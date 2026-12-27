"""A sitemap and robots.txt that list exactly the site's public pages (`sitemap-v1`, 0.5.281).

Until 0.5.280 the site had neither file. A search engine then finds pages only by
following links, and `/robots.txt` answered the 404 page. Adding the two files is easy;
keeping them true is the part that needs a check, because a sitemap is a second list of
pages that nobody looks at once it's written. A new page left out, a page removed but
still listed, a "thanks" page (marked `noindex`) listed anyway, or a robots.txt that
blocks a listed page are all silent: nothing on the site looks wrong.

`check(root, origin, pages, page_url)` returns `(status, detail)` lines for
`python -m app.site_check static`, which CI runs on every push:

  * with neither file there, one note (the site works without them);
  * `sitemap.xml` must be a plain sitemap (`<urlset>` in the sitemaps.org namespace, no
    DOCTYPE, under 1 MB) whose `<loc>` addresses are `https://` on the site's own origin,
    each listed once, each naming a page that exists, and together naming **every** page
    without `<meta name="robots" content="noindex">` and **none** with it;
  * a page's `<link rel="canonical">`, when it has one, must be that page's own address,
    so the sitemap and the page never name two different addresses for one page;
  * `robots.txt` must be there too, name `<origin>/sitemap.xml` on a `Sitemap:` line, and
    let every crawler (`User-agent: *`) fetch every listed page (read with Python's own
    `urllib.robotparser`, the same rules crawlers follow).

`lastmod` dates are not used: a date nobody updates is worse than none.

Standard library only, like app/disclaimer_check.py.
"""
from __future__ import annotations

import urllib.parse
import urllib.robotparser
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable

RULE = "sitemap-v1"
NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
MAX_BYTES = 1_000_000  # sitemaps.org allows 50 MB; ours lists about ten pages
SITEMAP = "sitemap.xml"
ROBOTS = "robots.txt"


class _Facts(HTMLParser):
    """The two things in a page's head this check needs: canonical link and robots meta."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.canonical: str | None = None
        self.noindex = False

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "link" and "canonical" in a.get("rel", "").lower().split():
            if self.canonical is None:
                self.canonical = a.get("href", "").strip()
        elif tag == "meta" and a.get("name", "").strip().lower() == "robots":
            words = {w.strip().lower() for w in a.get("content", "").split(",")}
            if words & {"noindex", "none"}:
                self.noindex = True


def page_facts(html: str) -> tuple[str | None, bool]:
    """(canonical href or None, whether the page asks not to be indexed)."""
    parser = _Facts()
    parser.feed(html)
    return parser.canonical, parser.noindex


def read_sitemap(data: bytes) -> list[str]:
    """The `<loc>` addresses in a sitemap, in order. ValueError says what's wrong."""
    if len(data) > MAX_BYTES:
        raise ValueError(f"is {len(data):,} bytes, over the {MAX_BYTES:,}-byte limit")
    if b"<!DOCTYPE" in data.upper():
        raise ValueError("has a DOCTYPE; a sitemap needs none")
    try:
        top = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError(f"is not well-formed XML ({exc})") from None
    if top.tag != f"{{{NS}}}urlset":
        raise ValueError(f"must start with <urlset xmlns=\"{NS}\">")
    locs = []
    for url in top:
        if url.tag != f"{{{NS}}}url":
            raise ValueError(f"has a <{url.tag.split('}')[-1]}> where only <url> belongs")
        found = [el for el in url if el.tag == f"{{{NS}}}loc"]
        if len(found) != 1:
            raise ValueError("has a <url> without exactly one <loc>")
        locs.append((found[0].text or "").strip())
    return locs


def check(root: Path, origin: str, pages: list[str],
          page_url: Callable[[str], str]) -> list[tuple[str, str]]:
    root = Path(root)
    origin = origin.rstrip("/")
    sitemap, robots = root / SITEMAP, root / ROBOTS
    if not sitemap.is_file() and not robots.is_file():
        return [("note", f"no {SITEMAP} or {ROBOTS}; search engines find pages by links only ({RULE})")]
    out: list[tuple[str, str]] = []
    if not sitemap.is_file():
        return [("fail", f"{ROBOTS} is here but {SITEMAP} isn't; add it or remove both ({RULE})")]

    # Which pages should be listed, under which address.
    want: dict[str, str] = {}  # address -> page
    hidden_pages: dict[str, str] = {}  # address of a noindex page -> page
    for page in pages:
        address = origin + page_url(page)
        canonical, noindex = page_facts((root / page).read_text(encoding="utf-8", errors="replace"))
        if canonical is not None and canonical != address:
            out.append(("fail", f"{page}: canonical link is {canonical!r} but the page is at "
                        f"{address}; search engines would file it under the wrong address ({RULE})"))
        (hidden_pages if noindex else want)[address] = page

    try:
        locs = read_sitemap(sitemap.read_bytes())
    except ValueError as exc:
        return out + [("fail", f"{SITEMAP} {exc} ({RULE})")]

    seen: set[str] = set()
    for loc in locs:
        if loc in seen:
            out.append(("fail", f"{SITEMAP} lists {loc} twice ({RULE})"))
            continue
        seen.add(loc)
        parts = urllib.parse.urlsplit(loc)
        if parts.scheme != "https" or f"{parts.scheme}://{parts.netloc}" != origin:
            out.append(("fail", f"{SITEMAP} lists {loc!r}, which isn't an https:// address on "
                        f"{origin} ({RULE})"))
        elif parts.query or parts.fragment:
            out.append(("fail", f"{SITEMAP} lists {loc!r}; page addresses here have no ? or # ({RULE})"))
        elif loc in hidden_pages:
            out.append(("fail", f"{SITEMAP} lists {loc}, but {hidden_pages[loc]} asks not to be "
                        f"indexed (noindex); take it out ({RULE})"))
        elif loc not in want:
            out.append(("fail", f"{SITEMAP} lists {loc}, but no public page is at that address "
                        f"(moved or removed?) ({RULE})"))
    for address, page in want.items():
        if address not in seen:
            out.append(("fail", f"{page} is a public page but {SITEMAP} doesn't list {address}; "
                        f"add it ({RULE})"))

    if not robots.is_file():
        out.append(("fail", f"{SITEMAP} is here but {ROBOTS} isn't, so crawlers aren't told where "
                    f"it is ({RULE})"))
    else:
        text = robots.read_text(encoding="utf-8", errors="replace")
        rules = urllib.robotparser.RobotFileParser()
        rules.parse(text.splitlines())
        named = [s.strip() for s in (rules.site_maps() or [])]
        if f"{origin}/{SITEMAP}" not in named:
            out.append(("fail", f"{ROBOTS} has no 'Sitemap: {origin}/{SITEMAP}' line ({RULE})"))
        blocked = [loc for loc in locs if loc in want and not rules.can_fetch("*", loc)]
        if blocked:
            out.append(("fail", f"{ROBOTS} stops crawlers fetching {len(blocked)} listed "
                        f"page(s), first {blocked[0]} ({RULE})"))

    if not out:
        out.append(("pass", f"{SITEMAP} lists all {len(want)} public pages and nothing else; "
                    f"{ROBOTS} points to it and blocks none of them; "
                    f"{len(hidden_pages)} noindex page(s) left out ({RULE})"))
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    from app import site_check
    parser = argparse.ArgumentParser(
        prog="python -m app.sitemap_check",
        description="Check that sitemap.xml lists every public page of the site and nothing "
                    "else, that each page's canonical link is its own address, and that "
                    "robots.txt points to the sitemap and blocks none of its pages. Reads "
                    "files only (python -m app.site_check static runs the same check).")
    parser.add_argument("--root", type=Path, default=site_check.DEFAULT_ROOT,
                        help="the site's folder (default: the repo root)")
    parser.add_argument("--origin", default=site_check.DEFAULT_ORIGIN,
                        help=f"the site's address (default: {site_check.DEFAULT_ORIGIN})")
    args = parser.parse_args(argv)
    root = args.root
    pages = site_check._list_pages(root, site_check.hidden_prefixes(root))
    lines = check(root, args.origin, pages, site_check._page_url)
    for status, detail in lines:
        print(f"{status:5} {detail}")
    return 1 if any(s == "fail" for s, _ in lines) else 0


if __name__ == "__main__":
    raise SystemExit(main())
