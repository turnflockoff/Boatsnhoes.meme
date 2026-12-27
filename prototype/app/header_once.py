"""Security headers in `_headers` written once, under `/*` only, and read the way a browser
reads them (`header-once-v1`).

    python -m app.header_once [--root ..]

`python -m app.site_check static` (CI, every push) approved the security headers in the
`/*` block of `_headers` and looked at nothing else in the file. Before 0.5.284 it passed:

  * a second rule for one page, such as `/old-page` with `Strict-Transport-Security:
    max-age=0`. `/*` covers every page, so that page gets two values for the header. Whether
    Netlify sends both or only one, the check approved a value the page may not send, and a
    browser that sees `max-age=0` on any one answer forgets HSTS for the whole domain;
  * the same header written twice under `/*`. The two values were joined with ", ", the way
    HTTP joins repeated headers, and then read as one: `Referrer-Policy:
    strict-origin-when-cross-origin, unsafe-url` passed, while a browser uses the *last*
    policy it knows, here `unsafe-url`, which sends the full address of every page to
    every other site;
  * an HSTS value a browser reads differently: `xmax-age=31536000; max-age=0` passed (the
    old pattern found `max-age=31536000` inside `xmax-age`; a browser ignores the unknown
    `xmax-age` and uses `max-age=0`), and so did `max-age=31536000; max-age=0`, which
    RFC 6797 says a browser must ignore whole (each directive may appear once);
  * a Content-Security-Policy with a comma. A browser reads `A, B` as two policies and
    enforces both, so one more `script-src 'none'` after a comma blocks every script, while
    the check read one policy and said every script fits.

The rules now (this module, standard library only, so the weekly site check still needs
nothing installed):

  * each of the six security headers below is written at most once in the whole file, and
    only under `/*` (any other path, `/*` written twice included, is refused, so the value
    checked is the value every page gets, whatever Netlify does with overlapping rules);
  * Strict-Transport-Security is read per RFC 6797 6.1: directives split at `;` outside
    quotes, names without case, each name once, `max-age` required and plain digits
    (quoted is allowed), unknown directives ignored, and a comma refused;
  * Referrer-Policy is read the way the Referrer Policy spec says: split at commas, the
    last policy the browser knows is the one used (compared without case, which can only
    make the check stricter: a browser that ignored a capitalised policy would fall back to
    `strict-origin-when-cross-origin`, which leaks nothing);
  * a Content-Security-Policy with a comma is refused: write one policy;
  * a line in `_headers` ending at anything but a newline (U+2028, U+0085, a form feed ...)
    is refused, because Python's `splitlines()`, which the checker uses, ends a line there
    and Netlify may not.

Other headers (`Cache-Control`, `Link` ...) may be set per path and repeated as before.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

RULE = "header-once-v1"

SECURITY = {
    "strict-transport-security": "Strict-Transport-Security",
    "x-content-type-options": "X-Content-Type-Options",
    "x-frame-options": "X-Frame-Options",
    "referrer-policy": "Referrer-Policy",
    "content-security-policy": "Content-Security-Policy",
    "permissions-policy": "Permissions-Policy",
}

REFERRER_POLICIES = (
    "no-referrer", "no-referrer-when-downgrade", "same-origin", "origin", "strict-origin",
    "origin-when-cross-origin", "strict-origin-when-cross-origin", "unsafe-url",
)
LEAKY_REFERRER = ("unsafe-url", "no-referrer-when-downgrade")

# Characters str.splitlines() ends a line at, besides "\n" and "\r".
_OTHER_LINE_ENDS = "\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
_TCHAR = frozenset("!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")


def _is_token(text: str) -> bool:
    return bool(text) and all(c in _TCHAR for c in text)


def header_lines(text: str) -> list[tuple[int, str, str, str]]:
    """(line number, path, Name, value) for every header line, read the way
    `site_check.parse_headers_file` reads the file."""
    out: list[tuple[int, str, str, str]] = []
    path: str | None = None
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not raw[:1].isspace():
            path = line.strip()
            continue
        if path is None or ":" not in line:
            continue
        name, value = line.strip().split(":", 1)
        out.append((number, path, name.strip(), value.strip()))
    return out


def _odd_line_ends(text: str) -> list[str]:
    found = []
    for number, line in enumerate(text.split("\n"), start=1):
        for ch in line.rstrip("\r"):
            if ch in _OTHER_LINE_ENDS or ch == "\r":
                found.append(f"line {number} holds U+{ord(ch):04X}, which this check reads as the end "
                             "of a line and Netlify may not; use plain newlines")
                break
    return found


def csp_policies(value: str) -> int:
    """How many policies a browser reads in one Content-Security-Policy value."""
    return sum(1 for part in value.split(",") if part.strip())


def problems(text: str) -> list[str]:
    """What's wrong with a `_headers` file under `header-once-v1` (empty when nothing is)."""
    found = _odd_line_ends(text)
    seen: dict[str, int] = {}
    for number, path, name, value in header_lines(text):
        key = name.lower()
        if key not in SECURITY:
            continue
        proper = SECURITY[key]
        if path != "/*":
            found.append(f"line {number} sets {proper} for {path}; security headers go only under "
                         "/*, once, so every page sends the value this check approved")
            continue
        if key in seen:
            found.append(f"line {seen[key]} and line {number} both set {proper} under /*; write it "
                         "once (browsers and Netlify don't all treat a repeated header the same way)")
            continue
        seen[key] = number
        if key == "content-security-policy" and "," in value:
            n = csp_policies(value)
            found.append(f"line {number}: Content-Security-Policy has a comma, so browsers read "
                         f"{n} policies and enforce each; write one policy")
    return found


def _split_outside_quotes(value: str, sep: str) -> list[str] | None:
    parts, current, quoted, escaped = [], [], False, False
    for ch in value:
        if escaped:
            escaped = False
        elif quoted and ch == "\\":
            escaped = True
        elif ch == '"':
            quoted = not quoted
        elif ch == sep and not quoted:
            parts.append("".join(current))
            current = []
            continue
        current.append(ch)
    if quoted or escaped:
        return None
    parts.append("".join(current))
    return parts


def _unquote(text: str) -> str | None:
    if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
        return None
    out, escaped = [], False
    for ch in text[1:-1]:
        if escaped:
            out.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == '"':
            return None
        else:
            out.append(ch)
    return None if escaped else "".join(out)


def hsts_max_age(value: str) -> tuple[int | None, str | None]:
    """(max-age, None) when a browser takes this Strict-Transport-Security value, or
    (None, why) when RFC 6797 says it must ignore it."""
    parts = _split_outside_quotes(value, ";")
    if parts is None:
        return None, "can't read it (a quote is never closed)"
    if _split_outside_quotes(value, ",") != [value]:
        return None, ("it has a comma (two values joined into one), and browsers ignore an HSTS "
                      "value they can't read")
    directives: dict[str, str | None] = {}
    for part in parts:
        part = part.strip()
        if not part:
            continue
        name, eq, raw = part.partition("=")
        name = name.strip()
        if not _is_token(name):
            return None, f"can't read the directive {part!r}"
        key = name.lower()
        if key in directives:
            return None, f"{name} is written more than once, so browsers ignore the whole value"
        val: str | None = None
        if eq:
            raw = raw.strip()
            val = _unquote(raw) if raw.startswith('"') else (raw if _is_token(raw) else None)
            if val is None and raw.startswith('"'):
                return None, f"can't read the value {raw!r}"
            if val is None:
                val = raw  # an odd value: a problem only if it's max-age's (checked below)
        directives[key] = val
    if "max-age" not in directives:
        return None, "there is no max-age, so browsers ignore it"
    age = directives["max-age"] or ""
    if not (age.isascii() and age.isdigit()):
        return None, f"max-age {age!r} is not a number of seconds, so browsers ignore it"
    return int(age), None


def referrer_policy_used(value: str) -> str | None:
    """The policy a browser uses for this Referrer-Policy value: the last one it knows."""
    used = None
    for token in value.split(","):
        token = token.strip().lower()
        if token in REFERRER_POLICIES:
            used = token
    return used


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.header_once", description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[2]),
                    help="the site's folder, holding _headers (default: the repo)")
    args = ap.parse_args(argv)
    path = Path(args.root) / "_headers"
    if not path.is_file():
        print(f"note  {path} isn't there, nothing to check ({RULE})")
        return 0
    found = problems(path.read_text(encoding="utf-8"))
    for line in found:
        print(f"FAIL  _headers: {line} ({RULE})")
    if not found:
        print(f"pass  _headers: each security header written once, under /* only ({RULE})")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
