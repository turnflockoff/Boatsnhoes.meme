"""Every jump link on the site lands where it says, read the way a browser reads it (`frag-links-v1`).

A jump link is an address with a `#part` on the end: the in-page menus (`#faq`, `#roadmap`),
the skip link (`#main`), the homepage's "Get Started" button, and a link to a part of another
page (`/contribute#join`). When the part names no element, a browser loads the page and stays
where it is: no error, no 404, nothing in any log. The link just quietly does nothing.

Up to 0.5.289 the site check skipped every address starting with `#` (it checks that files
exist, and `#faq` names no file), dropped the `#part` of every other address, and the
accessibility check only followed the skip link. Shown with the real 0.5.289 checks on a copy
of the site, all four of these passed (`site_check static` and `a11y_check` both exit 0):

  * the homepage's `id="roadmap"` removed, so the "Get Started" button and the menu's
    "Roadmap" link jump nowhere;
  * mine.html's `<section id="faq">` renamed `faqs`, so its menu's FAQ link jumps nowhere;
  * litepaper.html's contents linking `#Roadmap` to `id="roadmap"` (ids are case-sensitive);
  * casino.html linking `/contribute#join-testers`, a part contribute.html doesn't have.

`check(root, origin, pages, page_url, resolve, hidden)` reads every `<a href>` and `<area
href>` (and `xlink:href` on an SVG `<a>`) of every page and finds its target the way the HTML
spec's "find a potential indicated element" does:

  * an empty part (`#`, or only a text fragment `#:~:text=...`) and `#top` (any case) mean the
    top of the page, which always exists;
  * otherwise an element whose `id` is exactly the part, or an `<a name>` with it; failing
    that, the same with the part percent-decoded (`#caf%C3%A9` finds `id="café"`);
  * an address on this site with a path (`/contribute#join`, `mine.html#faq`, `/#roadmap`) is
    looked up in the page Netlify serves for that path. A path that serves nothing is the link
    check's job (it reports it already); a file that isn't a page (a `.pdf#page=2`) is skipped.

It fails a link whose part isn't found (naming an id that differs only in case, if there is
one), and one whose only target sits inside a `<template>` (never part of the page) or a
`<noscript>` (gone when scripts run, which is most visits). A target inside a `hidden` element
is a note: the browser can't scroll to it until a script shows it. Elements inside text-only
elements (`<textarea>`, `<title>`, `<iframe>`, `<xmp>` ...) aren't elements, so their ids don't
count, whatever the Python version's HTML reader does with them (inside an inline `<svg>`,
`<title>` is an ordinary SVG element, as it is in a browser).

Standard library only: the weekly GitHub site check runs with nothing installed.
"""
from __future__ import annotations

import urllib.parse
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable

from app import html_attrs

RULE = "frag-links-v1"

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
        "source", "track", "wbr"}
# Elements whose content a browser reads as text, never as elements. Python's HTML reader
# treats some of them that way only in newer releases, so this module ignores tags inside
# them itself and gets the same answer on every version.
TEXT_ONLY = {"textarea", "title", "iframe", "noembed", "noframes", "xmp", "plaintext",
             "script", "style"}
# The C0 controls and space a URL parser strips from both ends of an address.
_C0_SPACE = "".join(chr(c) for c in range(0x21))
MAX_PAGE_BYTES = 5_000_000  # a page bigger than this is reported, not read


@dataclass
class Targets:
    """Where a jump can land on one page."""
    ids: set[str] = field(default_factory=set)            # ids of elements in the page
    names: set[str] = field(default_factory=set)          # name="..." of <a> elements
    template_only: set[str] = field(default_factory=set)  # ids/names only inside <template>
    noscript_only: set[str] = field(default_factory=set)  # ids/names only inside <noscript>
    hidden: set[str] = field(default_factory=set)         # in the page, but inside `hidden`

    def find(self, part: str) -> str | None:
        """"found", "hidden", "template", "noscript", or None, for one already-decoded part."""
        if part in self.ids or part in self.names:
            return "hidden" if part in self.hidden else "found"
        if part in self.template_only:
            return "template"
        if part in self.noscript_only:
            return "noscript"
        return None


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.targets = Targets()
        # Open elements: (tag, inside template, inside noscript, inside hidden).
        self.stack: list[tuple[str, bool, bool, bool]] = []
        self.text_only: str | None = None  # the text-only element we're inside, if any
        self.links: list[tuple[str, str, int]] = []  # (tag, href, line)
        self._in_template_ids: set[str] = set()
        self._in_noscript_ids: set[str] = set()

    def _flags(self) -> tuple[bool, bool, bool]:
        if not self.stack:
            return False, False, False
        _, t, n, h = self.stack[-1]
        return t, n, h

    def handle_starttag(self, tag: str, attrs) -> None:
        if self.text_only is not None:
            return  # a browser reads this as text, not as an element
        a = html_attrs.first_copy(attrs)  # `attr-once-v1`: a browser keeps the first copy
        in_template, in_noscript, in_hidden = self._flags()
        hidden_here = "hidden" in a and a["hidden"].strip().lower() != "until-found"
        if tag in ("a", "area"):
            href = a.get("href")
            if href is None and tag == "a":
                href = a.get("xlink:href")
            if href is not None:
                self.links.append((tag, href, self.getpos()[0]))
        found: list[tuple[str, set[str]]] = []
        if a.get("id"):
            found.append((a["id"], self.targets.ids))
        if tag == "a" and a.get("name"):
            found.append((a["name"], self.targets.names))
        for value, live in found:
            if in_template:
                self._in_template_ids.add(value)
            elif in_noscript:
                self._in_noscript_ids.add(value)
            else:
                live.add(value)
                if in_hidden or hidden_here:
                    self.targets.hidden.add(value)
        if tag in TEXT_ONLY and not self._foreign():
            self.text_only = tag
            return
        if tag not in VOID:
            self.stack.append((tag, in_template or tag == "template",
                               in_noscript or tag == "noscript", in_hidden or hidden_here))

    def _foreign(self) -> bool:
        """Inside <svg> or <math>, where <title>, <style> and the rest are ordinary elements."""
        return any(entry[0] in ("svg", "math") for entry in self.stack)

    def handle_startendtag(self, tag: str, attrs) -> None:
        self.handle_starttag(tag, attrs)
        if self.text_only == tag:  # <textarea/>: HTML doesn't self-close it; read here as empty
            self.text_only = None
        elif tag not in VOID and self.stack and self.stack[-1][0] == tag:
            self.stack.pop()  # an SVG <circle/> really is self-closing

    def handle_endtag(self, tag: str) -> None:
        if self.text_only is not None:
            if tag == self.text_only:
                self.text_only = None
            return
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def close(self) -> None:
        super().close()
        t = self.targets
        live = t.ids | t.names
        t.template_only = self._in_template_ids - live
        t.noscript_only = self._in_noscript_ids - live


def read_page(html: str) -> tuple[Targets, list[tuple[str, str, int]]]:
    """(where jumps can land, [(tag, href, line)] of every link) for one page's HTML."""
    reader = _Reader()
    reader.feed(html)
    reader.close()
    return reader.targets, reader.links


def clean_href(value: str) -> str:
    """The address a browser's URL parser reads: ends stripped of C0 controls and spaces,
    every tab and newline dropped."""
    return value.strip(_C0_SPACE).replace("\t", "").replace("\n", "").replace("\r", "")


def fragment_part(fragment: str) -> str:
    """The part a browser looks up: the fragment without its text directive (`:~:` onwards)."""
    head, sep, _ = fragment.partition(":~:")
    return head


def resolve(targets: Targets, fragment: str) -> str:
    """What a jump to `#fragment` finds: "top", "found", "hidden", "template", "noscript" or
    "missing" (HTML: "find a potential indicated element", then "top")."""
    part = fragment_part(fragment)
    if part == "":
        return "top"
    got = targets.find(part)
    if got is None:
        decoded = urllib.parse.unquote(part, errors="replace")
        got = targets.find(decoded)
        if got is None and decoded.lower() == "top":
            return "top"
    return got or "missing"


def _case_hint(targets: Targets, part: str) -> str:
    want = urllib.parse.unquote(part, errors="replace").lower()
    close = sorted(i for i in targets.ids | targets.names if i.lower() == want)
    return f' (there is id="{close[0]}"; ids are case-sensitive)' if close else ""


def check(root: Path, origin: str, pages: list[str], page_url: Callable[[str], str],
          resolve_path: Callable[[Path, str], Path | None],
          hidden: list[str]) -> list[tuple[str, str]]:
    """("fail" | "note" | "pass", detail) lines for site_check's report."""
    root = Path(root)
    origin = origin.rstrip("/")
    base = root.resolve()
    cache: dict[Path, tuple[Targets, list[tuple[str, str, int]]] | None] = {}
    out: list[tuple[str, str]] = []
    jumps = 0

    def read(path: Path) -> tuple[Targets, list[tuple[str, str, int]]] | None:
        """One page's targets and links, read once however many pages link to it."""
        if path not in cache:
            data = path.read_bytes()
            too_big = len(data) > MAX_PAGE_BYTES
            cache[path] = None if too_big else read_page(data.decode("utf-8", errors="replace"))
        return cache[path]

    for page in pages:
        path = (root / page).resolve()
        got_page = read(path)
        if got_page is None:
            out.append(("fail", f"{page}: {path.stat().st_size:,} bytes, over this check's "
                                f"{MAX_PAGE_BYTES:,}; its links weren't read ({RULE})"))
            continue
        own, links = got_page
        page_address = origin + page_url(page)
        for tag, raw, line in links:
            href = clean_href(raw)
            if "#" not in href:
                continue
            try:
                url = urllib.parse.urljoin(page_address, href)
                parts = urllib.parse.urlsplit(url)
            except ValueError:
                continue  # an address no browser can read: the link check reports it
            if f"{parts.scheme}://{parts.netloc}".lower() != origin.lower():
                continue  # another site, mailto: and the like
            fragment = url.partition("#")[2]
            if href.startswith("#"):
                target_page, targets = page, own
            else:
                url_path = parts.path or "/"
                if any(url_path.startswith(h) for h in hidden):
                    continue  # the link check reports a link into a hidden folder
                found = resolve_path(root, url_path)
                if found is None or found.suffix.lower() not in (".html", ".htm"):
                    continue  # missing: the link check's job; not a page: no ids to find
                target_page = found.relative_to(base).as_posix()
                got_target = read(found)
                if got_target is None:
                    out.append(("fail", f"{page} line {line}: <{tag} href=\"{raw.strip()}\"> goes "
                                        f"to {target_page}, too big for this check to read ({RULE})"))
                    continue
                targets = got_target[0]
            jumps += 1
            where = f"{page} line {line}: <{tag} href=\"{raw.strip()}\">"
            part = fragment_part(fragment)
            got = resolve(targets, fragment)
            on = "this page" if target_page == page else target_page
            if got == "missing":
                out.append(("fail", f"{where} jumps to #{part}, but no element on {on} has "
                                    f'id="{part}" (or <a name>), so the link loads the page and goes '
                                    f"nowhere{_case_hint(targets, part)} ({RULE})"))
            elif got == "template":
                out.append(("fail", f"{where} jumps to #{part}, which on {on} is only inside a "
                                    "<template>, never part of the page itself, so the link goes "
                                    f"nowhere ({RULE})"))
            elif got == "noscript":
                out.append(("fail", f"{where} jumps to #{part}, which on {on} is only inside "
                                    "<noscript>; with scripts on (most visits) it isn't there, so the "
                                    f"link goes nowhere ({RULE})"))
            elif got == "hidden":
                out.append(("note", f"{where} jumps to #{part}, which on {on} is inside a hidden "
                                    "element; the browser can't scroll to it until a script shows "
                                    f"it ({RULE})"))
    if not any(s == "fail" for s, _ in out):
        if jumps:
            out.append(("pass", f"all {jumps} jump links (#...) on {len(pages)} pages land on an "
                                f"element that's there ({RULE})"))
        else:
            out.append(("note", f"no jump links (#...) on {len(pages)} pages ({RULE})"))
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    from app import site_check

    ap = argparse.ArgumentParser(prog="python -m app.frag_links", description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--origin", default=site_check.DEFAULT_ORIGIN)
    args = ap.parse_args(argv)
    root = Path(args.root)
    hidden = site_check.hidden_prefixes(root)
    lines = check(root, args.origin, site_check._list_pages(root, hidden), site_check._page_url,
                  site_check.resolve_local, hidden)
    for status, detail in lines:
        print(f"{status.upper():5} {detail}")
    return 1 if any(s == "fail" for s, _ in lines) else 0


if __name__ == "__main__":
    raise SystemExit(main())
