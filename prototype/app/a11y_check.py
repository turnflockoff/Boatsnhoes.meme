"""Check the website's pages for common accessibility problems (`a11y-check-v1`).

    python -m app.a11y_check [--root ..] [--owner-page index.html] [--out a11y.json]

Reads files only (CI runs it on every site change). For every page `site_check` would check
(folders hidden by `netlify.toml`, like /docs/, are skipped), it reads the HTML and the CSS
the page loads (local stylesheets and `<style>` blocks) and checks:

  * the page says its language (`lang-v1`: `<html lang>` a registered BCP 47 tag that names a
    real language, every other `lang` valid and not empty, `xml:lang` only beside the same
    `lang`, no `content-language` meta), has a title, and doesn't block zooming
    (`viewport-v1`: exactly one viewport tag, read the way a phone browser reads it, with
    zoom allowed, `maximum-scale` not under 2, `minimum-scale` not over 1, no `;`);
  * every image has `alt` (empty is fine for decoration); every inline `<svg>` is either
    hidden from screen readers (`aria-hidden="true"`) or is `role="img"` with a name;
  * every link and button has a name a screen reader can read out (its text, an image's
    alt, `aria-label` or `aria-labelledby`); text inside `aria-hidden` doesn't count;
  * (`name-role-v1`) a link or button named by `aria-label`/`aria-labelledby` has the words
    it shows inside that name (WCAG 2.5.3, so voice control works: "click Menu"); a
    `<ul>`/`<ol>`/`<menu>` holds only `<li>` items that keep their list-item role, and every
    `<li>` sits in one (since `list-v2`, 0.5.315, every role read the way Chromium's tree reads
    it, so `<div role="directory"><li>` and `<ul><li role="foo">` pass, as they do there);
  * every form field has a label (`<label>` around it or `for=` its id, `aria-label`,
    `aria-labelledby` or `title`); a placeholder is not a label;
  * exactly one `<h1>`, no skipped heading levels on the way down (h2 then h4), exactly one
    `<main>`; a page with a `<nav>` starts with a skip link to an id that exists;
  * ids are unique, and `for`, `aria-controls`, `aria-labelledby`, `aria-describedby` point
    at ids that exist; no `tabindex` above 0; nothing focusable inside `aria-hidden="true"`;
    (`tab-stops-v1`, 0.5.318) "focusable" and "first Tab stop" here mean what the Tab key
    really lands on in Chromium 159: `tabindex` read with HTML's integer rules, editing hosts,
    summaries, frames and media controls counted, disabled controls and anything in `hidden`,
    `inert`, `<template>` or a closed `<details>` not, a `<details>` visited as one group;
    (`radio-groups-v1`, 0.5.319) a group of radio buttons is one Tab stop (its checked radio,
    else the first one Tab reaches), and the arrow keys reach the rest of it, so a radio
    inside `aria-hidden="true"` counts when its group has a stop, even with `tabindex="-1"`;
    (`foreign-v1`, 0.5.327) SVG and MathML are read as the HTML parser builds them: `hidden`,
    `inert` and `contenteditable` do nothing on their elements, `<svg><button>` is no stop, an
    SVG `<a>` with `href` or `xlink:href` is one, and nothing SVG doesn't draw (`<defs>`,
    `<symbol>`, `<title>`, `<clipPath>`, ...) or MathML doesn't (`<mphantom>`) counts;
    (`display-v1`, 0.5.328) `display` is read: `display: none` in `style` (or SVG's own
    `display` attribute), `hidden`, a closed `<dialog>` and a `<datalist>` take an element and
    its inside out unless `style` shows them again, `display: contents` takes the element itself
    out, and `hidden="until-found"` hides what's inside only on a box that can hide it;
    (`sheet-display-v1`, 0.5.329) and `display` from the page's `<style>`s and local
    stylesheets too (cascade order, `@media` at a 1280 px and a 390 px window), so the checks that
    need the Tab order (skip link, `aria-hidden`, scroll regions) run at both widths and a
    finding only one width has says which;
    (`display-v2`, 0.5.330) columns draw nothing they hold (a column group only its columns),
    a `<dialog>`, flex and grid items and HTML in maths are block-level, what a `<details>`
    holds sits in a block, and the parser closes a `<button>` or `<li>` the way browsers do;
  * CSS: text colour against its own background (each gradient stop), or the page
    background when it sets none, is at least 4.5:1 (WCAG AA for normal text; we use it
    for large text too); a background with no text colour is checked against the body text
    colour; the focus outline is at least 3:1 against the page; `outline: none` is only
    allowed in a `:focus` rule that draws a replacement (box-shadow, border, background),
    and (`focus-forced-v1`) one that Windows' contrast themes keep: forced colours drop
    box-shadow and paint borders and backgrounds in system colours, so the replacement must be
    a border thicker than the element's own at every screen size, an underline on text that
    has none, `forced-color-adjust: none`, or an `@media (forced-colors: active)` rule for
    each selector that draws an outline, border or underline; a ring drawn only with
    box-shadow must be 3:1 against the page; a transparent outline (shown only in forced
    colours) needs something else drawn for normal colours;
    any transition, animation or smooth scrolling comes with a `prefers-reduced-motion`
    rule. Colours it can't read (hsl(), images, `currentColor`) are noted, not passed.
  * scripts (`motion-js-v1`, local `<script src>` files and inline `<script>` blocks): a
    script that scrolls with `behavior: 'smooth'` (or sets `scrollBehavior = 'smooth'`)
    overrides the stylesheet's reduced-motion rule, so the same statement must check
    `prefers-reduced-motion` itself (`matchMedia('(prefers-reduced-motion: reduce)')`),
    and not the wrong way round (`.matches ? 'smooth' : 'auto'`).
    Read as text, one line at a time: a check kept in a variable, or a call split over
    lines, isn't seen and fails, on purpose (the simple one-line form always passes).
  * menus (`menu-keys-v1`): a button with `aria-expanded` that a page script opens (the
    script names its id, or the id its `aria-controls` points at) needs some script on the
    page that handles the Escape key; comments don't count. `/assets/nav.js` does it.
  * pastes (`paste-fit-v1`): a `<textarea>` or text, search, url or tel `<input>` with
    `maxlength` keeps only what fits when someone pastes and drops the rest silently, so
    some script on the page must listen for `paste` (comments don't count).
    `/assets/nav.js` does it: it says under the field how much was left out.
  * scroll boxes (`scroll-keys-v1`): an element a stylesheet, `<style>` block or `style=""`
    gives `overflow`, `overflow-x` or `overflow-y` of `auto` or `scroll` (print-only rules,
    pseudo-elements and the page itself left out) must hold something Tab can reach, or
    itself have `tabindex="0"`, `role="region"` and a name (`aria-label`, or
    `aria-labelledby` its caption), so keyboard users can scroll what's cut off. A selector
    this checker can't match is a note.
  * long words (`long-words-v1`, WCAG 1.4.10 reflow): a run of 30 or more characters with no
    place a browser breaks a line (a space, or after `-`, an en or em dash, `?`, a soft
    hyphen, a zero-width space or `<wbr>`; not after `/` or `.`, so web addresses count) is
    too wide for a 320px screen, so a style on it or above it must set
    `overflow-wrap:anywhere|break-word` or `word-break:break-all|break-word`, or it must sit
    in a box that scrolls. `white-space:nowrap`/`pre` makes its spaces part of the run.
    Hidden text (`hidden`, `display:none`, a 1px clipped `.sr-only` box) is left out. It
    counts characters, not pixels: big headings can overflow with fewer.

  * ARIA (`aria-v1`, `app.aria_check`): every `aria-*` attribute is a real, current one with a
    value of its type (lowercase, no spaces around it, ids that exist), `role` is one real,
    non-abstract, current role, a role's required states are there and its prohibited ones
    aren't, an element that may not be named (`<div>`, `<span>`, a link with no `href`) has no
    `aria-label`, and every attribute is one the element's role (or its HTML role) supports.
    Since `aria-v2`, roles that only make sense together are read together: a `tab` must sit
    in a `tablist`, a `listitem` in a `list`, a `cell` in a `row` (looking through plain
    `<div>`s, "none" and `aria-owns`), and a `tablist`, `list`, `menu`, `grid` and the like
    must hold at least one of its items and nothing else a screen reader would count.
    Since `aria-v3`, numbers that must agree do: a slider's, progress bar's or meter's
    `aria-valuenow` lies between its `aria-valuemin` and `aria-valuemax` (0 and 100 when not
    written), the highest isn't below the lowest, and `aria-posinset` isn't past `aria-setsize`.
    Since `aria-v4`, a table's or grid's numbers agree with its counts: `aria-rowcount` isn't
    below the rows on the page, no row is wider than `aria-colcount`, no `aria-rowindex` or
    `aria-colindex` is past them, and row and column numbers go up in page order.
    Since `aria-v5`, spans are read the way ARIA 1.2 says browsers read them (a `<td>`/`<th>`'s
    own `colspan`/`rowspan`, its `aria-colspan`/`aria-rowspan` ignored and named if it disagrees),
    a cell's `aria-rowindex` matches its row's, and a row's own `aria-colindex` is checked.

Pages listed with `--owner-page` (default: `index.html`, the owner-approved homepage) are
checked the same way, but their findings are `note`s, not failures: they're for the owner
to decide on, and CI stays green.

What it can't see: content scripts add later (the browser check's report, the logbook's
period cards), colours that depend on which element sits on which background (text in a
card is compared with the page background), real screen-reader behaviour, and anything
about wording. A pass means "none of these known problems", not "fully accessible".

Writes a `bnh-a11y-check/1` JSON report with `--out`. Exit 0 when nothing failed, 1 when
something did, 2 on a usage error.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from app import aria_check, html_attrs, lang_tag, out_file, screen, viewport_meta
from app.site_check import _list_pages, hidden_prefixes, resolve_local

RULE = "a11y-check-v1"
FORMAT = "bnh-a11y-check/1"
DEFAULT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OWNER_PAGES = ("index.html",)
TEXT_RATIO = 4.5
NON_TEXT_RATIO = 3.0
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
        "source", "track", "wbr"}
NAMED_COLORS = {"white": (255, 255, 255), "black": (0, 0, 0)}


# ------------------------------------------------------------------ a tiny DOM

@dataclass
class Node:
    tag: str
    attrs: dict[str, str]
    parent: "Node | None" = None
    children: list = field(default_factory=list)  # Node or str
    ns: str = "html"   # `foreign-v1`: "html", "svg" or "math", as the HTML parser decides
    sheet: tuple | None = None   # `sheet-display-v1`: (value, important) stylesheets give `display`
    sheet_vis: tuple | None = None   # `visibility-v1`: the same for `visibility`
    sheet_flow: dict | None = None   # `display-v3`: {"float": ..., "position": ...}, the same for each

    def get(self, name: str, default: str | None = None) -> str | None:
        return self.attrs.get(name, default)

    def walk(self):
        yield self
        for c in self.children:
            if isinstance(c, Node):
                yield from c.walk()

    def ancestors(self):
        p = self.parent
        while p is not None:
            yield p
            p = p.parent


# `foreign-v1` (0.5.327): SVG and MathML inside a page, read the way the HTML standard's parser
# (and so Chromium 159, `tests/foreign_tab_stops_chromium.json`) builds them. An `<svg>` or `<math>`
# start tag opens "foreign content": what's written inside is an SVG or MathML element, not HTML,
# so HTML's empty elements aren't empty there (`<svg><input><rect/></input></svg>` nests the
# `<rect>`), except at an "integration point" (`<foreignObject>`, `<desc>` and `<title>` in SVG,
# `<annotation-xml encoding="text/html">` in MathML, and the text tags `<mi>`, `<mo>`, `<mn>`,
# `<ms>` and `<mtext>`), where HTML comes back. A few HTML tags (`<div>`, `<p>`, `<img>`,
# `<span>`, ...) can't live in foreign content at all: they close it and land after it.
_SVG_HTML_POINTS = frozenset({"foreignobject", "desc", "title"})
_MATH_TEXT_POINTS = frozenset({"mi", "mo", "mn", "ms", "mtext"})
_BREAKOUT = frozenset({
    "b", "big", "blockquote", "body", "br", "center", "code", "dd", "div", "dl", "dt", "em",
    "embed", "h1", "h2", "h3", "h4", "h5", "h6", "head", "hr", "i", "img", "li", "listing",
    "menu", "meta", "nobr", "ol", "p", "pre", "ruby", "s", "small", "span", "strong", "strike",
    "sub", "sup", "table", "tt", "u", "ul", "var"})


def _html_point(n: "Node") -> bool:
    """`n` is an HTML integration point: HTML comes back inside it."""
    if n.ns == "svg":
        return n.tag in _SVG_HTML_POINTS
    return n.ns == "math" and n.tag == "annotation-xml" and \
        (n.get("encoding") or "").lower() in ("text/html", "application/xhtml+xml")


def _integration_point(n: "Node") -> bool:
    return _html_point(n) or (n.ns == "math" and n.tag in _MATH_TEXT_POINTS)


def _takes_html(parent: "Node", tag: str) -> bool:
    """A start tag `tag` right inside `parent` is read by HTML's rules."""
    if parent.ns == "html" or _html_point(parent):
        return True
    return parent.ns == "math" and parent.tag in _MATH_TEXT_POINTS and tag not in ("mglyph", "malignmark")


def _child_ns(parent: "Node", tag: str) -> str:
    if parent.ns == "math" and parent.tag == "annotation-xml" and tag == "svg":
        return "svg"
    if _takes_html(parent, tag):
        return "svg" if tag == "svg" else "math" if tag == "math" else "html"
    return parent.ns


def _breaks_out(tag: str, attrs: dict[str, str]) -> bool:
    return tag in _BREAKOUT or (tag == "font" and any(k in attrs for k in ("color", "face", "size")))


# `display-v2` (0.5.330): the HTML standard's "has an element in scope": the walk up from the
# current element stops at these (HTML's `<table>`, cells, `<caption>`, `<template>`, `<object>`,
# `<marquee>`, `<applet>`, `<html>`, and the integration points of SVG and MathML).
_SCOPE_STOPS = frozenset({"applet", "caption", "html", "table", "td", "th", "marquee", "object", "template"})


def _open_in_scope(cur: "Node", tag: str) -> "Node | None":
    """The open HTML element `tag` nearest `cur`, when it is in scope; else None."""
    n = cur
    while n is not None and n.tag != "#document":
        if n.ns == "html" and n.tag == tag:
            return n
        if (n.ns == "html" and n.tag in _SCOPE_STOPS) or (n.ns == "svg" and n.tag in _SVG_HTML_POINTS) \
                or (n.ns == "math" and (n.tag in _MATH_TEXT_POINTS or n.tag == "annotation-xml")):
            return None
        n = n.parent
    return None


# `display-v2`: the standard's "special" elements; an `<li>` start tag closes an open `<li>` found
# walking up before any of them (but `<address>`, `<div>` and `<p>`, which it walks through).
_SPECIAL = frozenset("""address applet area article aside base basefont bgsound blockquote body br button
    caption center col colgroup dd details dir div dl dt embed fieldset figcaption figure footer form
    frame frameset h1 h2 h3 h4 h5 h6 head header hgroup hr html iframe img input keygen li link listing
    main marquee menu meta nav noembed noframes noscript object ol p param plaintext pre script search
    section select source style summary table tbody td template textarea tfoot th thead title tr track
    ul wbr xmp""".split())


def _open_li(cur: "Node") -> "Node | None":
    """The open `<li>` a new `<li>` start tag closes, or None."""
    n = cur
    while n is not None and n.tag != "#document":
        if n.ns == "html" and n.tag == "li":
            return n
        special = (n.tag in _SPECIAL) if n.ns == "html" else (
            n.tag in _SVG_HTML_POINTS if n.ns == "svg" else n.tag in _MATH_TEXT_POINTS or n.tag == "annotation-xml")
        if special and not (n.ns == "html" and n.tag in ("address", "div", "p")):
            return None
        n = n.parent
    return None


# `display-v3` (0.5.333): start tags HTML's parser drops in body text (the "in body" insertion mode,
# and inside a `<select>` or a MathML text tag): table parts with no `<table>` open, `<frame>`, and a
# `<head>` once the body has begun. Recorded in Chromium 159 (`tests/display_flow_chromium.json`):
# `<div><td tabindex="0">x</td></div>` is a `<div>` holding the text `x`, no cell and no Tab stop.
# Inside an open `<table>` (or a `<template>`) they're kept as before: the table modes that move,
# close or add cells and rows aren't modelled.
_TABLE_PARTS = frozenset({"caption", "col", "colgroup", "tbody", "td", "tfoot", "th", "thead", "tr"})


def _dropped_in_body(cur: "Node", tag: str, seen_head: bool) -> bool:
    """`display-v3`: an HTML start tag `tag` opened right inside `cur` is one the parser ignores."""
    if tag == "frame":
        return True
    if tag != "head" and tag not in _TABLE_PARTS:
        return False
    open_ = [cur, *cur.ancestors()]
    if tag == "head":
        return seen_head or any(a.ns == "html" and a.tag == "body" for a in open_)
    return tag in _TABLE_PARTS and not any(a.ns == "html" and a.tag in ("table", "template") for a in open_)


class _TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#document", {})
        self.cur = self.root
        self.styles: list[str] = []
        self.stylesheets: list[str] = []
        self.sheet_sources: list[tuple[str, str, "Node"]] = []   # sheet-display-v1: in page order
        self.scripts: list[str] = []         # `src` of each <script src=...>
        self.inline_scripts: list[str] = []  # text of each inline <script>
        self._in_style = False
        self._in_script = False
        self._seen_head = False

    def handle_starttag(self, tag, attrs):
        a = html_attrs.first_copy(attrs)  # `attr-once-v1`: a browser keeps the first copy
        if self.cur.ns != "html" and not _takes_html(self.cur, tag) and _breaks_out(tag, a):
            while self.cur.ns != "html" and not _integration_point(self.cur):
                self.cur = self.cur.parent or self.root
        ns = _child_ns(self.cur, tag)
        if ns == "html" and _dropped_in_body(self.cur, tag, self._seen_head):
            return   # `display-v3`: the parser ignores this start tag (its end tag finds nothing)
        if tag == "head" and ns == "html":
            self._seen_head = True
        if tag in ("button", "li") and ns == "html":   # `display-v2`: a <button> closes an open one,
            open_one = _open_in_scope(self.cur, "button") if tag == "button" else _open_li(self.cur)
            if open_one is not None:                       # an <li> an open <li>
                self.cur = open_one.parent or self.root
        node = Node(tag, a, self.cur, ns=ns)
        self.cur.children.append(node)
        if tag == "link" and "stylesheet" in a.get("rel", "").lower().split() and a.get("href"):
            self.stylesheets.append(a["href"])
            self.sheet_sources.append(("link", a["href"], node))
        if tag == "style":
            self._in_style = True
            self.styles.append("")
            self.sheet_sources.append(("style", str(len(self.styles) - 1), node))
        if tag == "script":
            if a.get("src"):
                self.scripts.append(a["src"])
            else:
                self._in_script = True
                self.inline_scripts.append("")
        if tag not in VOID or node.ns != "html":   # `<svg><input>` holds what follows it
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        # `foreign-v1`: `/>` closes an SVG or MathML element; on an HTML one it means nothing
        # (`<rect/>` written in HTML stays open, as in a browser)
        if self.cur.ns != "html" and self.cur.tag == tag:
            self.cur = self.cur.parent or self.root

    def set_cdata_mode(self, *args, **kwargs):
        # `foreign-v1`: `<title>`, `<style>`, `<script>`, `<textarea>`, ... inside SVG or MathML
        # hold elements, not plain text (Python 3.13 reads `<title>` as text everywhere)
        if self.cur.ns == "html":
            super().set_cdata_mode(*args, **kwargs)

    def handle_endtag(self, tag):
        if tag == "style":
            self._in_style = False
        if tag == "script":
            self._in_script = False
        # `foreign-v1`: inside SVG or MathML an end tag closes the nearest element of that name
        # until the walk reaches HTML; from HTML it closes the nearest HTML element of that name,
        # but never past an integration point (`<svg><title><b></svg>` ignores the `</svg>`)
        node = self.cur
        if node.ns != "html":
            while node is not None and node.parent is not None and node.ns != "html":
                if node.tag == tag:
                    self.cur = node.parent
                    return
                node = node.parent
            node = self.cur
        while node is not None and node.parent is not None:
            if node.tag == tag and node.ns == "html":
                self.cur = node.parent
                return
            if node.ns != "html" and _integration_point(node):
                return
            node = node.parent

    def handle_data(self, data):
        if self._in_style:
            self.styles[-1] += data
        elif self._in_script:
            self.inline_scripts[-1] += data
            self.cur.children.append(data)
        else:
            self.cur.children.append(data)


# `charref-v1`: the HTML standard keeps a numeric character reference to a control character or
# a noncharacter (`&#11;`, `&#127;`, `&#xFFFF;`), though it calls it a parse error; Python's
# `html.unescape` drops it, so `role="tab&#11;button"` was one word here and two in a browser
# (`tests/fallback_roles_chromium.json` holds the role text Chromium's DOM keeps). Those references
# are written out as their character before parsing; every other reference is left to Python,
# which decodes it the way the standard does. (A `<script>` or `<style>` holding such a reference
# as text gets the character too, where a browser keeps the text.)
_CHARREF = re.compile(r"&#(?:[xX]([0-9a-fA-F]{1,8})|([0-9]{1,10}));?")
_PY_DROPS = frozenset([*range(0x1, 0x9), 0xB, *range(0xE, 0x20), 0x7F, *range(0xFDD0, 0xFDF0)]
                      + [plane + low for plane in range(0, 0x110000, 0x10000) for low in (0xFFFE, 0xFFFF)])


def _keep_charrefs(text: str) -> str:
    def one(m: re.Match) -> str:
        cp = int(m.group(1), 16) if m.group(1) else int(m.group(2))
        return chr(cp) if cp in _PY_DROPS else m.group(0)
    return _CHARREF.sub(one, text) if "&#" in text else text


def parse_html(text: str) -> _TreeBuilder:
    b = _TreeBuilder()
    b.feed(_keep_charrefs(text))
    b.close()
    return b


def _hidden(node: Node) -> bool:
    return any(n.get("aria-hidden", "").lower() == "true" for n in [node, *node.ancestors()])


def _text(node: Node, ids: dict[str, Node]) -> str:
    """Text a screen reader would read for this subtree (simplified accessible-name rules)."""
    if node.get("aria-hidden", "").lower() == "true":
        return ""
    for attr in ("aria-labelledby",):
        if node.get(attr):
            return " ".join(_text(ids[i], ids) for i in node.get(attr).split() if i in ids).strip()
    if node.get("aria-label", "").strip():
        return node.get("aria-label").strip()
    if node.tag == "img":
        return (node.get("alt") or "").strip()
    if node.tag == "svg":
        for c in node.children:
            if isinstance(c, Node) and c.tag == "title":
                return _plain(c)
        return ""
    if node.tag in ("script", "style", "template"):
        return ""
    parts = []
    for c in node.children:
        parts.append(c if isinstance(c, str) else _text(c, ids))
    got = " ".join(" ".join(parts).split())
    return got or (node.get("title") or "").strip()


def _plain(node: Node) -> str:
    return " ".join("".join(c if isinstance(c, str) else _plain(c) for c in node.children).split())


# `tab-stops-v1` (0.5.318): which elements the Tab key lands on, and in what order, read the way
# Chromium 159 does (`tests/tab_stops_chromium.json`, written by `tests/make_tab_stops_chromium.py`:
# 318 pages, 1,284 elements, 370 Tab stops). Until 0.5.318 `_focusable` knew only `<a href>`,
# `<button>`, `<select>`, `<textarea>`, `<input>` and a `tabindex` of plain digits, so the skip-link,
# `aria-hidden` and scroll-box checks missed `contenteditable` (the limit 0.5.317 wrote down),
# `<summary>`, `<iframe>`, media controls and `tabindex="0abc"`, and counted disabled buttons and
# things inside `hidden`, `inert`, `<template>` or a closed `<details>`. Radio groups (the limit
# 0.5.318 wrote down) are read since `radio-groups-v1` (0.5.319): see `tab_order`.
_DISABLES = ("button", "input", "select", "textarea")


html_int = aria_check.html_int   # HTML's rules for parsing integers (`tabindex`)


def _summary_of(details: Node) -> Node | None:
    """A `<details>`' own summary: its first `<summary>` child, wherever it stands among them."""
    return next((c for c in details.children if isinstance(c, Node) and c.tag == "summary" and _html(c)), None)


def _html(n: Node) -> bool:
    return getattr(n, "ns", "html") == "html"


# `foreign-v1` (0.5.327): what SVG and MathML draw, recorded in Chromium 159
# (`tests/foreign_tab_stops_chromium.json`). Until 0.5.327 the Tab order read every element as
# HTML: `hidden` and `inert` on an `<svg>` took out what it held (they're HTML's attributes and do
# nothing there), `<svg><button>` was a Tab stop (inside SVG it's an unknown SVG tag, never
# drawn), `<a xlink:href>` wasn't, and what sat in a `<defs>` or `<clipPath>` counted. In SVG only
# a container draws what it holds; a shape draws itself but nothing inside it; text parts are
# drawn only inside `<text>` (`<textPath>` only right inside it; no `<a>` right inside an `<a>`);
# `<switch>` draws its first element child; every other SVG tag
# (`<defs>`, `<symbol>`, `<title>`, `<clipPath>`, gradients, filters, animations, unknown tags)
# draws neither itself nor anything inside it. MathML draws every tag but `<mphantom>` (and what
# it holds), what an `<mspace>` holds and all but the first child of a `<semantics>`; HTML in
# MathML is drawn only inside a text tag. `contenteditable` does nothing on SVG or MathML.
_SVG_CONTAINERS = frozenset({"svg", "g", "a", "switch", "foreignobject"})
_SVG_SHAPES = frozenset({"circle", "ellipse", "image", "line", "path", "polygon", "polyline",
                         "rect", "use"})
_SVG_TEXT_PARTS = frozenset({"tspan", "textpath", "a"})


def _first_element(n: Node) -> Node | None:
    return next((c for c in n.children if isinstance(c, Node)), None)


def _in_svg_text(n: Node) -> bool:
    """`n` sits inside an SVG `<text>`, through text parts only."""
    p = n.parent
    while p is not None and p.ns == "svg" and p.tag in _SVG_TEXT_PARTS:
        p = p.parent
    return p is not None and p.ns == "svg" and p.tag == "text"


def _svg_draws(a: Node, below: Node | None) -> bool:
    """SVG element `a` is drawn (`below` None), or draws its child `below`."""
    text = _in_svg_text(a)
    if text:   # inside <text>: only text parts, and no <a> inside an <a>
        if a.tag not in _SVG_TEXT_PARTS:
            return False
        return below is None or (below.ns == "svg" and below.tag in _SVG_TEXT_PARTS
                                 and (below.tag != "textpath" or a.tag == "a")
                                 and not (a.tag == "a" and below.tag == "a"))
    if a.tag == "text":
        return below is None or (below.ns == "svg" and below.tag in _SVG_TEXT_PARTS)
    if a.tag in _SVG_SHAPES:
        return below is None
    if a.tag not in _SVG_CONTAINERS:
        return False
    if below is None:
        return True
    if below.ns == "html":
        return a.tag == "foreignobject"
    if a.tag == "switch":
        return below is _first_element(a)
    return not (a.tag == "a" and below.tag == "a")   # no <a> right inside an <a>


def _math_draws(a: Node, below: Node | None) -> bool:
    if a.tag == "mphantom":
        return False
    if below is None:
        return True
    if a.tag == "mspace":
        return False
    if a.tag == "semantics" and below is not _first_element(a):
        return False
    return below.ns != "html" or a.tag in _MATH_TEXT_POINTS


def foreign_not_drawn(n: Node) -> bool:
    """`foreign-v1`: True when SVG or MathML around `n` (or `n` itself) isn't drawn, so nothing
    in it takes focus, HTML inside a `<foreignObject>` included."""
    below = None
    for a in (n, *n.ancestors()):
        if a.ns == "svg" and not _svg_draws(a, below):
            return True
        if a.ns == "math" and not _math_draws(a, below):
            return True
        below = a
    return False


# `display-v1` (0.5.328): what `display` takes out of the Tab order, recorded in Chromium 159
# (`tests/display_tab_stops_chromium.json`). Until 0.5.328 the Tab order read no `display` at all:
# `style="display:none"` took nothing out, a closed `<dialog>` and a `<datalist>` (the browser's own
# stylesheet gives both `display: none`) held Tab stops, and any `hidden` took everything out, even
# `hidden style="display:block"` (shown) and `hidden="until-found"` on an inline box (shown). Now:
#   * an element whose `display` computes to `none` takes itself and everything inside out, and
#     nothing inside brings it back. HTML elements read it the way `aria_check.not_drawn` does
#     (`aria-v24`: the `style` attribute, last valid one wins, `!important` first; the `hidden`
#     attribute, a closed `<dialog>` and a `<datalist>` unless `style` gives another `display`);
#     SVG elements from `style`, else their own `display` attribute (HTML and MathML ignore that
#     attribute); MathML elements from `style`;
#   * `display: contents` takes the element itself out but not what it holds, except where CSS
#     makes it `none`: replaced HTML elements (`_REPLACED`), every MathML element, and every SVG
#     element but `<g>`, `<use>`, `<tspan>` and an `<svg>` inside SVG. A `<details>` with no
#     `<summary>` stays a stop (Chromium records its built-in summary as the `<details>`);
#   * `hidden="until-found"` on an HTML box that hides what it holds (`aria_check._hides_contents`)
#     takes out what's inside, not the element;
#   * an `<area>` follows its image (its own `display` and its `<map>`'s don't count).
# Not read: a `display` that changes an element's own kind of box beyond `none` and `contents`.
# Stylesheets are read since `sheet-display-v1` (0.5.329, `declared_display`), `visibility` since
# `visibility-v1` (0.5.331, `invisible`).
_REPLACED = frozenset({"br", "wbr", "meter", "progress", "canvas", "embed", "object", "audio",
                       "iframe", "img", "video", "frame", "frameset", "input", "textarea", "select"})
_SVG_CONTENTS = frozenset({"g", "use", "tspan"})
_CSS_SPACE = re.compile(r"[ \t\n\r\f]+")


def _svg_display_attr(n: Node) -> str | None:
    """`display-v1`: the `display` an SVG element's own `display` attribute gives it (a CSS value,
    any letter case, spaces around it ignored), or None when it has no valid one."""
    v = n.get("display")
    if v is None:
        return None
    v = aria_check._css_unescape(aria_check._CSS_COMMENT.sub(" ", v))   # `display-v2`: as CSS reads it
    v = " ".join(w for w in _CSS_SPACE.split(v.lower()) if w)
    return v if aria_check.display_value_ok(v) else None


def _sheet_none(n: Node) -> bool:
    """`display-v1`: `aria_check.not_drawn` for an HTML element, with "HTML" decided by this
    parser's namespace (`Node.ns`, `foreign-v1`) instead of `aria_check.in_svg`'s tag names: a
    `display: none` in `style`, or the `hidden` attribute (not `until-found`), a `<dialog>` without
    `open` or a `<datalist>` with no `display` in `style` that shows them again."""
    d = declared_display(n)
    if d == "none":
        return True
    by_attr = n.get("hidden") is not None and (n.get("hidden") or "").lower() != "until-found"
    by_sheet = (n.tag == "dialog" and n.get("open") is None) or n.tag == "datalist"
    if not (by_attr or by_sheet):
        return False
    return d is None or d == "revert-layer" or (d == "revert" and by_sheet)


def computed_display(n: Node) -> str:
    """`display-v1`: the `display` `n` computes to, as far as the Tab order needs it: `none`,
    `contents`, or the value it draws with."""
    if n.tag == "#document":
        return "block"
    if _html(n):
        if _sheet_none(n):
            return "none"
        d = _html_display(n)
        if n.tag == "col" and d != "table-column":
            return "none"   # `display-v2`: Chromium draws a <col> only as a column
        return "none" if d == "contents" and n.tag in _REPLACED else d
    d = declared_display(n)
    if d in (None, "revert-layer") and n.ns == "svg":   # `display-v2`: `revert-layer` goes back to
        d = _svg_display_attr(n) or d                    # the attribute, `revert` past it
    if d == "inherit":
        d = computed_display(n.parent) if n.parent is not None else "inline"
    elif d in (None, "initial", "unset", "revert", "revert-layer"):
        d = "inline"
    if d == "contents" and not (n.ns == "svg" and (n.tag in _SVG_CONTENTS or (
            n.tag == "svg" and not _outer_svg(n)))):
        return "none"
    return d


def _outer_svg(n: Node) -> bool:
    """`display-v2`: an `<svg>` drawn as a box of the page around it: not inside SVG, or right
    inside a `<foreignObject>` (`display: contents` on one works like `none`)."""
    p = n.parent
    return n.ns == "svg" and n.tag == "svg" and (p is None or p.ns != "svg" or p.tag == "foreignobject")


def _html_display(n: Node) -> str:
    """`display-v2`: `_box_display`, with `<col>` and `<colgroup>` a column and a column
    group by default, and `display: inherit` read from the parent's computed `display` (what a
    `<details>` holds, but its summary, inherits from the details' content slot, a block)."""
    d = declared_display(n)
    if n.tag in ("col", "colgroup") and (d is None or d in ("revert", "revert-layer")):
        return "table-column" if n.tag == "col" else "table-column-group"
    p = n.parent
    if d == "inherit" and p is not None and p.tag != "#document" and _html(p):
        if p.tag == "details" and _summary_of(p) is not n:
            return "block"
        return drawn_box(p)
    return _box_display(n)


# `display-v1`: a flex or grid container makes the boxes right inside it block-level ("blockifies"
# them; a `display: contents` box in between passes that on), so an inline `hidden="until-found"`
# box there hides what it holds after all. Chromium 159 does this for `flex` and `grid` (and their
# `inline-` and `-webkit-` forms), not for the old `-webkit-box`. Only the `display` values probed
# are turned; `ruby`, `math` and `-webkit-inline-box` stay as written.
_FLEX_GRID = frozenset({"flex", "inline-flex", "grid", "inline-grid", "-webkit-flex", "-webkit-inline-flex"})
_BLOCKIFY = {"inline": "block", "inline-block": "block", "inline-flex": "flex", "inline-grid": "grid",
             "inline-table": "table", "-webkit-inline-flex": "-webkit-flex", "table-row-group": "block",
             "table-header-group": "block", "table-footer-group": "block", "table-row": "block",
             "table-cell": "block", "table-column-group": "block", "table-column": "block",
             "table-caption": "block"}


def _flex_or_grid(d: str) -> bool:
    words = d.split()
    return bool(set(words) & {"flex", "grid"}) or (len(words) == 1 and words[0] in _FLEX_GRID)


def _math_box(p: Node) -> bool:
    """`display-v2`: a MathML element drawn as maths (no `display` of its own, or one with `math`)."""
    d = declared_display(p)
    return d in (None, "revert", "revert-layer") or "math" in (d or "").split()


# `display-v3` (0.5.333): a floated or absolutely positioned box is made block-level too (CSS 2's
# table 9.7), the limit 0.5.330 wrote down. Recorded in Chromium 159 (`tests/display_flow_chromium.json`):
# `float: left`, `right`, `inline-start` or `inline-end`, and `position: absolute` or `fixed`, on an
# HTML element or a `<math>`, read from `style` and the stylesheets with `display`'s cascade
# (`_declared`; the last valid value wins, `!important` first, escapes and comments read as CSS
# reads them). Neither property is inherited: `inherit` takes the parent's, `initial`, `unset`,
# `revert` and `revert-layer` (past the sheets) give `none` and `static`. So a floated
# `display: table-column` box draws what it holds, and a floated `hidden="until-found"` inline box
# hides what it holds. (The browser's own sheet positions only a `<dialog>`, already read, and an
# open popover, which needs a script.)
_FLOATS = frozenset({"left", "right", "inline-start", "inline-end"})
_FLOAT_VALUES = _FLOATS | {"none"}
_POSITION_VALUES = frozenset({"static", "relative", "absolute", "fixed", "sticky"})
_CSS_WIDE = frozenset({"initial", "inherit", "unset", "revert", "revert-layer"})


def _flow_value(n: Node, prop: str, values: frozenset, initial: str) -> str:
    """`display-v3`: the value a not-inherited keyword property (`float`, `position`) computes to."""
    for a in (n, *n.ancestors()):   # `inherit` walks up; a loop, so a deep page can't overflow
        if a.tag == "#document":
            return initial
        flow = getattr(a, "sheet_flow", None) or {}
        d = _declared(aria_check.css_decl(a.get("style") or "", prop, lambda v: v in values or v in _CSS_WIDE),
                      flow.get(prop))
        if d != "inherit":
            return d if d in values else initial
    return initial


def computed_float(n: Node) -> str:
    return _flow_value(n, "float", _FLOAT_VALUES, "none")


def computed_position(n: Node) -> str:
    return _flow_value(n, "position", _POSITION_VALUES, "static")


def out_of_flow(n: Node) -> bool:
    """`display-v3`: `n` (an HTML element or a `<math>`) is floated or absolutely positioned."""
    if not (_html(n) or (n.ns == "math" and n.tag == "math")):
        return False
    return computed_position(n) in ("absolute", "fixed") or computed_float(n) in _FLOATS


def _blockified(n: Node) -> bool:
    """`n`'s box is made block-level: the box it sits in (looking through `display: contents`) is
    a flex or grid box. `display-v2`: also a `<dialog>` (the browser's sheet positions it), and an
    HTML box in MathML drawn as maths; what a `<details>` holds (but its summary) sits in the
    details' content slot, a block, so it never is. `display-v3`: also a floated or absolutely
    positioned box (`out_of_flow`), wherever it sits."""
    if _html(n) and n.tag == "dialog":
        return True
    if out_of_flow(n):
        return True
    c, p = n, n.parent
    while p is not None and p.tag != "#document":
        if _html(p) and p.tag == "details" and _summary_of(p) is not c:
            return False
        if computed_display(p) != "contents":
            break
        c, p = p, p.parent
    if p is None or p.tag == "#document":
        return False
    if p.ns == "math" and (_html(n) or (n.ns == "math" and n.tag == "math")):
        return _math_box(p) or _flex_or_grid(declared_display(p) or "")
    return _flex_or_grid(computed_display(p))


def drawn_box(n: Node) -> str:
    """`display-v2`: the `display` an element draws with: `computed_display`, made block-level when
    `_blockified` (a flex or grid item, a `<dialog>`, HTML in maths)."""
    d = computed_display(n)
    if d in ("none", "contents") or not _blockified(n):
        return d
    words = d.split()
    return _BLOCKIFY.get(d, d) if len(words) == 1 else " ".join("block" if w == "inline" else w for w in words)


def _until_found(n: Node) -> bool:
    return _html(n) and n.get("hidden") is not None and (n.get("hidden") or "").lower() == "until-found"


def hides_contents(n: Node) -> bool:
    """`display-v1`: `aria_check._hides_contents`, with the box blockified inside a flex or grid
    container (`_blockified`)."""
    if not _until_found(n):
        return False
    return aria_check.display_hides_contents(n, drawn_box(n))


# `display-v2` (0.5.330): columns, recorded in Chromium 159 (`tests/display_more_tab_stops_chromium.json`).
# `display: table-column` draws nothing it holds and `table-column-group` only its columns
# (looking through `display: contents`), but a `<button>`, a `<fieldset>` and a fieldset's first
# `<legend>` draw what they hold whatever `display` says; a `<math>` that is a column (or column
# group) draws nothing it holds; MathML inside maths reads no columns; form controls, replaced
# elements, buttons and fieldsets are never a column group's columns.
_COLUMNS = frozenset({"table-column", "table-column-group"})
# a form control, a replaced element, a `<button>` or a `<fieldset>` that says `table-column` is
# drawn as a box of its own, never as a column, so a column group doesn't draw it
_NOT_COLUMNS = _REPLACED | {"button", "fieldset"}


def _keeps_inside(n: Node) -> bool:
    if n.tag in ("button", "fieldset"):
        return True
    p = n.parent
    return (n.tag == "legend" and p is not None and p.tag == "fieldset" and _html(p)
            and next((c for c in p.children if isinstance(c, Node) and c.tag == "legend"), None) is n)


def _columns_hide(a: Node, below: str | None) -> bool:
    """`display-v2`: `a` (an HTML element or a `<math>`) draws no box under it whose `display`
    is `below` (None: not an HTML box) because `a` is a column or column group."""
    if _html(a):
        if _keeps_inside(a):
            return False
        d = drawn_box(a)
        return d == "table-column" or (d == "table-column-group" and below != "table-column")
    return a.ns == "math" and a.tag == "math" and drawn_box(a) in _COLUMNS


def display_none(n: Node) -> bool:
    """`display-v1`: True when `n` or an element above it computes to `display: none`, or an HTML
    element above it has `hidden="until-found"` and a box that hides what it holds."""
    below = prev = None   # `display-v2`: the nearest box under `a` on the way down, the element right under it
    for a in (n, *n.ancestors()):
        if a.tag == "#document":
            return False
        if computed_display(a) == "none":
            return True
        if a is not n and hides_contents(a):
            return True
        if below is not None and (_html(a) or (a.ns == "math" and a.tag == "math")):
            box = drawn_box(below) if _html(below) and below.tag not in _NOT_COLUMNS else None
            if _html(a) and a.tag == "details" and _summary_of(a) is not prev:
                box = "block"   # what a <details> holds sits in its content slot, a block
            if _columns_hide(a, box):
                return True
        if computed_display(a) != "contents":
            below = a
        prev = a
    return False


def _tabindex(n: Node) -> int | None:
    """`n`'s `tabindex` read with HTML's integer rules; `display-v1`: None on a `<details>` with
    `display: contents`, whose `tabindex` Chromium ignores (no place of its own in the order, and
    `-1` doesn't take its inside out)."""
    if (n.tag == "details" and _html(n) and n.get("tabindex") is not None
            and computed_display(n) == "contents"):
        return None
    return html_int(n.get("tabindex"))


def _no_box(n: Node) -> bool:
    """`display-v1`: `n` has `display: contents` (no box of its own), so it takes no focus itself;
    a `<details>` with no `<summary>` keeps its built-in summary's stop."""
    if computed_display(n) != "contents":
        return False
    return not (n.tag == "details" and _html(n) and _summary_of(n) is None)


def _out_of_page(n: Node) -> bool:
    """`n` can't take focus because of where it is: `inert` on it or above it, inside a
    `<template>` or `<noscript>` (scripts on), or inside a closed `<details>` but not its summary;
    all three only as HTML elements (`foreign-v1`), in SVG or MathML that isn't drawn, or where a
    `display` takes it out (`display-v1`: `hidden`, a closed `<dialog>`, `style`, ...)."""
    below = None
    for a in (n, *n.ancestors()):
        if not _html(a):
            below = a
            continue
        if a.get("inert") is not None:
            return True
        if a.tag in ("template", "noscript") and a is not n:
            return True
        if (a.tag == "details" and below is not None and a.get("open") is None
                and below is not _summary_of(a)):
            return True
        below = a
    return foreign_not_drawn(n) or display_none(n)


# `sheet-display-v1` (0.5.329): `display` from stylesheets, the limit 0.5.328 wrote down ("a
# `.hidden { display: none }` class still leaves a link a Tab stop here"). Recorded in Chromium 159
# at two window widths (`tests/sheet_display_chromium.json`, and the real site's pages). Until
# 0.5.329 only the `style` attribute and SVG's `display` attribute were read, so on this site the
# Menu button (`.menu{display:none}` on a wide screen) and the menu links (`.links{display:none}`
# on a phone) both counted as Tab stops at every width. Now `apply_sheets` reads every `<style>`
# and local `<link rel="stylesheet">` in page order, at one window size, and puts on each element
# the `display` they give it (`Node.sheet`); `declared_display` then picks between that and
# `style` the way the cascade does:
#   * `!important` in `style`, then `!important` in a sheet, then `style`, then a sheet; between
#     sheet rules the higher specificity wins, then the later rule;
#   * every author rule beats what `hidden` does (Chromium maps `hidden` like a presentational
#     attribute: a sheet's `display: block` shows a `hidden` element) and the browser's own
#     stylesheet (a closed `<dialog>`, a `<datalist>`); `revert` and `revert-layer` from a sheet
#     work the way they already did in `style` (`display-v1`); SVG's `display` attribute loses to
#     any sheet rule;
#   * `@media` is read for `min-width`/`max-width` (px or em), `width`, `orientation`, media types
#     (`all`, `screen`; `print` never), `prefers-reduced-motion` (no-preference),
#     `prefers-color-scheme` (light) and `forced-colors` (none): the window Playwright opens, with
#     no settings changed. A `media` attribute on `<style>` or `<link>` is read the same way.
# Not read (a rule is skipped, so the element keeps what it had; `sheet_rules_skipped` counts them):
# selectors with `+`, `~`, `:not()`, `:is()`, `:has()`, `:nth-*()` or any pseudo-class but `:root`,
# `:first-child`, `:last-child` and `:link` (`:hover`, `:active`, `:visited` and the `:focus` ones
# never match here: the page at rest, nothing focused, which Tab itself changes), attribute
# selectors other than `[a]` and `[a=v]`, `@supports`, `@layer`, `@container`, `@import`, a
# media feature not listed above, and stylesheets that aren't local files.
_MEDIA_TYPES = {"all": True, "screen": True, "print": False}
_MEDIA_FIXED = {("prefers-reduced-motion", "no-preference"): True, ("prefers-reduced-motion", "reduce"): False,
                ("prefers-color-scheme", "light"): True, ("prefers-color-scheme", "dark"): False,
                ("forced-colors", "none"): True, ("forced-colors", "active"): False}
_MEDIA_FEATURE = re.compile(r"\(\s*([a-z-]+)\s*(?::\s*([^)]*?)\s*)?\)\Z")
_LENGTH = re.compile(r"(-?\d*\.?\d+)(px|em|rem)?\Z")


def _px(value: str) -> float | None:
    m = _LENGTH.match(value.strip().lower())
    if not m or (m.group(2) is None and float(m.group(1)) != 0):
        return None
    return float(m.group(1)) * (16.0 if m.group(2) in ("em", "rem") else 1.0)


def _feature(name: str, value: str | None, width: int, height: int) -> bool | None:
    if name in ("width", "min-width", "max-width") and value is not None:
        px = _px(value)
        if px is None:
            return None
        return {"width": width == px, "min-width": width >= px, "max-width": width <= px}[name]
    if name == "orientation" and value in ("portrait", "landscape"):
        return (height >= width) == (value == "portrait")
    if value is None:
        return None
    return _MEDIA_FIXED.get((name, value))


def _one_query(q: str, width: int, height: int) -> bool | None:
    q = _CSS_SPACE.sub(" ", q.strip().lower())
    words = q.split(" ", 1) if q else [""]
    negate = False
    if words[0] in ("not", "only"):
        negate, q = words[0] == "not", (words[1] if len(words) > 1 else "")
    parts = [p.strip() for p in re.split(r"\s+and\s+|(?<=\))\s*and\s*(?=\()", q)] if q else []
    if not parts:
        return None
    ok = True
    for i, part in enumerate(parts):
        if i == 0 and part in _MEDIA_TYPES:
            got = _MEDIA_TYPES[part]
        else:
            m = _MEDIA_FEATURE.match(part)
            got = _feature(m.group(1), m.group(2), width, height) if m else None
        if got is None:
            return None
        ok = ok and got
    return (not ok) if negate else ok


def media_applies(media: str, width: int, height: int) -> bool | None:
    """`sheet-display-v1`: whether `media` (a `Rule.media` string of nested `@media` heads, or a
    `media` attribute's text) holds at a `width` x `height` px window: True, False, or None when
    it uses something this checker doesn't read (`@supports`, `@layer`, an unknown feature)."""
    media = media.strip()
    if not media:
        return True
    heads = [h.strip() for h in media.split("@") if h.strip()] if media.startswith("@") else ["media " + media]
    result = True
    for head in heads:
        if not head.lower().startswith("media"):
            return None
        got = [_one_query(q, width, height) for q in head[5:].split(",")]
        if any(g is True for g in got):
            continue
        if any(g is None for g in got):
            return None
        result = False
    return result


_DISPLAY_PSEUDO = {"root", "first-child", "last-child", "link"}
_AT_REST_NEVER = {"hover", "active", "visited", "focus", "focus-visible", "focus-within"}


def _sel_tokens(sel: str) -> list[str]:
    """A selector split into compounds and `>`, leaving spaces inside `[...]` and quotes alone."""
    out, cur, quote, depth = [], "", "", 0
    for ch in sel.strip():
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch in "[(":
            depth += 1
        elif ch in "])":
            depth = max(depth - 1, 0)
        elif not depth and (ch in " \t\n\r\f" or ch == ">"):
            if cur:
                out.append(cur)
            if ch == ">":
                out.append(">")
            cur = ""
            continue
        cur += ch
    return out + ([cur] if cur else [])


def _display_selector(sel: str):
    """`sheet-display-v1`: [(combinator, need), ...] left to right and its specificity, "never"
    for a selector that can't match the page at rest, or None when it's beyond this checker."""
    tokens = _sel_tokens(sel)
    if not tokens or any(c in sel for c in "+~\\"):
        return None
    out, comb, spec, never = [], " ", [0, 0, 0], False
    for t in tokens:
        if t == ">":
            if comb == ">" or not out:
                return None
            comb = ">"
            continue
        m = _COMPOUND.match(t)
        if not m or not t:
            return None
        need = {"tag": (m.group("tag") or "*").lower(), "classes": [], "ids": [], "attrs": [], "pseudo": []}
        spec[2] += need["tag"] != "*"
        for part in _PART.findall(m.group("rest") or ""):
            if part.startswith("::"):
                return "never"   # a pseudo-element's `display` isn't the element's
            if part.startswith(":"):
                name = part[1:].lower()
                if name in _AT_REST_NEVER:
                    never = True
                elif name not in _DISPLAY_PSEUDO:
                    return None
                need["pseudo"].append(name)
                spec[1] += 1
            elif part.startswith("."):
                need["classes"].append(part[1:])
                spec[1] += 1
            elif part.startswith("#"):
                need["ids"].append(part[1:])
                spec[0] += 1
            else:
                inner = part[1:-1].strip()
                k, eq, v = inner.partition("=")
                k = k.strip().lower()
                v = v.strip()
                if not re.fullmatch(r"[a-z_][\w-]*", k) or (eq and not re.fullmatch(
                        r"""[\w-]+|"[^"]*"|'[^']*'""", v)):
                    return None   # `~=`, `^=`, `|=`, ... and the ` i` flag aren't read
                need["attrs"].append((k, v[1:-1] if v[:1] in "\"'" and v else (v if eq else None)))
                spec[1] += 1
        out.append((comb, need))
        comb = " "
    if comb == ">":
        return None
    return "never" if never else (out, tuple(spec))


def _element_siblings(n: Node) -> list[Node]:
    return [c for c in (n.parent.children if n.parent is not None else []) if isinstance(c, Node)]


def _matches_need(n: Node, need) -> bool:
    if n.tag == "#document" or (need["tag"] != "*" and n.tag != need["tag"]):
        return False
    if any(n.get("id") != i for i in need["ids"]):
        return False
    classes = (n.get("class") or "").split()
    if any(c not in classes for c in need["classes"]):
        return False
    if any(k not in n.attrs or (v is not None and n.attrs[k] != v) for k, v in need["attrs"]):
        return False
    for p in need["pseudo"]:
        if p == "root" and not (n.parent is not None and n.parent.tag == "#document"):
            return False
        sibs = _element_siblings(n) if p in ("first-child", "last-child") else [n]
        if (p == "first-child" and sibs[0] is not n) or (p == "last-child" and sibs[-1] is not n):
            return False
        if p == "link" and not (n.tag in ("a", "area") and n.get("href") is not None):
            return False
    return True


def _display_matches(n: Node, parsed) -> bool:
    *rest, (comb, last) = parsed
    if not _matches_need(n, last):
        return False

    def up(node, i, comb):   # does parsed[:i+1] match some ancestor chain above `node`?
        if i < 0:
            return True
        need = rest[i][1]
        p = node.parent
        while p is not None and p.tag != "#document":
            if _matches_need(p, need) and up(p, i - 1, rest[i][0]):
                return True
            if comb == ">":
                return False
            p = p.parent
        return False
    return up(n, len(rest) - 1, comb)


def page_sheet_rules(root: Path, page: str, doc: "_TreeBuilder",
                     origin: str = "https://site.invalid") -> tuple[list["Rule"], list[str]]:
    """`sheet-display-v1`: every rule of the page's `<style>`s and local stylesheets, in page order
    (the order the cascade uses), with a `media` attribute kept as an outer `@media`; and the
    `href`s that aren't local files."""
    rules: list[Rule] = []
    missing = []
    for kind, value, node in doc.sheet_sources:
        if any(a.tag in ("template", "noscript") for a in node.ancestors()):
            continue
        media = (node.get("media") or "").strip()
        head = f"@media {media}" if media else ""
        if kind == "style":
            rules.extend(parse_css(doc.styles[int(value)], head))
            continue
        url = urllib.parse.urljoin(origin + "/" + page, value)
        path = resolve_local(root, urllib.parse.urlsplit(url).path) if url.startswith(origin + "/") else None
        if path is None:
            missing.append(value)
            continue
        rules.extend(parse_css(path.read_text(encoding="utf-8", errors="replace"), head))
    return rules, missing


SHEET_WIDTHS = ((1280, 720), (390, 844))   # a laptop window and a phone (the site's 390 px check)


def _sheet_entries(rules: list["Rule"], decl, width: int, height: int):
    """`sheet-display-v1`: (entries, rules skipped) for one property: each entry is (parsed
    selector, cascade key, value, important) for a rule whose `@media` holds at this size."""
    entries, skipped = [], 0
    for order, r in enumerate(rules):
        value, important = decl(r.raw)
        if value is None:
            continue
        applies = media_applies(r.media, width, height)
        if applies is None:
            skipped += 1
            continue
        if not applies:
            continue
        for sel in r.selector.split(","):
            parsed = _display_selector(sel)
            if parsed is None:
                skipped += 1
            elif parsed != "never":
                entries.append((parsed[0], (important, parsed[1], order), value, important))
    return entries, skipped


def _winner(n: Node, entries) -> tuple[str, bool] | None:
    best = None
    for parsed, key, value, important in entries:
        if (best is None or key > best[0]) and _display_matches(n, parsed):
            best = (key, value, important)
    return (best[1], best[2]) if best else None


def apply_sheets(root: Node, rules: list["Rule"], width: int = 1280, height: int = 720) -> dict:
    """`sheet-display-v1`: put on every element below `root` the `display` the stylesheet `rules`
    give it at a `width` x `height` window (`Node.sheet`: (value, important), or None), replacing
    what an earlier call put there; `visibility-v1` (0.5.331): the same for `visibility`
    (`Node.sheet_vis`); `display-v3` (0.5.333): `float` and `position` (`Node.sheet_flow`, not
    counted in the answer). Returns {"read": `display` rules read, "skipped": `display` rules not read,
    "visibility_read": ..., "visibility_skipped": ...}."""
    entries, skipped = _sheet_entries(rules, aria_check.display_decl, width, height)
    vis, vis_skipped = _sheet_entries(rules, aria_check.visibility_decl, width, height)
    flow = {prop: _sheet_entries(rules, lambda raw, p=prop, v=values: aria_check.css_decl(
                raw, p, lambda x: x in v or x in _CSS_WIDE), width, height)[0]
            for prop, values in (("float", _FLOAT_VALUES), ("position", _POSITION_VALUES))}
    for n in root.walk():
        n.sheet = _winner(n, entries)
        n.sheet_vis = _winner(n, vis)
        n.sheet_flow = {prop: _winner(n, e) for prop, e in flow.items()}   # `display-v3`
    return {"read": len(entries), "skipped": skipped,
            "visibility_read": len(vis), "visibility_skipped": vis_skipped}


def _declared(style_decl: tuple[str | None, bool], sheet: tuple[str, bool] | None) -> str | None:
    """The cascade between the `style` attribute's declaration and the sheets' winner for one
    property: `!important` in `style`, then `!important` in a sheet, then `style`, then a sheet;
    `revert-layer` in `style` goes back to the sheets' value, not past it."""
    value, important = style_decl
    if sheet is None or (value not in (None, "revert-layer") and (important or not sheet[1])):
        return value
    return sheet[0]


def declared_display(n: Node) -> str | None:
    """`sheet-display-v1`: the `display` the page's author gives `n`: `!important` in `style`, then
    `!important` in a sheet, then `style`, then a sheet (`Node.sheet`, from `apply_sheets`); None
    when neither gives one (with no sheets applied, `aria_check.inline_display`)."""
    return _declared(aria_check.display_decl(n.get("style") or ""), getattr(n, "sheet", None))


def _box_display(n: Node) -> str:
    """`aria_check.box_display`, with `declared_display` in place of the `style` attribute alone."""
    d = declared_display(n)
    if d in ("initial", "unset"):
        return "inline"
    if d == "inherit":
        return _box_display(n.parent) if getattr(n.parent, "tag", "#document") != "#document" else "inline"
    if d is None or d in ("revert", "revert-layer"):
        return "block" if n.tag in aria_check._BLOCK_TAGS else aria_check._TAG_DISPLAY.get(n.tag, "inline")
    return d


# `visibility-v1` (0.5.331): `visibility`, the limit 0.5.328 to 0.5.330 wrote down ("`visibility`
# still isn't read"). Recorded in Chromium 159 (`tests/visibility_chromium.json`, written by
# `tests/make_visibility_chromium.py`). Until 0.5.331 `visibility: hidden` left a link a Tab stop.
# In Chromium:
#   * an element whose `visibility` computes to `hidden` or `collapse` takes no focus, but unlike
#     `display: none` it takes nothing else out: `visibility` is inherited, and `visible` on an
#     element inside brings that element back (a `<summary>` in a hidden `<details>` too);
#   * the value is read from `style` and the stylesheets with the cascade `display` uses
#     (`_declared`): the last valid declaration wins, `!important` first; `inherit`, `unset` and
#     `revert` take the parent's value (no browser rule sets `visibility`), `initial` is `visible`,
#     and `revert-layer` in `style` goes back to the sheets, then to the parent's value;
#   * SVG elements also read their own `visibility` attribute (any letter case, spaces around it
#     ignored; `style` and any sheet rule beat it). HTML and MathML elements ignore the attribute;
#     `visibility-v2` (0.5.332, a second record: `tests/visibility_tab_stops_chromium.json`): the
#     attribute is read as CSS (escapes and comments; `hidden !important` is invalid there), and
#     `revert-layer` in SVG goes back to it (`display-v2`'s reading of `display`), `revert` past it;
#   * an `<area>` follows its image's `visibility`, not its own (as with `display`);
#   * `display: contents` passes `visibility` on to what it holds like any element.
#   * `visibility-v2`: the arrow keys of a radio group skip a hidden radio (`keyboard_stop`).
# Not read: `element.focus()` still takes a `<video controls>` with `visibility: hidden` (Tab
# doesn't; only the Tab order is modelled). `aria_check`'s own reading of `visibility` (the
# accessibility tree) follows the same rules since 0.5.334 (`aria-v26`), without stylesheets.
_VIS_FROM_PARENT = frozenset({"inherit", "unset", "revert", "revert-layer"})


def _svg_visibility_attr(n: Node) -> str | None:
    """`visibility-v1`: the value an SVG element's own `visibility` attribute gives it (any letter
    case, spaces around it ignored), or None when it has no valid one. `visibility-v2`: read as
    CSS reads it (escapes, comments), like `_svg_display_attr`; `!important` makes it invalid."""
    v = n.get("visibility")
    if v is None:
        return None
    v = aria_check._css_unescape(aria_check._CSS_COMMENT.sub(" ", v))
    v = " ".join(w for w in _CSS_SPACE.split(v.lower()) if w)
    return v if v in aria_check.VISIBILITY_VALUES else None


def declared_visibility(n: Node) -> str | None:
    """`visibility-v1`: the `visibility` the page's author gives `n` (`style` and the sheets,
    `_declared`), else an SVG element's own `visibility` attribute; None when nothing does."""
    d = _declared(aria_check.visibility_decl(n.get("style") or ""), getattr(n, "sheet_vis", None))
    if d in (None, "revert-layer") and n.ns == "svg":   # `visibility-v2`: `revert-layer` goes back
        d = _svg_visibility_attr(n) or d                 # to the attribute, `revert` past it
    return d


def computed_visibility(n: Node) -> str:
    """`visibility-v1`: `visible`, `hidden` or `collapse`, inherited from the parent unless `n`
    gives its own."""
    for a in (n, *n.ancestors()):   # a loop, not recursion: a deep page can't overflow the stack
        if a.tag == "#document":
            return "visible"
        d = declared_visibility(a)
        if d is not None and d not in _VIS_FROM_PARENT:
            return "visible" if d == "initial" else d
    return "visible"


def invisible(n: Node) -> bool:
    """`visibility-v1`: True when `n`'s `visibility` computes to `hidden` or `collapse`, so it
    takes no focus (what it holds can still, with `visibility: visible`)."""
    return computed_visibility(n) != "visible"


def _disabled(n: Node) -> bool:
    """A `<button>`, `<input>`, `<select>` or `<textarea>` with `disabled` (any value), or inside a
    `<fieldset disabled>` but not inside that fieldset's first `<legend>` child."""
    if n.tag not in _DISABLES or not _html(n):
        return False
    if n.get("disabled") is not None:
        return True
    below = n
    for a in n.ancestors():
        if a.tag == "fieldset" and _html(a) and a.get("disabled") is not None:
            legend = next((c for c in a.children if isinstance(c, Node) and c.tag == "legend"), None)
            if below is not legend:
                return True
        below = a
    return False


def used_maps(root: Node) -> dict[str, Node]:
    """{name: the first `<img usemap="#name">` using it}: a `<map>` with that name (or id) has
    its links on the page, through that image."""
    out: dict[str, Node] = {}
    for d in root.walk():
        u = (d.get("usemap") or "") if d.tag == "img" else ""
        if u.startswith("#") and len(u) > 1:
            out.setdefault(u[1:], d)
    return out


def _hidden_input(n: Node) -> bool:
    kind = n.get("type") or ""
    return n.tag == "input" and _html(n) and kind.isascii() and kind.lower() == "hidden"


def _area_img(n: Node, maps: dict[str, Node]) -> Node | None:
    """The image an `<area>` is shown through: its `<map>` must be one an `<img usemap>` uses.
    Chromium reads `hidden` and `inert` from that image, not from the `<area>` or its `<map>`."""
    m = next((a for a in n.ancestors() if a.tag == "map"), None)
    if m is None:
        return None
    return maps.get(m.get("name") or "") or maps.get(m.get("id") or "")


def _default_stop(n: Node) -> bool:
    """`n` is a Tab stop with no `tabindex`. In SVG and MathML (`foreign-v1`) only an SVG `<a>`
    with `href` or `xlink:href` (any value) is one; `contenteditable` does nothing there."""
    t = n.tag
    if not _html(n):
        return n.ns == "svg" and t == "a" and (n.get("href") is not None or n.get("xlink:href") is not None)
    if t == "area":
        return n.get("href") is not None
    if t == "a" and n.get("href") is not None:
        return True   # an <a> with no href can still be an editing box (`foreign-v1`, see below)
    if t in ("button", "select", "textarea", "iframe", "input"):
        return True
    if t == "summary":
        return n.parent is not None and n.parent.tag == "details" and _html(n.parent) and _summary_of(n.parent) is n
    if t == "details":   # its built-in summary takes the stop; display-v1: hidden by an `until-found`
        # box that hides; display-v2: or inside a <details> that is a column or column group
        return _summary_of(n) is None and not hides_contents(n) and drawn_box(n) not in _COLUMNS
    if t in ("audio", "video"):
        return n.get("controls") is not None
    return _editing_host(n)


def _editable(n: Node) -> bool:
    """`aria_check._editable`, reading only HTML elements' `contenteditable` (`foreign-v1`: on an
    SVG or MathML element it turns nothing on or off; an HTML box around one still does)."""
    for v in (n, *n.ancestors()):
        own = aria_check._editable_own(v) if _html(v) else None
        if own is not None:
            return own
    return False


def _editing_host(n: Node) -> bool:
    """`aria_check._editing_host` for the Tab order: an HTML element whose own `contenteditable`
    turns editing on, with no HTML editing above it (`foreign-v1`)."""
    return _html(n) and aria_check._editable_own(n) is True and (n.parent is None or not _editable(n.parent))


def _root(n: Node) -> Node:
    while n.parent is not None:
        n = n.parent
    return n


def tab_stop(n: Node, maps: dict[str, Node] | None = None) -> bool:
    """`tab-stops-v1`: True when the Tab key lands on `n` in Chromium. `maps`: `used_maps` of the
    page (worked out from `n`'s page when not given). A radio in a named group passes when it
    may be the group's stop; `tab_order` picks the one Tab lands on, `keyboard_stop` adds the
    ones the arrow keys reach."""
    if n.tag == "area":
        img = _area_img(n, used_maps(_root(n)) if maps is None else maps)
        if img is None or _out_of_page(img) or invisible(img):   # visibility-v1: the image's too
            return False
    elif _out_of_page(n) or _no_box(n) or invisible(n):   # display-v1: an <area> reads only its image's display
        return False
    if _hidden_input(n) or _disabled(n) or (n.tag == "audio" and _html(n) and n.get("controls") is None):
        return False   # an <audio> without controls isn't drawn at all
    if any(a.tag == "details" and _html(a) and (_tabindex(a) or 0) < 0
           for a in n.ancestors()):
        return False   # a <details> with a negative tabindex takes its whole inside out
    ti = _tabindex(n)
    if ti is not None and ti < 0:
        return False
    # inside editable content (not the box that turns editing on): a positive tabindex and a
    # link's own stop are dropped; tabindex="0" and form controls stay. `inert` turns editing
    # off (it only matters for an <area>, the one element `inert` doesn't take out above)
    inside = (_editable(n) and not _editing_host(n)
              and not any(a.get("inert") is not None and _html(a) for a in (n, *n.ancestors())))
    if inside and (ti or 0) > 0:
        return False
    if ti is not None:
        return True
    return not (inside and n.tag in ("a", "area")) and _default_stop(n)


def _entries(children: list, maps: dict[str, Node]) -> list[tuple[int, list[Node]]]:
    """(sort key, stops) for one focus scope, in page order. A `<details>` is a scope of its own
    (Chromium builds it from a shadow tree): its stop, then its summary's, then its inside's,
    all kept together where the `<details>`' own tabindex puts them."""
    out: list[tuple[int, list[Node]]] = []
    for c in children:
        if not isinstance(c, Node):
            continue
        ti = _tabindex(c)
        if c.tag == "details" and _html(c):
            if (ti is not None and ti < 0) or _out_of_page(c):
                continue
            summary = _summary_of(c)
            group = ([c] if tab_stop(c, maps) else []) \
                + (_scope([summary], maps) if summary is not None else []) \
                + _scope([k for k in c.children if k is not summary], maps)
            if group:
                out.append((max(ti or 0, 0), group))
            continue
        if tab_stop(c, maps):
            out.append((max(ti or 0, 0), [c]))
        out.extend(_entries(c.children, maps))
    return out


def _scope(children: list, maps: dict[str, Node]) -> list[Node]:
    e = _entries(children, maps)
    first = sorted((x for x in e if x[0] > 0), key=lambda x: x[0])
    return [n for _k, g in first + [x for x in e if x[0] == 0] for n in g]


# `radio-groups-v1` (0.5.319): radio buttons, read the way Chromium 159 does
# (`tests/radio_groups_chromium.json`, written by `tests/make_radio_groups_chromium.py`). Until
# 0.5.319 every radio counted as a Tab stop (the limit 0.5.318 wrote down). In Chromium:
#   * radios with the same non-empty `name` (letter case and spaces count) and the same form
#     owner are one group; a radio with no name, or `name=""`, is a group of its own. The form
#     owner is the `<form>` its `form` attribute names (no such `<form>`: none, even inside
#     one), else the nearest `<form>` around it;
#   * the group's checked radio is the last one written with `checked` (any value);
#   * Tab lands on one radio per group: the checked one when Tab could land on it, else the
#     first Tab could land on in the direction it travels (Shift+Tab: the last). A disabled,
#     hidden or `tabindex="-1"` checked radio leaves the group as if nothing were checked;
#   * from there the arrow keys go round every radio of the group that isn't disabled or out
#     of the page (`hidden`, `inert`, `<template>`, a closed `<details>`), `tabindex="-1"` and
#     `aria-hidden` ones included. Radios with no name or `name=""` and the same form owner are
#     one ring for the arrow keys, though Tab stops on each of them.
# Not read: a radio whose `form` attribute names a `<form>` written after it (the browser
# groups it before that form exists), radios inside editable content, Firefox and Safari.

def _is_radio(n: Node) -> bool:
    kind = n.get("type") or ""
    return n.tag == "input" and _html(n) and kind.isascii() and kind.lower() == "radio"


def _in_document(n: Node) -> bool:
    """Not inside a `<template>` (its content isn't in the page) or a `<noscript>`."""
    return not any(a.tag in ("template", "noscript") and _html(a) for a in n.ancestors())


def form_owner(n: Node) -> Node | None:
    """The `<form>` a control belongs to: the one its `form` attribute names, else the nearest
    `<form>` around it."""
    want = n.get("form")
    if want is not None:
        if not want:
            return None
        hit = next((d for d in _root(n).walk() if d.get("id") == want and _in_document(d)), None)
        return hit if hit is not None and hit.tag == "form" else None
    return next((a for a in n.ancestors() if a.tag == "form"), None)


def radio_group(n: Node) -> tuple[int, str] | None:
    """`radio-groups-v1`: a key shared by the radios of one named group (form owner and
    `name`); None for anything else, a radio with no name included."""
    if not _is_radio(n) or not n.get("name"):
        return None
    owner = form_owner(n)
    return (0 if owner is None else id(owner), n.get("name"))


def radio_groups(root: Node) -> dict[tuple[int, str], list[Node]]:
    """{group key: its radios in page order}, leaving out radios not in the page's document."""
    out: dict[tuple[int, str], list[Node]] = {}
    for d in root.walk():
        k = radio_group(d)
        if k is not None and _in_document(d):
            out.setdefault(k, []).append(d)
    return out


def checked_radio(members: list[Node]) -> Node | None:
    """The radio of a group that is checked when the page loads: the last written with
    `checked` (writing one unchecks the one before)."""
    return next((m for m in reversed(members) if m.get("checked") is not None), None)


def _one_per_group(stops: list[Node], root: Node) -> list[Node]:
    groups = radio_groups(root)
    seen: dict[tuple[int, str], list[Node]] = {}
    for n in stops:
        k = radio_group(n)
        if k is not None:
            seen.setdefault(k, []).append(n)
    keep = set()
    for k, cands in seen.items():
        on = checked_radio(groups.get(k, []))
        keep.add(id(on) if any(c is on for c in cands) else id(cands[0]))
    return [n for n in stops if radio_group(n) is None or id(n) in keep]


def tab_order(root: Node, back: bool = False) -> list[Node]:
    """`tab-stops-v1`: the page's Tab stops in the order Chromium visits them: in each scope (the
    page, each `<details>`' summary, each `<details>`' inside), positive `tabindex` first, lowest
    number first and then in page order, then the rest in page order. `radio-groups-v1`: one
    radio per group. `back`: the order Shift+Tab visits them (editable content not read)."""
    stops = _scope(root.children, used_maps(root))
    return _one_per_group(stops[::-1] if back else stops, root)


def keyboard_stop(n: Node, maps: dict[str, Node] | None = None) -> bool:
    """`radio-groups-v1`: True when a keyboard user can land on `n`: a Tab stop, or a radio the
    arrow keys reach from its group's Tab stop (`tabindex="-1"` doesn't stop them)."""
    if tab_stop(n, maps):
        return True
    if not _is_radio(n) or _disabled(n) or _out_of_page(n) or not _in_document(n) or invisible(n):
        return False   # `visibility-v2`: the arrow keys skip a hidden radio
    k = _arrow_group(n)
    return any(tab_stop(m, maps) for m in _root(n).walk()
               if _is_radio(m) and _in_document(m) and _arrow_group(m) == k)


def _arrow_group(n: Node) -> tuple[int, str]:
    """The radios the arrow keys go round together: like `radio_group`, except that radios with
    no name or `name=""` and the same form owner are one ring (Tab still stops on each)."""
    owner = form_owner(n)
    return (0 if owner is None else id(owner), n.get("name") or "")


# ------------------------------------------------------------------ colours

def parse_color(value: str) -> tuple[int, int, int, float] | None:
    v = value.strip().lower()
    if v in NAMED_COLORS:
        return (*NAMED_COLORS[v], 1.0)
    m = re.fullmatch(r"#([0-9a-f]{3,8})", v)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            h = "".join(ch * 2 for ch in h)
        if len(h) not in (6, 8):
            return None
        alpha = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha
    m = re.fullmatch(r"rgba?\(\s*([^)]*)\)", v)
    if m:
        parts = [p for p in re.split(r"[\s,/]+", m.group(1).strip()) if p]
        if len(parts) not in (3, 4):
            return None
        try:
            rgb = []
            for p in parts[:3]:
                rgb.append(round(float(p[:-1]) * 2.55) if p.endswith("%") else round(float(p)))
            a = 1.0
            if len(parts) == 4:
                a = float(parts[3][:-1]) / 100 if parts[3].endswith("%") else float(parts[3])
        except ValueError:
            return None
        if not all(0 <= c <= 255 for c in rgb) or not 0 <= a <= 1:
            return None
        return rgb[0], rgb[1], rgb[2], a
    return None


def _lum(rgb) -> float:
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb[:3]
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast_ratio(a, b) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return round((la + 0.05) / (lb + 0.05), 2)


def _blend(fg, bg) -> tuple[int, int, int]:
    a = fg[3] if len(fg) > 3 else 1.0
    return tuple(round(fg[i] * a + bg[i] * (1 - a)) for i in range(3))


# ------------------------------------------------------------------ CSS

@dataclass
class Rule:
    selector: str
    decls: dict[str, str]
    media: str
    raw: str = ""   # `sheet-display-v1`: the text inside the braces, as written


def _strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


_GAP = "\x00"   # `sheet-display-v1`: where a comment was (CSS reads one as a space between words)


def parse_css(css: str, media: str = "") -> list[Rule]:
    css = re.sub(r"/\*.*?\*/", _GAP, css, flags=re.S)
    rules: list[Rule] = []
    i, n = 0, len(css)
    while i < n:
        j = css.find("{", i)
        if j < 0:
            break
        head = css[i:j].replace(_GAP, "").strip()
        depth, k = 1, j + 1
        while k < n and depth:
            if css[k] == "{":
                depth += 1
            elif css[k] == "}":
                depth -= 1
            k += 1
        body = css[j + 1:k - 1]
        if head.startswith("@"):
            if head.lower().startswith(("@media", "@supports", "@layer")):
                rules.extend(parse_css(body, (media + " " + head).strip()))
        else:
            decls = {}
            for d in body.replace(_GAP, "").split(";"):
                if ":" in d:
                    prop, val = d.split(":", 1)
                    decls[prop.strip().lower()] = re.sub(r"\s*!important\s*$", "", val.strip())
            rules.append(Rule(" ".join(head.split()), decls, media, body.replace(_GAP, " ")))
        i = k
    return rules


def _custom_props(rules: list[Rule]) -> dict[str, str]:
    props: dict[str, str] = {}
    for r in rules:
        if r.media:
            continue
        if any(s.strip() in (":root", "html") for s in r.selector.split(",")):
            for k, v in r.decls.items():
                if k.startswith("--"):
                    props[k] = v
    return props


def _resolve(value: str, props: dict[str, str], depth: int = 0) -> str:
    if depth > 10:
        return value
    def sub(m):
        name, fallback = m.group(1), m.group(2)
        if name in props:
            return _resolve(props[name], props, depth + 1)
        return _resolve(fallback.strip(), props, depth + 1) if fallback is not None else "unset"
    return re.sub(r"var\(\s*(--[\w-]+)\s*(?:,\s*((?:[^()]|\([^()]*\))*))?\)", sub, value)


COLOR_TOKEN = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)")


def _background_colors(value: str):
    """('none',) | ('colors', [rgba...]) | ('unknown', reason)."""
    v = value.strip().lower()
    if v in ("", "none", "transparent", "inherit", "initial", "unset", "0"):
        return ("none", [])
    if "url(" in v:
        return ("unknown", "an image background")
    tokens = COLOR_TOKEN.findall(value)
    words = [w for w in re.split(r"[\s,()]+", v) if w in NAMED_COLORS]
    colors = []
    for t in tokens + words:
        c = parse_color(t)
        if c is None:
            return ("unknown", f"colour {t!r}")
        colors.append(c)
    if not colors:
        if "gradient" in v or "transparent" in v:
            return ("none", [])
        return ("unknown", f"background {value.strip()!r}")
    return ("colors", colors)


def _is_decoration(rule: Rule) -> bool:
    sel = rule.selector
    parts = [s.strip() for s in sel.split(",")]
    return all("::before" in p or "::after" in p or "::marker" in p or "::selection" in p
               or "::placeholder" in p for p in parts) or "content" in rule.decls


# ------------------------------------------------------------------ selectors (a small subset)

_COMPOUND = re.compile(r"""^(?P<tag>[a-zA-Z][\w-]*|\*)?(?P<rest>(?:[.#][\w-]+|\[[^\]]*\]|::?[\w-]+(?:\([^)]*\))?)*)$""")
_PART = re.compile(r"""[.#][\w-]+|\[[^\]]*\]|::?[\w-]+(?:\([^)]*\))?""")
_STATE_PSEUDO = {"hover", "focus", "focus-visible", "focus-within", "active", "visited", "link",
                 "first-child", "last-child", "checked", "disabled"}


def _parse_selector(sel: str):
    """List of (combinator, compound) from left to right, or None if unsupported."""
    sel = re.sub(r"\s*>\s*", " > ", sel.strip())
    tokens = sel.split()
    out, comb = [], " "
    for t in tokens:
        if t == ">":
            comb = ">"
            continue
        if t in ("+", "~") or "+" in t or "~" in t:
            return None
        m = _COMPOUND.match(t)
        if not m:
            return None
        parts = _PART.findall(m.group("rest") or "")
        spec = [0, 0, 0]
        need = {"tag": (m.group("tag") or "*").lower(), "classes": [], "id": None, "attrs": [], "pseudo_el": False}
        if need["tag"] != "*":
            spec[2] += 1
        for part in parts:
            if part.startswith("::"):
                need["pseudo_el"] = True
                spec[2] += 1
            elif part.startswith(":"):
                name = part[1:].split("(")[0].lower()
                if name not in _STATE_PSEUDO and name != "root":
                    return None
                if name == "root":
                    need["tag"] = "html"
                spec[1] += 1
            elif part.startswith("."):
                need["classes"].append(part[1:])
                spec[1] += 1
            elif part.startswith("#"):
                need["id"] = part[1:]
                spec[0] += 1
            else:
                inner = part[1:-1]
                if "=" in inner:
                    k, v = inner.split("=", 1)
                    need["attrs"].append((k.strip("~|^$* ").lower(), v.strip().strip("'\"")))
                else:
                    need["attrs"].append((inner.strip().lower(), None))
                spec[1] += 1
        out.append((comb, need, tuple(spec)))
        comb = " "
    return out or None


def _matches_compound(n: "Node", need) -> bool:
    if need["tag"] != "*" and n.tag != need["tag"]:
        return False
    if need["id"] and n.get("id") != need["id"]:
        return False
    classes = (n.get("class") or "").split()
    if any(c not in classes for c in need["classes"]):
        return False
    for k, v in need["attrs"]:
        if k not in n.attrs or (v is not None and n.attrs[k] != v):
            return False
    return True


def _matches(n: "Node", parsed) -> bool:
    *rest, (_, last, _) = parsed
    if not _matches_compound(n, last):
        return False
    node = n
    comb = parsed[-1][0]
    for c, need, _ in reversed(rest):
        if comb == ">":
            node = node.parent
            if node is None or not _matches_compound(node, need):
                return False
        else:
            node = node.parent
            while node is not None and not _matches_compound(node, need):
                node = node.parent
            if node is None:
                return False
        comb = c
    return True


def _specificity(parsed) -> tuple[int, int, int]:
    return tuple(sum(p[2][i] for p in parsed) for i in range(3))


class _Cascade:
    """Which (non-@media, non-pseudo-element) rule gives an element its colour or background."""

    def __init__(self, rules: list["Rule"], props: dict[str, str]):
        self.entries = []
        for order, r in enumerate(rules):
            if r.media:
                continue
            for sel in r.selector.split(","):
                parsed = _parse_selector(sel)
                if parsed and not any(p[1]["pseudo_el"] for p in parsed):
                    self.entries.append((parsed, _specificity(parsed), order, r))
        self.props = props

    def _winner(self, n: "Node", props: tuple[str, ...]):
        inline = _inline(n)
        if any(p in inline for p in props):
            return Rule(f'<{n.tag} style="...">', inline, "")
        best = None
        for parsed, spec, order, r in self.entries:
            if any(p in r.decls for p in props) and _matches(n, parsed):
                key = (spec, order)
                if best is None or key > best[0]:
                    best = (key, r)
        return best[1] if best else None

    def background(self, n: "Node"):
        """('colors', [...]) from the nearest element (itself or an ancestor) with a background."""
        node = n
        while node is not None and node.tag != "#document":
            r = self._winner(node, ("background", "background-color"))
            if r is not None:
                raw = r.decls.get("background-color", r.decls.get("background"))
                kind, cols = _background_colors(_resolve(raw, self.props))
                if kind != "none":
                    return kind, cols
            node = node.parent
        return "none", []

    def color(self, n: "Node"):
        node = n
        while node is not None and node.tag != "#document":
            r = self._winner(node, ("color",))
            if r is not None:
                raw = _resolve(r.decls["color"], self.props).strip()
                if raw.lower() not in ("inherit", "unset", "initial"):
                    return parse_color(raw)
            node = node.parent
        return None


def _inline(n: "Node") -> dict[str, str]:
    decls = {}
    for d in (n.get("style") or "").split(";"):
        if ":" in d:
            k, v = d.split(":", 1)
            decls[k.strip().lower()] = re.sub(r"\s*!important\s*$", "", v.strip())
    return decls


def _own_text(n: "Node") -> bool:
    return any(isinstance(c, str) and c.strip() for c in n.children) or any(
        isinstance(c, Node) and c.tag == "img" and (c.get("alt") or "").strip() for c in n.children)


def _matched_elements(doc, rule: "Rule") -> list["Node"] | None:
    """Elements on the page the rule applies to; None when the selector is beyond this checker."""
    if doc is None:
        return None
    found = []
    for sel in rule.selector.split(","):
        parsed = _parse_selector(sel)
        if parsed is None:
            return None
        found.extend(n for n in doc.root.walk() if n.tag != "#document" and _matches(n, parsed))
    return found


@dataclass
class Finding:
    status: str
    name: str
    detail: str


# ------------------------------------------------------------------ focus rings in forced colours

FORCED_RULE = "focus-forced-v1"
_FOCUS_PSEUDO = re.compile(r":focus(?:-visible)?(?![\w-])")
_BORDER_KEYS = ("border", "border-width", "border-top", "border-right", "border-bottom", "border-left",
                "border-top-width", "border-right-width", "border-bottom-width", "border-left-width",
                "border-block", "border-inline", "border-block-width", "border-inline-width",
                "border-block-start", "border-block-end", "border-inline-start", "border-inline-end")
_BORDER_WORDS = {"thin": 1.0, "medium": 3.0, "thick": 5.0}
_REPLACE_KEYS = ("box-shadow", "border-color", "background", "background-color", "text-decoration",
                 "text-decoration-line") + _BORDER_KEYS + ("border-style",)


def _forced_media(media: str) -> bool:
    """True for a rule inside `@media (forced-colors: active)`."""
    return "forced-colors:active" in re.sub(r"\s+", "", media.lower())


def _sel_parts(selector: str) -> list[str]:
    return [" ".join(p.split()) for p in selector.split(",") if p.strip()]


def _border_px(decls: dict[str, str], props: dict[str, str]) -> float | None:
    """The widest border these declarations give, in px (None when they don't say)."""
    widths: list[float] = []
    for k, v in decls.items():
        if k not in _BORDER_KEYS:
            continue
        words = _resolve(v, props).lower().replace(",", " ").split()
        if any(w in ("none", "hidden") for w in words) and k in ("border", "border-top", "border-right",
                                                               "border-bottom", "border-left"):
            widths.append(0.0)
        for w in words:
            m = re.fullmatch(r"(\d*\.?\d+)px", w)
            if m:
                widths.append(float(m.group(1)))
            elif w == "0":
                widths.append(0.0)
            elif w in _BORDER_WORDS:
                widths.append(_BORDER_WORDS[w])
    return max(widths) if widths else None


def _underlines(decls: dict[str, str], props: dict[str, str]) -> bool:
    return any("underline" in _resolve(decls.get(k, ""), props).lower()
               for k in ("text-decoration", "text-decoration-line"))


def _base_values(rules: list[Rule], base: str, test) -> list:
    """What the element's own (unfocused) rules say, screen-size rules included (print-only and
    forced-colours rules left out); rules that don't say are skipped."""
    found = []
    for r in rules:
        media = re.sub(r"\s+", "", r.media.lower())
        if "print" in media or _forced_media(r.media) or base not in _sel_parts(r.selector):
            continue
        v = test(r.decls)
        if v is not None:
            found.append(v)
    return found


def _draws_in_forced(decls: dict[str, str], props: dict[str, str]) -> bool:
    outline = _resolve(decls.get("outline", ""), props).strip().lower()
    style = _resolve(decls.get("outline-style", ""), props).strip().lower()
    width = _resolve(decls.get("outline-width", ""), props).strip().lower()
    if outline and outline not in ("none", "0", "0px", "0 none") and "none" not in outline.split():
        return True
    if style and style != "none" and width not in ("0", "0px"):
        return True
    return bool(_border_px(decls, props)) or _underlines(decls, props)


def _shadow_contrast(r: Rule, props: dict[str, str], label: str, page_bg) -> list[Finding]:
    """A ring drawn only with box-shadow must reach 3:1 against the page (WCAG 1.4.11)."""
    others = [k for k in _REPLACE_KEYS if k != "box-shadow" and k in r.decls]
    if "box-shadow" not in r.decls or others:
        return []
    shadow = _resolve(r.decls["box-shadow"], props)
    cols = [parse_color(t) for t in COLOR_TOKEN.findall(shadow)] + \
           [parse_color(w) for w in shadow.lower().split() if w in NAMED_COLORS]
    out = []
    for c in [c for c in cols if c]:
        seen = _blend(c, page_bg)
        ratio = contrast_ratio(seen, page_bg)
        if ratio < NON_TEXT_RATIO:
            out.append(Finding("fail", "focus", f"{label}: the focus ring is drawn only with box-shadow "
                               f"{_hex(seen)}, {ratio}:1 against the page, needs {NON_TEXT_RATIO}:1 "
                               "(WCAG 1.4.11), so it's too faint to find"))
    return out


def _focus_forced(r: Rule, rules: list[Rule], props: dict[str, str], label: str, page_bg) -> list[Finding]:
    """`focus-forced-v1`: a `:focus` rule removed the outline and drew a replacement. Windows'
    contrast themes (forced colours) drop box-shadow and paint every border, background and
    text in a few system colours, so only some replacements survive there: a border thicker
    than the element's own, an underline on text that had none, `forced-color-adjust: none`,
    or an `@media (forced-colors: active)` rule for each selector that draws an outline,
    border or underline. Anything else leaves keyboard users there with no visible focus."""
    out = _shadow_contrast(r, props, label, page_bg)
    if _resolve(r.decls.get("forced-color-adjust", ""), props).strip().lower() == "none":
        return out
    forced = [fr for fr in rules if _forced_media(fr.media) and _draws_in_forced(fr.decls, props)]
    missing = []
    for part in _sel_parts(r.selector):
        if any(part in _sel_parts(fr.selector) for fr in forced):
            continue
        base = " ".join(_FOCUS_PSEUDO.sub("", part).split()) or "*"
        width = _border_px(r.decls, props)
        if width is not None:
            before = _base_values(rules, base, lambda d: _border_px(d, props))
            if before and width > max(before):
                continue  # thicker than the element's own border at every screen size
        if _underlines(r.decls, props):
            plain = _base_values(rules, base, lambda d: (
                "none" in _resolve(d.get("text-decoration", d.get("text-decoration-line", "")), props).lower()
                if ("text-decoration" in d or "text-decoration-line" in d) else None))
            if plain and all(plain):
                continue  # underlined only when focused
        missing.append(part)
    if missing:
        drawn = [k for k in ("box-shadow", "border-color", "background", "background-color", "border",
                             "border-width", "text-decoration") if k in r.decls]
        out.append(Finding(
            "fail", "focus",
            f"{label}: removes the focus outline and draws its replacement with {', '.join(drawn) or 'a style'}, "
            "which Windows' contrast themes (forced colours) take away or paint the same as before, so keyboard "
            f"users there see no focus at all on {', '.join(f'`{m}`' for m in missing)}; keep an outline "
            "(`outline:2px solid transparent` is invisible normally and shows in forced colours) or put one back "
            f"in an `@media (forced-colors: active)` rule for the same selector ({FORCED_RULE})"))
    return out


def check_css(rules: list[Rule], where: str, doc: "_TreeBuilder | None" = None) -> list[Finding]:
    out: list[Finding] = []
    props = _custom_props(rules)
    page_bg = (255, 255, 255, 1.0)
    body_color = (0, 0, 0, 1.0)
    for r in rules:
        if r.media:
            continue
        sels = [s.strip() for s in r.selector.split(",")]
        if any(s in ("body", "html") for s in sels):
            for prop in ("background-color", "background"):
                if prop in r.decls:
                    kind, cols = _background_colors(_resolve(r.decls[prop], props))
                    if kind == "colors":
                        page_bg = cols[0]
            if "body" in sels and "color" in r.decls:
                c = parse_color(_resolve(r.decls["color"], props))
                if c:
                    body_color = c
    page_bg = _blend(page_bg, (255, 255, 255)) + (1.0,)
    cascade = _Cascade(rules, props)

    inline_rules = []
    if doc is not None:
        for el in doc.root.walk():
            decls = _inline(el) if el.tag != "#document" else {}
            if any(k in decls for k in ("color", "background", "background-color")):
                inline_rules.append((Rule(f'<{el.tag} style="{el.get("style")}">', decls, ""), el))
    for r in rules + [ir for ir, _ in inline_rules]:
        inline_el = next((el for ir, el in inline_rules if ir is r), None)
        label = f"{where}: `{r.selector}`" + (f" ({r.media})" if r.media else "")
        if inline_el is not None:
            label = f"inline {r.selector}"
        elif _is_decoration(r):
            continue
        bg_raw = r.decls.get("background-color", r.decls.get("background"))
        if bg_raw is not None:
            kind, bgs = _background_colors(_resolve(bg_raw, props))
        else:
            kind, bgs = "none", []
        on_page = [inline_el] if inline_el is not None else _matched_elements(doc, r)
        if on_page and inline_el is None:
            keys = [k for k in ("color", "background", "background-color") if k in r.decls]
            kept = [el for el in on_page if not all(k in _inline(el) or (k.startswith("background") and (
                "background" in _inline(el) or "background-color" in _inline(el))) for k in keys)]
            if not kept:
                continue  # every element it styles here overrides it inline (checked below)
            on_page = kept
        pairs = []  # (text colour, [background colours])
        if "color" in r.decls:
            raw = _resolve(r.decls["color"], props)
            if raw.strip().lower() in ("inherit", "unset", "initial"):
                continue
            fg = parse_color(raw)
            if fg is None:
                out.append(Finding("note", "contrast", f"{label}: can't read colour {raw!r}, not checked"))
                continue
            if kind == "unknown":
                out.append(Finding("note", "contrast", f"{label}: {bgs}, text contrast not checked"))
                continue
            if kind == "colors":
                pairs.append((fg, bgs))
            elif on_page:
                for el in on_page:
                    k2, b2 = cascade.background(el)
                    if k2 == "unknown":
                        out.append(Finding("note", "contrast", f"{label}: sits on {b2}, not checked"))
                    else:
                        pairs.append((fg, b2 if k2 == "colors" else [page_bg]))
            else:
                pairs.append((fg, [page_bg]))
        elif kind == "colors":
            if on_page is not None and on_page:
                texts = [el for el in on_page if _own_text(el) or any(
                    _own_text(d) for d in el.walk() if cascade.color(d) == cascade.color(el))]
                if not texts:
                    continue  # empty decoration (a dot, a bar): no text to read
                for el in texts:
                    pairs.append((cascade.color(el) or body_color, bgs))
            else:
                pairs.append((body_color, bgs))
        elif kind == "unknown":
            out.append(Finding("note", "contrast", f"{label}: {bgs}, text contrast not checked"))
            continue
        else:
            continue
        worst = None
        for fg_c, back_list in pairs:
            for b in back_list:
                b = _blend(b, page_bg)
                ratio = contrast_ratio(_blend(fg_c, b), b)
                if worst is None or ratio < worst[0]:
                    worst = (ratio, b, fg_c)
        if worst and worst[0] < TEXT_RATIO:
            out.append(Finding("fail", "contrast",
                               f"{label}: text {_hex(_blend(worst[2], worst[1]))} on {_hex(worst[1])} is "
                               f"{worst[0]}:1, needs {TEXT_RATIO}:1"))

    # focus rings
    for r in rules:
        sel = r.selector
        label = f"{where}: `{sel}`"
        outline = _resolve(r.decls.get("outline", ""), props).strip().lower()
        style = _resolve(r.decls.get("outline-style", ""), props).strip().lower()
        removes = outline in ("none", "0", "0px", "0 none") or style == "none" \
            or _resolve(r.decls.get("outline-width", ""), props).strip() in ("0", "0px")
        if removes:
            if _forced_media(r.media):
                continue  # forced colours' own rule: what it draws there is checked by eye, not here
            replaced = any(k in r.decls for k in _REPLACE_KEYS)
            if ":focus" not in sel:
                out.append(Finding("fail", "focus", f"{label}: removes the focus outline outside a :focus "
                                   "rule, so keyboard users can't see where they are"))
            elif not replaced:
                out.append(Finding("fail", "focus", f"{label}: removes the focus outline and draws "
                                   "nothing in its place"))
            else:
                out.extend(_focus_forced(r, rules, props, label, page_bg))
            continue
        if ":focus" in sel and not _forced_media(r.media) and "transparent" in (
                outline.split() + [_resolve(r.decls.get("outline-color", ""), props).strip().lower()]):
            # invisible in normal colours (forced colours paint it): something else must show focus
            if not any(k in r.decls for k in _REPLACE_KEYS):
                out.append(Finding("fail", "focus", f"{label}: a transparent outline only shows in forced "
                                   "colours and nothing else is drawn, so with normal colours keyboard users "
                                   "can't see where they are"))
            out.extend(_shadow_contrast(r, props, label, page_bg))
            continue
        if ":focus" in sel and outline:
            cols = [parse_color(t) for t in COLOR_TOKEN.findall(outline)] + \
                   [parse_color(w) for w in outline.split() if w in NAMED_COLORS]
            cols = [c for c in cols if c]
            for c in cols:
                ratio = contrast_ratio(_blend(c, page_bg), page_bg)
                if ratio < NON_TEXT_RATIO:
                    out.append(Finding("fail", "focus", f"{label}: focus outline {_hex(_blend(c, page_bg))} "
                                       f"is {ratio}:1 against the page, needs {NON_TEXT_RATIO}:1"))

    # motion
    moving = []
    for r in rules:
        if "prefers-reduced-motion" in r.media:
            continue
        for k, v in r.decls.items():
            v = v.strip().lower()
            if (k in ("transition", "transition-property", "transition-duration") and v not in ("none", "0s", "0")) \
                    or (k in ("animation", "animation-name") and v not in ("none",)) \
                    or (k == "scroll-behavior" and v == "smooth"):
                moving.append(r.selector)
                break
    if moving and not any("prefers-reduced-motion" in r.media for r in rules):
        out.append(Finding("fail", "motion", f"{where}: {len(moving)} rule(s) move things "
                           f"({', '.join(moving[:3])}) but there's no prefers-reduced-motion rule"))
    return out


def _hex(rgb) -> str:
    return "#" + "".join(f"{c:02x}" for c in rgb[:3])


# ------------------------------------------------------------------ HTML checks

def check_html(doc: _TreeBuilder) -> list[Finding]:
    out: list[Finding] = []
    nodes = list(doc.root.walk())[1:]
    ids: dict[str, Node] = {}
    dupes = set()
    for n in nodes:
        i = n.get("id")
        if i:
            if i in ids:
                dupes.add(i)
            ids[i] = n
    for i in sorted(dupes):
        out.append(Finding("fail", "ids", f"id {i!r} is used more than once"))

    # `lang-v1`: every lang (and xml:lang) read as a BCP 47 tag; a bare `lang` counts as ""
    tags = [(n.tag, {k: ("" if v is None else v) for k, v in n.attrs.items()}) for n in nodes]
    for problem in lang_tag.check_page(tags):
        out.append(Finding("fail", "lang", problem))
    # `aria-v1`: every aria-* attribute and role read against the WAI-ARIA 1.2 tables
    for problem in aria_check.check_nodes(nodes):
        out.append(Finding("fail", "aria", problem))
    title = next((n for n in nodes if n.tag == "title"), None)
    if title is None or not _plain(title):
        out.append(Finding("fail", "title", "page has no title"))
    # `viewport-v1`: every viewport tag, read the way a phone browser reads it
    vps = [n.get("content") for n in nodes if n.tag == "meta" and viewport_meta.is_viewport_name(n.get("name"))]
    for problem in viewport_meta.check_page(vps):
        out.append(Finding("fail", "zoom", problem))

    for n in nodes:
        if n.tag == "img" and "alt" not in n.attrs:
            out.append(Finding("fail", "image-alt", f"<img src={n.get('src')!r}> has no alt "
                               "(use alt=\"\" if it's decoration)"))
        if n.tag == "svg" and not _hidden(n):
            if (n.get("role") or "").lower() != "img":
                out.append(Finding("fail", "svg", "inline <svg> is neither aria-hidden=\"true\" "
                                   "(decoration) nor role=\"img\" with a label"))
            elif not _text(n, ids):
                out.append(Finding("fail", "svg", "<svg role=\"img\"> has no name (aria-label or <title>)"))

    for n in nodes:
        if _hidden(n):
            continue
        if n.tag == "a" and n.get("href") is not None and not _text(n, ids):
            out.append(Finding("fail", "link-name", f"link to {n.get('href')!r} has no text a screen "
                               "reader can read"))
        is_button = n.tag == "button" or (n.get("role") or "").lower() == "button"
        if is_button and not _text(n, ids):
            out.append(Finding("fail", "button-name", f"button{_ident(n)} has no text a screen reader "
                               "can read"))
        if n.tag == "input" and (n.get("type") or "").lower() in ("submit", "reset", "button") \
                and (n.get("type") or "").lower() == "button" and not (n.get("value") or n.get("aria-label")):
            out.append(Finding("fail", "button-name", f"input button{_ident(n)} has no value or label"))
        if n.tag == "input" and (n.get("type") or "").lower() == "image" and not (n.get("alt") or "").strip():
            out.append(Finding("fail", "button-name", f"image button{_ident(n)} has no alt"))
        if _is_field(n) and not _field_named(n, nodes, ids):
            out.append(Finding("fail", "field-label", f"form field{_ident(n)} has no label "
                               "(a placeholder isn't one)"))

    # references
    for n in nodes:
        for attr in ("aria-controls", "aria-labelledby", "aria-describedby", "for"):
            if n.get(attr) is None or (attr == "for" and n.tag != "label"):
                continue
            for ref in n.get(attr).split():
                if ref not in ids:
                    out.append(Finding("fail", "reference", f"<{n.tag} {attr}={ref!r}> points at an id "
                                       "that doesn't exist"))

    # headings
    heads = [(int(n.tag[1]), _plain(n)) for n in nodes if re.fullmatch(r"h[1-6]", n.tag)]
    h1 = sum(1 for lvl, _ in heads if lvl == 1)
    if h1 != 1:
        out.append(Finding("fail", "headings", f"page has {h1} <h1> (needs exactly one)"))
    prev = 0
    for lvl, text in heads:
        if prev and lvl > prev + 1:
            out.append(Finding("fail", "headings", f"<h{lvl}> {text[:40]!r} skips a level after <h{prev}>"))
        prev = lvl

    mains = [n for n in nodes if n.tag == "main" or (n.get("role") or "").lower() == "main"]
    if len(mains) != 1:
        out.append(Finding("fail", "landmarks", f"page has {len(mains)} <main> (needs exactly one)"))

    if any(n.tag == "nav" for n in nodes):
        first = next((n for n in tab_order(doc.root) if not _hidden(n)), None)
        href = (first.get("href") or "") if first is not None and first.tag == "a" else ""
        if not href.startswith("#") or len(href) < 2:
            out.append(Finding("fail", "skip-link", "page has a menu but doesn't start with a skip link, so "
                               "keyboard users tab through the menu on every page"))
        elif urllib.parse.unquote(href[1:]) not in ids:
            out.append(Finding("fail", "skip-link", f"skip link points at {href!r}, which doesn't exist"))
        elif any(a.tag in ("header", "nav") for a in first.ancestors()):
            out.append(Finding("fail", "skip-link", f"the first link ({href!r}) is part of the header, not a "
                               "skip link; add one before the header that jumps to the main content"))
        else:
            target = ids[urllib.parse.unquote(href[1:])]
            if not any(t.tag == "main" or (t.get("role") or "").lower() == "main"
                       for t in [target, *target.ancestors()]):
                out.append(Finding("fail", "skip-link", f"skip link points at {href!r}, which isn't the "
                                   "main content"))

    maps = used_maps(doc.root)
    for n in nodes:
        ti = (n.get("tabindex") or "").strip()
        if (html_int(ti) or 0) > 0:
            out.append(Finding("fail", "tabindex", f"<{n.tag}{_ident(n)}> has tabindex={ti}, which "
                               "changes the keyboard order"))
        if n.get("aria-hidden", "").lower() == "true":
            if any(keyboard_stop(d, maps) for d in n.walk()):   # radio-groups-v1: arrows too
                out.append(Finding("fail", "aria-hidden", f"<{n.tag}{_ident(n)} aria-hidden=\"true\"> "
                                   "contains something keyboard users can still reach"))
    return out


# `name-role-v1` (0.5.282). axe-core 4.14.1 in Chromium at 390 px on 0.5.281 found, on the
# homepage only, two kinds of problem the checks above don't look for:
#   * label in name (WCAG 2.5.3): the Menu button's spoken name was "Toggle navigation", so a
#     voice-control user who says "click Menu", the word on screen, gets nothing; the logo
#     link reads "Boats N Hoes home" while the screen shows "B" and "BOATS N HOES" run
#     together;
#   * a list holding things that aren't list items: the updates carousel was a <ul> whose
#     <li> slides had role="group", which takes away their list-item role, so a screen reader
#     announces a list of six with no items in it.
# Checked here from the HTML alone, the same way axe-core decides them (the list part, since
# `list-v2` in 0.5.315, the way Chromium's tree decides it; see `list_problems`).
NAME_ROLE_RULE = "name-role-v1"
LIST_RULE = "list-v2"   # 0.5.315: the list part, roles read the way Chromium reads them
_LIST_PARENTS = ("ul", "ol", "menu")
_LIST_CHILD_OK = ("li", "script", "template")


def _visible_text(node: Node) -> str:
    """The words a sighted user sees inside `node`: its text, run together the way the
    browser shows inline text, skipping images, scripts and `hidden` elements. Text marked
    aria-hidden still counts: it's hidden from screen readers, not from eyes, and a
    voice-control user reads it off the screen (axe-core decides it the same way)."""
    out = []
    for c in node.children:
        if isinstance(c, str):
            out.append(c)
        elif c.get("hidden") is not None \
                or c.tag in ("img", "svg", "script", "style", "template", "noscript"):
            continue
        else:
            out.append(_visible_text(c))
    return "".join(out)


def _words(text: str) -> str:
    """Lower case, letters and digits only, single spaces: how speech software compares."""
    return " ".join(re.sub(r"[^\w]|_", " ", text.lower()).split())


def check_names_roles(doc: _TreeBuilder) -> list[Finding]:
    out: list[Finding] = []
    nodes = list(doc.root.walk())[1:]
    ids = {n.get("id"): n for n in nodes if n.get("id")}
    for n in nodes:
        if _hidden(n):
            continue
        role = (n.get("role") or "").lower()
        control = (n.tag == "a" and n.get("href") is not None) or n.tag == "button" \
            or role in ("button", "link")
        if not control or not ((n.get("aria-label") or "").strip() or n.get("aria-labelledby")):
            continue
        seen = _words(_visible_text(n))
        if len(seen.replace(" ", "")) < 2:  # an icon or one letter: nothing to say aloud
            continue
        name = _text(n, ids)
        if f" {seen} " not in f" {_words(name)} ":
            what = "link" if n.tag == "a" or role == "link" else "button"
            out.append(Finding("fail", "label-in-name", f"{what}{_ident(n)} shows "
                               f"{' '.join(_visible_text(n).split())[:40]!r} but its spoken name is "
                               f"{name[:40]!r}; voice-control users say what they see, so the name "
                               "must contain the visible words (or drop aria-label, so the visible words are the name)"))
    for kind, n, c in list_problems(nodes):
        if kind == "holds":
            out.append(Finding("fail", "list", f"<{n.tag}{_ident(n)}> holds a <{c.tag}>; a "
                               "list may hold only <li> items (wrap the content in <li>)"))
        elif kind == "lost":
            out.append(Finding("fail", "list", f"<li{_ident(c)} role={c.get('role')!r}> in "
                               f"<{n.tag}{_ident(n)}> is no longer a list item, so screen "
                               "readers announce a list with nothing in it (drop the role, or "
                               "use <div>s instead of a list)"))
        else:
            out.append(Finding("fail", "list", f"<li{_ident(n)}> isn't inside a <ul>, <ol> or "
                               "<menu>, so it isn't read as part of a list"))
    return out


def list_problems(nodes: list[Node]) -> list[tuple[str, Node, Node | None]]:
    """`list-v2` (0.5.315): the list rule of `name-role-v1`, with every role read the way
    Chromium's tree reads it (`aria_check.chromium_role`, `aria-v8` to `aria-v16`). Until 0.5.314
    the role attribute was lowercased and compared with `list` as one word, the way axe-core
    reads it, so `<div role=" list"><li>`, `<div role="directory"><li>` and `<ul><li role="foo">`
    failed (Chromium: a list item in a list) and a `<ul role="directory">` holding a `<div>`
    passed (Chromium: a list). Recorded in `tests/list_rule_chromium.json`. Each problem is
    ("holds", list, child), ("lost", list, li) or ("outside", li, None):

      * a `<ul>`, `<ol>` or `<menu>` Chromium reads as a list holds an element other than
        `<li>`, `<script>` or `<template>`;
      * an `<li>` right inside it isn't a list item to Chromium, unless `aria_check.li_dropped`
        says the list's own role attribute drops it (`aria-v16` names that one, once per list);
      * an `<li>` Chromium reads as a list item sits in neither a `<ul>`, `<ol>` or `<menu>`
        nor an element Chromium reads as a list.
    """
    ids, _owners = aria_check.index(nodes)
    taken, _found = aria_check.owns_graph(nodes, ids)
    roles: dict[int, str | None] = {}

    def role(n: Node) -> str | None:
        if id(n) not in roles:
            roles[id(n)] = aria_check.chromium_role(n, ids, taken)
        return roles[id(n)]

    out: list[tuple[str, Node, Node | None]] = []
    for n in nodes:
        if n.tag in _LIST_PARENTS and role(n) == "list":
            for c in n.children:
                if not isinstance(c, Node):
                    continue
                if c.tag not in _LIST_CHILD_OK:
                    out.append(("holds", n, c))
                elif c.tag == "li" and not aria_check.li_dropped(c) and role(c) != "listitem":
                    out.append(("lost", n, c))
        if n.tag == "li" and role(n) == "listitem":
            p = n.parent
            if p is None or not (p.tag in _LIST_PARENTS or role(p) == "list"):
                out.append(("outside", n, None))
    return out


def _ident(n: Node) -> str:
    if n.get("id"):
        return f" #{n.get('id')}"
    if n.get("name"):
        return f" name={n.get('name')!r}"
    return ""


def _is_field(n: Node) -> bool:
    if n.tag in ("select", "textarea"):
        return True
    return n.tag == "input" and (n.get("type") or "text").lower() not in (
        "hidden", "submit", "reset", "button", "image")


def _field_named(n: Node, nodes: list[Node], ids: dict[str, Node]) -> bool:
    if (n.get("aria-label") or "").strip() or (n.get("title") or "").strip():
        return True
    if n.get("aria-labelledby"):
        return bool(_text(n, ids))
    for a in n.ancestors():
        if a.tag == "label":
            return bool(_text(a, ids))
    fid = n.get("id")
    if fid:
        return any(x.tag == "label" and x.get("for") == fid and _text(x, ids) for x in nodes)
    return False


# ------------------------------------------------------------------ scripts

# `motion-js-v1`: smooth scrolling started by a script. `scrollIntoView`, `scrollTo` and
# `scrollBy` with `behavior: 'smooth'` animate whatever the stylesheet says, so the
# stylesheet's `@media (prefers-reduced-motion: reduce)` rule can't stop them. Before 0.5.228
# the GPU page's "Add to the form" button glided down the page for a visitor who had asked
# their system for less motion (shown in Chromium with reduced motion switched on).
_SMOOTH_JS = re.compile(r"""\bbehavior\s*:|\bscrollBehavior\s*=""")
_SMOOTH_WORD = re.compile(r"""(['"`])smooth\1""")
# `matchMedia('(prefers-reduced-motion: reduce)').matches ? 'smooth' : ...`: the question
# asked, and the answer used the wrong way round.
_BACKWARDS = re.compile(r"""prefers-reduced-motion\s*:\s*reduce[^?]*\?\s*(['"`])smooth\1""")


def _statement(text: str, at: int) -> str:
    """The statement around offset `at`, read as text: on the same line, from the `;` before
    it (or the line's start) to the `;` after it (or the line's end). The site's scripts keep
    one scroll call on one line; a call split over lines fails the check, on purpose, and
    asks for the simple form rather than a parser."""
    line_start = text.rfind("\n", 0, at) + 1
    line_end = text.find("\n", at)
    if line_end == -1:
        line_end = len(text)
    seg_start = max(line_start, text.rfind(";", line_start, at) + 1)
    seg_end = text.find(";", at, line_end)
    return text[seg_start:seg_end if seg_end != -1 else line_end]


def check_script(text: str, where: str) -> list[Finding]:
    """Smooth scrolling in `text` that doesn't check `prefers-reduced-motion` in the same
    statement (`motion-js-v1`)."""
    out = []
    for m in _SMOOTH_JS.finditer(text):
        line_text = text[text.rfind("\n", 0, m.start()) + 1:m.start()].lstrip()
        if line_text.startswith(("//", "/*", "*")):
            continue  # a comment line, like the one explaining this rule
        statement = _statement(text, m.start())
        if not _SMOOTH_WORD.search(statement[statement.find(m.group(0)):]):
            continue  # `behavior: 'auto'`, or a setting that isn't about scrolling
        line = text.count("\n", 0, m.start()) + 1
        if _BACKWARDS.search(statement):
            out.append(Finding("fail", "motion", f"{where} line {line}: scrolls smoothly "
                               "exactly when the visitor asked for reduced motion (the "
                               "`? 'smooth' : 'auto'` answers are the wrong way round)"))
        elif "prefers-reduced-motion" not in statement:
            out.append(Finding("fail", "motion", f"{where} line {line}: scrolls smoothly "
                               "(behavior: 'smooth') without checking prefers-reduced-motion; "
                               "use matchMedia('(prefers-reduced-motion: reduce)').matches ? "
                               "'auto' : 'smooth' in the same statement"))
    return out


# `menu-keys-v1` (0.5.229): a menu button a script opens must let Escape close it. Before
# 0.5.229 the phone menu on every subpage stayed open on Escape (shown in Chromium at 390 px
# on /mine, /contribute and /reports/). Read as text, like `motion-js-v1`: comments are
# dropped first, so a comment that only mentions Escape doesn't count.
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_ESCAPE_KEY = re.compile(r"""(['"`])Escape\1""")


def _code_only(text: str) -> str:
    text = _BLOCK_COMMENT.sub(" ", text)
    return "\n".join("" if line.lstrip().startswith("//") else line for line in text.split("\n"))


def check_menu_keys(doc: _TreeBuilder, scripts: list[tuple[str, str]]) -> list[Finding]:
    """Menu buttons (`aria-expanded`, with or without `aria-controls`) that a page script
    opens, on a page
    where no script handles the Escape key (`menu-keys-v1`)."""
    code = [(where, _code_only(text)) for where, text in scripts]
    if any(_ESCAPE_KEY.search(text) for _, text in code):
        return []
    out = []
    for n in list(doc.root.walk())[1:]:
        bid, target = n.get("id") or "", (n.get("aria-controls") or "").strip()
        if n.get("aria-expanded") is None or not (bid or target):
            continue
        names = [x for x in (bid, target) if x]
        users = [where for where, text in code
                 if any(re.search(r"""['"`#]""" + re.escape(x) + r"""['"`\]\s]""", text) for x in names)]
        if users:
            what = f"#{target}" if target else "a menu"
            out.append(Finding("fail", "menu-keys", f"<{n.tag}{_ident(n)}> opens {what} "
                               f"(from {users[0]}), but no script on the page lets Escape close "
                               "it; load /assets/nav.js, which closes it on Escape and when "
                               "focus leaves it"))
    return out


# `paste-fit-v1` (0.5.232): a text field with `maxlength` keeps only what fits when someone
# pastes and drops the rest without a word. Shown on 0.5.231 in Chromium: 14,147 characters
# pasted into the GPU page's report field kept 12,000, the project probe's JSON at the end was
# gone, nothing was said and the form would send the rest. Such a field needs some script on
# the page that listens for `paste` (comments don't count). `/assets/nav.js` does it.
_PASTE_LISTENER = re.compile(r"""addEventListener\(\s*(['"`])paste\1""")
_CUT_TYPES = ("text", "search", "url", "tel")


def check_paste_fit(doc: _TreeBuilder, scripts: list[tuple[str, str]]) -> list[Finding]:
    """Text fields with `maxlength` on a page where no script listens for `paste`
    (`paste-fit-v1`)."""
    if any(_PASTE_LISTENER.search(_code_only(text)) for _, text in scripts):
        return []
    out = []
    for n in list(doc.root.walk())[1:]:
        if n.get("maxlength") is None:
            continue
        if n.tag != "textarea" and not (
                n.tag == "input" and (n.get("type") or "text").strip().lower() in _CUT_TYPES):
            continue
        out.append(Finding("fail", "paste-fit", f"<{n.tag}{_ident(n)}> has maxlength="
                           f"{n.get('maxlength')!r}, so a longer paste is cut without a word; "
                           "load /assets/nav.js, which says how much was left out"))
    return out


# `scroll-keys-v1` (0.5.247): a box that scrolls must be reachable by keyboard. Found with
# axe-core in Chromium at 390 px on 0.5.246: the wide tables (`.tablewrap`) on /tokenomics,
# /litepaper and /meme-lab and the /litepaper diagram (`.prose pre`) scroll sideways on a
# phone, hold nothing focusable, and so a keyboard or switch user could never scroll them.
_SCROLL_PROPS = ("overflow", "overflow-x", "overflow-y")
_SCROLL_VALUE = re.compile(r"\b(auto|scroll)\b", re.I)


def _region_name(n: Node, ids: dict[str, Node]) -> str:
    """The name a screen reader reads for a scroll region: aria-labelledby, else aria-label."""
    if n.get("aria-labelledby"):
        return " ".join(_text(ids[i], ids) for i in n.get("aria-labelledby").split()
                        if i in ids).strip()
    return (n.get("aria-label") or "").strip()


def _scroll_ok(n: Node, ids: dict[str, Node]) -> bool:
    maps = used_maps(_root(n))
    if any(keyboard_stop(d, maps) for d in list(n.walk())[1:]):
        return True  # Tab (or an arrow key in a radio group) lands inside it, and the browser scrolls what it lands on into view
    return ((n.get("tabindex") or "").strip() == "0"
            and (n.get("role") or "").strip().lower() == "region"
            and bool(_region_name(n, ids)))


def check_scroll_keys(doc: _TreeBuilder, rules: list[Rule]) -> list[Finding]:
    """Boxes a style makes scroll (`overflow*: auto|scroll`) that a keyboard can't reach or a
    screen reader can't name (`scroll-keys-v1`)."""
    props = _custom_props(rules)
    ids = {n.get("id"): n for n in doc.root.walk() if n.get("id")}
    why: dict[int, tuple[Node, str]] = {}
    out: list[Finding] = []

    def scrolls(decls: dict[str, str]) -> str | None:
        for p in _SCROLL_PROPS:
            if p in decls:
                v = _resolve(decls[p], props)
                if _SCROLL_VALUE.search(v):
                    return f"{p}:{' '.join(v.split()).lower()}"
        return None

    for r in rules:
        media = r.media.lower()
        if "print" in media and "screen" not in media:
            continue
        setting = scrolls(r.decls)
        if setting is None:
            continue
        if "::" in r.selector or re.search(r":(before|after)\b", r.selector):
            continue
        found = _matched_elements(doc, r)
        if found is None:
            out.append(Finding("note", "scroll-keys", f"`{r.selector}` sets {setting}, but this "
                               "checker can't tell which elements it matches; check by hand that "
                               "a keyboard can reach and scroll them"))
            continue
        for n in found:
            why.setdefault(id(n), (n, f"{setting} from `{r.selector}`"))
    for n in list(doc.root.walk())[1:]:
        setting = scrolls(_inline(n))
        if setting is not None:
            why.setdefault(id(n), (n, f'{setting} from its style=""'))
    for n, reason in why.values():
        if n.tag in ("html", "body"):
            continue  # the page itself scrolls with the arrow keys
        if _hidden(n) or any(a.get("hidden") is not None for a in [n, *n.ancestors()]):
            continue
        if _scroll_ok(n, ids):
            continue
        label = n.tag + (f"#{n.get('id')}" if n.get("id") else
                         "".join(f".{c}" for c in (n.get("class") or "").split()[:1]))
        out.append(Finding("fail", "scroll-keys", f"<{label}> scrolls ({reason}) "
                           "but a keyboard can't reach it or a screen reader can't name it, so "
                           "keyboard users never see what's cut off; give it tabindex=\"0\", "
                           "role=\"region\" and aria-label (or aria-labelledby its caption)"))
    return out


# `long-words-v1` (0.5.248): text must reflow on a 320 CSS px screen (WCAG 1.4.10). Found in
# Chromium at 320 px on 0.5.247: the GitHub address on /stay-safe
# ("github.com/turnflockoff/Boatsnhoes.meme", 39 characters, no place a browser breaks a
# line) ran 284 px wide in a 230 px card, and because `body` has `overflow-x:hidden` its last
# letters were cut off with no way to scroll to them. With WCAG's text-spacing override the
# same happened to "received." on /meme-thanks. A browser only breaks a line at a space or
# after `-`, an en or em dash, `?`, a soft hyphen or a zero-width space (measured in
# Chromium; not after `/`, `.`, `_`, `=` or `&`), unless a style lets it break inside words.
LONG_RUN = 30  # about 230 px of 14-16 px text: the narrowest text column at 320 px
_BREAK_AFTER = set("-\u00ad\u2013\u2014?")
_SPACE = set(" \t\n\r\f\u200b")
_INLINE_TAGS = {"a", "abbr", "b", "bdi", "bdo", "cite", "code", "data", "dfn", "em", "i", "kbd",
                "label", "mark", "q", "s", "samp", "small", "span", "strong", "sub", "sup",
                "time", "u", "var"}
_SKIP_TAGS = {"script", "style", "template", "noscript", "textarea", "select", "option",
              "head", "title", "svg"}
_BLOCKY = re.compile(r"\b(block|flex|grid|table|list-item|inline-block|inline-flex|inline-grid)\b")


def _scroll_boxes(doc: _TreeBuilder, rules: list[Rule], props: dict[str, str]) -> set[int]:
    """ids of elements a screen style makes scroll (the same reading as `scroll-keys-v1`)."""
    boxes: set[int] = set()

    def scrolls(decls: dict[str, str]) -> bool:
        return any(p in decls and _SCROLL_VALUE.search(_resolve(decls[p], props))
                   for p in _SCROLL_PROPS)

    for r in rules:
        media = r.media.lower()
        if ("print" in media and "screen" not in media) or not scrolls(r.decls):
            continue
        if "::" in r.selector or re.search(r":(before|after)\b", r.selector):
            continue
        boxes.update(id(n) for n in (_matched_elements(doc, r) or []))
    boxes.update(id(n) for n in list(doc.root.walk())[1:] if scrolls(_inline(n)))
    return boxes


def check_long_words(doc: _TreeBuilder, rules: list[Rule]) -> list[Finding]:
    """Words or addresses too long to fit a 320 px screen that no style lets wrap
    (`long-words-v1`)."""
    props = _custom_props(rules)
    cascade = _Cascade(rules, props)
    boxes = _scroll_boxes(doc, rules, props)
    memo: dict[tuple[int, tuple[str, ...]], tuple[str, str]] = {}

    def inherited(n: Node, names: tuple[str, ...]) -> tuple[str, str]:
        """(value, where) of the nearest rule on n or an ancestor that sets one of `names`."""
        key = (id(n), names)
        if key not in memo:
            r = cascade._winner(n, names)
            if r is not None:
                raw = next(r.decls[p] for p in names if p in r.decls)
                value = " ".join(_resolve(raw, props).lower().split())
                if value in ("inherit", "unset"):
                    memo[key] = inherited(n.parent, names) if n.parent else ("", "")
                else:
                    memo[key] = (value, f"{names[0]}:{value} from `{r.selector}`")
            elif n.parent is not None and n.parent.tag != "#document":
                memo[key] = inherited(n.parent, names)
            else:
                memo[key] = ("", "")
        return memo[key]

    owned: dict[tuple[int, str], str] = {}

    def own(n: Node, prop: str) -> str:
        if (id(n), prop) not in owned:
            r = cascade._winner(n, (prop,))
            owned[(id(n), prop)] = " ".join(_resolve(r.decls[prop], props).lower().split()) \
                if r else ""
        return owned[(id(n), prop)]

    hid: dict[int, bool] = {}

    def unseen(n: Node) -> bool:
        if id(n) not in hid:
            if n.tag == "#document":
                hid[id(n)] = False
            elif n.get("hidden") is not None or own(n, "display") == "none":
                hid[id(n)] = True
            elif (own(n, "clip") or own(n, "clip-path")) and \
                    re.fullmatch(r"[01](px)?", own(n, "width")):  # the `.sr-only` 1px box
                hid[id(n)] = True
            else:
                hid[id(n)] = unseen(n.parent) if n.parent is not None else False
        return hid[id(n)]

    def wraps(n: Node) -> bool:
        ow = inherited(n, ("overflow-wrap", "word-wrap"))[0]
        wb = inherited(n, ("word-break",))[0]
        return ow in ("anywhere", "break-word") or wb in ("break-all", "break-word")

    def nowrap(n: Node) -> str:
        ws, where = inherited(n, ("white-space",))
        if ws.split()[:1] and ws.split()[0] in ("nowrap", "pre"):
            return where
        tw, where = inherited(n, ("text-wrap-mode", "text-wrap"))
        return where if tw.split()[:1] == ["nowrap"] else ""

    out: list[Finding] = []
    seen: set[str] = set()
    run: list[tuple[str, Node]] = []

    def flush():
        stretch: list[tuple[str, Node]] = []
        longest: list[tuple[str, Node]] = []
        for ch, n in run + [("", doc.root)]:
            ok = ch == "" or wraps(n) or any(id(a) in boxes for a in [n, *n.ancestors()])
            if ok:
                if len(stretch) > len(longest):
                    longest = stretch
                stretch = []
            else:
                stretch.append((ch, n))
        run.clear()
        if len(longest) < LONG_RUN:
            return
        word = "".join(c for c, _ in longest).strip()
        if word in seen:
            return
        seen.add(word)
        n = longest[0][1]
        label = n.tag + (f"#{n.get('id')}" if n.get("id") else
                         "".join(f".{c}" for c in (n.get("class") or "").split()[:1]))
        shown = word if len(word) <= 60 else word[:57] + "..."
        why = nowrap(n)
        extra = f" ({why}, so its spaces don't break the line either)" if why else ""
        out.append(Finding("fail", "long-words", f"<{label}> holds {shown!r}{extra}: "
                           f"{len(longest)} characters with nowhere a browser may break the "
                           "line, and no style lets it break inside words, so on a 320px-wide "
                           "screen (WCAG 1.4.10, reflow) it runs past the edge and is cut off; "
                           "give the page overflow-wrap:break-word, or put <wbr> where it may "
                           "break"))

    def visit(n: Node):
        for c in n.children:
            if isinstance(c, str):
                if unseen(n):
                    continue
                nw = bool(nowrap(n))
                for ch in c:
                    if ch in _SPACE and not nw:
                        flush()
                    elif ch in _BREAK_AFTER:
                        run.append((ch, n))
                        flush()
                    else:
                        run.append((ch, n))
                continue
            if c.tag in _SKIP_TAGS:
                continue
            # <br>, <wbr> and blocks end a run; so does a child of a flex or grid box (each
            # is a box of its own: the nav's links)
            boundary = (c.tag not in _INLINE_TAGS or bool(_BLOCKY.search(own(c, "display")))
                        or bool(re.search(r"\b(inline-)?(flex|grid)\b", own(n, "display"))))
            if boundary:
                flush()
            visit(c)
            if boundary:
                flush()

    body = next((n for n in doc.root.walk() if n.tag == "body"), doc.root)
    visit(body)
    flush()
    return out


def _check_scripts(root: Path, page: str, doc: _TreeBuilder,
                   origin: str = "https://site.invalid") -> list[Finding]:
    out: list[Finding] = []
    texts: list[tuple[str, str]] = []
    base = origin + "/" + page
    for src in doc.scripts:
        url = urllib.parse.urljoin(base, src)
        path = resolve_local(root, urllib.parse.urlsplit(url).path) \
            if url.startswith(origin + "/") else None
        if path is None:
            out.append(Finding("note", "script", f"script {src!r} isn't a local file, not checked"))
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        texts.append((src, text))
        out.extend(check_script(text, src))
    for i, text in enumerate(doc.inline_scripts, start=1):
        texts.append((f"inline script {i}", text))
        out.extend(check_script(text, f"inline script {i}"))
    out.extend(check_menu_keys(doc, texts))
    out.extend(check_paste_fit(doc, texts))
    return out


# ------------------------------------------------------------------ site

def _load_css(root: Path, page: str, doc: _TreeBuilder, origin: str = "https://site.invalid") -> tuple[list[Rule], list[str]]:
    rules: list[Rule] = []
    missing = []
    base = origin + "/" + page
    for href in doc.stylesheets:
        url = urllib.parse.urljoin(base, href)
        if not url.startswith(origin + "/"):
            missing.append(href)
            continue
        path = resolve_local(root, urllib.parse.urlsplit(url).path)
        if path is None:
            missing.append(href)
            continue
        rules.extend(parse_css(path.read_text(encoding="utf-8", errors="replace")))
    for css in doc.styles:
        rules.extend(parse_css(css))
    return rules, missing


def _at_widths(doc: _TreeBuilder, sheets: list[Rule], check) -> list[Finding]:
    """`sheet-display-v1`: `check()`'s findings with the page's stylesheets applied at each of
    `SHEET_WIDTHS` in turn (what the keyboard reaches can differ between a laptop and a phone),
    each finding once, marked with its width when only one width has it."""
    runs = []
    for w, h in SHEET_WIDTHS:
        apply_sheets(doc.root, sheets, w, h)
        runs.append((w, check()))
    apply_sheets(doc.root, [], *SHEET_WIDTHS[0])   # leave no sheet display behind
    out: list[Finding] = []
    for w, found in runs:
        for f in found:
            everywhere = all(f in other for _, other in runs)
            g = f if everywhere else Finding(f.status, f.name, f"{f.detail} (at {w} px wide)")
            if g not in out:
                out.append(g)
    return out


def check_site(root: Path = DEFAULT_ROOT, owner_pages=DEFAULT_OWNER_PAGES) -> dict:
    root = Path(root)
    if not root.is_dir():
        raise OSError(f"{root} is not a folder")
    owner = set(owner_pages)
    data = {"format": FORMAT, "rule": RULE, "root": str(root),
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "owner_pages": sorted(owner), "ok": True, "checks": []}
    for page in _list_pages(root, hidden_prefixes(root)):
        doc = parse_html((root / page).read_text(encoding="utf-8", errors="replace"))
        rules, missing = _load_css(root, page, doc)
        sheets = page_sheet_rules(root, page, doc)[0]
        findings = _at_widths(doc, sheets, lambda: check_html(doc))
        findings.extend(check_names_roles(doc))
        for href in missing:
            findings.append(Finding("note", "css", f"stylesheet {href!r} isn't a local file, not checked"))
        findings.extend(check_css(rules, "CSS", doc))
        findings.extend(_at_widths(doc, sheets, lambda: check_scroll_keys(doc, rules)))
        findings.extend(check_long_words(doc, rules))
        findings.extend(_check_scripts(root, page, doc))
        is_owner = page in owner
        failed = False
        for f in findings:
            status = f.status
            detail = f"{page}: {f.detail}"
            if status == "fail" and is_owner:
                status = "note"
                detail += " (owner-approved page: noted only)"
            if status == "fail":
                failed = True
                data["ok"] = False
            data["checks"].append({"name": f.name, "status": status, "detail": detail, "page": page})
        if not failed:
            data["checks"].append({"name": "page", "status": "pass", "page": page,
                                   "detail": f"{page}: no accessibility failures found"})
    counts: dict[str, int] = {}
    for c in data["checks"]:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    data["counts"] = counts
    return data


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.a11y_check", description=__doc__.split("\n")[0])
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--owner-page", action="append",
                    help="page whose findings are notes only (repeatable; default: index.html)")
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
        result = check_site(args.root, tuple(args.owner_page) if args.owner_page else DEFAULT_OWNER_PAGES)
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for c in result["checks"]:
        # `charref-v1`: a page can hold control characters (now also from `&#27;` and the like);
        # findings quote page text, so they're printed through `screen.say` like the site checker's
        print(f"{c['status'].upper():5} {c['name']:12} {screen.say(c['detail'], screen.MAX_SCREEN_LINE_CHARS)}")
    counts = result["counts"]
    print(f"\n{'OK' if result['ok'] else 'PROBLEMS FOUND'}: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())))
    if args.out is not None:
        try:  # whole or not at all, never over or through anything (`out-file-v2`)
            out_file.write_new(args.out, (json.dumps(result, indent=2) + "\n").encode("utf-8"))
        except out_file.OutFileError as e:
            print(f"not written: {e}", file=sys.stderr)
            return 2
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
