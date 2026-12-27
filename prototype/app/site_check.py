"""Check the website's security headers, links and share cards (`site-check-v1`).

The site is static files at the repo root, served by Netlify with the headers in `_headers`
and the rules in `netlify.toml`. This tool checks two things:

    python -m app.site_check static [--root ..] [--origin https://boatsnhoes.meme] [--out f.json]
    python -m app.site_check live --url https://boatsnhoes.meme [--out site-check.json]

`static` reads files only (CI runs it on every site change):
  * `_headers` has the security headers for every page (`/*`): HSTS for at least 180 days,
    `nosniff`, a referrer policy, a Content-Security-Policy, and framing blocked
    (`frame-ancestors` or `X-Frame-Options`); each of those written once, under `/*` only,
    and read the way a browser reads it (`header-once-v1`, app/header_once.py: an HSTS value
    a browser would ignore or read as a shorter max-age, a Referrer-Policy list whose last
    known policy leaks, or a CSP with a comma, which browsers read as two policies, fails);
  * every page's scripts, styles, images, frames, form targets, and the URLs its scripts
    `fetch()` are allowed by that CSP (otherwise the browser silently blocks them), and
    inline scripts/styles are only used if the CSP allows inline code; since `page-refs-v1`
    (app/page_refs.py) that includes `srcset`, `poster`, `<object>`/`<embed>`, `formaction`,
    `ping`, preload links, SVG `<image>`, `on...=` attributes and `javascript:` addresses, and
    a page may not carry a `<base>`, a `<meta http-equiv>` refresh or CSP, or a
    `<meta name="referrer">`/`referrerpolicy` that leaks full addresses to other sites;
    since `css-refs-v1` (app/css_refs.py) the addresses in CSS are read the way a browser
    tokenizes it, in linked stylesheets, the stylesheets they @import, `<style>` blocks and
    `style="..."` attributes, each against the directive a browser uses (`font-src` inside
    @font-face, `style-src` for @import, `img-src` otherwise), and CSS a browser would
    silently drop (a bad `url(`, a string broken across lines, a comment that never closes,
    an @import that isn't first) fails;
  * every `.svg` file the site serves is read the way a browser reads a picture file
    (`svg-check-v1`, app/svg_check.py): well-formed SVG with a usable viewBox, no script,
    `on...=`, `javascript:` or HTML inside, nothing loaded from outside the file (only `#id`
    references, every one found, no id used twice), and no DOCTYPE declarations;
  * `_redirects` and `netlify.toml` are read in Netlify's order (`netlify-config-v1`,
    app/netlify_rules.py): each private folder (`docs/`, `prototype/`, `prompts/`,
    `.github/`) is hidden by the first rule that could match it, a forced 404 with no
    conditions, and `netlify.toml` sets no security header (they live in `_headers`);
  * every local link and file a page uses exists (Netlify's pretty URLs: `/contribute` is
    `contribute.html`), and none points into a folder `netlify.toml` hides (`/docs/` ...);
  * every jump link (`#faq`, `/contribute#join`) lands on an element that's there
    (`frag-links-v1`, app/frag_links.py), found the way a browser finds it: exact id or
    `<a name>`, then percent-decoded, `#` and `#top` always fine, not only inside a
    `<template>` or `<noscript>`;
  * no tag carries an attribute twice (`attr-once-v1`, app/html_attrs.py): a browser keeps the
    first copy, and every HTML reader in these checks now reads it that way too;
  * every page and text file is read in the encoding a browser picks (`charset-v1`,
    app/text_encoding.py): strict UTF-8 with no U+FFFD left in it, each page saying
    `<meta charset="utf-8">` where the HTML spec's prescan finds it (the first 1024 bytes),
    once, and no `@charset`, XML `encoding=`, `<script charset>` or `Content-Type` header
    naming another encoding;
  * pages with a share card have og:title, og:description, og:image and twitter:card, and
    the image is on this site, exists, and matches any width/height the page states.
    Since `share-image-v1` (app/share_image.py) og:image and twitter:image are read whole
    (PNG, JPEG, GIF or WebP; not cut off or damaged; under 5 MB; at least 200 x 200; file
    name matching the kind), and the apple-touch-icon must be a readable PNG.
    Pages without a card, or without a canonical URL, are only noted;
  * `sitemap.xml` lists every public page and nothing else, each page's canonical link is its
    own address, and `robots.txt` points to the sitemap and blocks none of its pages
    (`sitemap-v1`, app/sitemap_check.py; neither file there is only a note);
  * every form is wired the way Netlify Forms needs, and no page script adds a field
    Netlify never saw (`netlify-forms-v1`, app/netlify_forms.py);
  * every page's footer carries the lawyer-approved disclaimer word for word, as written in
    docs/plan/COMPLIANCE-DRAFTS.md, and no stylesheet the page uses hides it
    (`disclaimer-v1`, `disclaimer-v2`, `disclaimer-v3`, `disclaimer-v4`, `disclaimer-v5`,
    `disclaimer-v6`, `disclaimer-v7`, `disclaimer-v8`, `disclaimer-v9`, app/disclaimer_check.py), nor paints it too faint to
    read against what's behind it, nor makes it too small to read (under 9px once sizes and
    scales are worked out), nor piles its letters up or pulls them apart (`letter-spacing`
    under -0.1em or over 1em, `word-spacing` under -0.1em), nor tilts, skews, turns or
    pushes it away in 3D until it is too small, behind the viewer, or showing its back, nor
    draws another box over it (a fixed bar, a `::before`/`::after` in the footer) or under it
    in a colour it can't be read on;
  * every link to another site (`outbound-links-v1`) uses https://, a link opening a new
    tab has rel="noopener" (or "noreferrer"), and a link into this project's GitHub repo
    (`.../blob/main/<file>`, `.../tree/main/<folder>`) names a file or folder that exists
    in the repo, so moving a doc can't quietly break a link on the live site. Links a
    page's script builds at run time are not seen.

`live` asks the deployed site, without following redirects:
  * each page answers 200 with exactly the headers `_headers` says (names and spacing may
    differ); a value Netlify changed or dropped shows up here;
  * `http://` redirects to `https://` on the same host, and `www.` redirects to the bare
    domain (HTTPS certificates are checked by the request itself);
  * a real file in each folder `netlify.toml` hides answers 404 (not 200);
  * the homepage's share image loads as an image;
  * with `--outbound`, each other-site address the pages link to is asked once: 2xx or a
    redirect passes, 404/410 fails (the page it names is gone), anything else (403, 429,
    5xx, no answer) is only a note, since other sites block robots and have bad days.
It sends only plain GET requests, like a browser; it changes nothing anywhere.

Every request has a whole-answer deadline (`fetch-deadline-v1`, `WHOLE_ANSWER_SECONDS`, 30 s):
urllib's own timeout only limits each single read, so a site sending one byte every few
seconds could keep the weekly run going for hours. An answer that isn't HTTP, has too many
or too long headers, or stops before its stated length is one "no answer" line, never a
crash. The outbound pass as a whole stops asking after `OUTBOUND_BUDGET_SECONDS` (600 s) and
notes the rest. Name lookup (DNS) happens before the deadline's watch starts and follows the
system's own limits.

Both write a `bnh-site-check/1` JSON report with `--out` and exit 0 when nothing failed,
1 when something did, 2 on a usage error.
"""
from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable

from app import (css_refs, disclaimer_check, frag_links, header_once, html_attrs, netlify_forms, netlify_rules,
                 out_file, page_refs, sitemap_check, svg_check, text_encoding)
from app import share_image as share_pic  # `share-image-v1`; live_check has a share_image flag
from app.screen import say_lines

RULE = "site-check-v1"
FORMAT = "bnh-site-check/1"
DEFAULT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ORIGIN = "https://boatsnhoes.meme"
DEFAULT_LIVE_PAGES = ["/", "/contribute", "/stay-safe", "/mine", "/tokenomics", "/litepaper", "/casino", "/meme-lab", "/reports/", "/assets/site.css", "/reports/index.json",
                      "/robots.txt", "/sitemap.xml"]
MIN_HSTS_SECONDS = 15_552_000  # 180 days
MAX_BODY = 2_000_000
REDIRECT_CODES = {301, 302, 307, 308}
OUTBOUND_RULE = "outbound-links-v1"
REPO_SLUG = "turnflockoff/boatsnhoes.meme"  # this project's GitHub repo; GitHub ignores case
REPO_BRANCH = "main"  # the branch the live site deploys from, and the one its links name
GONE_CODES = {404, 410}
MAX_OUTBOUND = 60  # addresses asked per live run; more is a sign something is wrong
DEADLINE_RULE = "fetch-deadline-v1"
WHOLE_ANSWER_SECONDS = 30.0  # one request, from connecting to the last byte
OUTBOUND_BUDGET_SECONDS = 600.0  # the whole outbound pass; later addresses are noted, not asked
_clock = time.monotonic  # tests swap it

# Which CSP directive applies when one is missing (CSP Level 3). Directives not listed here
# (form-action, frame-ancestors, base-uri) never fall back: if missing, anything is allowed.
FALLBACKS = {
    "script-src": ["default-src"], "style-src": ["default-src"], "img-src": ["default-src"],
    "font-src": ["default-src"], "connect-src": ["default-src"], "media-src": ["default-src"],
    "manifest-src": ["default-src"], "frame-src": ["child-src", "default-src"],
    "object-src": ["default-src"],
}


# ------------------------------------------------------------------ small parsers

def parse_headers_file(text: str) -> dict[str, dict[str, tuple[str, str]]]:
    """Netlify `_headers`: a path line, then indented `Name: value` lines.
    Returns {path: {lowercase name: (Name, value)}}; repeated names are joined with ", "."""
    rules: dict[str, dict[str, tuple[str, str]]] = {}
    current: dict[str, tuple[str, str]] | None = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not raw[:1].isspace():
            current = rules.setdefault(line.strip(), {})
            continue
        if current is None or ":" not in line:
            continue
        name, value = line.strip().split(":", 1)
        key = name.strip().lower()
        value = value.strip()
        if key in current:
            value = current[key][1] + ", " + value
        current[key] = (name.strip(), value)
    return rules


def headers_for(rules: dict[str, dict[str, tuple[str, str]]], path: str) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for pattern, block in rules.items():
        if pattern == path or (pattern.endswith("*") and path.startswith(pattern[:-1])):
            out.update(block)
    return out


def parse_csp(value: str) -> dict[str, list[str]]:
    csp: dict[str, list[str]] = {}
    for part in value.split(";"):
        bits = part.split()
        if bits and bits[0].lower() not in csp:  # browsers ignore a repeated directive
            csp[bits[0].lower()] = bits[1:]
    return csp


def _source_matches(source: str, url: str, origin: str) -> bool:
    s = source.strip()
    low = s.lower()
    parsed = urllib.parse.urlsplit(url)
    if low == "'self'":
        return f"{parsed.scheme}://{parsed.netloc}".lower() == origin.lower()
    if low.startswith("'"):
        return False  # 'none', 'unsafe-inline', nonces, hashes: not a URL match
    if low.endswith(":") and "/" not in low:  # scheme source, e.g. data: or https:
        return parsed.scheme.lower() == low[:-1]
    m = re.fullmatch(r"(?:(?P<scheme>[a-z][a-z0-9+.-]*)://)?(?P<host>\*|\*\.[^/:]+|[^/:*]+)"
                     r"(?::(?P<port>\d+|\*))?(?P<path>/.*)?", low)
    if not m or parsed.scheme.lower() not in ("http", "https"):
        return False
    if m["scheme"] and m["scheme"] != parsed.scheme.lower():
        return False
    host = (parsed.hostname or "").lower()
    want = m["host"]
    if want == "*":
        pass
    elif want.startswith("*."):
        if not host.endswith(want[1:]):
            return False
    elif host != want:
        return False
    if m["port"] and m["port"] != "*" and str(parsed.port or "") != m["port"]:
        return False
    if m["path"]:
        path = parsed.path or "/"
        if m["path"].endswith("/"):
            return path.startswith(m["path"])
        return path == m["path"]
    return True


def directive_for(csp: dict[str, list[str]], directive: str) -> tuple[str, list[str]] | None:
    for name in [directive] + FALLBACKS.get(directive, []):
        if name in csp:
            return name, csp[name]
    return None


def csp_allows(csp: dict[str, list[str]], directive: str, url: str, origin: str) -> bool:
    found = directive_for(csp, directive)
    if found is None:
        return True
    return any(_source_matches(src, url, origin) for src in found[1])


def csp_allows_inline(csp: dict[str, list[str]], directive: str) -> bool:
    found = directive_for(csp, directive)
    if found is None:
        return True
    sources = [s.lower() for s in found[1]]
    # With a nonce or hash present, browsers ignore 'unsafe-inline'.
    if any(s.startswith(("'nonce-", "'sha256-", "'sha384-", "'sha512-")) for s in sources):
        return False
    return "'unsafe-inline'" in sources


def hidden_prefixes(root: Path) -> list[str]:
    """Folders Netlify really answers with 404 (e.g. /docs/): the first rule that could match
    them, `_redirects` first, is a forced 404 with no conditions (`netlify-config-v1`)."""
    return netlify_rules.hidden_prefixes(root)


def resolve_local(root: Path, url_path: str) -> Path | None:
    """The file Netlify would serve for a path (pretty URLs: /x -> x.html, /x/ -> x/index.html)."""
    path = urllib.parse.unquote(url_path.split("?", 1)[0].split("#", 1)[0])
    if not path.startswith("/"):
        return None
    base = root.resolve()
    rel = path.lstrip("/")
    candidates = [base / rel / "index.html"] if path.endswith("/") else [
        base / rel, base / (rel + ".html"), base / rel / "index.html"]
    for c in candidates:
        try:
            c = c.resolve()
        except (OSError, ValueError):  # ValueError: a `%00` in the address (until 0.5.290 a crash)
            continue
        if c.is_file() and (c == base or base in c.parents):
            return c
    return None


# ------------------------------------------------------------------ report helpers

class Report:
    def __init__(self, kind: str, **meta):
        self.data = {"format": FORMAT, "rule": RULE, "kind": kind,
                     "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **meta,
                     "ok": True, "checks": []}

    def add(self, status: str, name: str, detail: str, **extra) -> None:
        self.data["checks"].append({"name": name, "status": status, "detail": detail, **extra})
        if status == "fail":
            self.data["ok"] = False

    def summary(self) -> dict:
        counts: dict[str, int] = {}
        for c in self.data["checks"]:
            counts[c["status"]] = counts.get(c["status"], 0) + 1
        self.data["counts"] = counts
        return self.data


# ------------------------------------------------------------------ static checks

class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[str, str, str]] = []  # (directive or "link", url, tag)
        self.anchors: list[tuple[str, str, str]] = []  # (href, target, rel) of each <a>
        self.meta: dict[str, str] = {}
        self.canonical = False
        self.touch_icons: list[str] = []  # `share-image-v1`: each apple-touch-icon href
        self.inline_scripts = 0
        self.inline_styles = 0
        self._in_inline_script = False
        self.style_blocks: list[str] = []  # `css-refs-v1`: each <style> element's text
        self.style_attrs: list[tuple[str, str]] = []  # (tag, value) of each style="..."
        self._in_style = False
        self.reader = page_refs.PageReader()  # `page-refs-v1`: the attributes read below miss
        self.repeats = html_attrs.RepeatWatch()  # `attr-once-v1`: tags with a repeated attribute

    def handle_starttag(self, tag, attrs):
        a = html_attrs.first_copy(attrs)  # `attr-once-v1`: a browser keeps the first copy
        self.repeats.start(tag, attrs, self.getpos()[0])
        self.reader.start(tag, a)
        if "style" in a:
            self.inline_styles += 1
            self.style_attrs.append((tag, a["style"]))
        if tag == "script":
            kind = a.get("type", "").lower()
            if a.get("src"):
                self.refs.append(("script-src", a["src"], tag))
            elif kind in ("", "text/javascript", "module", "application/javascript"):
                self._in_inline_script = True
        elif tag == "style":
            self.inline_styles += 1
            self._in_style = True
            self.style_blocks.append("")
        elif tag == "link":
            rel = a.get("rel", "").lower().split()
            href = a.get("href", "")
            if not href:
                return
            if "stylesheet" in rel:
                self.refs.append(("style-src", href, tag))
            elif {"icon", "apple-touch-icon", "mask-icon"} & set(rel):
                self.refs.append(("img-src", href, tag))
                if "apple-touch-icon" in rel:
                    self.touch_icons.append(href)
            elif "manifest" in rel:
                self.refs.append(("manifest-src", href, tag))
            elif "canonical" in rel:
                self.canonical = True
        elif tag in ("img", "source", "input") and a.get("src"):
            directive = "img-src" if tag != "source" else "media-src"
            self.refs.append((directive, a["src"], tag))
        elif tag in ("video", "audio") and a.get("src"):
            self.refs.append(("media-src", a["src"], tag))
        elif tag in ("iframe", "frame") and a.get("src"):
            self.refs.append(("frame-src", a["src"], tag))
        elif tag == "form":
            self.refs.append(("form-action", a.get("action", ""), tag))
        elif tag == "a" and a.get("href"):
            self.refs.append(("link", a["href"], tag))
            self.anchors.append((a["href"], a.get("target", ""), a.get("rel", "")))
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key.startswith(("og:", "twitter:")) and key not in self.meta:
                self.meta[key] = a.get("content", "")

    def handle_data(self, data):
        if self._in_style:
            self.style_blocks[-1] += data
        if self._in_inline_script and data.strip():
            self.inline_scripts += 1
            self._in_inline_script = False

    def handle_endtag(self, tag):
        self.repeats.end(tag)
        if tag == "script":
            self._in_inline_script = False
        elif tag == "style":
            self._in_style = False


FETCH_RE = re.compile(r"""\bfetch\(\s*(['"`])([^'"`$]+)\1""")


def _page_url(page: str) -> str:
    if page == "index.html":
        return "/"
    if page.endswith("/index.html"):
        return "/" + page[: -len("index.html")]
    return "/" + page[: -len(".html")] if page.endswith(".html") else "/" + page


def _list_pages(root: Path, hidden: list[str]) -> list[str]:
    pages = []
    for path in sorted(root.rglob("*.html")):
        rel = path.relative_to(root).as_posix()
        parts = rel.split("/")
        if any(p.startswith(".") or p == "node_modules" for p in parts):
            continue
        if any(("/" + rel).startswith(h) for h in hidden):
            continue
        pages.append(rel)
    return pages


def _check_header_file(report: Report, rules: dict, csp_value: str | None) -> dict[str, list[str]]:
    block = rules.get("/*")
    if block is None:
        report.add("fail", "headers", "_headers has no `/*` block, so pages get no security headers")
        return {}
    hsts = block.get("strict-transport-security", ("", ""))[1]
    # Read the way RFC 6797 says a browser reads it (`header-once-v1`): before, a pattern found
    # `max-age=31536000` inside `xmax-age=31536000; max-age=0` and passed a value a browser
    # takes as max-age=0.
    age, unreadable = header_once.hsts_max_age(hsts) if hsts else (None, None)
    if not hsts:
        report.add("fail", "headers", "Strict-Transport-Security is missing")
    elif unreadable:
        report.add("fail", "headers", f"Strict-Transport-Security is one browsers won't use as written: "
                   f"{unreadable}: {hsts!r} ({header_once.RULE})")
    elif age is None or age < MIN_HSTS_SECONDS:
        report.add("fail", "headers", f"Strict-Transport-Security max-age is below {MIN_HSTS_SECONDS} "
                   f"(180 days): {hsts!r}")
    else:
        report.add("pass", "headers", f"Strict-Transport-Security: {hsts}")
    xcto = block.get("x-content-type-options", ("", ""))[1]
    if xcto.lower() != "nosniff":
        report.add("fail", "headers", f"X-Content-Type-Options should be nosniff, is {xcto or 'missing'!r}")
    else:
        report.add("pass", "headers", "X-Content-Type-Options: nosniff")
    ref = block.get("referrer-policy", ("", ""))[1]
    used = header_once.referrer_policy_used(ref)  # the last policy a browser knows wins
    if not ref or used is None or used in header_once.LEAKY_REFERRER:
        why = f", and browsers use {used!r}" if used and used != ref.strip().lower() else ""
        report.add("fail", "headers", f"Referrer-Policy should be set and not leak full URLs, "
                   f"is {ref or 'missing'!r}{why}")
    else:
        report.add("pass", "headers", f"Referrer-Policy: {ref}")
    if not csp_value:
        report.add("fail", "headers", "Content-Security-Policy is missing")
        csp: dict[str, list[str]] = {}
    else:
        csp = parse_csp(csp_value)
        report.add("pass", "headers", "Content-Security-Policy is set")
    xfo = block.get("x-frame-options", ("", ""))[1].upper()
    if "frame-ancestors" in csp or xfo in ("DENY", "SAMEORIGIN"):
        report.add("pass", "headers", "framing by other sites is blocked")
    else:
        report.add("fail", "headers", "framing by other sites is not blocked (no CSP frame-ancestors, "
                   f"X-Frame-Options is {xfo or 'missing'!r})")
    if "permissions-policy" not in block:
        report.add("note", "headers", "no Permissions-Policy (optional)")
    return csp


def _check_ref(report: Report, root: Path, origin: str, csp: dict, hidden: list[str],
               page: str, base_url: str, directive: str, ref: str, where: str) -> None:
    ref = ref.strip()
    if directive != "form-action" and (not ref or ref.startswith("#")):
        return
    if ref.lower().startswith(("mailto:", "tel:", "javascript:", "sms:")):
        return
    try:
        url = urllib.parse.urljoin(base_url, ref) if ref else base_url
        parsed = urllib.parse.urlsplit(url)
    except ValueError as exc:  # `http://[::1/x`: until 0.5.290 this stopped the whole check
        report.add("fail", "link", f"{page}: {where} {ref[:80]} isn't an address a browser can "
                   f"read ({exc}), so it goes nowhere", page=page)
        return
    local = f"{parsed.scheme}://{parsed.netloc}".lower() == origin.lower()
    if directive != "link" and csp and not csp_allows(csp, directive, url, origin):
        found = directive_for(csp, directive)
        via = f" (via {found[0]})" if found and found[0] != directive else ""
        report.add("fail", "csp", f"{page}: {where} {ref} is blocked by {directive}{via}", page=page)
        return
    if not local or parsed.scheme not in ("http", "https"):
        return
    path = parsed.path or "/"
    for prefix in hidden:
        if path.startswith(prefix):
            report.add("fail", "link", f"{page}: {where} {path} is hidden by netlify.toml (404 on the site)",
                       page=page)
            return
    if resolve_local(root, path) is None:
        report.add("fail", "link", f"{page}: {where} {path} does not exist", page=page)


def _check_card(report: Report, root: Path, origin: str, page: str, parser: _PageParser) -> None:
    meta = parser.meta
    if not meta:
        report.add("note", "share-card", f"{page}: no share card (fine for pages nobody shares)", page=page)
        return
    for key in ("og:title", "og:description", "og:image", "twitter:card"):
        if not meta.get(key, "").strip():
            report.add("fail", "share-card", f"{page}: missing {key}", page=page)
    if not (parser.canonical or meta.get("og:url")):
        report.add("note", "share-card", f"{page}: no canonical link or og:url "
                   "(shares may show the address the visitor used)", page=page)
    image = meta.get("og:image", "").strip()
    if not image:
        return
    # `share-image-v1` (0.5.292): X reads twitter:image before og:image, so it is checked the
    # same way; both pictures are read whole (`share_image`), not just their first 24 bytes.
    shown = []
    for key in ("og:image", "twitter:image"):
        url = meta.get(key, "").strip()
        if key == "twitter:image" and (key not in meta or url == image):
            continue  # not given (X falls back to og:image), or the same picture, read once
        path = _check_card_image(report, root, origin, page, key, url, meta)
        if path is None:
            return
        shown.append(path)
    report.add("pass", "share-card", f"{page}: share card complete ({', '.join(shown)})", page=page)


def _check_card_image(report: Report, root: Path, origin: str, page: str, key: str, image: str,
                      meta: dict[str, str]) -> str | None:
    """The address path of a share card picture that a preview robot can show, else None
    (after reporting why)."""
    if not image:
        report.add("fail", "share-card", f"{page}: {key} is empty", page=page)
        return None
    try:
        parsed = urllib.parse.urlsplit(image)
        netloc = parsed.netloc
    except ValueError:
        report.add("fail", "share-card", f"{page}: {key} {image!r} isn't an address a robot can read",
                   page=page)
        return None
    if parsed.scheme != "https":
        report.add("fail", "share-card", f"{page}: {key} must be a full https:// URL, is {image!r}", page=page)
        return None
    if f"{parsed.scheme}://{netloc}".lower() != origin.lower():
        report.add("fail", "share-card", f"{page}: {key} {image} is on another site", page=page)
        return None
    file = resolve_local(root, parsed.path)
    if file is None:
        report.add("fail", "share-card", f"{page}: {key} {parsed.path} does not exist", page=page)
        return None
    try:
        picture = share_pic.read(file)
    except share_pic.BadShareImage as exc:
        why = " (link previews on Facebook, X, Discord and others don't show SVG)" if "SVG" in str(exc) else ""
        report.add("fail", "share-card", f"{page}: {key} {parsed.path} {exc}{why}", page=page)
        return None
    problems = share_pic.card_problems(picture, parsed.path, meta.get("twitter:card", ""))
    if key == "og:image":
        for wkey, value, word in (("og:image:width", picture.width, "wide"),
                                  ("og:image:height", picture.height, "tall")):
            stated = meta.get(wkey, "").strip()
            if stated and stated != str(value):
                problems.append(f"has {wkey} saying {stated} but the picture is {value} {word}")
        stated = meta.get("og:image:type", "").strip()
        if stated and stated.lower() != picture.mime:
            problems.append(f"has og:image:type saying {stated} but the picture is {picture.mime}")
    for problem in problems:
        report.add("fail", "share-card", f"{page}: {key} {parsed.path} {problem}", page=page)
    return None if problems else parsed.path


def _check_touch_icons(report: Report, root: Path, page: str, parser: _PageParser) -> None:
    """`share-image-v1`: the home-screen icon iPhones and iPads use is a PNG they can read."""
    for href in parser.touch_icons:
        try:
            path = urllib.parse.urlsplit(href).path
        except ValueError:
            continue  # _check_ref already failed it
        file = resolve_local(root, urllib.parse.urljoin("/" + page, path)) if path else None
        if file is None:
            continue  # _check_ref already failed a missing file
        try:
            icon = share_pic.read(file)
        except share_pic.BadShareImage as exc:
            why = "; iPhones and iPads want a PNG here" if "SVG" in str(exc) else ""
            report.add("fail", "touch-icon", f"{page}: apple-touch-icon {path} {exc}{why}", page=page)
            continue
        problems = share_pic.name_problems(icon, path)
        if icon.kind != "png":
            problems.append(f"is a {icon.kind.upper()}; iPhones and iPads want a PNG here")
        for problem in problems:
            report.add("fail", "touch-icon", f"{page}: apple-touch-icon {path} {problem}", page=page)
        if not problems and (icon.width != icon.height or icon.width < share_pic.APPLE_ICON_SIDE):
            report.add("note", "touch-icon", f"{page}: apple-touch-icon {path} is {icon.width} x "
                       f"{icon.height}; iOS asks for a {share_pic.APPLE_ICON_SIDE} x "
                       f"{share_pic.APPLE_ICON_SIDE} square", page=page)


def _outbound_url(origin: str, base_url: str, href: str) -> str | None:
    """The full address an <a href> points at, if it is on another site (http or https)."""
    href = href.strip()
    if not href or href.startswith("#"):
        return None
    try:
        url = urllib.parse.urljoin(base_url, href)
        parsed = urllib.parse.urlsplit(url)
        hostname = parsed.hostname
    except ValueError:
        return None  # _check_ref reports an address a browser can't read
    if parsed.scheme not in ("http", "https") or not hostname:
        return None
    if f"{parsed.scheme}://{parsed.netloc}".lower() == origin.lower():
        return None  # this site (a link to this site over plain http is checked like the rest)
    return url


def _repo_target(url: str, repo: str) -> tuple[str, str, str] | None:
    """(kind, branch, path) for github.com/<repo>/blob|tree|raw/<branch>/<path>, else None."""
    parsed = urllib.parse.urlsplit(url)
    if (parsed.hostname or "").lower() not in ("github.com", "www.github.com"):
        return None
    parts = [urllib.parse.unquote(p) for p in parsed.path.split("/") if p]
    if len(parts) < 4 or "/".join(parts[:2]).lower() != repo.lower():
        return None
    if parts[2] not in ("blob", "tree", "raw"):
        return None
    return parts[2], parts[3], "/".join(parts[4:])


def _repo_path_exists(root: Path, kind: str, path: str) -> bool:
    if not path:
        return kind == "tree"  # tree/main with no path is the repo's front page
    if any(p in ("", ".", "..") for p in path.split("/")) or "\\" in path or "\x00" in path:
        return False
    target = root / path
    try:
        target.resolve().relative_to(Path(root).resolve())
    except ValueError:
        return False
    return target.is_dir() if kind == "tree" else target.is_file()


def _check_outbound(report: Report, root: Path, origin: str, page: str, base_url: str,
                    parser: _PageParser, repo: str, seen: dict[str, list[str]]) -> None:
    for href, target, rel in parser.anchors:
        url = _outbound_url(origin, base_url, href)
        if url is None:
            continue
        seen.setdefault(url, [])
        if page not in seen[url]:
            seen[url].append(page)
        if urllib.parse.urlsplit(url).scheme != "https":
            report.add("fail", "outbound", f"{page}: link {url} is plain http://; use https:// "
                       "(visitors would leave over an unencrypted connection)", page=page, url=url)
        if target.strip().lower() == "_blank" and not ({"noopener", "noreferrer"} & set(rel.lower().split())):
            report.add("fail", "outbound", f"{page}: link {url} opens a new tab without "
                       'rel="noopener" (in older browsers the other site could redirect this tab)',
                       page=page, url=url)
        found = _repo_target(url, repo)
        if found is None:
            continue
        kind, branch, path = found
        if branch != REPO_BRANCH:
            report.add("note", "outbound", f"{page}: link {url} names branch {branch!r}, not "
                       f"{REPO_BRANCH!r}; it may break once that branch is gone", page=page, url=url)
        elif not _repo_path_exists(root, kind, path):
            what = "folder" if kind == "tree" else "file"
            report.add("fail", "outbound", f"{page}: link {url} names {what} {path or '/'} which is "
                       "not in the repo (moved or renamed?), so it is a 404 on GitHub", page=page, url=url)


def outbound_links(root: Path = DEFAULT_ROOT, origin: str = DEFAULT_ORIGIN) -> dict[str, list[str]]:
    """Every other-site address the repo's pages link to, with the pages that link to it."""
    root = Path(root)
    origin = origin.rstrip("/")
    seen: dict[str, list[str]] = {}
    scratch = Report("outbound")
    for page in _list_pages(root, hidden_prefixes(root)):
        parser = _PageParser()
        parser.feed((root / page).read_text(encoding="utf-8", errors="replace"))
        _check_outbound(scratch, root, origin, page, origin + _page_url(page), parser, REPO_SLUG, seen)
    return dict(sorted(seen.items()))


def static_check(root: Path = DEFAULT_ROOT, origin: str = DEFAULT_ORIGIN, repo: str = REPO_SLUG) -> dict:
    root = Path(root)
    origin = origin.rstrip("/")
    report = Report("static", root=str(root), origin=origin)
    headers_path = root / "_headers"
    headers_text = headers_path.read_text(encoding="utf-8") if headers_path.is_file() else None
    rules = parse_headers_file(headers_text) if headers_text is not None else {}
    csp_value = rules.get("/*", {}).get("content-security-policy", ("", ""))[1]
    csp = _check_header_file(report, rules, csp_value)
    if headers_text is not None:
        once = header_once.problems(headers_text)
        for problem in once:
            report.add("fail", "headers", f"_headers: {problem} ({header_once.RULE})")
        if not once:
            report.add("pass", "headers", "_headers: each security header written once, under /* only "
                       f"({header_once.RULE})")
    for status, detail in netlify_rules.check(root):  # `netlify-config-v1`
        report.add(status, "netlify", detail)
    hidden = hidden_prefixes(root)
    scanned_assets: set[Path] = set()
    form_fields: dict[str, tuple[str, tuple[str, ...]]] = {}  # form name -> (first page, fields)
    outbound: dict[str, list[str]] = {}  # other-site address -> pages linking to it
    try:
        approved = disclaimer_check.approved_text(root)
    except ValueError as exc:
        approved = None
        report.add("fail", "disclaimer", f"{exc}, so no page's disclaimer can be checked "
                   f"({disclaimer_check.RULE})")
    else:
        if approved is None:
            report.add("note", "disclaimer", f"{disclaimer_check.DOC.as_posix()} isn't here, so "
                       f"footers weren't checked for the approved disclaimer ({disclaimer_check.RULE})")
    pages = _list_pages(root, hidden)
    for page in pages:
        base_url = origin + _page_url(page)
        parser = _PageParser()
        html = (root / page).read_text(encoding="utf-8", errors="replace")
        parser.feed(html)
        before = sum(1 for c in report.data["checks"] if c["status"] == "fail")
        _check_forms(report, root, origin, page, base_url, html, parser, form_fields)
        if approved:
            carries, why = disclaimer_check.check_page(page, html, approved, root)
            if not carries:
                report.add("fail", "disclaimer", why, page=page)
        for line, tag, names in parser.repeats.found:  # `attr-once-v1`
            report.add("fail", "page", html_attrs.describe(page, line, tag, names), page=page)
        for problem in parser.reader.problems:  # `page-refs-v1`
            report.add("fail", "page", f"{page}: {problem}", page=page)
        for note in parser.reader.notes:
            report.add("note", "page", f"{page}: {note}", page=page)
        if parser.inline_scripts and csp and not csp_allows_inline(csp, "script-src"):
            report.add("fail", "csp", f"{page}: inline script is blocked by script-src "
                       "(no 'unsafe-inline')", page=page)
        if parser.reader.inline_scripts and csp and not csp_allows_inline(csp, "script-src"):
            report.add("fail", "csp", f"{page}: an on...= event attribute or javascript: address is "
                       f"inline script, blocked by script-src (no 'unsafe-inline') ({page_refs.RULE})",
                       page=page)
        if parser.inline_styles and csp and not csp_allows_inline(csp, "style-src"):
            report.add("fail", "csp", f"{page}: inline style is blocked by style-src "
                       "(no 'unsafe-inline')", page=page)
        for directive, ref, where in parser.reader.refs:  # `page-refs-v1`
            _check_ref(report, root, origin, csp, hidden, page, base_url, directive, ref, where)
        for directive, ref, tag in parser.refs:
            _check_ref(report, root, origin, csp, hidden, page, base_url, directive, ref, f"<{tag}>")
            if directive in ("script-src", "style-src"):
                url = urllib.parse.urljoin(base_url, ref)
                if url.lower().startswith(origin.lower() + "/"):
                    asset = resolve_local(root, urllib.parse.urlsplit(url).path)
                    if asset and asset not in scanned_assets:
                        scanned_assets.add(asset)
                        _check_asset(report, root, origin, csp, hidden, page, url, asset, directive,
                                     scanned_assets)
        for i, block in enumerate(parser.style_blocks, 1):  # `css-refs-v1`
            _check_css(report, root, origin, csp, hidden, page, base_url, block,
                       f"<style> {i}", scanned_assets)
        for tag, value in parser.style_attrs:
            _check_css(report, root, origin, csp, hidden, page, base_url, value,
                       f'the style="..." on <{tag}>', scanned_assets, attribute=True)
        _check_card(report, root, origin, page, parser)
        _check_touch_icons(report, root, page, parser)
        _check_outbound(report, root, origin, page, base_url, parser, repo, outbound)
        after = sum(1 for c in report.data["checks"] if c["status"] == "fail")
        if after == before:
            report.add("pass", "page", f"{page}: every resource and link checks out", page=page)
    if approved and not any(c["name"] == "disclaimer" and c["status"] == "fail"
                            for c in report.data["checks"]):
        report.add("pass", "disclaimer", f"all {len(pages)} pages carry the approved disclaimer "
                   f"in their footer ({disclaimer_check.RULE})")
    for status, detail in svg_check.check(root, hidden):  # `svg-check-v1`
        report.add(status, "svg", detail)
    toml_data, _toml_rules, _toml_problems = netlify_rules.load(root)
    for status, detail in text_encoding.check(root, hidden, rules,
                                              toml_data.get("headers")):  # `charset-v1`
        report.add(status, "charset", detail)
    for status, detail in frag_links.check(root, origin, pages, _page_url, resolve_local,
                                           hidden):  # `frag-links-v1`
        report.add(status, "jump", detail)
    for status, detail in sitemap_check.check(root, origin, pages, _page_url):  # `sitemap-v1`
        report.add(status, "sitemap", detail)
    bad = any(c["name"] == "outbound" and c["status"] == "fail" for c in report.data["checks"])
    in_repo = sum(1 for url in outbound if _repo_target(url, repo))
    if outbound and not bad:
        report.add("pass", "outbound", f"{len(outbound)} other-site addresses ({in_repo} into this repo): "
                   f"all https, new tabs safe, repo files exist ({OUTBOUND_RULE})")
    return report.summary()


def _check_forms(report: Report, root: Path, origin: str, page: str, base_url: str, html: str,
                 parser: _PageParser, seen: dict[str, tuple[str, tuple[str, ...]]]) -> None:
    """Netlify form wiring (`netlify-forms-v1`): each form, then the scripts on its page."""
    forms = netlify_forms.parse_forms(html)
    netlify = [f for f in forms if f.is_netlify]
    for form in forms:
        found = netlify_forms.form_problems(form)
        for problem in found:
            report.add("fail", "form", f"{page}: {problem}", page=page)
        if not form.is_netlify or not form.name:
            continue
        fields = tuple(sorted(form.field_names()))
        first = seen.setdefault(form.name, (page, fields))
        if first[1] != fields:
            report.add("fail", "form", f"{page}: form {form.name!r} has different fields from the "
                       f"form of that name on {first[0]}; Netlify keeps one list of fields per form "
                       "name, so give each its own name", page=page)
        elif not found:
            report.add("pass", "form", f"{page}: form {form.name!r} ready for Netlify "
                       f"({len(fields)} fields)", page=page)
    if not netlify:
        return
    known = {name for f in netlify for name in f.field_names()}
    for i, text in enumerate(netlify_forms.inline_scripts(html), 1):
        for problem in netlify_forms.script_problems(f"inline script {i}", text, known):
            report.add("fail", "form", f"{page}: {problem}", page=page)
    for directive, ref, _ in parser.refs:
        if directive != "script-src":
            continue
        url = urllib.parse.urljoin(base_url, ref)
        if not url.lower().startswith(origin.lower() + "/"):
            continue
        asset = resolve_local(root, urllib.parse.urlsplit(url).path)
        if asset is None:
            continue
        name = asset.resolve().relative_to(root.resolve()).as_posix()
        text = asset.read_text(encoding="utf-8", errors="replace")
        for problem in netlify_forms.script_problems(name, text, known):
            report.add("fail", "form", f"{page}: {problem}", page=page)


def _check_asset(report, root, origin, csp, hidden, page, url, asset: Path, directive: str,
                 scanned: set | None = None) -> None:
    text = asset.read_text(encoding="utf-8", errors="replace")
    name = asset.relative_to(root.resolve()).as_posix()
    if directive == "script-src":
        for _, ref in FETCH_RE.findall(text):
            _check_ref(report, root, origin, csp, hidden, page, url, "connect-src", ref, f"fetch() in {name}")
    else:
        _check_css(report, root, origin, csp, hidden, page, url, text, name,
                   scanned if scanned is not None else {asset})


def _check_css(report, root, origin, csp, hidden, page, base_url: str, text: str, name: str,
               scanned: set, attribute: bool = False, depth: int = 0) -> None:
    """Every address a piece of CSS fetches (`css-refs-v1`, app/css_refs.py), resolved against
    the address of the CSS itself (a stylesheet's own URL, or the page for inline CSS), and
    each local stylesheet it @imports opened and read the same way."""
    reading = css_refs.read(text, attribute=attribute)
    for problem in reading.problems:
        report.add("fail", "page", f"{page}: {name} {problem} ({css_refs.RULE})", page=page)
    for ref in reading.refs:
        where = f"{ref.how} in {name}" + ("" if attribute else f" line {ref.line}")
        _check_ref(report, root, origin, csp, hidden, page, base_url, ref.directive, ref.url, where)
        if ref.directive != "style-src":
            continue
        url = urllib.parse.urljoin(base_url, ref.url.strip())
        if not url.lower().startswith(origin.lower() + "/"):
            continue
        asset = resolve_local(root, urllib.parse.urlsplit(url).path)
        if asset is None or asset in scanned:
            continue
        if depth + 1 >= css_refs.MAX_IMPORT_DEPTH:
            report.add("fail", "page", f"{page}: {where} is @import number {depth + 1} in a chain; "
                       f"this check stops there ({css_refs.RULE})", page=page)
            continue
        scanned.add(asset)
        child = asset.read_text(encoding="utf-8", errors="replace")
        _check_css(report, root, origin, csp, hidden, page, url, child,
                   asset.resolve().relative_to(root.resolve()).as_posix(), scanned, depth=depth + 1)


# ------------------------------------------------------------------ live checks

@dataclass
class Response:
    status: int
    headers: dict[str, str]  # lowercase names
    body: bytes


class FetchError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class _Watchdog:
    """Shuts a request's connection once the whole answer has taken `seconds` (`fetch-deadline-v1`).

    urllib's `timeout` limits each single read, not the answer: shown on 0.5.217, a server
    sending its headers one byte every 0.5 s held a fetch with `timeout=2` for 18.5 s, and
    at the real 15 s and 2 MB a dripping site could hold the weekly run for hours (GitHub
    lets a job run 6). The timer shuts the socket down from outside, which ends whatever
    read is waiting. It keeps a duplicate of the connected socket, because the TLS wrap
    detaches the original object; shutting the duplicate shuts the one connection."""

    def __init__(self, seconds: float):
        self.fired = False
        self._lock = threading.Lock()
        self._socks: list[socket.socket] = []
        self._timer = threading.Timer(seconds, self._fire)
        self._timer.daemon = True

    @staticmethod
    def _shut(sock: socket.socket) -> None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def start(self) -> None:
        self._timer.start()

    def attach(self, sock: socket.socket) -> None:
        dup = sock.dup()
        with self._lock:
            self._socks.append(dup)
            fired = self.fired
        if fired:  # the deadline passed while connecting
            self._shut(dup)

    def _fire(self) -> None:
        with self._lock:
            self.fired = True
            socks = list(self._socks)
        for sock in socks:
            self._shut(sock)

    def stop(self) -> None:
        self._timer.cancel()
        self._timer.join()  # no thread is left running after a fetch (`test-leftovers-v1`)
        with self._lock:
            socks, self._socks = self._socks, []
        for sock in socks:
            sock.close()


def _watched(http_class, watch: _Watchdog):
    class Watched(http_class):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            make = self._create_connection

            def create(*cargs, **ckwargs):
                sock = make(*cargs, **ckwargs)
                watch.attach(sock)
                return sock
            self._create_connection = create
    return Watched


def _opener(watch: _Watchdog) -> urllib.request.OpenerDirector:
    class HTTP(urllib.request.HTTPHandler):
        def do_open(self, http_class, req, **kwargs):
            return super().do_open(_watched(http_class, watch), req, **kwargs)

    class HTTPS(urllib.request.HTTPSHandler):
        def do_open(self, http_class, req, **kwargs):
            return super().do_open(_watched(http_class, watch), req, **kwargs)
    return urllib.request.build_opener(_NoRedirect(), HTTP(), HTTPS())


def _stated_length(headers) -> int | None:
    value = (headers.get("content-length") or "").strip()
    return int(value) if value.isdigit() and len(value) <= 18 else None


def fetch_url(url: str, timeout: float = 15.0, deadline: float | None = None,
              max_body: int | None = None, user_agent: str | None = None) -> Response:
    """One GET, redirects NOT followed, HTTPS certificates verified, body capped at
    `max_body` bytes (MAX_BODY, 2 MB, unless a caller asks otherwise; `app.vuln_check` asks for one byte
    over its own cap, so it can tell "too big" from "exactly the cap").

    The whole answer must arrive within `deadline` seconds (default `WHOLE_ANSWER_SECONDS`),
    and anything that isn't a whole HTTP answer is a `FetchError` (`fetch-deadline-v1`).
    Non-2xx answers are judged by status and headers only, so their body is never read."""
    limit = WHOLE_ANSWER_SECONDS if deadline is None else deadline
    if max_body is None:  # read MAX_BODY now, not when the module loaded
        max_body = MAX_BODY
    watch = _Watchdog(limit)
    req = urllib.request.Request(url, headers={"User-Agent": user_agent or f"{FORMAT} (+{RULE})"})
    watch.start()
    try:
        try:
            with _opener(watch).open(req, timeout=min(timeout, limit)) as resp:
                headers = {k.lower(): v for k, v in resp.headers.items()}
                body = resp.read(max_body)
                status = resp.status
        except urllib.error.HTTPError as e:  # 3xx (not followed), 4xx, 5xx
            headers = {k.lower(): v for k, v in (e.headers or {}).items()}
            e.close()
            status, body = e.code, b""
        except http.client.HTTPException as e:  # not HTTP, >100 headers, a 64 KiB line, cut short
            if watch.fired:
                raise FetchError(f"no whole answer within {limit:g} s") from None
            raise FetchError(f"not a proper HTTP answer ({type(e).__name__}: {str(e)[:200]})") from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            if watch.fired:
                raise FetchError(f"no whole answer within {limit:g} s") from None
            raise FetchError(str(getattr(e, "reason", e))) from None
    finally:
        watch.stop()
    if watch.fired:
        raise FetchError(f"no whole answer within {limit:g} s")
    stated = _stated_length(headers)
    if stated is not None and len(body) < min(stated, max_body) and 200 <= status < 300:
        raise FetchError(f"answer cut short: {len(body)} of {stated} bytes")
    return Response(status, headers, body)


def _norm(value: str) -> str:
    return " ".join(value.split())


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return host == "localhost"


def _hidden_samples(root: Path, hidden: list[str]) -> list[str]:
    out = []
    for prefix in hidden:
        folder = root / prefix.strip("/")
        files = sorted(p for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []
        out.append("/" + files[0].relative_to(root).as_posix() if files else prefix)
    return out


def _og_image(body: bytes) -> str | None:
    parser = _PageParser()
    parser.feed(body.decode("utf-8", errors="replace"))
    return parser.meta.get("og:image") or None


def live_check(base_url: str, root: Path = DEFAULT_ROOT, fetch: Callable[[str], Response] = fetch_url,
               pages: list[str] | None = None, check_www: bool = True, share_image: bool = True,
               outbound: bool = False) -> dict:
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("--url must start with https:// (or http:// for a local test server)")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("--url must be the site's address only, e.g. https://boatsnhoes.meme")
    base = f"{parsed.scheme}://{parsed.netloc}"
    host = parsed.hostname
    root = Path(root)
    rules = parse_headers_file((root / "_headers").read_text(encoding="utf-8"))
    report = Report("live", base_url=base)

    def get(url: str) -> Response | None:
        try:
            return fetch(url)
        except FetchError as e:
            report.add("fail", "fetch", f"{url}: could not connect ({e})", url=url)
            return None

    # 1. Pages answer 200 with the headers _headers promises.
    home: Response | None = None
    for path in pages or DEFAULT_LIVE_PAGES:
        url = base + path
        r = get(url)
        if r is None:
            continue
        if path == "/":
            home = r
        if r.status != 200:
            report.add("fail", "page", f"{path}: answered {r.status}, expected 200", url=url)
            continue
        wanted = headers_for(rules, path)
        bad = []
        for key, (name, value) in wanted.items():
            got = r.headers.get(key)
            if got is None:
                bad.append(f"{name} missing")
            elif _norm(got) != _norm(value):
                bad.append(f"{name} is {got!r}, _headers says {value!r}")
        if bad:
            report.add("fail", "headers", f"{path}: " + "; ".join(bad), url=url)
        else:
            report.add("pass", "headers", f"{path}: 200 with all {len(wanted)} headers from _headers", url=url)

    # 2. http:// -> https://, same host.
    if parsed.scheme != "https":
        report.add("skip", "https-redirect", "base URL is http://, so there is no HTTPS to check")
    else:
        url = f"http://{parsed.netloc}/"
        r = get(url)
        if r is not None:
            loc = r.headers.get("location", "")
            if r.status in REDIRECT_CODES and loc.startswith(f"https://{parsed.netloc}/"):
                report.add("pass", "https-redirect", f"{url} -> {r.status} {loc}", url=url)
            else:
                report.add("fail", "https-redirect", f"{url} answered {r.status} {loc or '(no Location)'}, "
                           f"expected a redirect to https://{parsed.netloc}/", url=url)

    # 3. www. -> bare domain.
    if not check_www or parsed.scheme != "https" or _is_ip(host) or host.startswith("www."):
        report.add("skip", "www-redirect", "not checked (turned off, local address, or already www)")
    else:
        url = f"https://www.{parsed.netloc}/"
        r = get(url)
        if r is not None:
            loc = r.headers.get("location", "")
            if r.status in REDIRECT_CODES and loc.startswith(base + "/"):
                report.add("pass", "www-redirect", f"{url} -> {r.status} {loc}", url=url)
            else:
                report.add("fail", "www-redirect", f"{url} answered {r.status} {loc or '(no Location)'}, "
                           f"expected a redirect to {base}/", url=url)

    # 4. Folders netlify.toml hides really answer 404 (a real file, not a made-up path).
    hidden = hidden_prefixes(root)  # plus private folders a broken rule fails to hide
    hidden += [p for p in netlify_rules.private_folders(root) if p not in hidden]
    for path in _hidden_samples(root, hidden):
        url = base + path
        r = get(url)
        if r is None:
            continue
        if r.status == 404:
            report.add("pass", "hidden-path", f"{path}: 404 as netlify.toml says", url=url)
        else:
            report.add("fail", "hidden-path", f"{path}: answered {r.status}; netlify.toml should hide "
                       f"/{path.strip('/').split('/')[0]}/ with a 404", url=url)

    # 5. The homepage's share image loads as an image.
    if not share_image:
        report.add("skip", "share-image", "turned off")
    elif home is None or home.status != 200:
        report.add("fail", "share-image", "homepage didn't load, so its share image wasn't checked")
    else:
        image = _og_image(home.body)
        if not image:
            report.add("fail", "share-image", "homepage has no og:image")
        else:
            r = get(image)
            if r is not None:
                ctype = r.headers.get("content-type", "")
                if r.status == 200 and ctype.lower().startswith("image/"):
                    # `share-image-v1`: the bytes a preview robot gets, read whole.
                    try:
                        picture = share_pic.read_bytes(r.body)
                    except share_pic.BadShareImage as exc:
                        report.add("fail", "share-image", f"{image}: 200 {ctype}, but the picture {exc}",
                                   url=image)
                    else:
                        report.add("pass", "share-image", f"{image}: 200 {ctype}, {picture.kind} "
                                   f"{picture.width} x {picture.height}, {len(r.body)} bytes", url=image)
                else:
                    report.add("fail", "share-image", f"{image}: answered {r.status} {ctype or '(no type)'}, "
                               "expected an image", url=image)

    # 6. Other sites the pages link to still answer (`outbound-links-v1`), each asked once.
    if not outbound:
        report.add("skip", "outbound", "not asked (add --outbound)")
    else:
        links = outbound_links(root, base)
        if len(links) > MAX_OUTBOUND:
            report.add("note", "outbound", f"{len(links)} other-site addresses; only the first "
                       f"{MAX_OUTBOUND} were asked")
        started = _clock()
        asking = list(links.items())[:MAX_OUTBOUND]
        for n, (url, on_pages) in enumerate(asking):
            where = ", ".join(on_pages)
            if _clock() - started >= OUTBOUND_BUDGET_SECONDS:  # `fetch-deadline-v1`
                left = [u for u, _ in asking[n:]]
                report.add("note", "outbound", f"{len(left)} other-site addresses not asked: the "
                           f"outbound check's {OUTBOUND_BUDGET_SECONDS:g} s were used up (slow sites?); "
                           f"first not asked: {left[0]}", not_asked=left)
                break
            try:
                r = fetch(url)
            except FetchError as e:
                report.add("note", "outbound", f"{url}: no answer ({e}); couldn't confirm (on {where})", url=url)
                continue
            if 200 <= r.status < 300:
                report.add("pass", "outbound", f"{url}: {r.status} (on {where})", url=url)
            elif r.status in REDIRECT_CODES or r.status == 303:
                loc = r.headers.get("location", "") or "(no Location)"
                report.add("pass", "outbound", f"{url}: {r.status} -> {loc} (on {where})", url=url)
            elif r.status in GONE_CODES:
                report.add("fail", "outbound", f"{url}: {r.status}, the page is gone; fix or remove the "
                           f"link on {where}", url=url)
            else:
                report.add("note", "outbound", f"{url}: {r.status}; couldn't confirm (sites often turn "
                           f"robots away; open it in a browser) (on {where})", url=url)
    return report.summary()


# ------------------------------------------------------------------ CLI

def _print(result: dict) -> None:
    # Details quote headers, redirects and page text the live site (or whatever answers at
    # --url) sent: printed safely (`operator-screen-v1`, app/screen.py).
    lines = [f"{c['status'].upper():5} {c['name']:15} {c['detail']}" for c in result["checks"]]
    counts = result.get("counts", {})
    lines += ["", f"{'OK' if result['ok'] else 'PROBLEMS FOUND'}: "
              + ", ".join(f"{v} {k}" for k, v in sorted(counts.items()))]
    sys.stdout.write(say_lines(lines))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.site_check", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("static", help="check the repo's pages and _headers (reads files only)")
    st.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    st.add_argument("--origin", default=DEFAULT_ORIGIN)
    st.add_argument("--out", type=Path)
    lv = sub.add_parser("live", help="check the deployed site (plain GET requests)")
    lv.add_argument("--url", default=DEFAULT_ORIGIN)
    lv.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    lv.add_argument("--page", action="append", help="path to check (repeatable); default: main pages")
    lv.add_argument("--no-www", action="store_true", help="skip the www. -> bare domain check")
    lv.add_argument("--no-share-image", action="store_true", help="skip loading the share image")
    lv.add_argument("--outbound", action="store_true",
                    help="also ask each other site the pages link to (404/410 fails; other answers are notes)")
    lv.add_argument("--out", type=Path)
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
        if args.cmd == "static":
            result = static_check(args.root, args.origin)
        else:
            result = live_check(args.url, root=args.root, pages=args.page, check_www=not args.no_www,
                                share_image=not args.no_share_image, outbound=args.outbound)
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    _print(result)
    if args.out is not None:
        try:  # whole or not at all, never over or through anything (`out-file-v2`)
            out_file.write_new(args.out, (json.dumps(result, indent=2) + "\n").encode("utf-8"))
        except out_file.OutFileError as e:
            print(f"not written: {e}", file=sys.stderr)
            return 2
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
