"""Netlify's routing files read the way Netlify reads them (`netlify-config-v1`).

    python -m app.netlify_rules [--root ..]

The repo keeps its internal folders (`docs/`, `prototype/`, `prompts/`, `.github/`) off the
public site with 404 rules in `netlify.toml`. Before 0.5.286 the site check found those
rules by looking for any `[[redirects]]` entry with `status = 404` and a `from` ending in
`/*`, and looked at nothing else. It passed, and treated the folder as hidden, when:

  * the rule had no `force = true`. Netlify's redirect rules don't apply where a file
    exists ("shadowing"; `force` is "`false` by default", and its docs say a 404 rule like
    this is "only ... returned for nonexistent assets"), so every real file in `docs/`
    would still be served;
  * another rule came first. Netlify "will process the first matching rule it finds,
    reading from top to bottom", and "Rules in the `_redirects` file are always processed
    first". A `_redirects` file with `/docs/* /docs/:splat 200!`, or a `/*` rule above the
    404 rules in `netlify.toml`, wins, and the check never read `_redirects` at all;
  * the rule had `conditions`, `query` or `signed`, so it hides the folder only from some
    visitors (one country, one browser language, requests with a given query string);
  * the rule's own target was inside the folder (`to = "/docs/:splat"`): a forced 404 then
    serves that file's contents, with a 404 status;
  * a rule was deleted: nothing said `/prompts/` should be hidden, so its absence passed;
  * `netlify.toml` itself didn't parse: the check crashed instead of failing.

And `netlify.toml` can set headers too (`[[headers]]`). Netlify's headers page doesn't say
how those combine with `_headers` (the 0.5.284 check reads `_headers` only), so a
`Strict-Transport-Security = "max-age=0"` there wasn't seen.

The rules now (this module, standard library only, so the weekly site check still needs
nothing installed):

  * rules are read in Netlify's order: every `_redirects` line first, then `netlify.toml`'s
    `[[redirects]]`, top to bottom;
  * each private folder that exists in the site's root must be hidden, and the *first* rule
    that could match any path in it must be exactly `/<folder>/*`, `status = 404` with
    `force = true` (`404!` in `_redirects`), with no conditions, query or signature, and a
    target that is a plain page on this site, outside every private folder. Matching is
    worked out per path segment (`:name` matches any one segment, `*` the rest), and an
    earlier rule counts if it *could* match, so a `/*` or `/:any/*` rule above the 404 rule
    fails. To be safe either way, earlier rules are compared without case and after
    percent-decoding (Netlify's matching is case-sensitive, so this can only be stricter);
  * other forced, unconditional 404 rules of the same shape (`/drafts/*`) also count as
    hiding their folder, so the page list leaves them out, as before;
  * no `[[headers]]` entry in `netlify.toml` may set one of the six security headers
    (`app.header_once.SECURITY`): they live in `_headers` only, where they are checked, so
    whatever Netlify does with two sources, the checked value is the sent value. Other
    headers may be set there;
  * `[build] publish` must be `.` (the checks read the repo root; another folder would make
    them check files that aren't served), a `[context.*]` section may not change `publish`,
    `redirects` or `headers`, and there may be no edge functions (`edge_functions` in
    `netlify.toml`, or a `netlify/edge-functions/` folder): Netlify "processes edge
    functions before redirects", and this check can't read what they do;
  * a `netlify.toml` that doesn't parse, or a `_redirects` line it can't read, fails.

What it doesn't do: it doesn't model Netlify's pretty URLs, proxies to other sites, or
Netlify Identity roles beyond "a rule with conditions doesn't count as hiding". The live
check (`python -m app.site_check live`) still asks the deployed site for a real file in each
private folder and expects a 404.
"""
from __future__ import annotations

import argparse
import re
import sys
import tomllib
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

from app import header_once

RULE = "netlify-config-v1"
PRIVATE = ("docs", "prototype", "prompts", ".github")  # kept off the site, stay on GitHub
_STATUS = re.compile(r"(\d{3})(!?)")  # always fullmatch: `$` would allow a final newline
_CONTEXT_KEYS = ("publish", "redirects", "headers", "edge_functions")


@dataclass
class Rule:
    where: str          # "_redirects line 3" / "netlify.toml [[redirects]] #2"
    src: str
    to: str
    status: int
    force: bool
    conditional: list[str] = field(default_factory=list)  # names of conditions present


def _parse_redirects_file(text: str) -> tuple[list[Rule], list[str]]:
    """`_redirects`: `from [key=value ...] to [status[!]] [Condition=a,b ...]`, one per line."""
    rules, problems = [], []
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        tokens = line.split()
        where = f"_redirects line {number}"
        src, rest = tokens[0], tokens[1:]
        query = []
        while rest and "=" in rest[0] and not rest[0].startswith(("/", "http:", "https:")):
            query.append(rest.pop(0))
        if not rest:
            problems.append(f"{where}: no target after {src!r}, so it can't be read")
            continue
        to, rest = rest[0], rest[1:]
        status, force = 301, False
        if rest and _STATUS.fullmatch(rest[0]):
            found = _STATUS.fullmatch(rest.pop(0))
            status, force = int(found.group(1)), found.group(2) == "!"
        conditional = (["query"] if query else []) + [t.split("=", 1)[0] for t in rest]
        if not src.startswith("/") and not src.startswith(("http:", "https:")):
            problems.append(f"{where}: {src!r} isn't a path, so it can't be read")
            continue
        rules.append(Rule(where, src, to, status, force, conditional))
    return rules, problems


def _toml_rules(data: dict) -> tuple[list[Rule], list[str]]:
    rules, problems = [], []
    entries = data.get("redirects", [])
    if not isinstance(entries, list):
        return [], ["netlify.toml: `redirects` isn't a list of [[redirects]] tables"]
    for number, entry in enumerate(entries, 1):
        where = f"netlify.toml [[redirects]] #{number}"
        if not isinstance(entry, dict):
            problems.append(f"{where}: isn't a table")
            continue
        src, to = entry.get("from"), entry.get("to", "")
        status, force = entry.get("status", 301), entry.get("force", False)
        if not isinstance(src, str) or not isinstance(to, str):
            problems.append(f"{where}: `from` and `to` must be text")
            continue
        if isinstance(status, bool) or not isinstance(status, int) or not isinstance(force, bool):
            problems.append(f"{where}: `status` must be a number and `force` true or false")
            continue
        conditional = [k for k in ("conditions", "query", "signed") if entry.get(k)]
        rules.append(Rule(where, src, to, status, force, conditional))
    return rules, problems


def _segments(path: str) -> list[str]:
    parts = path.split("?", 1)[0].split("/")[1:]
    while parts and parts[-1] == "":  # Netlify matches with or without a trailing slash
        parts.pop()
    return parts


def could_match_inside(pattern: str, folder: str, loose: bool = True) -> bool:
    """Could a rule's `from` match the folder's own address or any path inside it?

    `folder` is like "docs" or "a/b". With `loose`, both sides are percent-decoded and
    compared without case, which can only find more matches than Netlify does."""
    if pattern.startswith(("http:", "https:")):  # a rule for one host: its path still counts
        pattern = "/" + pattern.split("//", 1)[-1].partition("/")[2]
    if loose:
        pattern, folder = urllib.parse.unquote(pattern).casefold(), folder.casefold()
    want = [s for s in folder.split("/") if s]
    for i, seg in enumerate(_segments(pattern)):
        if seg == "*":
            return True
        if i >= len(want):
            return True  # every folder segment matched and the pattern goes deeper
        if seg.endswith("*") and want[i].startswith(seg[:-1]):
            return True
        if seg.startswith(":") or seg == want[i]:
            continue
        return False
    return len(_segments(pattern)) >= len(want)


def _hides(rule: Rule, folder: str) -> str | None:
    """None when this rule really hides /folder/, else why not."""
    if rule.src != f"/{folder}/*":
        return (f"{rule.where} ({rule.src} -> {rule.to}) is read before any rule that hides "
                f"/{folder}/: Netlify uses the first rule that matches, so put the 404 rule first")
    if rule.status != 404:
        return f"{rule.where}: /{folder}/* answers {rule.status}, not 404"
    if not rule.force:
        return (f"{rule.where}: /{folder}/* has no force = true (`404!` in _redirects), so Netlify "
                f"still serves every file that exists there; only missing paths get the 404")
    if rule.conditional:
        return (f"{rule.where}: /{folder}/* has {', '.join(rule.conditional)}, so it hides the "
                f"folder only from some visitors or requests")
    to = rule.to.split("?", 1)[0]
    if not to.startswith("/") or ":" in to or "*" in to:
        return (f"{rule.where}: /{folder}/* shows {rule.to!r}; a 404 rule must show a plain page "
                f"on this site (like /404.html), not another site or a path built from the request")
    for other in PRIVATE:
        if could_match_inside(to, other):
            return (f"{rule.where}: /{folder}/* shows {rule.to!r}, which is inside /{other}/: a "
                    f"forced 404 serves that file's contents to anyone")
    return None


def load(root: Path) -> tuple[dict, list[Rule], list[str]]:
    """(netlify.toml as data, rules in Netlify's order, problems reading them)."""
    root = Path(root)
    rules, problems, data = [], [], {}
    redirects = root / "_redirects"
    if redirects.is_file():
        found, bad = _parse_redirects_file(redirects.read_text(encoding="utf-8", errors="replace"))
        rules += found
        problems += bad
    toml = root / "netlify.toml"
    if toml.is_file():
        try:
            data = tomllib.loads(toml.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            problems.append(f"netlify.toml doesn't parse ({exc}), so Netlify may refuse the "
                            f"deploy and nothing in it can be checked")
            data = {}
        found, bad = _toml_rules(data)
        rules += found
        problems += bad
    return data, rules, problems


def hidden_prefixes(root: Path) -> list[str]:
    """Folders Netlify really answers with 404, like "/docs/": the first rule that could
    match the folder is a forced, unconditional 404 for exactly that folder."""
    _, rules, _ = load(root)
    out = []
    for rule in rules:
        if rule.status == 404 and rule.src.endswith("/*") and rule.src.startswith("/"):
            folder = rule.src[1:-2]
            if not folder or "*" in folder or ":" in folder:
                continue
            first = next((r for r in rules if could_match_inside(r.src, folder)), None)
            if first is rule and _hides(rule, folder) is None and f"/{folder}/" not in out:
                out.append(f"/{folder}/")
    return out


def private_folders(root: Path) -> list[str]:
    """The private folders that exist in this site's root, like "/docs/"."""
    return [f"/{name}/" for name in PRIVATE if (Path(root) / name).is_dir()]


def check(root: Path) -> list[tuple[str, str]]:
    """(status, detail) lines: "pass", "fail" or "note"."""
    root = Path(root)
    out: list[tuple[str, str]] = []
    data, rules, problems = load(root)
    out += [("fail", f"{p} ({RULE})") for p in problems]
    for prefix in private_folders(root):
        folder = prefix.strip("/")
        first = next((r for r in rules if could_match_inside(r.src, folder)), None)
        if first is None:
            out.append(("fail", f"nothing hides {prefix}: add a [[redirects]] rule from "
                        f"\"/{folder}/*\" to \"/404.html\" with status = 404 and force = true ({RULE})"))
            continue
        why = _hides(first, folder)
        out.append(("fail", f"{why} ({RULE})") if why else
                   ("pass", f"{prefix} is hidden: {first.where} is the first rule for it, "
                    f"a forced 404 with no conditions ({RULE})"))
    headers = data.get("headers", [])
    for number, entry in enumerate(headers if isinstance(headers, list) else [], 1):
        values = entry.get("values", {}) if isinstance(entry, dict) else {}
        for name in values if isinstance(values, dict) else {}:
            if str(name).strip().casefold() in header_once.SECURITY:
                out.append(("fail", f"netlify.toml [[headers]] #{number} (for {entry.get('for')!r}) "
                            f"sets {name}: security headers live in _headers only, where they're "
                            f"checked; Netlify doesn't say how the two files combine ({RULE})"))
    build = data.get("build", {}) if isinstance(data.get("build", {}), dict) else {}
    publish = build.get("publish")
    if publish is not None and str(publish).strip().rstrip("/") not in (".", ""):
        out.append(("fail", f"netlify.toml publishes {publish!r}, but every check here reads the "
                    f"repo root (publish = \".\") ({RULE})"))
    contexts = data.get("context", {}) if isinstance(data.get("context", {}), dict) else {}
    for name, ctx in contexts.items():
        changed = [k for k in _CONTEXT_KEYS if isinstance(ctx, dict) and k in ctx]
        if changed:
            out.append(("fail", f"netlify.toml [context.{name}] changes {', '.join(changed)}: this "
                        f"check reads only the main settings, so keep those there ({RULE})"))
    if "edge_functions" in data or "edge_functions" in build or (root / "netlify" / "edge-functions").is_dir():
        out.append(("fail", "edge functions are set up: Netlify runs them before redirects, so one "
                    f"could answer for a hidden folder, and this check can't read them ({RULE})"))
    if not any(s == "fail" for s, _ in out):
        out.append(("pass", f"netlify.toml and _redirects read in Netlify's order: "
                    f"{len(private_folders(root))} private folders hidden, no security headers "
                    f"outside _headers ({RULE})"))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.netlify_rules", description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[2]),
                    help="the site's folder, holding netlify.toml (default: the repo)")
    args = ap.parse_args(argv)
    lines = check(Path(args.root))
    for status, detail in lines:
        print(f"{'FAIL' if status == 'fail' else status:<5} {detail}")
    return 1 if any(s == "fail" for s, _ in lines) else 0


if __name__ == "__main__":
    sys.exit(main())
