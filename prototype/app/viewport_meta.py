"""The viewport tag read the way a phone browser reads it (`viewport-v1`, 0.5.294).

Code audit, hundred-and-eighty-fourth pass. A page's `<meta name="viewport" content="...">`
tells a phone how wide to lay the page out and how far people may pinch-zoom it. Blocking
zoom (`user-scalable=no`, or a `maximum-scale` under 2) fails WCAG 1.4.4 "Resize text": people
with low vision can't make the words bigger. `a11y_check` has refused that since 0.5.x, but it
read the tag its own way: it split `content` on commas only, removed spaces only (not tabs or
line breaks), read numbers with Python's `float()` (all or nothing) and counted only `no` and
`0` as "no zooming". Phone browsers don't read it like that. Shown on 0.5.293 with the real
`a11y_check` on a copy of the site, one edit to mine.html at a time, each edited page also
loaded into Chromium 159 (phone mode, 390 px) and asked to zoom to 10x: **9 of 10 passed
(exit 0)**, and in every one of the 9 Chromium would not zoom at all:

  * `width=device-width; initial-scale=1; maximum-scale=1` (semicolons, a common copy-paste);
  * `width=device-width, initial-scale=1,<newline>maximum-scale=1` (the tag split over lines);
  * `width=device-width,<tab>maximum-scale=1`;
  * `width=device-width, maximum-scale=1.0x` (a typo after the number; browsers keep the 1);
  * `width=device-width, maximum-scale=no` (`no` is 0 here; Chromium also shrank the page
    to a quarter of its size);
  * `width=device-width, maximum-scale=one` (a word that isn't a number counts as 0, same);
  * `width=device-width, user-scalable=false` (only `yes`, `device-width`, `device-height`
    and numbers of 1 or more allow zooming; `false`, `none`, `0.5` all forbid it);
  * a second viewport tag after the good one: `<meta name="viewport" content="maximum-scale=1">`
    (each tag replaces the one before; the checker read only the first);
  * `width=device-width, minimum-scale=5` (starts at 5x, Chromium's top zoom, so pinching
    does nothing).

The tenth, `maximum-scale = 1` with spaces around `=`, was already caught.

This module reads `content` the way Chromium's `HTMLMetaElement::ParseContentAttribute` does
(written from how that code behaves, then checked against the installed Chromium on every case
in the tests and on thousands of generated ones): the text is lowercased (ASCII only); keys and
values are separated by spaces, tabs, line breaks, `=` or `,` (a `;` is *not* a separator, it
stays in the value, and browsers warn about it); a number is read as far as it goes and the
rest ignored, a value with no number at the start is 0; for scales `yes` is 1, `no` is 0,
`device-width`/`device-height` are 10, a negative number means "not set", and everything is
held to 0..10. For `user-scalable`: `yes`, `device-width`, `device-height` and numbers whose
size is 1 or more allow zoom, anything else forbids it.

The rule (`check_page`) is stricter than any one browser, on purpose:

  * a page has exactly one viewport tag (a second one wins in browsers, and two can disagree);
  * `user-scalable`, as read above, must allow zoom;
  * `maximum-scale`, as read above, must be "not set" or at least 2 (a `minimum-scale` that a
    browser would let lift it is not counted: the page should say what it means);
  * `minimum-scale`, as read above, must be "not set" or at most 1: a bigger one starts the
    page zoomed in and, at or past the browser's own top zoom (5 in Chromium), pins it there
    so pinching does nothing (found by the generated cases, not by hand);
  * a `;` anywhere in `content` is refused: Chromium only warns about it, and what it then
    reads depends on where the spaces happen to be.

Checked against the real browser: `tests/viewport_chromium.json` holds Chromium 159's answers
(top and bottom zoom after asking for 10x and 0.01x) for 2,038 viewport strings, written by
`tests/make_viewport_chromium.py`; the tests replay them with no browser needed. Chromium
won't zoom 761 of them. Read this way, not one of the 761 passes; 21 that Chromium does let
you zoom are refused (each one a `minimum-scale` between 1 and 5), on purpose. The 0.5.293
reader passed 470 of the 761.

Standard library only, so `a11y_check` in CI needs nothing installed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

VERSION = "viewport-v1"

# Chromium: ' ', '\t', '\n', '\r', '=', ',' and the end of the string end a key or a value.
_SEPARATORS = frozenset(" \t\n\r=,\0")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
AUTO = None  # "not set"


def _lower_ascii(s: str) -> str:
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in s)


def pairs(content: str) -> list[tuple[str, str]]:
    """Key/value pairs in `content`, in order, split the way Chromium splits them."""
    buf = _lower_ascii(content)
    n = len(buf)

    def at(i: int) -> str:
        return buf[i] if i < n else "\0"

    out: list[tuple[str, str]] = []
    i = 0
    while i < n:
        while at(i) in _SEPARATORS and i < n:
            i += 1
        kb = i
        while at(i) not in _SEPARATORS:
            i += 1
        ke = i
        while at(i) != "=":
            if at(i) == "," or i >= n:
                break
            i += 1
        while at(i) in _SEPARATORS:
            if at(i) == "," or i >= n:
                break
            i += 1
        vb = i
        while at(i) not in _SEPARATORS:
            i += 1
        out.append((buf[kb:ke], buf[vb:i]))
    return out


def number(value: str) -> float:
    """A number read as far as it goes (`1.0x` is 1); a value with no number first is 0."""
    m = _NUMBER.match(value)
    if not m:
        return 0.0
    try:
        v = float(m.group(0))
    except (OverflowError, ValueError):  # pragma: no cover - the pattern only matches numbers
        return 0.0
    if v != v:  # pragma: no cover
        return 0.0
    return v


def scale(value: str) -> float | None:
    """`initial-`, `minimum-` and `maximum-scale`: 0..10, or AUTO for a negative number."""
    if value == "yes":
        return 1.0
    if value == "no":
        return 0.0
    if value in ("device-width", "device-height"):
        return 10.0
    v = number(value)
    if v < 0:
        return AUTO
    return min(max(v, 0.0), 10.0)


def user_zoom(value: str) -> bool:
    """`user-scalable`: True when it allows zooming."""
    if value == "yes":
        return True
    if value == "no":
        return False
    if value in ("device-width", "device-height"):
        return True
    return abs(number(value)) >= 1


@dataclass
class Viewport:
    content: str
    max_scale: float | None = AUTO
    min_scale: float | None = AUTO
    initial_scale: float | None = AUTO
    user_scalable: bool = True
    semicolon: bool = False
    keys: list[str] = field(default_factory=list)

    @property
    def blocks_zoom(self) -> bool:
        return (not self.user_scalable
                or (self.max_scale is not AUTO and self.max_scale < 2)
                or (self.min_scale is not AUTO and self.min_scale > 1))


def read(content: str) -> Viewport:
    """What a phone browser makes of one viewport tag's `content` (later keys win)."""
    vp = Viewport(content=content, semicolon=";" in content)
    for key, value in pairs(content):
        vp.keys.append(key)
        if key == "maximum-scale":
            vp.max_scale = scale(value)
        elif key == "minimum-scale":
            vp.min_scale = scale(value)
        elif key == "initial-scale":
            vp.initial_scale = scale(value)
        elif key == "user-scalable":
            vp.user_scalable = user_zoom(value)
    return vp


def is_viewport_name(name: str | None) -> bool:
    """`<meta name>` matches "viewport" ignoring ASCII case only, with no trimming."""
    return name is not None and _lower_ascii(name) == "viewport"


def check_page(contents: list[str | None]) -> list[str]:
    """Problems with a page's viewport tags (their `content` values, in page order)."""
    if not contents:
        return ["no viewport tag, so phones show a shrunken desktop page"]
    out: list[str] = []
    if len(contents) > 1:
        out.append(f"{len(contents)} viewport tags (browsers use the last one; keep exactly one)")
    for c in contents:
        vp = read(c or "")
        shown = " ".join((c or "").split())
        if vp.semicolon:
            out.append(f"viewport {shown!r} uses ';' between settings (browsers want ',')")
        if not vp.user_scalable:
            out.append(f"viewport {shown!r} stops people zooming in (user-scalable is off)")
        elif vp.max_scale is not AUTO and vp.max_scale < 2:
            out.append(f"viewport {shown!r} stops people zooming in (maximum-scale "
                       f"{vp.max_scale:g}, needs 2 or more)")
        elif vp.min_scale is not AUTO and vp.min_scale > 1:
            out.append(f"viewport {shown!r} pins the zoom (minimum-scale {vp.min_scale:g}, "
                       "needs 1 or less)")
    return out
