"""Check every locked package for known security problems (`vuln-check-v1`).

`requirements.lock` pins each package to one exact version (see `app.deps_check`). A version
that was fine the day it was locked can later turn out to have a security hole. This tool
asks the Python Package Index (PyPI) about each exact locked version. PyPI's answer includes
the known problems for that version from the Open Source Vulnerabilities database (OSV),
the same source `pip-audit` uses by default.

    python -m app.vuln_check [--lock requirements.lock] [--exceptions vuln-exceptions.json]
                             [--out vuln-check.json]

For every package in the lock (Windows-only ones too), one plain GET to
`https://pypi.org/pypi/<name>/<version>/json`:
  * `vulns` pass: PyPI knows no problem for that exact version.
  * `vulns` fail: it knows one. Records that are the same problem under different names
    (a GHSA id, a PYSEC id, a CVE number) are shown once, with the version that fixes it.
    Fix: raise the version in requirements.txt and re-make the lock (see its header).
  * `vulns` note: a problem a person looked at and accepted for now, listed in
    `vuln-exceptions.json` (`bnh-vuln-exceptions/1`) with the package, the problem's id,
    why it's acceptable, the day it was reviewed and an end date at most 90 days later. On
    the end date it fails again until someone looks again. An exception that no longer
    matches anything is a note (remove it); a malformed or expired one fails.
  * `lookup` fail: PyPI couldn't be reached (after one retry), didn't know the version, or
    answered about a different package or without any vulnerability data. "Couldn't check"
    never counts as clean.

How PyPI is asked (`pypi-fetch-v1`, 0.5.220; the weekly workflow runs this unattended):
  * each answer must arrive whole within ANSWER_SECONDS (connecting, TLS, headers and body
    together), through the same watchdog as the site checker (`app/site_check.py`,
    `fetch-deadline-v1`); a slow, cut-short or not-HTTP answer is retried once, then a
    `lookup` fail for that package, never a crash;
  * no compression is asked for and a compressed answer is refused; at most
    MAX_ANSWER_BYTES are read;
  * redirects are followed only to https on PyPI's own host, at most MAX_REDIRECTS times;
  * the answer must be plain JSON (`app/json_file.py`: no key written twice, no NaN, at
    most 32 levels deep), and every vulnerability record must have the shape PyPI uses (an
    `id`, lists of text for `aliases` and `fixed_in`, text or null elsewhere; at most
    MAX_RECORDS); anything else is "couldn't check", never "no known problems";
  * all lookups together get RUN_BUDGET_SECONDS; packages not asked by then fail as not
    checked.

Prints one line per check, writes a `bnh-vuln-check/1` JSON report with `--out` (never over
an existing file), exits 0 when nothing failed, 1 when something did, 2 on a usage error or
an unreadable lock or exceptions file. It reads only public data and sends only package
names and versions; it installs, changes and uploads nothing. It only knows problems that
have been reported and published, so a pass means "nothing known today", not "safe".
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urljoin, urlsplit

from packaging.utils import canonicalize_name

from app import deps_check, json_file, out_file, site_check
from app.screen import say

SCHEMA = "bnh-vuln-check/1"
RULE = "vuln-check-v1"
FETCH_RULE = "pypi-fetch-v1"
ANSWER_SECONDS = 30.0  # one answer, from connecting to its last byte
RUN_BUDGET_SECONDS = 600.0  # every lookup together; the 32 real ones take about 3 s
MAX_ANSWER_BYTES = 8 * 1024 * 1024  # the biggest real answer seen is 1.2 MB (758 records)
MAX_RECORDS = 5000  # vulnerability records in one answer
MAX_NAMES = 100  # aliases in one record
MAX_REDIRECTS = 3
EXCEPTIONS_SCHEMA = "bnh-vuln-exceptions/1"
DEFAULT_LOCK = deps_check.DEFAULT_LOCK
DEFAULT_EXCEPTIONS = deps_check.PROTOTYPE_DIR / "vuln-exceptions.json"
PYPI_JSON = "https://pypi.org/pypi"
MAX_EXCEPTION_DAYS = 90
DETAIL_CHARS = 200


class LookupFailed(Exception):
    """PyPI couldn't tell us about this version (network trouble, unknown version, ...)."""


# A fetcher takes (canonical name, version) and returns PyPI's JSON answer as a dict,
# or raises LookupFailed.
Fetcher = Callable[[str, str], dict]
# A getter does one GET and returns site_check.Response, or raises site_check.FetchError.
Getter = Callable[..., "site_check.Response"]


def _get(url: str, *, deadline: float, max_body: int) -> "site_check.Response":
    return site_check.fetch_url(url, timeout=deadline, deadline=deadline, max_body=max_body,
                                user_agent=f"{SCHEMA} (+https://boatsnhoes.meme)")


def make_pypi_fetch(get: Getter | None = None, *, base: str = PYPI_JSON, retries: int = 1,
                    pause: float = 2.0, sleep: Callable[[float], None] = time.sleep,
                    deadline: float = ANSWER_SECONDS, max_bytes: int = MAX_ANSWER_BYTES) -> Fetcher:
    """Return a fetcher that asks PyPI's JSON API (`pypi-fetch-v1`). `get` does one GET
    (tests pass a fake); by default `site_check.fetch_url`, which ends any answer that isn't
    whole within `deadline` seconds. No-answer, slow or broken answers, 429 and 5xx are
    retried `retries` times."""
    get = get or _get
    home = urlsplit(base)

    def one(url: str):
        """Follow redirects on PyPI's own https host only; return the final Response."""
        for _ in range(MAX_REDIRECTS + 1):
            r = get(url, deadline=deadline, max_body=max_bytes + 1)
            if r.status not in site_check.REDIRECT_CODES:
                return r
            where = urljoin(url, r.headers.get("location", ""))
            to = urlsplit(where)
            if to.netloc == home.netloc and to.scheme != home.scheme:
                raise LookupFailed(f"PyPI redirected to {say(to.scheme, 10)}, not {home.scheme}")
            if (to.scheme, to.netloc) != (home.scheme, home.netloc):
                raise LookupFailed(f"PyPI redirected to another site ({say(to.netloc or where, 80)})")
            url = where
        raise LookupFailed(f"PyPI redirected more than {MAX_REDIRECTS} times")

    def fetch(name: str, version: str) -> dict:
        url = f"{base}/{quote(name, safe='')}/{quote(version, safe='')}/json"
        last = ""
        for attempt in range(retries + 1):
            if attempt:
                sleep(pause)
            try:
                r = one(url)
            except site_check.FetchError as e:
                last = f"couldn't reach PyPI ({say(str(e), 120)})"
                continue
            if r.status == 404:
                raise LookupFailed("PyPI has no such version (404)")
            if r.status == 429 or r.status >= 500:
                last = f"PyPI answered {r.status}"
                continue
            if r.status != 200:
                raise LookupFailed(f"PyPI answered {r.status}")
            encoding = r.headers.get("content-encoding", "identity").strip().lower()
            if encoding not in ("", "identity"):
                raise LookupFailed(f"PyPI's answer was compressed ({say(encoding, 20)}), "
                                   "which wasn't asked for")
            if len(r.body) > max_bytes:
                raise LookupFailed(f"PyPI's answer was over {max_bytes} bytes")
            try:
                data = json_file.parse(r.body, "PyPI's answer")
            except json_file.UnsafeJSONError as e:
                raise LookupFailed(f"{e}") from None
            if not isinstance(data, dict):
                raise LookupFailed("PyPI's answer wasn't a JSON object")
            return data
        raise LookupFailed(last + (f", tried {retries + 1} times" if retries else ""))

    fetch.close = lambda: None  # type: ignore[attr-defined]  # nothing kept open between lookups
    return fetch


def record_problem(records: list) -> str | None:
    """None if every vulnerability record has the shape PyPI uses, else why not (one line).
    A record that can't be read is never skipped: "couldn't check" is not "clean"."""
    if len(records) > MAX_RECORDS:
        return f"{len(records)} vulnerability records (limit {MAX_RECORDS})"
    for i, rec in enumerate(records, start=1):
        where = f"vulnerability record {i}"
        if not isinstance(rec, dict):
            return f"{where} is not an object"
        vid = rec.get("id")
        if not isinstance(vid, str) or not vid.strip():
            return f"{where} has no id"
        for key in ("aliases", "fixed_in"):
            value = rec.get(key)
            if value is None:
                continue
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                return f"{where} ({say(vid, 40)}): '{key}' is not a list of text"
            if len(value) > MAX_NAMES:
                return f"{where} ({say(vid, 40)}): {len(value)} entries in '{key}' (limit {MAX_NAMES})"
        for key in ("summary", "details", "link"):
            if rec.get(key) is not None and not isinstance(rec.get(key), str):
                return f"{where} ({say(vid, 40)}): '{key}' is not text"
        if not isinstance(rec.get("withdrawn"), (str, bool, type(None))):
            return f"{where} ({say(vid, 40)}): 'withdrawn' is not a date, true/false or null"
    return None


# ------------------------------------------------------------------ exceptions file

def _date(value, field: str) -> dt.date:
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError:
        raise ValueError(f"'{field}' must be a date like 2026-11-24, got {value!r}") from None


def load_exceptions(path: Path) -> dict:
    """Read the exceptions file. A missing file means "no exceptions"."""
    try:  # strict JSON, a regular file only (`repo-json-v1`)
        data = deps_check.load_repo_json(path, "exceptions file")
    except FileNotFoundError:
        return {"schema": EXCEPTIONS_SCHEMA, "exceptions": []}
    if not isinstance(data, dict) or data.get("schema") != EXCEPTIONS_SCHEMA:
        raise ValueError(f"{path.name}: expected schema {EXCEPTIONS_SCHEMA!r}")
    if not isinstance(data.get("exceptions"), list):
        raise ValueError(f"{path.name}: needs an 'exceptions' list (it can be empty)")
    return data


def check_exceptions(data: dict, today: dt.date, report: deps_check.Report) -> list[dict]:
    """Validate each exception; return the usable ones (well-formed and not expired)."""
    usable: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for i, ex in enumerate(data.get("exceptions", []), start=1):
        where = f"exception {i}"
        if not isinstance(ex, dict):
            report.add("fail", "exception", f"{where} is not an object")
            continue
        pkg = canonicalize_name(str(ex.get("package", "")).strip()) if str(ex.get("package", "")).strip() else ""
        vid = str(ex.get("id", "")).strip()
        reason = str(ex.get("reason", "")).strip()
        if not pkg or not vid:
            report.add("fail", "exception", f"{where} needs a 'package' and the problem's 'id'")
            continue
        where = f"exception for {pkg} {vid}"
        if len(reason) < 20:
            report.add("fail", "exception", f"{where}: 'reason' must say in a sentence why it's acceptable", pkg)
            continue
        try:
            reviewed = _date(ex.get("reviewed"), "reviewed")
            expires = _date(ex.get("expires"), "expires")
        except ValueError as e:
            report.add("fail", "exception", f"{where}: {e}", pkg)
            continue
        if reviewed > today:
            report.add("fail", "exception", f"{where}: reviewed date {reviewed} is in the future", pkg)
            continue
        if expires <= reviewed or (expires - reviewed).days > MAX_EXCEPTION_DAYS:
            report.add("fail", "exception", f"{where}: 'expires' must be after 'reviewed' and at most "
                       f"{MAX_EXCEPTION_DAYS} days later", pkg)
            continue
        if (pkg, vid.upper()) in seen:
            report.add("fail", "exception", f"{where} is listed twice", pkg)
            continue
        seen.add((pkg, vid.upper()))
        if today >= expires:
            report.add("fail", "exception", f"{where} ended on {expires}; look at it again: upgrade, "
                       "or renew it with a new reason and dates", pkg)
            continue
        usable.append({"package": pkg, "id": vid, "reason": reason,
                       "reviewed": str(reviewed), "expires": str(expires), "used": False})
    return usable


# ------------------------------------------------------------------ findings

def group_vulns(records: list) -> tuple[list[dict], int]:
    """Merge records that name the same problem (shared id or alias). Withdrawn records are
    dropped. Returns (groups, number withdrawn). Records must have passed `record_problem`.
    Linear in the number of names (`pypi-fetch-v1`; the old pairwise merge took seconds
    on a few thousand records)."""
    live = []
    withdrawn = 0
    for rec in records:
        if rec.get("withdrawn"):
            withdrawn += 1
            continue
        live.append(rec)

    parent: dict[str, str] = {}

    def root(n: str) -> str:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    rec_names = []
    for rec in live:
        names = {str(rec["id"]).strip().upper()} | {a.strip().upper() for a in rec.get("aliases") or []
                                                    if a.strip()}
        rec_names.append(names)
        first = None
        for n in sorted(names):
            parent.setdefault(n, n)
            if first is None:
                first = root(n)
            else:
                r = root(n)
                if r != first:
                    parent[r] = first
    groups: dict[str, dict] = {}
    for rec, names in zip(live, rec_names):
        g = groups.setdefault(root(next(iter(names))), {"names": set(), "records": []})
        g["names"] |= names
        g["records"].append(rec)

    out = []
    for g in groups.values():
        recs = g["records"]
        ids = sorted({str(r["id"]).strip() for r in recs})
        aliases = sorted({a.strip() for r in recs for a in (r.get("aliases") or []) if a.strip()} - set(ids))
        fixed = sorted({v for r in recs for v in (r.get("fixed_in") or [])})
        text = next((str(r.get("summary") or r.get("details") or "").strip() for r in recs
                     if (r.get("summary") or r.get("details"))), "")
        text = " ".join(text.split())
        if len(text) > DETAIL_CHARS:
            text = text[: DETAIL_CHARS - 3] + "..."
        link = next((str(r["link"]) for r in sorted(recs, key=lambda r: str(r["id"])) if r.get("link")), "")
        out.append({"ids": ids, "aliases": aliases, "fixed_in": fixed, "summary": text,
                    "link": link, "_names": g["names"]})
    out.sort(key=lambda f: f["ids"][0])
    return out, withdrawn


def _label(f: dict) -> str:
    cves = [a for a in f["aliases"] + f["ids"] if a.upper().startswith("CVE-")]
    return ", ".join(f["ids"]) + (f" ({', '.join(sorted(set(cves)))})" if cves else "")


def check_vulns(lock_text: str, exceptions: dict, fetch: Fetcher, today: dt.date | None = None,
                budget: float = RUN_BUDGET_SECONDS,
                clock: Callable[[], float] = time.monotonic) -> dict:
    today = today or dt.date.today()
    started = clock()
    report = deps_check.Report("vulns")
    entries = deps_check.parse_lock(lock_text, report)
    if not entries:
        report.add("fail", "lookup", "the lock lists no packages to check")
    usable = check_exceptions(exceptions, today, report)
    findings: list[dict] = []
    checked = 0

    for e in entries:
        if clock() - started > budget:  # `pypi-fetch-v1`: a slow PyPI can't hold the run for hours
            report.add("fail", "lookup", f"{e.name}=={e.version}: not asked, the run's {budget:g} s "
                       "for all lookups was used up; couldn't check it", e.name)
            continue
        try:
            data = fetch(e.name, e.version)
        except LookupFailed as err:
            report.add("fail", "lookup", f"{e.name}=={e.version}: {err}; couldn't check it", e.name)
            continue
        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        got_name = canonicalize_name(str(info.get("name", ""))) if info.get("name") else ""
        if got_name != e.name or str(info.get("version", "")) != e.version:
            report.add("fail", "lookup", f"{e.name}=={e.version}: PyPI answered about "
                       f"{got_name or '?'}=={info.get('version', '?')}; couldn't check it", e.name)
            continue
        records = data.get("vulnerabilities")
        if not isinstance(records, list):
            report.add("fail", "lookup", f"{e.name}=={e.version}: PyPI's answer has no vulnerability "
                       "list; couldn't check it", e.name)
            continue
        problem = record_problem(records)
        if problem:
            report.add("fail", "lookup", f"{e.name}=={e.version}: PyPI's answer has {problem}; "
                       "couldn't check it", e.name)
            continue
        checked += 1
        groups, withdrawn = group_vulns(records)
        if withdrawn:
            report.add("note", "vulns", f"{e.name}=={e.version}: {withdrawn} withdrawn report(s) ignored", e.name)
        if not groups:
            report.add("pass", "vulns", f"{e.name}=={e.version}: no known problems", e.name)
            continue
        for g in groups:
            names = g.pop("_names")
            fix = f"fixed in {', '.join(g['fixed_in'])}" if g["fixed_in"] else "no fixed version listed yet"
            ex = next((x for x in usable if x["package"] == e.name and x["id"].upper() in names), None)
            finding = {"package": e.name, "version": e.version, **g, "accepted": None}
            if ex:
                ex["used"] = True
                finding["accepted"] = {k: ex[k] for k in ("id", "reason", "reviewed", "expires")}
                report.add("note", "vulns", f"{e.name}=={e.version}: {_label(g)}, {fix}; accepted until "
                           f"{ex['expires']} ({ex['reason']})", e.name)
            else:
                report.add("fail", "vulns", f"{e.name}=={e.version}: {_label(g)}, {fix}. "
                           f"{g['summary'] or 'No description.'} Raise the version in requirements.txt "
                           "and re-make the lock, or add a reviewed entry to vuln-exceptions.json", e.name)
            findings.append(finding)

    for ex in usable:
        if not ex["used"]:
            report.add("note", "exception", f"exception for {ex['package']} {ex['id']} matches nothing "
                       "in the lock any more; remove it", ex["package"])

    result = report.summary()
    result.update({
        "schema": SCHEMA,
        "rule": RULE,
        "checked_on": str(today),
        "source": "PyPI JSON API (OSV data)",
        "fetch_rule": FETCH_RULE,
        "packages": len(entries),
        "packages_checked": checked,
        "findings": findings,
    })
    return result


# ------------------------------------------------------------------ CLI

def main(argv: list[str] | None = None, fetch: Fetcher | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.vuln_check", description=__doc__.split("\n")[0])
    ap.add_argument("--lock", type=Path, default=DEFAULT_LOCK)
    ap.add_argument("--exceptions", type=Path, default=DEFAULT_EXCEPTIONS)
    ap.add_argument("--out", type=Path)
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if args.out is not None:  # `out-file-v2`: refuse a used or impossible name before checking
        try:
            out_file.check_new(args.out, out_file.CHECKED_NOTHING)
        except out_file.OutFileError as e:
            print(f"not written: {e}", file=sys.stderr)
            return 2
    try:
        lock_text = deps_check.read_repo_text(args.lock, "lock file")
        exceptions = load_exceptions(args.exceptions)
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    own = fetch is None
    fetch = fetch or make_pypi_fetch()
    try:
        result = check_vulns(lock_text, exceptions, fetch)
    finally:
        if own:
            fetch.close()  # type: ignore[attr-defined]
    deps_check._print(result)
    print(f"{result['packages_checked']} of {result['packages']} packages checked against PyPI "
          f"on {result['checked_on']}; {len(result['findings'])} known problem(s)")
    if args.out is not None:
        try:  # whole or not at all, never over or through anything (`out-file-v2`)
            out_file.write_new(args.out, (json.dumps(result, indent=2) + "\n").encode("utf-8"))
        except out_file.OutFileError as e:
            print(f"not written: {e}", file=sys.stderr)
            return 2
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
