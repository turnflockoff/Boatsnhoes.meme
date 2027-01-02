"""The weekly vulnerability check asks PyPI safely (`pypi-fetch-v1`, code audit
hundred-and-twenty-fourth pass; see app/vuln_check.py).

Shown on 0.5.219 with real local servers standing in for PyPI (the `vuln-check` workflow
runs every Monday, unattended, and had no time limit, so GitHub's 6 hours applied):
  * an answer whose headers came one byte every 0.25 s was accepted after 86 s; httpx's
    `timeout=20` limits each single read, not the answer, so a drip never trips it;
  * a 298 KB gzip answer was unpacked to 300 MB and parsed (peak memory 620 MB to 1.4 GB),
    because httpx asks for compression and unpacks it; there was no size limit at all;
  * an answer nested 100,000 brackets deep crashed the run with a RecursionError, and a
    record with `"aliases": 5` with a TypeError: traceback, no report, no other package;
  * `"vulnerabilities"` written twice, a real record first and `[]` second, passed as
    "no known problems" (Python keeps the last copy); a record with no id was skipped the
    same way;
  * a redirect to another site was followed (the other site was asked) before it was
    refused.

These tests use real sockets on 127.0.0.1 for the getter, and the real fetcher and checker.
"""
from __future__ import annotations

import gzip
import json
import random
import socket
import threading
import time
from pathlib import Path

import pytest

from app import site_check as sc
from app import vuln_check as vc
from tests.test_fetch_deadline import Scripted, _read_request, answer, drip, silent

SHORT = 1.0
H = "sha256:" + "a" * 64
REPO = Path(__file__).resolve().parents[2]


def ok_body(name="p", version="1.0", vulns=()) -> bytes:
    return json.dumps({"info": {"name": name, "version": version},
                       "vulnerabilities": list(vulns)}).encode()


def http(body: bytes, status="200 OK", extra=b"") -> bytes:
    return (f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n").encode() + extra + b"\r\n" + body


def fetcher(s: Scripted, **kw):
    kw.setdefault("retries", 0)
    kw.setdefault("deadline", SHORT)
    return vc.make_pypi_fetch(base=s.url().rstrip("/") + "/pypi", **kw)


def lookup(s: Scripted, **kw) -> tuple[float, object]:
    start = time.monotonic()
    try:
        result: object = fetcher(s, **kw)("p", "1.0")
    except vc.LookupFailed as e:
        result = e
    return time.monotonic() - start, result


def lock(**pkgs: str) -> str:
    return "\n".join(f"{n}=={v} \\\n    --hash={H}" for n, v in pkgs.items()) + "\n"


NO_EXCEPTIONS = {"schema": vc.EXCEPTIONS_SCHEMA, "exceptions": []}


def run_check(fetch, **pkgs) -> dict:
    return vc.check_vulns(lock(**(pkgs or {"p": "1.0"})), NO_EXCEPTIONS, fetch)


def details(result: dict, status: str) -> list[str]:
    return [c["detail"] for c in result["checks"] if c["status"] == status]


# ---------------------------------------------------------------- slow answers

@pytest.mark.parametrize("prefix", [
    b"HTTP/1.1 200 OK\r\nX-Slow: ",                          # headers never end
    b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n{",  # body never ends
], ids=["headers", "body"])
def test_a_dripping_answer_is_cut_at_the_deadline(prefix):
    with Scripted(drip(prefix)) as s:
        took, result = lookup(s)
    assert isinstance(result, vc.LookupFailed), result
    assert "no whole answer within 1 s" in str(result)
    assert took < SHORT + 1.5, took


def test_a_server_that_never_answers_is_cut_at_the_deadline():
    with Scripted(silent) as s:
        took, result = lookup(s)
    assert isinstance(result, vc.LookupFailed) and "no whole answer" in str(result), result
    assert took < SHORT + 1.5, took


def test_the_real_getter_gets_the_deadline_and_the_size_cap(monkeypatch):
    seen = []

    def spy(url, **kw):
        seen.append(kw)
        return sc.Response(200, {}, ok_body())
    monkeypatch.setattr(sc, "fetch_url", spy)
    assert vc.make_pypi_fetch()("p", "1.0")["info"]["name"] == "p"
    assert seen[0]["deadline"] == vc.ANSWER_SECONDS <= 60
    assert seen[0]["max_body"] == vc.MAX_ANSWER_BYTES + 1
    assert seen[0]["user_agent"].startswith(vc.SCHEMA)


class Several:
    """A server on 127.0.0.1 that answers connection i with scripts[i]."""

    def __init__(self, scripts):
        self.stop = threading.Event()
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(len(scripts))
        self.srv.settimeout(0.1)  # so the thread notices `stop` even if nobody connects
        self.port = self.srv.getsockname()[1]
        self.accepted = 0

        def run() -> None:
            for script in scripts:
                while True:
                    try:
                        conn, _ = self.srv.accept()
                        break
                    except TimeoutError:
                        if self.stop.is_set():
                            return
                    except OSError:
                        return
                self.accepted += 1
                try:
                    conn.settimeout(10)
                    script(conn, self.stop)
                except OSError:
                    pass
                finally:
                    conn.close()
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def url(self, scheme: str = "http") -> str:
        return f"{scheme}://127.0.0.1:{self.port}/"

    def __enter__(self) -> Several:
        return self

    def __exit__(self, *exc) -> None:
        self.stop.set()
        self.thread.join(5)
        self.srv.close()


def test_a_slow_first_answer_is_retried_once_and_the_second_one_counts():
    with Several([drip(b"HTTP/1.1 200 OK\r\nX-Slow: "), answer(http(ok_body()))]) as s:
        result = fetcher(s, retries=1, pause=0.0)("p", "1.0")
    assert result["info"]["version"] == "1.0" and s.accepted == 2


def test_two_slow_answers_are_a_lookup_fail_not_a_hang():
    drips = [drip(b"HTTP/1.1 200 OK\r\nX-Slow: ")] * 2
    with Several(drips) as s:
        start = time.monotonic()
        res = run_check(fetcher(s, retries=1, pause=0.0))
        took = time.monotonic() - start
    assert not res["ok"] and res["packages_checked"] == 0
    assert "couldn't reach PyPI (no whole answer within 1 s), tried 2 times; couldn't check it" in details(res, "fail")[0]
    assert took < 2 * SHORT + 2, took


def test_all_lookups_together_have_a_budget():
    calls = []
    now = [0.0]

    def fetch(name, version):
        calls.append(name)
        now[0] += 250.0  # each lookup takes 250 s of the 600 s budget
        return json.loads(ok_body(name, version))
    res = vc.check_vulns(lock(a="1", b="1", c="1", d="1"), NO_EXCEPTIONS, fetch,
                         clock=lambda: now[0])
    assert calls == ["a", "b", "c"]  # d is never asked: 750 s had passed when its turn came
    fails = details(res, "fail")
    assert len(fails) == 1 and fails[0].startswith("d==1: not asked, the run's 600 s")
    assert "couldn't check it" in fails[0] and not res["ok"] and res["packages_checked"] == 3


def test_the_workflow_has_a_time_limit():
    text = (REPO / ".github" / "workflows" / "vuln-check.yml").read_text()
    limits = [int(line.split(":")[1]) for line in text.splitlines()
              if line.strip().startswith("timeout-minutes:")]
    assert limits and all(0 < m <= 30 for m in limits)
    # the budget plus one slow last lookup (and its retry) fits inside it, with 5 minutes
    # left for checking out and installing
    assert vc.RUN_BUDGET_SECONDS + 2 * vc.ANSWER_SECONDS + 2 < min(limits) * 60 - 300


# ---------------------------------------------------------------- big and odd answers

def test_compression_is_not_asked_for_and_a_compressed_answer_is_refused():
    big = ok_body()[:-1] + b', "pad": "' + b" " * 5_000_000 + b'"}'
    packed = gzip.compress(big)
    asked = []

    def script(conn, stop):
        data = b""
        while b"\r\n\r\n" not in data:
            data += conn.recv(4096)
        asked.append(data.lower())
        conn.sendall(http(packed, extra=b"Content-Encoding: gzip\r\n"))
    with Scripted(script) as s:
        _took, result = lookup(s)
    assert isinstance(result, vc.LookupFailed) and "compressed (gzip)" in str(result), result
    # urllib asks for none ("identity"); httpx asked for gzip, deflate (and more) and unpacked it
    assert b"gzip" not in asked[0] and b"deflate" not in asked[0]
    assert b"user-agent: bnh-vuln-check/1" in asked[0]  # says who is asking, not "site-check"


@pytest.mark.parametrize("stated", [True, False], ids=["content-length", "until-close"])
def test_an_answer_over_the_size_cap_is_refused(stated):
    body = ok_body()[:-1] + b', "pad": "' + b"x" * 5000 + b'"}'
    raw = http(body) if stated else b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n" + body
    with Scripted(answer(raw)) as s:
        _took, result = lookup(s, max_bytes=1000)
    assert isinstance(result, vc.LookupFailed) and "over 1000 bytes" in str(result), result


def test_the_site_checkers_getter_reads_up_to_the_cap_it_is_given():
    # site_check keeps its own 2 MB cap; vuln_check asks for more (8 MiB + 1) and must get it.
    body = b"x" * (sc.MAX_BODY + 500_000)
    with Scripted(answer(http(body))) as s:
        r = sc.fetch_url(s.url(), deadline=5.0, max_body=len(body) + 1)
    assert r.status == 200 and len(r.body) == len(body)
    with Scripted(answer(http(body))) as s:
        assert len(sc.fetch_url(s.url(), deadline=5.0).body) == sc.MAX_BODY  # unchanged default


def test_an_answer_exactly_at_the_cap_is_read():
    body = ok_body()
    with Scripted(answer(http(body))) as s:
        _took, result = lookup(s, max_bytes=len(body))
    assert isinstance(result, dict) and result["info"]["name"] == "p", result


@pytest.mark.parametrize("raw, words", [
    (b"SSH-2.0-OpenSSH_9.6\r\n", "not a proper HTTP answer"),
    (b"HTTP/1.1 200 OK\r\nContent-Length: 999\r\n\r\n{\"info\"", "cut short"),
    (http(b"[" * 100_000 + b"]" * 100_000), "nested deeper than 32"),
    (http(b'{"info": {"name": "p", "version": "1.0"}, "vulnerabilities": NaN}'), "not plain JSON"),
    (http(b'{"info": {"name": "p", "version": "1.0"}, "vulnerabilities": [], "vulnerabilities": []}'),
     "appears twice"),
    (http(b"\xff\xfe{}"), "not UTF-8"),
], ids=["not-http", "cut-short", "deep", "nan", "duplicate-key", "not-utf8"])
def test_an_odd_answer_is_one_lookup_fail_not_a_crash(raw, words):
    with Scripted(answer(raw)) as s:
        res = run_check(fetcher(s))
    fails = details(res, "fail")
    assert len(fails) == 1 and fails[0].startswith("p==1.0: ") and words in fails[0], fails
    assert fails[0].endswith("couldn't check it") and res["packages_checked"] == 0


def test_a_duplicated_list_can_no_longer_hide_a_problem():
    # The first copy names a real problem, the second is empty: on 0.5.219 the package passed.
    rec = {"id": "GHSA-real", "aliases": ["CVE-2026-1"], "fixed_in": ["2.0"], "details": "Bad.",
           "summary": None, "link": "https://osv.dev/vulnerability/GHSA-real", "withdrawn": None}
    body = (b'{"info": {"name": "p", "version": "1.0"}, "vulnerabilities": [' + json.dumps(rec).encode()
            + b'], "vulnerabilities": []}')
    with Scripted(answer(http(body))) as s:
        res = run_check(fetcher(s))
    assert not res["ok"] and not details(res, "pass")


# ---------------------------------------------------------------- redirects

def test_a_redirect_to_another_site_is_refused_before_asking_it():
    with Several([answer(b"")]) as other:
        target = other.url() + "pypi/p/1.0/json"
        with Scripted(answer(http(b"", "302 Found", f"Location: {target}\r\n".encode()))) as s:
            _took, result = lookup(s)
        assert isinstance(result, vc.LookupFailed) and "another site" in str(result), result
        assert other.accepted == 0


def test_redirects_on_pypis_own_host_are_followed_a_few_times():
    def get_for(chain):
        asked = []

        def get(url, *, deadline, max_body):
            asked.append(url)
            nxt = chain.get(url)
            if nxt:
                return sc.Response(301, {"location": nxt}, b"")
            return sc.Response(200, {}, ok_body())
        return get, asked

    base = "https://pypi.org/pypi"
    hop = {f"{base}/p/1.0/json": "/pypi/p/1.0/json?a",
           f"{base}/p/1.0/json?a": "https://pypi.org/pypi/p/1.0/json?b"}
    get, asked = get_for(hop)
    assert vc.make_pypi_fetch(get)("p", "1.0")["info"]["name"] == "p"
    assert asked[-1] == f"{base}/p/1.0/json?b"

    loop = {f"{base}/p/1.0/json": "/pypi/p/1.0/json?1", f"{base}/p/1.0/json?1": "/pypi/p/1.0/json?2",
            f"{base}/p/1.0/json?2": "/pypi/p/1.0/json?3", f"{base}/p/1.0/json?3": "/pypi/p/1.0/json?4"}
    get, asked = get_for(loop)
    with pytest.raises(vc.LookupFailed, match="more than 3 times"):
        vc.make_pypi_fetch(get)("p", "1.0")
    assert len(asked) == 4

    get, _ = get_for({f"{base}/p/1.0/json": "http://pypi.org/pypi/p/1.0/json"})
    with pytest.raises(vc.LookupFailed, match="redirected to http, not https"):
        vc.make_pypi_fetch(get)("p", "1.0")


# ---------------------------------------------------------------- record shapes

GOOD = {"id": "GHSA-x", "aliases": ["CVE-2026-2"], "fixed_in": ["2.0"], "details": "Bad.",
        "summary": None, "link": "https://osv.dev/vulnerability/GHSA-x", "source": "osv",
        "withdrawn": None}


@pytest.mark.parametrize("record, words", [
    ("GHSA-x", "record 1 is not an object"),
    ({**GOOD, "id": ""}, "record 1 has no id"),
    ({k: v for k, v in GOOD.items() if k != "id"}, "record 1 has no id"),
    ({**GOOD, "id": 7}, "record 1 has no id"),
    ({**GOOD, "aliases": 5}, "'aliases' is not a list of text"),
    ({**GOOD, "aliases": "CVE-2026-2"}, "'aliases' is not a list of text"),
    ({**GOOD, "fixed_in": [2.0]}, "'fixed_in' is not a list of text"),
    ({**GOOD, "summary": {"a": 1}}, "'summary' is not text"),
    ({**GOOD, "link": ["x"]}, "'link' is not text"),
    ({**GOOD, "withdrawn": {"at": "now"}}, "'withdrawn' is not a date"),
    ({**GOOD, "aliases": ["A"] * (vc.MAX_NAMES + 1)}, f"(limit {vc.MAX_NAMES})"),
])
def test_a_malformed_record_is_couldnt_check_never_clean_never_a_crash(record, words):
    def fetch(name, version):
        return {"info": {"name": name, "version": version}, "vulnerabilities": [GOOD, record][1:]}
    res = run_check(fetch)
    fails = details(res, "fail")
    assert len(fails) == 1 and words in fails[0] and fails[0].endswith("couldn't check it"), fails
    assert not details(res, "pass") and res["packages_checked"] == 0


def test_too_many_records_is_couldnt_check():
    many = [{**GOOD, "id": f"GHSA-{i}", "aliases": []} for i in range(vc.MAX_RECORDS + 1)]
    res = run_check(lambda n, v: {"info": {"name": n, "version": v}, "vulnerabilities": many})
    assert f"{vc.MAX_RECORDS + 1} vulnerability records (limit {vc.MAX_RECORDS})" in details(res, "fail")[0]


def test_real_shaped_records_still_pass_through_unchanged():
    withdrawn = {**GOOD, "id": "GHSA-old", "aliases": [], "withdrawn": "2026-01-02T00:00:00Z"}
    twin = {**GOOD, "id": "PYSEC-1", "aliases": ["GHSA-x", "CVE-2026-2"]}
    res = run_check(lambda n, v: {"info": {"name": n, "version": v},
                                  "vulnerabilities": [GOOD, twin, withdrawn]})
    assert res["packages_checked"] == 1 and len(res["findings"]) == 1
    assert res["findings"][0]["ids"] == ["GHSA-x", "PYSEC-1"] and res["fetch_rule"] == "pypi-fetch-v1"
    assert any("1 withdrawn" in d for d in details(res, "note"))


# ---------------------------------------------------------------- grouping

def _reference_groups(records):
    """The 0.5.219 pairwise merge, kept here to check the new one gives the same answer."""
    groups = []
    for rec in records:
        if rec.get("withdrawn"):
            continue
        names = {rec["id"].strip().upper()} | {a.strip().upper() for a in rec.get("aliases") or []
                                               if a.strip()}
        hits = [g for g in groups if g & names]
        merged = set(names)
        for g in hits:
            merged |= g
            groups.remove(g)
        groups.append(merged)
    return sorted(sorted(g) for g in groups)


def test_grouping_matches_the_old_merge_on_random_records():
    rng = random.Random(220)
    for _ in range(200):
        pool = [f"N-{i}" for i in range(rng.randint(1, 30))]
        recs = [{"id": rng.choice(pool), "aliases": rng.sample(pool, rng.randint(0, min(3, len(pool)))),
                 "withdrawn": rng.choice([None, None, None, "2026-01-01"])}
                for _ in range(rng.randint(0, 25))]
        groups, _w = vc.group_vulns(recs)
        assert sorted(sorted(g["_names"]) for g in groups) == _reference_groups(recs)


def test_grouping_the_largest_allowed_answer_is_quick():
    recs = [{"id": f"GHSA-{i}", "aliases": [f"CVE-{i}", f"CVE-{i + 1}"] + [f"X-{i}-{j}" for j in range(20)]}
            for i in range(vc.MAX_RECORDS)]
    start = time.monotonic()
    groups, _w = vc.group_vulns(recs)
    assert len(groups) == 1  # each shares a CVE with the next: one chain
    assert time.monotonic() - start < 2.0
