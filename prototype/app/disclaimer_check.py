"""Every public page carries the approved disclaimer in its footer, where a visitor can see it.

`disclaimer-v1` (0.5.238): the owner's lawyer approved one disclaimer on 2026-12-18.
`docs/plan/COMPLIANCE-DRAFTS.md` holds the approved words (the quote under "**Disclaimer**").
At 0.5.237 three of the twelve pages had no footer at all and nothing checked it.
`site_check static` (run by CI on every site change) calls `check_page` for each public page.
A page passes when the visible text of one of its `<footer>` elements contains the approved
words, word for word, in order. Spacing, line breaks, `&nbsp;` and character references
(`&#36;` for `$`) don't matter; extra words around it are fine ("Draft project.", "No
gambling is offered on this site.").

`disclaimer-v2` (0.5.239): v1 only read inline `style=""` attributes, so one rule in
`/assets/site.css` (`footer p{display:none}`, or putting the words in the existing
`.sr-only` class) hid the words from every visitor while CI stayed green. Now the page's own
stylesheets count too: every local `<link rel="stylesheet">` (not `alternate`, `disabled`
or print-only) and every `<style>` block, including rules inside `@media`, `@supports`,
`@layer` and `@container` (a rule that only applies on phones still hides it from phone
visitors). Print-only rules are skipped: a printout isn't a visitor's screen.

Text a visitor can't see doesn't count:
  * HTML comments, `<script>`, `<style>`, `<template>`, `<noscript>`, and anything inside an
    element marked `hidden` or `aria-hidden="true"`;
  * anything inside an element that a style (inline or from a stylesheet) gives
    `display:none`, `content-visibility:hidden`, `opacity:0`, a `clip`/`clip-path` that
    leaves nothing, or a `transform` that scales it to 0;
  * text whose nearest style for that property gives `visibility:hidden`/`collapse`,
    `font-size:0`, a transparent `color` or `-webkit-text-fill-color`, or a `text-indent`
    that pushes it off the page (these are inherited, so a closer element can set them back).

Where it is careful rather than exact (a wrong "hidden" fails CI; a wrong "visible" would
let hidden words through, so it always leans to "hidden"):
  * a hiding rule counts even if a later or stronger rule would show the element again:
    reword the CSS so nothing hides the footer, rather than relying on the cascade;
  * a selector part it can't evaluate (`:has()`, `:lang()`, a namespace) counts as matching,
    and the failure says so;
  * a stylesheet it can't read (another site, a missing file, `@import`, nested rules) fails
    the page if the disclaimer is otherwise there, because it can't tell.
`disclaimer-v3` (0.5.240): v2 didn't look at where a rule puts the words. `site.css` already
has `.hide{position:absolute;left:-9999px}` (the forms' honeypot field) and
`.skip{position:absolute;left:-999px}` (the skip link); either class on the disclaimer moved it
off-screen while CI stayed green, and so did a far negative margin, `translateX(-9999px)`, a
`1px` box with `overflow:hidden`, and the standalone `scale:0` property. Now an element (and
everything in it) is also hidden when:
  * it is positioned (`absolute`, `fixed` or `relative`, from any rule) and moved far by
    `left`/`right` (either way: off the left edge, or off the right edge, which the site clips),
    `top` (up) or `bottom` (up), or the `inset` properties that mean the same;
  * `margin-left`/`margin-inline-start` moves it far either way, or `margin-top`/
    `margin-block-start` far up (the `margin`, `margin-inline` and `margin-block` shorthands too);
  * `transform: translate...()` or the `translate` property moves it far on any axis, or the
    `scale` property scales it to 0;
  * its `width`, `height`, `max-width`, `max-height` (or the `inline-size`/`block-size` names)
    is 1px or less, and `overflow` (any axis) or `contain: paint|strict|content` clips it.
"Far" means at least 500px, 30em/rem, or 100% / 100vw / 100vh (so the usual centring trick,
`left:50%; transform:translateX(-50%)`, still passes). Moving it down or right of a small
amount, `top:100%` (a dropdown under its parent), and a 2px box are not counted.

`disclaimer-v4` (0.5.241): v3 only understood plain values. A CSS variable
(`:root{--d:none}` then `display:var(--d)`, or `var(--missing, none)`), a sum
(`left:calc(50% - 99999px)`, `opacity:calc(1 - 1)`), `min()`/`max()`/`clamp()`, and a negative
`opacity` (the browser treats `-1` as `0`) all hid the words while CI stayed green. Now:
  * `var()` is filled in from the custom properties (`--name`) the element or its ancestors set,
    nearest first, with the fallback when none is set (and nested variables inside those). Every
    value a variable could take counts (it leans to "hidden"), and the failure names the
    variable and where it was set. A variable that is set nowhere and has no fallback makes the
    browser drop the declaration, so it hides nothing. More than 256 combinations counts as
    hidden, with a message.
  * `calc()`, `min()`, `max()` and `clamp()` are worked out. With one unit the result keeps it
    (`calc(-9999px)` is `-9999px`); with mixed units (`50% - 99999px`) it is worked out at the
    two widths the site is tested at, 390 and 1440 px wide (`%` taken as the page width, `em`
    as 16px), and "far" means a whole page width. So `calc(50% - 10px)` still passes.
  * `opacity` at or below 0 hides.

`disclaimer-v5` (0.5.242): v4 only counted a fully transparent colour. `filter:brightness(0)`,
`filter:opacity(0)`, `filter:blur(8px)`, `-webkit-text-fill-color` set to the page's own
background colour (every browser paints text with it instead of `color`, and it is inherited,
so one line on `footer` did it), `opacity:.1`, and a `color-mix()` that came out as the
background colour all left 0 readable pixels in Chromium while `site_check` and `a11y_check`
both stayed green. Now:
  * the text's colour is worked out the way the browser paints it: `-webkit-text-fill-color`
    when set, otherwise `color` (with `currentcolor`, `initial` and inheritance followed), read
    by `app/css_color.py` (named colours, hex, `rgb()`, `hsl()`, `hwb()`, `color-mix()` in
    srgb). Then every `filter` colour function (`brightness`, `contrast`, `grayscale`,
    `hue-rotate`, `invert`, `opacity`, `saturate`, `sepia`) and `opacity` on the element and
    its ancestors is applied, nearest first;
  * what sits behind it is the nearest background colour (a semi-transparent one laid over the
    next one up; every stop of a gradient counts; a filter on that element or above it changes
    the background too, except on `html`/`body`, whose background the browser paints on the
    page itself, unfiltered);
  * the text must stand out by at least `MIN_CONTRAST`, 4.5:1 (WCAG AA for normal text, the
    bar `a11y_check` holds every page to). Every value any matching rule could give counts.
    The failure names the colours, the ratio and each rule involved;
  * a `filter` with `opacity(0)`, a blur of `BLUR_LIMIT_PX` (2px) or more, or a `url(...)` it
    can't work out hides the element outright. A filter the browser throws away (a negative
    amount, an unknown function) hides nothing, as in Chromium.
Where it leans to "hidden": a colour it can't read (`oklch()`, `lab()`, `light-dark()`, a
`color-mix()` in another space, or one the browser would drop) and a background image
(`url()`, `image-set()`) fail the page with a message saying so; an `opacity` counts against the
text only, so faded but readable text over a contrasting box of its own can fail; readable but
weak text (for example `filter:invert(1)` on the footer's grey, about 3:1) fails because it is
under the site's own bar.

`disclaimer-v6` (0.5.243): v5 only caught a size of exactly 0, and never read the `font`
shorthand at all, so `font:0/0 a` (a zero size written the short way) passed too. Measured in
Chromium on the real page at 390 and 1440 px: `font-size:1px`, `font-size:.05em`, `font:1px a`,
`transform:scale(.05)`, `scale:.05`, `zoom:.05`, `font-size-adjust:.01` and `font-size:.3vw`
each left the disclaimer's lines 0 to 1px high while CI stayed green. Now:
  * the font size is worked out the way the browser does, from the root down: the `font`
    shorthand's size, `px`/`pt`/... , `em`/`%`/`ex`/`ch` from the parent, `rem` from the root,
    `vw`/`vh`/container units at both page widths, the size keywords (`xx-small` is 9px,
    `smaller` divides by 1.2), `calc()`/`min()`/`max()`/`clamp()`, and the browser's own
    `font-size:smaller` on `<small>`, `<sub>` and `<sup>` (nested ones add up; a page rule that
    surely applies to the element replaces it). A negative size is dropped, as in Chromium
    (v1 to v5 wrongly counted `font-size:-5px` as hidden);
  * it is multiplied by every `transform` scale (`scale()`, `scaleX()`, `scaleY()`,
    `scale3d()`, `matrix()`, `matrix3d()`, the smaller axis), `scale` and `zoom` on the element
    and above it (`zoom:0` counts as 1, as in Chromium), and by `font-size-adjust` (taken against
    a typical font's shares: x-height 0.5, cap height 0.7);
  * the text must come out at least `MIN_TEXT_PX`, 9px, on both screens. Every value any
    matching rule could give counts (it leans to "hidden"), and the failure names the size,
    the screen width and each rule. A size or scale it can't work out (`round()`, `abs()`)
    counts as too small.

`disclaimer-v7` (0.5.244): v6 kept the size but not the spacing, so `letter-spacing:-1em`
(every letter in one spot, pushed off the left edge), `-.2em`, `-20%`, `-1vw` and
`calc(1em - 30px)` piled the letters up, `letter-spacing:2em` left a column of loose letters,
and `word-spacing:-.2em` ran the words together, all while CI stayed green. Measured in
Chromium on the real page at 390 and 1440 px. Now the spacing is worked out the way the browser
does (`em`/`ex`/`ch` count from the font size of the element that sets it, and that px is what
is inherited, so `footer{font-size:24px;letter-spacing:-.1em}` is -0.2em of the 12px text;
`%` stays a share of the text's own size; `vw`, `calc()` and the rest as in v6), and the text
fails when `letter-spacing` comes out under `MIN_SPACING_EM` (-0.1em) or over
`MAX_LETTER_SPACING_EM` (1em) of its font size, or `word-spacing` under -0.1em, for any value a
matching rule allows (an `em` amount counts from the largest size the element may have), on
both screens. An amount it can't work out (`round()`) counts as hidden. Still passing, measured
readable: `-.1em`, `-10%`, `1em`, `normal`, `word-spacing:50em` (one word a line), and an
invalid value such as `letter-spacing:5` (dropped by the browser).

`disclaimer-v8` (0.5.245): v7 read only the scale functions of a `transform`, so the third
dimension got past it. Measured in Chromium on the real page at 390 and 1440 px:
`perspective(100px) translateZ(-900px)` (or `perspective:100px` on the parent with
`translateZ(-900px)` or `translate:0 0 -900px`) left 1.5px lines, `perspective(100px)
translateZ(150px)` put the words behind the viewer's eye (nothing drawn), `rotateX(90deg)`,
`rotate:x 90deg` and `rotate3d(1,0,0,90deg)` turned them edge-on (0px), `rotateX(80deg)` left
2.6px lines, `rotateY(89deg)` a box 6px wide, `rotateY(180deg)` with
`backface-visibility:hidden` drew nothing, and `skewX(80deg)` smeared every line into a streak,
all while CI stayed green. Now:
  * every transform function (`perspective()`, `translate3d()`/`translateZ()`,
    `rotateX/Y/Z()`, `rotate3d()`, `skew()`, `scale()`, `matrix()`, `matrix3d()`), the `translate`,
    `rotate` and `scale` properties and the parent's `perspective` property are multiplied into
    one 4x4 matrix in the browser's order, for every combination the styles allow (each may
    also be unset; more than `MAX_3D_COMBOS` counts as hidden);
  * the matrix is drawn flat the way the browser does (dividing by the depth) at the element's
    centre: the text shrinks by the smaller of how far the two axes reach times the sine of the
    angle left between them, so a tilt away from the viewer, a skew or a far-away depth
    shrinks it, and the v6 floor (`MIN_TEXT_PX`, 9px) applies. A plain turn (`rotate(180deg)`)
    or a mirror keeps the size. Ancestors' transforms multiply, as in v6;
  * a centre at or behind the viewer's eye, and `backface-visibility:hidden` on an element whose
    back faces the viewer (Chromium's test: the inverse matrix's z-to-z entry below 0, so
    `rotateY(180deg)` hides and `scaleX(-1)` doesn't), hide the element and everything in it;
  * two scales on one element (`scale:.75` and `transform:scale(.75)`) now multiply; v6 took
    only the smaller one;
  * the depth amount of a translation no longer counts as "moved off-screen": v1 to v7 failed
    `translateZ(-900px)` with no perspective, which Chromium draws unchanged.
Where it leans to "hidden": a skew over about 41 degrees fails on the 12px disclaimer (the
letters' height across the slant drops under 9px; `skewX(45deg)` can still be read, but runs off
a phone's left edge), a depth or perspective in a unit that needs the page size (`vw`) or a share
(`%`) counts as can't-work-out, and `em` in a transform counts as 16px. Approximations: the
matrix is read at the element's centre with `perspective-origin` on it (an element far from the
parent's centre is drawn a little differently), `transform-origin` is ignored, and a perspective
reaches only the element's own children, as in the browser without `preserve-3d`.

`disclaimer-v9` (0.5.246): v8 read the disclaimer's own styles and its parents', never another
box drawn on top of it. Measured in Chromium on the real page, scrolled to the end, at 390 and
1440 px: `footer::after{content:"";position:absolute;inset:0;background:#0a0908}` (or a 1px box
with `box-shadow:0 0 0 9999px`, or words as its `content`) left no letter, a `::before` with
`backdrop-filter:blur(8px)` smeared it, a fixed full-screen `backdrop-filter` blurred the whole
screen, a fixed bar at the bottom with `z-index:5` covered it, a fixed consent bar ran its own
words through it, and boxes under the words in red or orange left grey on red (2.3:1) or on
orange (1.2:1), all while CI stayed green. Now, once the words are found readable:
  * the boxes that may sit over or under them are listed: every box fixed to the screen
    (`position:fixed`) anywhere on the page (an element, or a `::before`/`::after` that exists
    because `content` is set), since a fixed box sits over the end of the page where the footer
    is; and every absolutely placed box inside the footer (the footer's own `::before`/`::after`
    too). The disclaimer's own containers don't count. A box that is marked `hidden`, hidden by
    a style (v1 to v8's rules), `visibility:hidden`, or inside something hidden paints nothing;
  * a box paints when it has a background, a `box-shadow`, a `border` or `outline`, a
    `backdrop-filter` (it blurs or recolours what is behind it), words or pictures of its own
    (an element's text or children, a pseudo-element's `content` other than `""`);
  * which is on top is worked out from `z-index` the way the browser stacks layers: from the
    nearest element the box and the words share, the first element on each side that is
    positioned with a number for `z-index` makes a layer and decides; otherwise the box uses its
    own `z-index` (`auto` is 0) and plain text sits under every positioned box. A tie counts
    as over (the browser puts whichever comes later on top). The real `site.css` gives `footer`
    `position:relative;z-index:1`, so a fixed box with `z-index` auto is painted under the words;
  * a box over the words fails the page. A box under them fails if it has words or pictures of
    its own (the two overlap), and otherwise its colours join the contrast floor (v5, 4.5:1):
    the page's dark under the words passes, red or orange fails;
  * still passing: a bar fixed along the top (it starts within `TOP_BAR_PX`, 200px, of the
    top, its bottom isn't pinned, it is at most 200px tall with its padding, and no transform,
    shadow or wide border moves or grows it), a rule line at most `THIN_PX` (2px) high or wide
    that only paints a background, a box with `content:none`, and a box that paints nothing.
Where it leans to "covered": a `z-index` it can't read counts as on top; a colour it can't read
under the words, or a background image, counts as hidden; every rule that may match counts (a
`position:fixed` from any matching rule makes a box fixed). Approximations: other things that
make a layer in the browser (`opacity` under 1, `transform`, `filter`, `isolation`) are not
counted, a fixed box inside a transformed parent is taken as fixed to the screen, and the filters
and opacity on the way up are left out of the contrast against a box under the words.

Not checked: `mix-blend-mode` (the footer is its own layer here, so it hid nothing when
measured), `text-shadow` and `-webkit-text-stroke`, boxes drawn over the words that are
placed `relative` (moved with offsets or negative margins) or `sticky`, absolutely placed
boxes outside the footer (the homepage's orbit drawings are such boxes), elements pulled
over the footer by a negative margin, a `<dialog>` opened as a modal,
`text-align`/`text-justify` stretching words apart, `font-stretch` and
`font-variation-settings` squeezing the letters, `transform-style:preserve-3d` chains (each
step is counted flat and multiplied, so two 45-degree turns count as half size each, not as one
edge-on turn), text made so big it runs off the screen (`perspective` with `translateZ()` toward
the viewer, `scale(3)`),
`@property` initial values, the `all` shorthand, `clip: rect()` with `calc()`, math functions
other than these four (`round()`, `abs()`, `sin()`...), an ancestor that clips a box moved only
a little, the visitor's own minimum font size setting, and anything a script does after the
page loads.

Changing the approved words means changing the doc first; the pages then fail until they
match, which is the point. If the doc isn't in the folder being checked (a test site), the
check is a note, not a failure. If the doc is there but the quote can't be found, that fails:
the check would otherwise quietly stop working.

Standard library only: `site_check` runs on GitHub with no packages installed.
"""
from __future__ import annotations

import itertools
import math as _math
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

from app import css_color

RULE = "disclaimer-v9"
DOC = Path("docs") / "plan" / "COMPLIANCE-DRAFTS.md"
MAX_SHEET_BYTES = 2 * 1024 * 1024
_SKIP_TAGS = {"script", "style", "template", "noscript"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
         "track", "wbr"}
# A start tag of one of these closes an open <p> (HTML's "close a p element" rule).
_CLOSES_P = {"address", "article", "aside", "blockquote", "details", "dialog", "div", "dl",
             "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5",
             "h6", "header", "hgroup", "hr", "main", "menu", "nav", "ol", "p", "pre", "search",
             "section", "table", "ul"}
_P_SCOPE = {"applet", "button", "caption", "html", "marquee", "object", "table", "td", "template",
            "th"}

# Properties whose hiding value hides the whole element, whatever its children say.
_SUBTREE_PROPS = {"display", "content-visibility", "opacity", "clip", "clip-path", "transform",
                  "scale", "translate", "filter"}
# What paints behind the text: read by `_Visibility.text_faint` for the contrast floor.
_PAINT_PROPS = {"background", "background-color", "background-image"}
# Inherited properties: the nearest element that sets one decides for the text inside it.
_INHERITED_PROPS = {"visibility", "font-size", "color", "-webkit-text-fill-color", "text-indent"}
# Properties that only hide in combination (an offset needs `position`; a tiny box needs
# something that clips): read together by `_box_hides`.
_OFFSETS = {"left", "right", "top", "bottom", "inset", "inset-inline", "inset-block",
            "inset-inline-start", "inset-inline-end", "inset-block-start", "inset-block-end"}
_MARGINS = {"margin", "margin-left", "margin-top", "margin-inline", "margin-block",
            "margin-inline-start", "margin-block-start"}
_SIZES = {"width", "height", "max-width", "max-height", "inline-size", "block-size",
          "max-inline-size", "max-block-size"}
_CLIPS = {"overflow", "overflow-x", "overflow-y", "overflow-inline", "overflow-block", "contain"}
_BOX_PROPS = {"position"} | _OFFSETS | _MARGINS | _SIZES | _CLIPS
# What decides how big the text comes out on screen: read by `_Visibility.text_tiny` (v6).
# `font` is the shorthand; its size is read as a `font-size` (see `_font_shorthand_size`).
_TEXT_SIZE_PROPS = {"font", "font-size-adjust", "zoom"}
# Spacing between letters and between words (v7): inherited, read by `_Visibility.text_piled`.
_SPACING_PROPS = {"letter-spacing", "word-spacing"}
# 3D (v8): `rotate` and `backface-visibility` on the element, `perspective` on its parent;
# read with `transform`, `translate` and `scale` by `_Visibility._turn` and `_Visibility._shrink`.
_3D_PROPS = {"rotate", "perspective", "backface-visibility"}
# Boxes drawn over the words (v9): what makes a `::before`/`::after` box exist, what it paints,
# how tall it is and which layer it sits in; read by `_Visibility.covered`. `border*` and
# `outline*` paint too (see `_kept`).
_COVER_PROPS = {"content", "box-shadow", "backdrop-filter", "-webkit-backdrop-filter", "z-index",
                "min-height", "min-block-size", "min-width", "min-inline-size", "padding",
                "padding-top", "padding-bottom", "padding-left", "padding-right", "padding-block",
                "padding-inline", "padding-block-start", "padding-block-end",
                "padding-inline-start", "padding-inline-end"}
_PROPS = (_SUBTREE_PROPS | _INHERITED_PROPS | _BOX_PROPS | _PAINT_PROPS | _TEXT_SIZE_PROPS
          | _SPACING_PROPS | _3D_PROPS | _COVER_PROPS)


def _kept(prop: str) -> bool:
    """A declaration this check reads: a property that can hide, or a custom property (`--x`)."""
    return prop in _PROPS or prop.startswith(("--", "border", "outline"))

# Pseudo-classes that are false for a visitor who has just opened the page.
_STATE_FALSE = {"hover", "active", "focus", "focus-visible", "focus-within", "visited", "target",
                "target-within", "autofill", "-webkit-autofill", "user-invalid", "user-valid",
                "fullscreen", "modal", "picture-in-picture", "popover-open", "playing", "paused"}
# Pseudo-elements that style generated boxes, not the element's own text.
_OTHER_BOXES = {"before", "after", "marker", "placeholder", "selection", "backdrop",
                "file-selector-button", "cue", "grammar-error", "spelling-error",
                "target-text", "highlight", "part", "slotted", "view-transition"}
_ABS_FONT_UNITS = {"px", "pt", "pc", "in", "cm", "mm", "q", "rem", "vw", "vh", "vmin", "vmax",
                   "svw", "svh", "lvw", "lvh", "dvw", "dvh", "vi", "vb"}
_FONT_KEYWORDS = {"xx-small", "x-small", "small", "medium", "large", "x-large", "xx-large",
                  "xxx-large", "initial", "revert", "revert-layer"}


def normalize(text: str) -> str:
    """One space between words, whatever the spacing was (line breaks, tabs, nbsp)."""
    return " ".join(text.split())  # str.split() also splits on nbsp (U+00A0)


def approved_text(root: Path) -> str | None:
    """The approved words from the compliance doc, or None if the doc isn't there.

    Raises ValueError if the doc is there but has no quote under "**Disclaimer**"."""
    path = Path(root) / DOC
    if not path.is_file():
        return None
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if not line.startswith("**Disclaimer**"):
            continue
        quote: list[str] = []
        for later in lines[i + 1:]:
            if later.startswith(">"):
                quote.append(later[1:].strip())
            elif quote:
                break
        text = normalize(" ".join(quote))
        if text:
            return text
    raise ValueError(f"{DOC.as_posix()} has no quoted text under a '**Disclaimer**' line")


# ------------------------------------------------------------------ the page as a tree

class _El:
    __slots__ = ("tag", "attrs", "parent", "kids")

    def __init__(self, tag: str, attrs: list, parent: _El | None) -> None:
        self.tag = tag
        self.attrs: dict[str, str] = {}
        for name, value in attrs:
            self.attrs.setdefault(name.lower(), value or "")  # browsers keep the first copy
        self.parent = parent
        self.kids: list = []  # _El or str

    def elements(self) -> list[_El]:
        return [k for k in self.kids if isinstance(k, _El)]

    def ancestors(self):
        node = self.parent
        while node is not None and node.tag != "#document":
            yield node
            node = node.parent


class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _El("#document", [], None)
        self.stack = [self.root]

    def _truncate_to(self, i: int) -> None:
        del self.stack[i:]

    def _close_p(self) -> None:
        for i in range(len(self.stack) - 1, 0, -1):
            tag = self.stack[i].tag
            if tag == "p":
                self._truncate_to(i)
                return
            if tag in _P_SCOPE:
                return

    def _close_item(self, tags: set[str], stop: set[str]) -> None:
        for i in range(len(self.stack) - 1, 0, -1):
            tag = self.stack[i].tag
            if tag in tags:
                self._truncate_to(i)
                return
            if tag in stop:
                return

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in _CLOSES_P:
            self._close_p()
        if tag == "li":
            self._close_item({"li"}, {"ul", "ol", "menu", "table"})
        elif tag in ("dt", "dd"):
            self._close_item({"dt", "dd"}, {"dl", "table"})
        el = _El(tag, attrs, self.stack[-1])
        self.stack[-1].kids.append(el)
        if tag not in _VOID:
            self.stack.append(el)

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        self.handle_starttag(tag, attrs)  # HTML ignores the "/" in <div/>

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                self._truncate_to(i)
                return

    def handle_data(self, data: str) -> None:
        self.stack[-1].kids.append(data)


def _parse(html: str) -> _El:
    tree = _Tree()
    tree.feed(html)
    tree.close()
    return tree.root


def _walk(el: _El):
    for kid in el.kids:
        if isinstance(kid, _El):
            yield kid
            yield from _walk(kid)


def _text(el: _El) -> str:
    return "".join(k if isinstance(k, str) else _text(k) for k in el.kids)


# ------------------------------------------------------------------ CSS: rules and values

def _strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?(?:\*/|\Z)", " ", css, flags=re.S)


def _scan(css: str, i: int, stops: str) -> tuple[int, str | None]:
    """Index of the next top-level character in `stops` (outside strings and brackets)."""
    depth = 0
    quote = ""
    n = len(css)
    while i < n:
        ch = css[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "\\":
            i += 1
        elif depth == 0 and ch in stops:
            return i, ch
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        i += 1
    return n, None


def _block_end(css: str, open_at: int) -> int:
    """Index of the '}' closing the '{' at open_at (or len(css) if it never closes)."""
    depth = 0
    i = open_at
    while True:
        i, ch = _scan(css, i, "{}")
        if ch is None:
            return len(css)
        depth += 1 if ch == "{" else -1
        if depth == 0:
            return i
        i += 1


def _print_only(media: str) -> bool:
    items = [m.strip().lower() for m in _split_top(media, ",")]
    items = [m[5:].strip() if m.startswith("only ") else m for m in items]
    return bool(items) and all(re.match(r"print\b", m) for m in items)


def _split_top(text: str, sep: str) -> list[str]:
    parts = []
    i = 0
    while True:
        j, ch = _scan(text, i, sep)
        parts.append(text[i:j])
        if ch is None:
            return [p for p in parts if p.strip()]
        i = j + 1


_GROUP_AT = {"media", "supports", "layer", "container", "document", "-moz-document", "scope",
             "starting-style"}


def _rules(css: str, source: str, out: list, problems: list[str]) -> None:
    """Append (selector list, [(property, value)], source) for every style rule in css."""
    i = 0
    while i < len(css):
        j, ch = _scan(css, i, "{;}")
        prelude = css[i:j].strip()
        if ch is None:
            return
        if ch in ";}":
            if prelude.lower().startswith("@import"):
                problems.append(f"{source} uses @import, which this check doesn't follow "
                                "(put those rules in the file itself)")
            i = j + 1
            continue
        end = _block_end(css, j)
        body = css[j + 1:end]
        i = end + 1
        if prelude.startswith("@"):
            name = re.match(r"@([-\w]*)", prelude).group(1).lower()
            if name == "media" and _print_only(prelude[6:]):
                continue
            if name in _GROUP_AT:
                _rules(body, source, out, problems)
            continue  # @font-face, @keyframes, @page...: no element styles
        if _scan(body, 0, "{")[1] is not None:
            problems.append(f"{source} nests rules inside `{prelude[:60]}`, which this check "
                            "can't read (write each rule out in full)")
            continue
        decls = [d for d in _declarations(body) if _kept(d[0])]
        if decls and prelude:
            out.append((prelude, decls, source))


def _declarations(block: str) -> list[tuple[str, str]]:
    out = []
    for part in _split_top(block, ";"):
        if ":" not in part:
            continue
        name, value = part.split(":", 1)
        value = re.sub(r"!\s*important\s*$", "", value.strip(), flags=re.I).strip()
        out.append((name.strip().lower(), value.lower()))
    return out


_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?"


def _number(value: str) -> tuple[float, str] | None:
    m = re.fullmatch(rf"({_NUM})([a-z%]*)", value.strip())
    return (float(m.group(1)), m.group(2)) if m else None


_MATH_FUNCS = {"calc", "min", "max", "clamp", "-webkit-calc", "-moz-calc"}
# The two page sizes the site is checked at (a phone and a desktop), for mixed-unit sums.
_VIEWPORTS = ((390, 844), (1440, 900))
_PX = {"px": 1.0, "pt": 4 / 3, "pc": 16.0, "in": 96.0, "cm": 96 / 2.54, "mm": 96 / 25.4,
       "q": 96 / 101.6, "em": 16.0, "rem": 16.0}
_TOKEN = re.compile(rf"\s*(?:({_NUM})([a-z%]*)|([a-z-]+)\(|([-+*/(),]))")


class _MathError(Exception):
    pass


def _factors(w: float, h: float) -> dict[str, float]:
    f = dict(_PX)
    for u in ("%", "vw", "svw", "lvw", "dvw", "vi"):
        f[u] = w / 100
    for u in ("vh", "svh", "lvh", "dvh", "vb"):
        f[u] = h / 100
    f.update({"vmin": min(w, h) / 100, "vmax": max(w, h) / 100, "": 1.0})
    return f


def _math_eval(text: str, factors: dict[str, float]) -> float:
    """Work out a calc()/min()/max()/clamp() expression, each unit multiplied by its factor."""
    toks: list[tuple[str, object]] = []
    pos, text = 0, text.strip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise _MathError(text[pos:pos + 20])
        pos = m.end()
        if m.group(1) is not None:
            if m.group(2) not in factors:
                raise _MathError(m.group(2))
            toks.append(("n", float(m.group(1)) * factors[m.group(2)]))
        elif m.group(3):
            toks.append(("f", m.group(3)))
        else:
            toks.append(("o", m.group(4)))
    i = 0

    def peek():
        return toks[i] if i < len(toks) else (None, None)

    def take(kind, val=None):
        nonlocal i
        if peek()[0] != kind or (val is not None and peek()[1] != val):
            raise _MathError(f"expected {val or kind}")
        i += 1
        return toks[i - 1][1]

    def expr() -> float:
        nonlocal i
        v = term()
        while peek() in (("o", "+"), ("o", "-")):
            op = take("o")
            w = term()
            v = v + w if op == "+" else v - w
        return v

    def term() -> float:
        nonlocal i
        v = factor()
        while peek() in (("o", "*"), ("o", "/")):
            op = take("o")
            w = factor()
            if op == "/" and w == 0:
                raise _MathError("division by zero")
            v = v * w if op == "*" else v / w
        return v

    def factor() -> float:
        kind, val = peek()
        if kind == "n":
            return take("n")
        if (kind, val) == ("o", "("):
            take("o", "(")
            v = expr()
            take("o", ")")
            return v
        if kind == "f" and val in _MATH_FUNCS:
            take("f")
            args = [expr()]
            while peek() == ("o", ","):
                take("o", ",")
                args.append(expr())
            take("o", ")")
            if val in ("min", "max"):
                return min(args) if val == "min" else max(args)
            if val == "clamp" and len(args) == 3:
                return max(args[0], min(args[1], args[2]))
            if len(args) == 1 and val != "clamp":
                return args[0]
        raise _MathError(f"can't read {val}")

    v = expr()
    if i != len(toks):
        raise _MathError("left over")
    return v


def _amounts(value: str, px: bool = False) -> list[tuple[float, str]]:
    """The (number, unit) a value can come to: one for a plain value or a one-unit sum; for a
    sum mixing units, one per page size in `_VIEWPORTS`, as a share of the page width ("vw"),
    or in px with `px=True`. Empty when it isn't a number or can't be worked out."""
    v = value.strip()
    n = _number(v)
    if n is not None:
        return [n]
    m = re.fullmatch(r"([a-z-]+)\(.*\)", v, re.S)
    if not m or m.group(1) not in _MATH_FUNCS:
        return []
    units = {u for _n, u in re.findall(rf"({_NUM})([a-z%]*)", v)} - {""}
    try:
        if len(units) <= 1:
            unit = next(iter(units), "")
            return [(_math_eval(v, {unit: 1.0, "": 1.0}), unit)]
        out = []
        for w, h in _VIEWPORTS:
            total = _math_eval(v, _factors(w, h))
            out.append((total, "px") if px else (total * 100 / w, "vw"))
        return out
    except (_MathError, OverflowError, ValueError, RecursionError):
        return []


def _zero(value: str) -> bool:
    return any(n[0] == 0 for n in _amounts(value))


def _transparent(value: str) -> bool:
    v = value.strip()
    if v == "transparent":
        return True
    m = re.fullmatch(r"#([0-9a-f]{4}|[0-9a-f]{8})", v)
    if m:
        hexes = m.group(1)
        return hexes[-1] == "0" if len(hexes) == 4 else hexes[-2:] == "00"
    m = re.fullmatch(r"(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\((.*)\)", v)
    if m:
        args = m.group(1)
        alpha = args.split("/")[-1] if "/" in args else None
        if alpha is None:
            parts = [p for p in re.split(r"[\s,]+", args.strip()) if p]
            alpha = parts[3] if v.startswith(("rgba", "hsla", "rgb(", "hsl(")) and len(parts) == 4 else None
        return alpha is not None and _zero(alpha)
    return False


def _empty_clip(value: str) -> bool:
    m = re.fullmatch(r"rect\((.*)\)", value.strip())
    if not m:
        return False
    parts = [p for p in re.split(r"[\s,]+", m.group(1).strip()) if p]
    nums = [_number(p) for p in parts]
    if len(nums) != 4 or any(n is None or n[1] not in ("", "px") for n in nums):
        return False
    top, right, bottom, left = (n[0] for n in nums)
    return bottom <= top or right <= left


def _functions(value: str, names: str) -> list[tuple[str, list[str]]]:
    """(name, top-level arguments) for each call to a function matching `names` (a regex) in
    value; arguments may hold brackets of their own, such as `calc(1 - 1)`."""
    out = []
    for m in re.finditer(rf"(?<![-\w])({names})\(", value):
        depth, j = 1, m.end()
        while j < len(value) and depth:
            depth += {"(": 1, ")": -1}.get(value[j], 0)
            j += 1
        inner = value[m.end():j - 1 if depth == 0 else j]
        args = [a for part in _split_top(inner, ",") for a in _split_top(part, " ")]
        out.append((m.group(1), [a.strip() for a in args if a.strip()]))
    return out


def _empty_clip_path(value: str) -> bool:
    v = value.strip()
    for _name, args in _functions(v, "inset"):
        return bool(args) and any(n[1] == "%" and n[0] >= 50 for n in _amounts(args[0]))
    for _name, args in _functions(v, "circle|ellipse"):
        return bool(args) and _zero(args[0])
    return False


def _scaled_away(value: str) -> bool:
    for name, nums in _functions(value, "scale[xy3d]*"):
        if name == "scale3d":
            nums = nums[:2]
        if any(_zero(p) for p in nums):
            return True
    return False


# How far counts as "off-screen": 500px, 30em, or a whole container / viewport.
_FAR = {"px": 500, "em": 30, "rem": 30, "%": 100, "vw": 100, "vh": 100, "vmin": 100, "vmax": 100,
        "svw": 100, "svh": 100, "lvw": 100, "lvh": 100, "dvw": 100, "dvh": 100, "vi": 100,
        "vb": 100, "pt": 375, "pc": 32, "in": 6, "cm": 14, "mm": 140, "q": 560}


def _far(value: str) -> int:
    """-1 if value moves something far back (left/up), +1 far forward, 0 otherwise."""
    for n in _amounts(value):
        if n[1] not in _FAR:
            continue
        if n[0] <= -_FAR[n[1]]:
            return -1
        if n[0] >= _FAR[n[1]]:
            return 1
    return 0


def _values(value: str) -> list[str]:
    return [v.strip() for v in _split_top(value, " ") if v.strip()]


def _sides(value: str) -> dict[str, str]:
    """top/right/bottom/left from a 1-4 value shorthand (`margin`, `inset`)."""
    v = _values(value)
    if not 1 <= len(v) <= 4:
        return {}
    if len(v) == 3:
        v = [*v, v[1]]
    elif len(v) < 3:
        v = v * (4 // len(v))
    return dict(zip(("top", "right", "bottom", "left"), v))


def _start_end(value: str) -> tuple[str, str]:
    v = _values(value)
    return (v[0], v[1] if len(v) > 1 else v[0]) if v else ("", "")


def _translated_away(prop: str, value: str) -> bool:
    """Whether a translation moves the element far across the screen. The depth (z) amount
    moves nothing across the screen: without a `perspective` nothing changes, and with one the
    element grows or shrinks, which `_flatten` works out (v8; v1 to v7 counted
    `translateZ(-900px)` as off-screen, though Chromium shows the text unchanged)."""
    if prop == "translate":
        return any(_far(v) for v in _values(value)[:2])
    for name, args in _functions(value, "translate(?:x|y|z|3d)?"):
        across = [] if name == "translatez" else args[:2]
        if any(_far(p) for p in across):
            return True
    return False


# Filter functions: their default when written with no argument, and whether a value over 1
# is cut to 1. A negative value makes the whole `filter` line invalid, so the browser drops it.
_FILTER_DEFAULTS = {"brightness": 1.0, "contrast": 1.0, "saturate": 1.0, "grayscale": 1.0,
                    "invert": 1.0, "opacity": 1.0, "sepia": 1.0}
_FILTER_CAPPED = {"grayscale", "invert", "opacity", "sepia"}
_ANGLES = {"": 1.0, "deg": 1.0, "grad": 0.9, "rad": 180 / 3.141592653589793, "turn": 360.0}
# A blur this wide (or wider) leaves 12px text unreadable. Measured in Chromium on mine.html:
# blur(1px) still reads, blur(8px) leaves no pixel of the text standing out.
BLUR_LIMIT_PX = 2.0
_UNREADABLE = "unreadable"


def _filter_ops(value: str) -> list[tuple[str, float]] | None | str:
    """The functions of a `filter` value as (name, amount), with blur in px.

    [] for `none`; None when the browser drops the line (a negative amount, an unknown
    function, a stray word); `_UNREADABLE` when it is valid but this check can't tell what it
    does (`url(#svg-filter)`, a sum it can't work out)."""
    v = value.strip().lower()
    if v in ("none", "initial", "unset", "inherit", "revert", "revert-layer"):
        return []
    ops: list[tuple[str, float]] = []
    for token in (t for t in _split_top(v, " ") if t.strip()):
        m = re.fullmatch(r"([a-z-]+)\((.*)\)", token.strip(), re.S)
        if not m:
            return None
        name, inner = m.group(1), m.group(2).strip()
        if name == "url":
            return _UNREADABLE
        if name == "drop-shadow":
            continue  # draws a shadow; the text itself is unchanged
        if name == "blur":
            if not inner:
                continue
            amounts = _amounts(inner, px=True)
            if not amounts:
                return _UNREADABLE
            px = []
            for n, unit in amounts:
                if n < 0 or (unit not in _PX and not (unit == "" and n == 0)):
                    return None
                px.append(n * _PX.get(unit, 1.0))
            ops.append(("blur", max(px)))
            continue
        if name == "hue-rotate":
            amounts = _amounts(inner) if inner else [(0.0, "")]
            if not amounts:
                return _UNREADABLE
            n, unit = amounts[0]
            if unit not in _ANGLES or (unit == "" and n != 0):
                return None
            ops.append((name, n * _ANGLES[unit]))
            continue
        if name not in _FILTER_DEFAULTS:
            return None
        if not inner:
            ops.append((name, _FILTER_DEFAULTS[name]))
            continue
        amounts = _amounts(inner)
        if not amounts:
            return _UNREADABLE
        n, unit = amounts[0]
        if unit not in ("", "%") or n < 0:
            return None
        n = n / 100 if unit == "%" else n
        ops.append((name, min(n, 1.0) if name in _FILTER_CAPPED else n))
    return ops


def _filter_hides(value: str) -> str | None:
    """Why this `filter` hides the element and everything in it, or None."""
    ops = _filter_ops(value)
    if ops == _UNREADABLE:
        return "a filter this check can't work out, so it counts as hidden"
    if not ops:
        return None
    alpha = 1.0
    for name, n in ops:
        if name == "opacity":
            alpha *= n
        if name == "blur" and n >= BLUR_LIMIT_PX:
            return f"blurred by {n:g}px, too blurred to read"
    return "made fully see-through" if alpha <= 0 else None


def _subtree_hides(prop: str, value: str) -> bool:
    if prop == "filter":
        return _filter_hides(value) is not None
    if prop == "scale":
        return any(_zero(v) for v in _values(value))
    if prop == "translate":
        return _translated_away(prop, value)
    if prop == "display":
        return value.split()[:1] == ["none"]
    if prop == "content-visibility":
        return value == "hidden"
    if prop == "opacity":
        return any(n[0] <= 0 for n in _amounts(value))  # the browser treats -1 as 0
    if prop == "clip":
        return _empty_clip(value)
    if prop == "clip-path":
        return _empty_clip_path(value)
    if prop == "transform":
        return _scaled_away(value) or _translated_away(prop, value)
    return False


def _offset_moves(prop: str, value: str) -> bool:
    """Does this offset (on a positioned element) move it far out of sight?"""
    if prop == "inset":
        return any(_offset_moves(side, v) for side, v in _sides(value).items())
    if prop in ("inset-inline", "inset-block"):
        start, end = _start_end(value)
        axis = prop.split("-")[1]
        return _offset_moves(f"inset-{axis}-start", start) or _offset_moves(f"inset-{axis}-end", end)
    far = _far(value)
    if prop in ("left", "right", "inset-inline-start", "inset-inline-end"):
        return far != 0  # off the left edge, or off the right edge (the site clips sideways)
    if prop in ("top", "inset-block-start"):
        return far < 0   # pulled up above the page; far down is still reachable by scrolling
    if prop in ("bottom", "inset-block-end"):
        return far > 0   # a big `bottom` pushes it up
    return False


def _margin_moves(prop: str, value: str) -> bool:
    if prop == "margin":
        sides = _sides(value)
        return _margin_moves("margin-left", sides.get("left", "")) or \
            _margin_moves("margin-top", sides.get("top", ""))
    if prop in ("margin-inline", "margin-block"):
        start = _start_end(value)[0]
        return _margin_moves(f"{prop}-start", start)
    far = _far(value)
    if prop in ("margin-left", "margin-inline-start"):
        return far != 0
    if prop in ("margin-top", "margin-block-start"):
        return far < 0
    return False


def _tiny(value: str) -> bool:
    return any(n[0] <= 0 or (n[1] == "px" and n[0] <= 1) for n in _amounts(value, px=True))


def _clips(prop: str, value: str) -> bool:
    if prop == "contain":
        return any(v in ("paint", "strict", "content") for v in value.split())
    return any(v in ("hidden", "clip", "scroll", "auto") for v in value.split())


def _box_hides(decls: list[tuple[str, str, str]]) -> str | None:
    """Why these declarations together move or squeeze an element out of sight, or None.

    They may come from different rules; like the rest of this check, it doesn't run the
    cascade, so any matching rule counts (it leans to "hidden")."""
    positioned = next(((v, w) for p, v, w in decls
                       if p == "position" and v.split()[:1] in (["absolute"], ["fixed"], ["relative"])),
                      None)
    for prop, value, where in decls:
        if positioned and prop in _OFFSETS and _offset_moves(prop, value):
            return (f"{prop}:{value} from {where}, with position:{positioned[0]} from "
                    f"{positioned[1]} (moved off-screen)")
        if prop in _MARGINS and _margin_moves(prop, value):
            return f"{prop}:{value} from {where} (moved off-screen)"
    tiny = next(((p, v, w) for p, v, w in decls if p in _SIZES and _tiny(v)), None)
    clip = next(((p, v, w) for p, v, w in decls if p in _CLIPS and _clips(p, v)), None)
    if tiny and clip:
        return (f"{tiny[0]}:{tiny[1]} from {tiny[2]}, with {clip[0]}:{clip[1]} from {clip[2]} "
                f"(squeezed into a box too small to show it)")
    return None


def _inherited_verdict(prop: str, value: str) -> str | None:
    """'hide', 'show', or None (this value leaves it to the parent)."""
    if value in ("inherit", "unset", ""):
        return None
    if prop == "visibility":
        return "hide" if value in ("hidden", "collapse") else "show"
    if prop == "font-size":
        plain = _number(value)
        if plain is not None and plain[0] < 0:
            return None  # a negative size is invalid: the browser drops it (v6, measured)
        amounts = _amounts(value, px=True)
        if amounts:
            if any(n[0] <= 0 for n in amounts):
                return "hide"
            # em, % follow the parent (a mixed-unit sum comes back in px)
            return "show" if all(n[1] in _ABS_FONT_UNITS for n in amounts) else None
        return "show" if value in _FONT_KEYWORDS else None  # smaller, larger...
    if prop in ("color", "-webkit-text-fill-color"):
        if value == "currentcolor":
            return None
        return "hide" if _transparent(value) else "show"
    if prop == "text-indent":
        first = (_values(value) or [""])[0]
        amounts = _amounts(first)
        if not amounts:
            return None
        limits = {"px": -500, "em": -30, "rem": -30, "%": -50, "vw": -50}
        hides = any(n[1] in limits and n[0] <= limits[n[1]] for n in amounts)
        return "hide" if hides else "show"
    return None


# ------------------------------------------------------------------ text size (v6)

# Text that comes out smaller than this on screen, in CSS px, is too small to read. It is the
# smallest size browsers name (`xx-small`); the site's smallest text is 10px and the disclaimer
# 12px. Measured in Chromium on the real page: `font-size:1px`, `.05em`, `transform:scale(.05)`,
# `zoom:.05` and `font-size-adjust:.01` each leave lines 0 to 1px high.
MIN_TEXT_PX = 9.0
_MEDIUM_PX = 16.0
_ABS_SIZE_PX = {"xx-small": 9.0, "x-small": 10.0, "small": 13.0, "medium": 16.0, "large": 18.0,
                "x-large": 24.0, "xx-large": 32.0, "xxx-large": 48.0}
# `font: caption` and friends take the system's UI font; Chromium on Linux gave 16px. 13px is
# what other systems use, the smaller guess.
_SYSTEM_FONTS = {"caption", "icon", "menu", "message-box", "small-caption", "status-bar"}
_SYSTEM_FONT_PX = "13px"
# Elements the browser's own style sheet gives `font-size: smaller`: nested ones add up.
_UA_SMALLER = {"small", "sub", "sup"}
_UA_WHERE = "the browser's own style for"
# Font-relative units as a share of the font size (typical fonts; the check is approximate).
_FONT_UNIT_SHARE = {"em": 1.0, "ex": 0.5, "ch": 0.5, "cap": 0.7, "ic": 1.0, "lh": 1.2}
# `font-size-adjust` sets one of the font's measurements to this share of the font size; a
# typical font's own share, so the glyphs scale by (value / share).
_ADJUST_SHARE = {"ex-height": 0.5, "cap-height": 0.7, "ch-width": 0.5, "ic-width": 1.0,
                 "ic-height": 1.0}
_ANGLE_UNITS = {"deg", "grad", "rad", "turn"}
_DROPPED = "dropped"   # a value the browser throws away: it changes nothing
_UNKNOWN = "unknown"   # a value this check can't work out: it counts as too small


def _font_shorthand_size(value: str) -> str | None:
    """The font-size a `font` shorthand sets, or None if the browser would drop it.

    `font: [style] [variant] [weight] [stretch] <size>[/<line-height>] <family>`: the size is the
    first part that is a length, a percentage, a size keyword or a calc(); a bare number is a
    weight (`700`), except `0`."""
    v = value.strip()
    if v in ("inherit", "unset", "initial", "revert", "revert-layer"):
        return v
    if v in _SYSTEM_FONTS:
        return _SYSTEM_FONT_PX
    for token in _split_top(v, " "):
        token = token.strip()
        if token == "/":
            continue
        head = (_split_top(token, "/") or [""])[0].strip()
        if head in _ABS_SIZE_PX or head in ("smaller", "larger", "math"):
            return head
        n = _number(head)
        if n is not None:
            if n[1] in _ANGLE_UNITS or (n[1] == "" and n[0] != 0):
                continue  # `oblique 10deg`, a weight
            return head
        if re.fullmatch(r"([a-z-]+)\(.*\)", head, re.S) and head.split("(")[0] in _MATH_FUNCS:
            return head
        if token.startswith(("'", '"')):
            return None  # reached the family without a size
    return None


def _font_size_px(value: str, parent: float, root: float, viewport: tuple[int, int]):
    """The px size `font-size: value` gives, from the parent's and the root's size; or
    `_DROPPED` (the browser ignores it) or `_UNKNOWN` (this check can't work it out)."""
    v = value.strip()
    if v in _ABS_SIZE_PX:
        return _ABS_SIZE_PX[v]
    if v == "smaller":
        return parent / 1.2
    if v == "larger":
        return parent * 1.2
    if v in ("math", "revert", "revert-layer"):
        return parent  # no default size for footer text: it takes the parent's
    if v == "initial":
        return _MEDIUM_PX
    n = _number(v)
    if n is not None and n[1] == "" and n[0] != 0:
        return _DROPPED  # a bare number is not a size
    if n is None and not re.fullmatch(r"([a-z-]+)\(.*\)", v, re.S):
        return _DROPPED  # an unknown word
    factors = _factors(*viewport)
    for unit in ("cqw", "cqi"):
        factors[unit] = viewport[0] / 100
    for unit in ("cqh", "cqb"):
        factors[unit] = viewport[1] / 100
    factors["cqmin"], factors["cqmax"] = factors["vmin"], factors["vmax"]
    factors["%"] = parent / 100
    for unit, share in _FONT_UNIT_SHARE.items():
        factors[unit] = parent * share
        factors["r" + unit] = root * share
    try:
        px = _math_eval(v, factors)
    except (_MathError, OverflowError, ValueError, RecursionError):
        return _UNKNOWN if "(" in v else _DROPPED
    if px < 0:
        return _DROPPED if n is not None else 0.0  # calc() clamps; a plain negative is invalid
    return px


# The spacing floor and ceiling (v7), as shares of the text's own font size. Measured in
# Chromium on the real page: at -0.1em the disclaimer is tight but reads; at -0.2em letters run
# into each other and can't be read, and at -1em every letter sits in one spot (pushed off the
# left edge). Up to 1em apart the words still read; at 2em each line is a few loose letters, and
# at 3em the longest words run off a phone screen (which the site clips). Words pushed together
# by `word-spacing` under -0.1em run into one another ("workonthisnetwork").
MIN_SPACING_EM = -0.1
MAX_LETTER_SPACING_EM = 1.0


def _spacing_px(value: str, owner_px: float, text_px: float, root: float,
                viewport: tuple[int, int]):
    """The px `letter-spacing`/`word-spacing: value` adds at the text, or `_DROPPED` (the browser
    ignores it) or `_UNKNOWN` (this check can't work it out).

    `em` (and `ex`, `ch`...) count from the font size of the element that sets it (the browser
    turns them into px there, and that px is what is inherited); `%` stays a share and counts
    from the text's own font size, as Chromium shows in its computed style ("-10%")."""
    v = value.strip()
    if v in ("normal", "initial", "revert", "revert-layer"):
        return 0.0
    n = _number(v)
    if n is not None and n[1] == "" and n[0] != 0:
        return _DROPPED  # a bare number is not a length
    if n is None and not re.fullmatch(r"([a-z-]+)\(.*\)", v, re.S):
        return _DROPPED  # an unknown word
    factors = _factors(*viewport)
    for unit in ("cqw", "cqi"):
        factors[unit] = viewport[0] / 100
    for unit in ("cqh", "cqb"):
        factors[unit] = viewport[1] / 100
    factors["cqmin"], factors["cqmax"] = factors["vmin"], factors["vmax"]
    factors["%"] = text_px / 100
    for unit, share in _FONT_UNIT_SHARE.items():
        factors[unit] = owner_px * share
        factors["r" + unit] = root * share
    try:
        return _math_eval(v, factors)
    except (_MathError, OverflowError, ValueError, RecursionError):
        return _UNKNOWN if "(" in v else _DROPPED


def _ratio(arg: str) -> float | None:
    """A scale factor written as a number or a percentage; None if it can't be read."""
    amounts = _amounts(arg)
    if len(amounts) != 1 or amounts[0][1] not in ("", "%"):
        return None
    n, unit = amounts[0]
    return n / 100 if unit == "%" else n


def _scale_factor(prop: str, value: str):
    """How much this `transform`, `scale` or `zoom` shrinks what's inside (the smaller of the
    two axes, as a positive factor), or `_UNKNOWN`."""
    v = value.strip()
    if prop == "zoom":
        if v in ("normal", "reset", "initial", "unset", "inherit", "revert", "revert-layer"):
            return 1.0
        r = _ratio(v)
        if r is None:
            return _UNKNOWN if "(" in v else 1.0
        return 1.0 if r <= 0 else r   # Chromium treats `zoom:0` as 1; a negative is invalid
    if prop == "scale":
        parts = _values(v)
        if v in ("none", "initial", "unset", "inherit", "revert", "revert-layer") or not parts:
            return 1.0
        ratios = [_ratio(a) for a in parts[:2]]
        if any(r is None for r in ratios):
            return _UNKNOWN
        return min(abs(r) for r in ratios)
    m = _transform_matrix("transform", v)   # v8: every function, 3D included
    if m == _UNKNOWN:
        return _UNKNOWN
    f = _flatten(m)
    return 0.0 if f == _BEHIND else f


def _adjust_factor(value: str):
    """How much `font-size-adjust: value` scales the glyphs (approximate), or `_UNKNOWN`."""
    parts = _values(value.strip())
    if not parts or parts[-1] in ("none", "from-font", "initial", "revert", "revert-layer"):
        return 1.0
    metric = parts[0] if len(parts) == 2 else "ex-height"
    if metric not in _ADJUST_SHARE or len(parts) > 2:
        return 1.0  # invalid: dropped
    amounts = _amounts(parts[-1])
    if len(amounts) != 1 or amounts[0][1] != "":
        return _UNKNOWN if "(" in parts[-1] else 1.0
    n = amounts[0][0]
    return 1.0 if n < 0 else n / _ADJUST_SHARE[metric]


# ------------------------------------------------------------------ 3D transforms (v8)


# What `_transform_matrix` and `_flatten` give for a transform that puts the element behind
# the viewer (a point at or past the perspective's eye): the browser draws nothing.
_BEHIND = "behind"
MAX_3D_COMBOS = 4096


def _identity() -> list[list[float]]:
    return [[1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]


def _mat_mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def _mat_inverse(m: list[list[float]]) -> list[list[float]] | None:
    """The inverse of a 4x4 matrix (Gauss-Jordan), or None when it has none."""
    a = [row[:] + [1.0 if r == c else 0.0 for c in range(4)] for r, row in enumerate(m)]
    for col in range(4):
        pivot = max(range(col, 4), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            return None
        a[col], a[pivot] = a[pivot], a[col]
        p = a[col][col]
        a[col] = [x / p for x in a[col]]
        for r in range(4):
            if r != col and a[r][col]:
                f = a[r][col]
                a[r] = [x - f * y for x, y in zip(a[r], a[col])]
    return [row[4:] for row in a]


def _top_functions(value: str) -> list[tuple[str, list[str]]] | None:
    """(name, arguments) for each top-level function in a transform list, in order; None when
    something other than functions is there (the browser drops such a value)."""
    out, i, v = [], 0, value.strip()
    while i < len(v):
        m = re.compile(r"\s*([a-z][a-z0-9]*)\(").match(v, i)
        if not m:
            return None if v[i:].strip() else out
        depth, j = 1, m.end()
        while j < len(v) and depth:
            depth += {"(": 1, ")": -1}.get(v[j], 0)
            j += 1
        if depth:
            return None
        inner = v[m.end():j - 1]
        args = [a for part in _split_top(inner, ",") for a in _split_top(part, " ")]
        out.append((m.group(1), [a.strip() for a in args if a.strip()]))
        i = j
    return out


def _angle_deg(arg: str) -> float | None:
    amounts = _amounts(arg)
    if len(amounts) != 1:
        return None
    n, unit = amounts[0]
    if unit not in _ANGLES or (unit == "" and n != 0):
        return None
    return n * _ANGLES[unit]


def _length_px(arg: str, depth: bool = False):
    """A length in px. A share (`%`) of the box, or a unit that needs the page size, counts as 0
    across the screen (it moves, it doesn't shrink); along the depth axis (`depth=True`) it
    can't be worked out (`_UNKNOWN`). `em`/`rem` count as 16px."""
    amounts = _amounts(arg, px=True)
    if len(amounts) != 1:
        return _UNKNOWN if depth or not amounts else 0.0
    n, unit = amounts[0]
    if unit in _PX:
        return n * _PX[unit]
    if unit == "" and n == 0:
        return 0.0
    return _UNKNOWN if depth else 0.0


def _rotation(x: float, y: float, z: float, deg: float) -> list[list[float]]:
    """CSS `rotate3d(x, y, z, deg)`."""
    n = _math.sqrt(x * x + y * y + z * z)
    if n == 0:
        return _identity()
    x, y, z = x / n, y / n, z / n
    a = _math.radians(deg)
    c, s, t = _math.cos(a), _math.sin(a), 1 - _math.cos(a)
    return [[t * x * x + c, t * x * y - s * z, t * x * z + s * y, 0.0],
            [t * x * y + s * z, t * y * y + c, t * y * z - s * x, 0.0],
            [t * x * z - s * y, t * y * z + s * x, t * z * z + c, 0.0],
            [0.0, 0.0, 0.0, 1.0]]


def _perspective(d: float) -> list[list[float]]:
    m = _identity()
    m[3][2] = -1.0 / max(d, 1.0)  # Chromium treats a depth under 1px as 1px
    return m


def _translation(x: float, y: float, z: float) -> list[list[float]]:
    m = _identity()
    m[0][3], m[1][3], m[2][3] = x, y, z
    return m


def _scaling(x: float, y: float, z: float = 1.0) -> list[list[float]]:
    m = _identity()
    m[0][0], m[1][1], m[2][2] = x, y, z
    return m


def _function_matrix(name: str, args: list[str]):
    """One transform function as a 4x4 matrix, or `_UNKNOWN`."""
    if name in ("scale", "scalex", "scaley", "scalez", "scale3d"):
        nums = [_ratio(a) for a in args]
        if not nums or any(n is None for n in nums):
            return _UNKNOWN
        if name == "scale" and len(nums) in (1, 2):
            return _scaling(nums[0], nums[-1])
        if name == "scale3d" and len(nums) == 3:
            return _scaling(*nums)
        if len(nums) == 1 and name != "scale3d":
            return _scaling(*{"scalex": (nums[0], 1.0), "scaley": (1.0, nums[0]),
                              "scalez": (1.0, 1.0, nums[0])}[name])
        return _UNKNOWN
    if name in ("matrix", "matrix3d"):
        nums = [_ratio(a) for a in args]
        if any(n is None for n in nums):
            return _UNKNOWN
        if name == "matrix" and len(nums) == 6:
            a, b, c, d, e, f = nums
            return [[a, c, 0.0, e], [b, d, 0.0, f], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]
        if name == "matrix3d" and len(nums) == 16:
            return [[nums[c * 4 + r] for c in range(4)] for r in range(4)]  # column by column
        return _UNKNOWN
    if name in ("translate", "translatex", "translatey", "translatez", "translate3d"):
        want = {"translate": (1, 2), "translatex": (1,), "translatey": (1,), "translatez": (1,),
                "translate3d": (3,)}[name]
        if len(args) not in want:
            return _UNKNOWN
        if name == "translatez":
            parts = [None, None, args[0]]
        elif name == "translatey":
            parts = [None, args[0], None]
        else:
            parts = (args + [None, None])[:3]
        x, y = (_length_px(p) if p else 0.0 for p in parts[:2])
        z = _length_px(parts[2], depth=True) if parts[2] else 0.0
        if _UNKNOWN in (x, y, z):
            return _UNKNOWN
        return _translation(x, y, z)
    if name in ("rotate", "rotatez", "rotatex", "rotatey", "rotate3d"):
        if name == "rotate3d":
            if len(args) != 4:
                return _UNKNOWN
            axis = [_ratio(a) for a in args[:3]]
            if any(a is None for a in axis):
                return _UNKNOWN
        elif len(args) != 1:
            return _UNKNOWN
        else:
            axis = {"rotate": (0, 0, 1), "rotatez": (0, 0, 1), "rotatex": (1, 0, 0),
                    "rotatey": (0, 1, 0)}[name]
        deg = _angle_deg(args[-1])
        return _UNKNOWN if deg is None else _rotation(*axis, deg)
    if name in ("skew", "skewx", "skewy"):
        if not 1 <= len(args) <= (2 if name == "skew" else 1):
            return _UNKNOWN
        angles = [_angle_deg(a) for a in args]
        if any(a is None for a in angles):
            return _UNKNOWN
        ax, ay = {"skew": (angles[0], angles[-1] if len(angles) == 2 else 0.0),
                  "skewx": (angles[0], 0.0), "skewy": (0.0, angles[0])}[name]
        m = _identity()
        m[0][1], m[1][0] = _math.tan(_math.radians(ax)), _math.tan(_math.radians(ay))
        return m
    if name == "perspective":
        if len(args) != 1:
            return _UNKNOWN
        if args[0] == "none":
            return _identity()
        d = _length_px(args[0], depth=True)
        if d == _UNKNOWN or d < 0:
            return _UNKNOWN
        return _perspective(d)
    return _UNKNOWN


def _transform_matrix(prop: str, value: str):
    """The 4x4 matrix a `transform`, `translate`, `rotate` or `scale` value gives (about the
    element's centre), or `_UNKNOWN`. `none` and the CSS-wide words give the identity."""
    v = value.strip()
    if v in ("none", "initial", "unset", "inherit", "revert", "revert-layer", ""):
        return _identity()
    if prop == "transform":
        funcs = _top_functions(v)
        if funcs is None:
            return _UNKNOWN
        m = _identity()
        for name, args in funcs:
            f = _function_matrix(name, args)
            if f == _UNKNOWN:
                return _UNKNOWN
            m = _mat_mul(m, f)
        return m
    parts = _values(v)
    if prop == "translate":
        if not 1 <= len(parts) <= 3:
            return _UNKNOWN
        return _function_matrix("translate3d", (parts + ["0", "0"])[:3])
    if prop == "scale":
        if not 1 <= len(parts) <= 3:
            return _UNKNOWN
        return _function_matrix("scale3d", (parts + [parts[0], "1"])[:3] if len(parts) == 1
                                else (parts + ["1"])[:3])
    if prop == "rotate":
        if len(parts) == 1:
            return _function_matrix("rotate", parts)
        if len(parts) == 2:
            axis_word = next((p for p in parts if p in ("x", "y", "z")), None)
            if axis_word is None:
                return _UNKNOWN
            angle = [p for p in parts if p != axis_word][0]
            return _function_matrix("rotate" + axis_word, [angle])
        if len(parts) == 4:
            return _function_matrix("rotate3d", parts)
        return _UNKNOWN
    if prop == "perspective":  # the property, set on the parent
        return _function_matrix("perspective", [v])
    return _UNKNOWN


def _flatten(m: list[list[float]]):
    """How much the matrix shrinks text at the element's centre once drawn flat on the screen:
    the smaller of how far the two axes reach, times the sine of the angle left between them
    (a skew or a turn away from the viewer squashes the letters), or `_BEHIND` when the centre
    lands at or behind the viewer's eye, where the browser draws nothing."""
    w = m[3][3]
    if w <= 1e-9:
        return _BEHIND
    x0, y0 = m[0][3], m[1][3]
    ax, ay = (m[0][0] * w - x0 * m[3][0]) / (w * w), (m[1][0] * w - y0 * m[3][0]) / (w * w)
    bx, by = (m[0][1] * w - x0 * m[3][1]) / (w * w), (m[1][1] * w - y0 * m[3][1]) / (w * w)
    la, lb = _math.hypot(ax, ay), _math.hypot(bx, by)
    if la < 1e-12 or lb < 1e-12:
        return 0.0
    sine = abs(ax * by - ay * bx) / (la * lb)
    return min(la, lb) * sine


def _faces_away(m: list[list[float]]) -> bool:
    """Whether the element's back faces the viewer (what `backface-visibility:hidden` hides):
    Chromium's test, the inverse matrix's z-to-z entry below 0. A turn (`rotateY(180deg)`)
    shows the back; a mirror (`scaleX(-1)`) doesn't."""
    inv = _mat_inverse(m)
    return inv is not None and inv[2][2] < 0


# ------------------------------------------------------------------ selectors

def _unescape(ident: str) -> str:
    def one(m: re.Match) -> str:
        if m.group(1):
            try:
                return chr(int(m.group(1), 16))
            except (ValueError, OverflowError):
                return "\ufffd"
        return m.group(2)
    return re.sub(r"\\(?:([0-9a-fA-F]{1,6})[ \t\n\f]?|(.))", one, ident)


_ESC = r"\\(?:[0-9a-fA-F]{1,6}[ \t\n\f]?|.)"  # a hex escape takes one space after it
_IDENT = rf"-?(?:[_a-zA-Z\u0080-\U0010ffff]|{_ESC})(?:[-\w\u0080-\U0010ffff]|{_ESC})*"


def _parse_complex(sel: str) -> list | None:
    """[(combinator, [parts])], first combinator '', or None if it can't be read."""
    out: list = []
    i, n = 0, len(sel)
    comb = ""
    while i < n:
        ws = False
        while i < n and sel[i].isspace():
            i, ws = i + 1, True
        if i >= n:
            break
        if sel[i] in ">+~":
            comb = sel[i]
            i += 1
            continue
        if out and not comb:
            comb = " " if ws else ""
            if not comb:
                return None
        parts, i = _parse_compound(sel, i)
        if parts is None:
            return None
        out.append((comb if out else "", parts))
        comb = ""
    return out or None


def _parse_compound(sel: str, i: int) -> tuple[list | None, int]:
    parts: list = []
    n = len(sel)
    while i < n and not sel[i].isspace() and sel[i] not in ">+~":
        ch = sel[i]
        if ch == "*":
            if i + 1 < n and sel[i + 1] == "|":
                return None, i
            parts.append(("any",))
            i += 1
            continue
        if ch in "#.":
            m = re.compile(_IDENT).match(sel, i + 1)
            if not m:
                return None, i
            parts.append(("id" if ch == "#" else "class", _unescape(m.group(0))))
            i = m.end()
            continue
        if ch == "[":
            end, found = _scan(sel, i + 1, "]")
            if found is None:
                return None, i
            attr = _parse_attr(sel[i + 1:end])
            if attr is None:
                return None, i
            parts.append(attr)
            i = end + 1
            continue
        if ch == ":":
            element = sel.startswith("::", i)
            m = re.compile(_IDENT).match(sel, i + (2 if element else 1))
            if not m:
                return None, i
            name = _unescape(m.group(0)).lower()
            i = m.end()
            arg = None
            if i < n and sel[i] == "(":
                end, found = _scan(sel, i + 1, ")")
                if found is None:
                    return None, i
                arg = sel[i + 1:end]
                i = end + 1
            if element or name in ("before", "after", "first-line", "first-letter"):
                parts.append(("pseudo-element", name))
            else:
                parts.append(("pseudo", name, arg))
            continue
        m = re.compile(_IDENT).match(sel, i)
        if not m or (m.end() < n and sel[m.end()] == "|"):
            return None, i
        parts.append(("tag", _unescape(m.group(0)).lower()))
        i = m.end()
    return (parts or None), i


def _parse_attr(text: str) -> tuple | None:
    m = re.fullmatch(rf"\s*({_IDENT})\s*(?:([~|^$*]?=)\s*(?:\"((?:[^\"\\]|\\.)*)\"|'((?:[^'\\]|\\.)*)'"
                     rf"|({_IDENT}|[-\w]+))\s*([is])?)?\s*", text, re.I)
    if not m:
        return None
    value = next((g for g in (m.group(3), m.group(4), m.group(5)) if g is not None), None)
    return ("attr", _unescape(m.group(1)).lower(), m.group(2), None if value is None else _unescape(value),
            (m.group(6) or "").lower() == "i")


def _all(values) -> bool | None:
    result: bool | None = True
    for v in values:
        if v is False:
            return False
        if v is None:
            result = None
    return result


def _any(values) -> bool | None:
    result: bool | None = False
    for v in values:
        if v is True:
            return True
        if v is None:
            result = None
    return result


def _nth(arg: str, index: int) -> bool | None:
    a_b = arg.strip().lower().replace(" ", "")
    if " of " in arg.lower():
        return None
    if a_b == "odd":
        a, b = 2, 1
    elif a_b == "even":
        a, b = 2, 0
    else:
        m = re.fullmatch(r"([-+]?\d*)n([-+]\d+)?|([-+]?\d+)", a_b)
        if not m:
            return None
        if m.group(3) is not None:
            a, b = 0, int(m.group(3))
        else:
            a = {"": 1, "+": 1, "-": -1}.get(m.group(1), None)
            a = int(m.group(1)) if a is None else a
            b = int(m.group(2) or 0)
    if a == 0:
        return index == b
    return (index - b) % a == 0 and (index - b) // a >= 0


class _Selector:
    """One complex selector; `match(el)` is True, False or None (can't tell)."""

    def __init__(self, text: str) -> None:
        self.text = " ".join(text.split())
        self.parsed = _parse_complex(self.text)

    def match(self, el: _El, pseudo: str | None = None) -> bool | None:
        """Does it style el (pseudo=None), or el's `::before`/`::after` box (v9)?"""
        if self.parsed is None:
            return None
        if pseudo is not None:
            comb, parts = self.parsed[-1]
            if ("pseudo-element", pseudo) not in parts:
                return False
            rest = [p for p in parts if p != ("pseudo-element", pseudo)] or [("any",)]
            other = _Selector.__new__(_Selector)
            other.text, other.parsed = self.text, [*self.parsed[:-1], (comb, rest)]
            return other.match(el)
        memo: dict = {}
        return self._at(el, len(self.parsed) - 1, memo)

    def _at(self, el: _El, k: int, memo: dict) -> bool | None:
        key = (id(el), k)
        if key in memo:
            return memo[key]
        comb, parts = self.parsed[k]
        result = _compound(el, parts)
        if result is not False and k > 0:
            if comb == " ":
                candidates = list(el.ancestors())
            elif comb == ">":
                candidates = [p for p in [el.parent] if p is not None and p.tag != "#document"]
            else:
                sibs = el.parent.elements() if el.parent is not None else []
                before = sibs[:sibs.index(el)] if el in sibs else []
                candidates = before[-1:] if comb == "+" else before
            result = _all([result, _any(self._at(c, k - 1, memo) for c in candidates)])
        memo[key] = result
        return result


def _selector_list(text: str) -> list[_Selector]:
    return [_Selector(s) for s in _split_top(text, ",")]


def _compound(el: _El, parts: list) -> bool | None:
    return _all(_part(el, p) for p in parts)


def _part(el: _El, part: tuple) -> bool | None:
    kind = part[0]
    if kind == "any":
        return True
    if kind == "tag":
        return el.tag == part[1]
    if kind == "id":
        return el.attrs.get("id") == part[1]
    if kind == "class":
        return part[1] in el.attrs.get("class", "").split()
    if kind == "attr":
        _, name, op, want, fold = part
        if name not in el.attrs:
            return False
        if op is None:
            return True
        have = el.attrs[name]
        if fold:
            have, want = have.lower(), want.lower()
        if op == "=":
            return have == want
        if op == "~=":
            return want in have.split()
        if op == "|=":
            return have == want or have.startswith(want + "-")
        if not want:
            return False
        return {"^=": have.startswith(want), "$=": have.endswith(want), "*=": want in have}[op]
    if kind == "pseudo-element":
        # ::first-line/::first-letter style the element's own text; the rest style other boxes.
        return part[1] in ("first-line", "first-letter")
    return _pseudo(el, part[1], part[2])


def _pseudo(el: _El, name: str, arg: str | None) -> bool | None:
    parent = el.parent
    sibs = parent.elements() if parent is not None else [el]
    if name in _STATE_FALSE:
        return False
    if name == "root":
        return parent is not None and parent.tag == "#document"
    if name in ("not", "is", "where", "matches", "-webkit-any", "-moz-any") and arg is not None:
        found = _any(s.match(el) for s in _selector_list(arg))
        if name == "not":
            return None if found is None else not found
        return found
    if name in ("link", "any-link"):
        return el.tag in ("a", "area") and "href" in el.attrs
    if name == "defined":
        return True
    if name == "empty":
        return not any(isinstance(k, _El) or k for k in el.kids)
    same_type = [s for s in sibs if s.tag == el.tag]
    pos = {"first-child": (sibs, False), "last-child": (sibs, True), "only-child": (sibs, None),
           "first-of-type": (same_type, False), "last-of-type": (same_type, True),
           "only-of-type": (same_type, None)}
    if name in pos:
        group, last = pos[name]
        if last is None:
            return len(group) == 1
        return bool(group) and group[-1 if last else 0] is el
    nth = {"nth-child": (sibs, False), "nth-last-child": (sibs, True),
           "nth-of-type": (same_type, False), "nth-last-of-type": (same_type, True)}
    if name in nth and arg is not None:
        group, last = nth[name]
        index = (len(group) - group.index(el)) if last else group.index(el) + 1
        return _nth(arg, index)
    return None  # :has(), :lang(), :dir(), :checked, form states...: can't tell from here


# ------------------------------------------------------------------ the page's stylesheets

def _sheet_file(root: Path, page: str, href: str) -> tuple[Path | None, str | None]:
    href = href.strip()
    if re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:|//", href):
        return None, f"stylesheet {href[:80]!r} is on another site, so this check can't read it"
    path = unquote(href.split("#", 1)[0].split("?", 1)[0])
    base = root if path.startswith("/") else (root / page).parent
    target = (base / path.lstrip("/")).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError:
        return None, f"stylesheet {href[:80]!r} points outside the site folder"
    if not target.is_file():
        return None, f"stylesheet {href[:80]!r} isn't in the site folder, so this check can't read it"
    if target.stat().st_size > MAX_SHEET_BYTES:
        return None, f"stylesheet {href[:80]!r} is over {MAX_SHEET_BYTES // (1024 * 1024)} MiB"
    return target, None


def _inside(el: _El, tag: str) -> bool:
    return any(a.tag == tag for a in el.ancestors())


def page_rules(tree: _El, page: str, root: Path | None) -> tuple[list, list[str]]:
    """(rules, problems) for the stylesheets a page applies, in page order."""
    rules: list = []
    problems: list[str] = []
    for el in _walk(tree):
        if _inside(el, "template") or el.tag not in ("link", "style"):
            continue
        if _print_only(el.attrs.get("media", "")) or "disabled" in el.attrs:
            continue
        if el.tag == "style":
            _rules(_strip_comments(_text(el)), f"{page} <style>", rules, problems)
            continue
        rel = el.attrs.get("rel", "").lower().split()
        if "stylesheet" not in rel or "alternate" in rel:
            continue
        href = el.attrs.get("href", "")
        if root is None:
            continue  # library use without a site folder: only <style> blocks are read
        target, problem = _sheet_file(Path(root), page, href)
        if problem:
            problems.append(problem)
            continue
        css = target.read_text(encoding="utf-8", errors="replace")
        _rules(_strip_comments(css), href.split("?", 1)[0], rules, problems)
    compiled = [(_selector_list(sel), decls, source, sel) for sel, decls, source in rules]
    return compiled, problems


# ------------------------------------------------------------------ CSS variables

_UNSURE = "(a selector this check can't fully read, so it counts as matching)"
MAX_VAR_COMBOS = 256
MAX_VAR_DEPTH = 8
_TOO_MANY = "*too-many-variables*"


def _var_refs(value: str) -> list[tuple[int, int, str, str | None]]:
    """(start, end, name, fallback or None) for each outermost `var(...)` in value."""
    out = []
    i = 0
    while True:
        k = value.find("var(", i)
        if k < 0:
            return out
        if k > 0 and (value[k - 1].isalnum() or value[k - 1] in "-_\\"):
            i = k + 4
            continue
        depth, j, comma, quote = 1, k + 4, None, None
        while j < len(value) and depth:
            ch = value[j]
            if quote:
                quote = None if ch == quote else quote
            elif ch in "\"'":
                quote = ch
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 1 and comma is None:
                comma = j
            j += 1
        inner_end = j - 1 if depth == 0 else j  # an unclosed var( runs to the end, as in CSS
        name = value[k + 4:comma if comma is not None else inner_end].strip()
        fallback = value[comma + 1:inner_end].strip() if comma is not None else None
        out.append((k, j, name, fallback))
        i = j


# ------------------------------------------------------------------ what a visitor sees

class _Visibility:
    def __init__(self, rules: list) -> None:
        self.rules = rules
        self._raw: dict[int, list] = {}
        self._decls: dict[int, list] = {}
        self._hidden: dict[int, str | None] = {}
        self.reasons: list[str] = []  # why footer text was left out (style rules only)
        self.reason_texts: list[str] = []  # the text each reason left out, same order
        self._cache: dict = {}

    def raw_decls(self, el: _El) -> list[tuple[str, str, str]]:
        """(property, value as written, where it came from) for every style that applies or
        may apply, custom properties (`--x`) included."""
        key = id(el)
        if key not in self._raw:
            found = []
            if el.tag in _UA_SMALLER:  # the browser's own style sheet shrinks these (v6)
                found.append(("font-size", "smaller", f"{_UA_WHERE} <{el.tag}>"))
            for selectors, decls, source, text in self.rules:
                verdict = _any(s.match(el) for s in selectors)
                if verdict is False:
                    continue
                where = f"`{' '.join(text.split())[:80]}` in {source}"
                if verdict is None:
                    where += " " + _UNSURE
                found.extend((prop, value, where) for prop, value in decls)
            for prop, value in _declarations(el.attrs.get("style", "")):
                if _kept(prop):
                    found.append((prop, value, f"the inline style on <{el.tag}>"))
            self._raw[key] = found
        return self._raw[key]

    def custom(self, el: _El, name: str) -> tuple[list[tuple[str, str, _El]], bool]:
        """(the values custom property `name` may have at el, whether it may also be unset).

        Custom properties are inherited, so the nearest element that sets it decides; every
        value set there counts (no cascade is run). A setting from a selector this check can't
        fully read may not apply, so the search goes on up past it."""
        found: list[tuple[str, str, _El]] = []
        for e in [el, *el.ancestors()]:
            definite = unset_here = False
            for prop, value, where in self.raw_decls(e):
                if prop != name or value in ("inherit", "unset"):
                    continue
                if value in ("initial", "revert", "revert-layer"):
                    unset_here = True  # no value here: the fallback is used
                else:
                    found.append((value, where, e))
                if _UNSURE not in where:
                    definite = True
            if definite:
                return found, unset_here
        return found, True

    def resolve(self, el: _El, value: str, depth: int = 0) -> list[tuple[str | None, list[str]]]:
        """Every value `value` may come to at el once its var()s are filled in, with notes on
        where each variable was set. None means the browser drops the declaration (a variable
        set nowhere, with no fallback). Raises OverflowError past MAX_VAR_COMBOS."""
        refs = _var_refs(value)
        if not refs:
            return [(value, [])]
        if depth > MAX_VAR_DEPTH:
            return [(None, ["variables nested too deep"])]  # a loop: the browser drops it
        choices = []
        for _start, _end, name, fallback in refs:
            options: list[tuple[str | None, list[str]]] = []
            found, maybe_unset = self.custom(el, name) if name.startswith("--") else ([], True)
            for cvalue, where, owner in found:
                for v, notes in self.resolve(owner, cvalue, depth + 1):
                    options.append((v, [f"{name}:{cvalue} from {where}", *notes]))
            if maybe_unset:
                if fallback is not None:
                    for v, notes in self.resolve(el, fallback, depth + 1):
                        options.append((v, [f"the fallback in var({name}, {fallback})", *notes]))
                else:
                    options.append((None, [f"{name} not set"]))
            choices.append(options)
        total = 1
        for options in choices:
            total *= max(len(options), 1)
        if total > MAX_VAR_COMBOS:
            raise OverflowError(total)
        out = []
        for combo in itertools.product(*choices):
            if any(v is None for v, _ in combo):
                out.append((None, [n for _, notes in combo for n in notes]))
                continue
            text, last = [], 0
            for (start, end, _name, _fb), (v, _notes) in zip(refs, combo):
                text.append(value[last:start])
                text.append(v)
                last = end
            text.append(value[last:])
            out.append(("".join(text).strip(), [n for _, notes in combo for n in notes]))
        return out

    def decls(self, el: _El) -> list[tuple[str, str, str]]:
        """(property, value, where it came from) for every style that applies or may apply,
        with CSS variables filled in (one entry for each value a variable may take)."""
        key = id(el)
        if key not in self._decls:
            self._decls[key] = self._fill(el, self.raw_decls(el))
        return self._decls[key]

    def _fill(self, el: _El, raw: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
        """raw declarations with CSS variables filled in from el and its ancestors."""
        found = []
        for prop, value, where in raw:
            if prop.startswith("--"):
                continue
            if "var(" not in value:
                found.append((prop, value, where))
                continue
            try:
                options = self.resolve(el, value)
            except (OverflowError, RecursionError):
                found.append((_TOO_MANY, f"{prop}:{value}", where))
                continue
            for v, notes in options:
                if v is None:
                    continue  # dropped by the browser: hides nothing
                note = f"written {prop}:{value}" + (f", with {', '.join(notes)}" if notes else "")
                found.append((prop, v, f"{where} ({note})"))
        # the `font` shorthand always sets the size too (v6): read it as a font-size
        for prop, value, where in list(found):
            if prop == "font":
                size = _font_shorthand_size(value)
                if size is not None:
                    found.append(("font-size", size, f"{where} (the size in font:{value})"))
        return found

    def element_hidden(self, el: _El) -> str | None:
        """Why el (and everything in it) is hidden, or None. Style rules only."""
        key = id(el)
        if key not in self._hidden:
            why = None
            for prop, value, where in self.decls(el):
                if prop == _TOO_MANY:
                    why = (f"{value} from {where} uses more than {MAX_VAR_COMBOS} combinations of "
                           "CSS variables to check, so it counts as hidden")
                    break
                if prop in _SUBTREE_PROPS and _subtree_hides(prop, value):
                    why = f"{prop}:{value} from {where}"
                    if prop == "filter":
                        why += f" ({_filter_hides(value)})"
                    break
            if why is None:
                why = _box_hides(self.decls(el))
            if why is None and el.tag != "#document":
                why = self.turned_away(el)
            self._hidden[key] = why
        return self._hidden[key]

    def text_hidden(self, parent: _El) -> str | None:
        """Why text directly inside `parent` is hidden by an inherited style, or None."""
        for prop in sorted(_INHERITED_PROPS):
            for el in [parent, *parent.ancestors()]:
                verdicts = [(_inherited_verdict(prop, v), v, w) for p, v, w in self.decls(el) if p == prop]
                hide = next(((v, w) for verdict, v, w in verdicts if verdict == "hide"), None)
                if hide:
                    return f"{prop}:{hide[0]} from {hide[1]}"
                if any(verdict == "show" for verdict, _, _ in verdicts):
                    break
        return None

    # ---------------------------------------------------------- the contrast floor (v5)

    def _inherited(self, el: _El, prop: str) -> tuple[list[tuple[str, str, _El]], bool]:
        """(every value an inherited property may have at el, whether it may be set nowhere).
        The nearest element that sets it decides; every value set there counts."""
        found: list[tuple[str, str, _El]] = []
        for e in [el, *el.ancestors()]:
            definite = False
            for p, value, where in self.decls(e):
                if p != prop or value.strip().lower() in ("inherit", "unset"):
                    continue
                found.append((value, where, e))
                if _UNSURE not in where:
                    definite = True
            if definite:
                return found, False
        return found, True

    def _colors(self, el: _El | None) -> list[tuple[tuple | None, str]]:
        """Every `color` the text at el may have, as (colour or None if unreadable, note)."""
        if el is None or el.tag == "#document":
            return [(_BLACK, "the browser's default text colour (black)")]
        key = ("color", id(el))
        if key not in self._cache:
            out: list[tuple[tuple | None, str]] = []
            found, maybe_unset = self._inherited(el, "color")
            for value, where, owner in found:
                low = value.strip().lower()
                note = f"color:{value} from {where}"
                if low == "initial":
                    out.append((_BLACK, note))
                elif low in ("revert", "revert-layer"):
                    out.extend(self._colors(owner.parent))
                elif "currentcolor" in low:
                    for parent_color, pnote in self._colors(owner.parent):
                        c = css_color.parse(value, parent_color) if parent_color else None
                        out.append((c, f"{note}, with currentcolor from {pnote}"))
                else:
                    out.append((css_color.parse(value), note))
            if maybe_unset:
                out.append((_BLACK, "the browser's default text colour (black)"))
            self._cache[key] = out
        return self._cache[key]

    def _text_colors(self, el: _El) -> list[tuple[tuple | None, str]]:
        """What the text is painted in: `-webkit-text-fill-color` when set (every browser
        paints with it instead of `color`), otherwise `color`."""
        colors = self._colors(el)
        found, maybe_unset = self._inherited(el, "-webkit-text-fill-color")
        out: list[tuple[tuple | None, str]] = []
        for value, where, _owner in found:
            low = value.strip().lower()
            note = f"-webkit-text-fill-color:{value} from {where}"
            if low in ("currentcolor", "initial", "revert", "revert-layer"):
                out.extend(colors)
            elif "currentcolor" in low:
                out.extend((css_color.parse(value, c) if c else None, f"{note}, with {cnote}")
                           for c, cnote in colors)
            else:
                out.append((css_color.parse(value), note))
        if maybe_unset:
            out.extend(colors)
        return out

    def _paint(self, prop: str, value: str, el: _El) -> list[tuple[tuple | None, str]]:
        """The colours a background declaration may put behind the text; [] for none."""
        low = value.strip().lower()
        if low in ("none", "transparent", "initial", "unset", "inherit", "revert", "revert-layer", ""):
            return []
        if prop == "background-color":
            if "currentcolor" in low:
                return [(css_color.parse(value, c) if c else None, f", with {n}") for c, n in self._colors(el)]
            return [(css_color.parse(value), "")]
        out: list[tuple[tuple | None, str]] = []
        layers = _split_top(low, ",")
        for i, layer in enumerate(layers):
            for token in (t.strip() for t in _split_top(layer, " ") if t.strip()):
                fn = re.match(r"([a-z-]+)\(", token)
                name = fn.group(1) if fn else None
                if name and _GRADIENT.fullmatch(name):
                    out.extend(_gradient_colors(token))
                elif name and name not in _COLOR_FUNCS:
                    if name in _NOT_IMAGES:
                        continue  # a size or position worked out with calc() and the like
                    out.append((None, f" (an image: {token[:60]})"))
                elif i == len(layers) - 1 and (name or token in css_color.NAMED or token.startswith("#")
                                               or token in ("currentcolor", "transparent")):
                    if token == "currentcolor":
                        out.extend((c, f", with {n}") for c, n in self._colors(el))
                    else:
                        out.append((css_color.parse(token), ""))
        return [(c, n) for c, n in out if c is None or c[3] > 0]

    def _backdrops(self, el: _El | None) -> list[tuple[tuple | None, str, _El | None]]:
        """Every opaque colour that may sit behind text at el, as (colour or None if this
        check can't tell, note, the element that paints it or None for the page itself)."""
        if el is None or el.tag == "#document":
            return [(_WHITE, "the browser's default white page", None)]
        key = ("bg", id(el))
        if key in self._cache:
            return self._cache[key]
        out: list[tuple[tuple | None, str, _El | None]] = []
        definite = False
        for prop, value, where in self.decls(el):
            if prop not in _PAINT_PROPS:
                continue
            if _UNSURE not in where:
                definite = True
            note = f"{prop}:{value} from {where}"
            layers = self._paint(prop, value, el)
            if not layers:
                out.extend(self._backdrops(el.parent))
            for c, extra in layers:
                if c is None:
                    out.append((None, note + extra, el))
                elif c[3] >= 1:
                    out.append((c, note + extra, el))
                else:
                    for back, bnote, _owner in self._backdrops(el.parent):
                        if back is None:
                            out.append((None, bnote, _owner))
                        else:
                            out.append((css_color.over(c, back), f"{note}{extra}, over {bnote}", el))
        if not definite:
            out.extend(self._backdrops(el.parent))
        seen, unique = set(), []
        for c, note, owner in out:
            k = (css_color.hex_of(c) if c else note, id(owner))
            if k not in seen:
                seen.add(k)
                unique.append((c, note, owner))
        self._cache[key] = unique
        return unique

    def _effects(self, el: _El) -> list[tuple[list, float, str]]:
        """(filter functions, opacity, note) for each way el's own `filter` and `opacity` may
        come out, the no-effect case included."""
        filters: list[tuple[list, str]] = [([], "")]
        alphas: list[tuple[float, str]] = [(1.0, "")]
        for prop, value, where in self.decls(el):
            if prop == "filter":
                ops = _filter_ops(value)
                if isinstance(ops, list) and ops:
                    filters.append(([o for o in ops if o[0] != "blur"], f"filter:{value} from {where}"))
            elif prop == "opacity":
                for n, unit in _amounts(value):
                    if unit in ("", "%"):
                        a = n / 100 if unit == "%" else n
                        if a < 1:
                            alphas.append((max(a, 0.0), f"opacity:{value} from {where}"))
        return [(ops, a, "; ".join(x for x in (fn, an) if x))
                for (ops, fn), (a, an) in itertools.product(filters, alphas)]

    def text_faint(self, parent: _El) -> str | None:
        """Why text directly inside `parent` is too faint to read, or None: its colour, after
        every filter and opacity on the way up, against what sits behind it, below
        `MIN_CONTRAST` for any combination the styles allow (it leans to "hidden")."""
        key = ("faint", id(parent))
        if key in self._cache:
            return self._cache[key]
        why = self._faint(parent)
        self._cache[key] = why
        return why

    def _faint(self, parent: _El) -> str | None:
        chain = [parent, *parent.ancestors()]
        for e in chain:
            for prop, value, where in self.decls(e):
                if prop == _TOO_MANY and value.split(":", 1)[0] in _COLOR_PROPS:
                    return (f"{value} from {where} uses more than {MAX_VAR_COMBOS} combinations of CSS "
                            "variables to check, so it counts as hidden")
        texts = self._text_colors(parent)
        for c, note in texts:
            if c is None:
                return f"{note}: a colour this check can't read, so it counts as hidden"
        backs = self._backdrops(parent)
        for c, note, _owner in backs:
            if c is None:
                return f"{note}: this check can't tell what colour is behind the text, so it counts as hidden"
        effects = [self._effects(e) for e in chain]
        total = len(texts) * len(backs)
        for options in effects:
            total *= len(options)
        if total > MAX_COLOR_COMBOS:
            return (f"its colours, backgrounds and filters make more than {MAX_COLOR_COMBOS} "
                    "combinations to check, so it counts as hidden")
        worst = None
        for combo in itertools.product(*effects):
            for text, tnote in texts:
                for back, bnote, owner in backs:
                    group = set()  # elements whose filter covers the background as well
                    if owner is not None and owner.tag not in ("html", "body"):
                        group = {id(owner), *(id(a) for a in owner.ancestors())}
                    t, b = text, back
                    for e, (ops, alpha, _n) in zip(chain, combo):
                        t = css_color.apply_filter(t, ops)
                        t = (*t[:3], t[3] * alpha)
                        if id(e) in group:
                            b = css_color.apply_filter(b, ops)
                    b = (*b[:3], 1.0)
                    seen = css_color.over(t, b)
                    ratio = round(css_color.contrast(seen, b), 2)
                    if worst is None or ratio < worst[0]:
                        notes = [n for (_o, _a, n) in combo if n]
                        worst = (ratio, seen, b, tnote, bnote, notes)
        if worst is None or worst[0] >= MIN_CONTRAST:
            return None
        ratio, seen, back, tnote, bnote, notes = worst
        extra = "".join(f"; {n}" for n in notes)
        return (f"too faint to read: text {css_color.hex_of(seen)} on {css_color.hex_of(back)} is "
                f"{ratio:g}:1, needs {MIN_CONTRAST:g}:1 ({tnote}; on {bnote}{extra})")


    # ---------------------------------------------------------- the size floor (v6)

    def _root(self, el: _El) -> _El:
        while el.parent is not None and el.parent.tag != "#document":
            el = el.parent
        return el

    def _font_px(self, el: _El | None, viewport: tuple[int, int],
                 largest: bool = False) -> tuple[float, list[str]]:
        """The smallest font size, in px, any matching rules can give el, with the rules; the
        largest with `largest=True` (v7: an `em` spacing counts from it), infinite when one of
        them can't be worked out."""
        if el is None or el.tag == "#document":
            return _MEDIUM_PX, []
        worse = (lambda a, b: a > b) if largest else (lambda a, b: a < b)
        key = ("fpx", id(el), viewport, largest)
        if key in self._cache:
            return self._cache[key]
        self._cache[key] = (_MEDIUM_PX, [])  # a guard; finished below
        best: tuple[float, list[str]] | None = None
        found, maybe_unset = self._inherited(el, "font-size")
        # the browser's own style is the weakest: a page rule that surely applies replaces it
        authored = {id(o) for _v, w, o in found if not w.startswith(_UA_WHERE) and _UNSURE not in w}
        found = [f for f in found if not (f[1].startswith(_UA_WHERE) and id(f[2]) in authored)]
        root = self._root(el)
        for value, where, owner in found:
            parent_px, parent_notes = self._font_px(owner.parent, viewport, largest)
            root_px = _MEDIUM_PX if owner is root else self._font_px(root, viewport, largest)[0]
            px = _font_size_px(value, parent_px, root_px, viewport)
            note = f"font-size:{value} from {where}"
            if px == _DROPPED:
                option = (parent_px, parent_notes)
            elif px == _UNKNOWN:
                option = (float("inf") if largest else 0.0, [f"{note}: a size this check can't work out"])
            else:
                num = _number(value)
                relative = not (value in _ABS_SIZE_PX or (num is not None and num[1] in _ABS_FONT_UNITS))
                option = (px, [note, *(parent_notes if relative else [])])
            if best is None or worse(option[0], best[0]):
                best = option
        if maybe_unset and (best is None or worse(_MEDIUM_PX, best[0])):
            best = (_MEDIUM_PX, [])
        self._cache[key] = best or (_MEDIUM_PX, [])
        return self._cache[key]

    def _turns(self, el: _El) -> list[tuple[object, list[str]]] | str:
        """(matrix, rules) for every combination of the parent's `perspective` and el's
        `translate`, `rotate`, `scale` and `transform` the styles allow (each may also be
        unset), applied in the browser's order; the matrix is `_UNKNOWN` when a value can't be
        worked out. A message instead when there are more than `MAX_3D_COMBOS` (v8)."""
        key = ("turns", id(el))
        if key in self._cache:
            return self._cache[key]
        decls = self.decls(el)
        options = []
        parent = el.parent if el.parent is not None and el.parent.tag != "#document" else None
        groups = [("perspective", self.decls(parent) if parent is not None else [], " (on the parent)")]
        groups += [(p, decls, "") for p in ("translate", "rotate", "scale", "transform")]
        for prop, source, suffix in groups:
            opts = [(None, None)]
            for p, value, where in source:
                if p == prop and value.strip() not in ("none", "inherit", "unset", "initial"):
                    opts.append((_transform_matrix(prop, value), f"{prop}:{value} from {where}{suffix}"))
            options.append(opts)
        count = 1
        for opts in options:
            count *= len(opts)
        if count > MAX_3D_COMBOS:
            out = (f"its transforms allow more than {MAX_3D_COMBOS} combinations to check, so "
                   "they count as hidden")
        else:
            out = []
            for combo in itertools.product(*options):
                m, notes = _identity(), []
                for part, note in combo:
                    if part is None:
                        continue
                    notes.append(note)
                    m = _UNKNOWN if (m == _UNKNOWN or part == _UNKNOWN) else _mat_mul(m, part)
                if notes and not (len(notes) == 1 and combo[0][0] is not None):
                    out.append((m, notes))  # a perspective alone, with no transform, does nothing
        self._cache[key] = out
        return out

    def turned_away(self, el: _El) -> str | None:
        """Why a 3D transform hides el and everything in it, or None (v8): its centre is put at
        or behind the viewer's eye (`perspective` with `translateZ()` toward the viewer), or
        `backface-visibility:hidden` with its back turned to the viewer (`rotateY(180deg)`)."""
        turns = self._turns(el)
        if isinstance(turns, str):
            return turns
        backface = [w for p, v, w in self.decls(el) if p == "backface-visibility" and v.strip() == "hidden"]
        for m, notes in turns:
            if m == _UNKNOWN:
                continue
            if _flatten(m) == _BEHIND:
                return f"{'; '.join(notes)}: that puts it behind the viewer, where the browser draws nothing"
            if backface and _faces_away(m):
                return (f"{'; '.join(notes)} turns its back to the viewer, and "
                        f"backface-visibility:hidden from {backface[0]} hides a turned-away back")
        return None

    def _shrink(self, el: _El) -> tuple[float, list[str]]:
        """How much `transform` (3D included, v8), `translate`, `rotate`, `scale` and the
        parent's `perspective`, and `zoom`, on el and above it, and an inherited
        `font-size-adjust`, shrink its text: the product of the smallest each may give."""
        factor, notes = 1.0, []
        for e in [el, *el.ancestors()]:
            if e.tag == "#document":
                continue
            turns = self._turns(e)
            smallest = (1.0, "")
            if isinstance(turns, str):
                smallest = (0.0, turns)
            else:
                for m, rules in turns:
                    f = _UNKNOWN if m == _UNKNOWN else _flatten(m)
                    if f == _BEHIND:
                        continue  # `turned_away` reports it
                    if f == _UNKNOWN:
                        f, why = 0.0, f"{'; '.join(rules)}: a transform this check can't work out"
                    else:
                        why = "; ".join(rules)
                    if f < smallest[0]:
                        smallest = (f, why)
            zooms = []
            for prop, value, where in self.decls(e):
                if prop == "zoom":
                    f = _scale_factor(prop, value)
                    why = f"{prop}:{value} from {where}"
                    zooms.append((0.0, f"{why}: a scale this check can't work out") if f == _UNKNOWN
                                 else (f, why))
            if smallest[0] < 1.0:
                factor *= smallest[0]
                notes.append(smallest[1])
            z = min(zooms, default=(1.0, ""), key=lambda t: t[0])
            if z[0] < 1.0:
                factor *= z[0]
                notes.append(z[1])
        found, maybe_unset = self._inherited(el, "font-size-adjust")
        smallest = (1.0, "")
        for value, where, _owner in found:
            f = _adjust_factor(value)
            if f == _UNKNOWN:
                f, why = 0.0, f"font-size-adjust:{value} from {where}: a value this check can't work out"
            else:
                why = f"font-size-adjust:{value} from {where}"
            if f < smallest[0]:
                smallest = (f, why)
        if smallest[0] < 1.0:
            factor *= smallest[0]
            notes.append(smallest[1])
        return factor, notes

    def text_tiny(self, parent: _El) -> str | None:
        """Why text directly inside `parent` comes out too small to read, or None: its font
        size (the `font` shorthand, `em`, `%`, `smaller`, `calc()` and viewport units worked
        out at both page widths), times every `transform` scale, `scale` and `zoom` on the way
        up and `font-size-adjust`, under `MIN_TEXT_PX` for any combination the styles allow."""
        key = ("tiny", id(parent))
        if key in self._cache:
            return self._cache[key]
        factor, shrink_notes = self._shrink(parent)
        why = None
        for viewport in _VIEWPORTS:
            px, notes = self._font_px(parent, viewport)
            seen = px * factor
            if seen < MIN_TEXT_PX:
                rules = [*notes, *shrink_notes] or ["the browser's default size"]
                why = (f"too small to read: the text comes out about {seen:.2g}px on a "
                       f"{viewport[0]}px-wide screen, needs {MIN_TEXT_PX:g}px ({'; '.join(rules)})")
                break
        self._cache[key] = why
        return why


    # ---------------------------------------------------------- letters piled up or pulled apart (v7)

    def _spacings(self, el: _El | None, prop: str, viewport: tuple[int, int],
                  text_px: float) -> list[tuple[float | None, list[str]]]:
        """Every px amount inherited `prop` (`letter-spacing`/`word-spacing`) may add at text
        whose font size is `text_px`, with the rules; None for one this check can't work out."""
        if el is None or el.tag == "#document":
            return [(0.0, [])]
        found, maybe_unset = self._inherited(el, prop)
        out: list[tuple[float | None, list[str]]] = []
        root = self._root(el)
        for value, where, owner in found:
            # an `em` amount counts from the largest font size the element may have: the
            # biggest pile (or gap) any matching rules allow
            owner_px = self._font_px(owner, viewport, largest=True)[0]
            root_px = _MEDIUM_PX if owner is root else self._font_px(root, viewport, largest=True)[0]
            note = f"{prop}:{value} from {where}"
            if owner_px == float("inf") or root_px == float("inf"):
                if re.search(r"\d(r?(em|ex|ch|cap|ic|lh))\b", value):
                    out.append((None, [f"{note}, from a font size this check can't work out"]))
                    continue
                owner_px = root_px = _MEDIUM_PX  # not used: the amount has no font units
            px = _spacing_px(value, owner_px, text_px, root_px, viewport)
            if px == _DROPPED:
                out.extend(self._spacings(owner.parent, prop, viewport, text_px))
            elif px == _UNKNOWN:
                out.append((None, [f"{note}: an amount this check can't work out"]))
            else:
                num = _number(value)
                if num is not None and num[1] in _FONT_UNIT_SHARE and owner_px != text_px:
                    note += f" ({num[0]:g}{num[1]} of that element's {owner_px:.3g}px font)"
                out.append((px, [note]))
        if maybe_unset:
            out.append((0.0, []))
        return out

    def text_piled(self, parent: _El) -> str | None:
        """Why text directly inside `parent` can't be read for its spacing, or None: letters
        pulled together past `MIN_SPACING_EM` (they pile up), pulled apart past
        `MAX_LETTER_SPACING_EM`, or words pushed into each other past `MIN_SPACING_EM`, as a
        share of the text's font size, for any value the matching rules allow, on both screens."""
        key = ("piled", id(parent))
        if key in self._cache:
            return self._cache[key]
        why = None
        for viewport in _VIEWPORTS:
            text_px = self._font_px(parent, viewport)[0]
            if text_px <= 0:
                continue  # no text to space: the size floor says why
            for prop in ("letter-spacing", "word-spacing"):
                for px, notes in self._spacings(parent, prop, viewport, text_px):
                    where = f"on a {viewport[0]}px-wide screen ({'; '.join(notes)})"
                    if px is None:
                        why = f"spacing this check can't work out, so it counts as hidden {where}"
                        break
                    share = round(px / text_px, 4)
                    if share < MIN_SPACING_EM:
                        what = "letters pile on top of each other" if prop == "letter-spacing" \
                            else "words run into each other"
                        why = (f"{what}: {prop} comes out {share:.3g}em of the {text_px:.3g}px text, "
                               f"needs at least {MIN_SPACING_EM:g}em {where}")
                        break
                    if prop == "letter-spacing" and share > MAX_LETTER_SPACING_EM:
                        why = (f"letters pulled too far apart: letter-spacing comes out {share:.3g}em "
                               f"of the {text_px:.3g}px text, at most {MAX_LETTER_SPACING_EM:g}em "
                               f"reads {where}")
                        break
                if why:
                    break
            if why:
                break
        self._cache[key] = why
        return why

    # ---------------------------------------------------------- boxes drawn over the words (v9)

    def pseudo_decls(self, el: _El, which: str) -> list[tuple[str, str, str]]:
        """Like `decls`, for el's `::before` or `::after` box (no inline styles reach it)."""
        key = ("pseudo", id(el), which)
        if key not in self._cache:
            raw = []
            for selectors, decls, source, text in self.rules:
                verdict = _any(s.match(el, which) for s in selectors)
                if verdict is False:
                    continue
                where = f"`{' '.join(text.split())[:80]}` in {source}"
                if verdict is None:
                    where += " " + _UNSURE
                raw.extend((prop, value, where) for prop, value in decls)
            self._cache[key] = self._fill(el, raw)
        return self._cache[key]

    def _gone(self, el: _El) -> bool:
        """el or an element above it is marked hidden or hidden by a style: it paints nothing."""
        for e in [el, *el.ancestors()]:
            if e.tag == "#document":
                break
            if _marked_hidden(e) or e.tag == "head" or self.element_hidden(e):
                return True
        return False

    def _invisible(self, el: _El, own: list | None) -> bool:
        """Every value `visibility` may have for el (or its pseudo box, `own`) hides it."""
        values: list[str] = []
        if own is not None:
            values = [v for p, v, w in own if p == "visibility" and v not in ("inherit", "unset")]
        if not values:
            found, maybe_unset = self._inherited(el, "visibility")
            if maybe_unset:
                return False
            values = [v for v, _w, _e in found]
        return bool(values) and all(v.split()[:1] in (["hidden"], ["collapse"]) for v in values)

    def _boxes(self, tree: _El, footer: _El, text_el: _El):
        """(description, declarations, host element, pseudo name or None) for every box that may
        sit over or under the disclaimer: boxes fixed to the screen anywhere on the page, and
        absolutely placed boxes inside the footer (or the footer's own ::before/::after)."""
        text_chain = {id(text_el), *(id(a) for a in text_el.ancestors())}
        in_footer = {id(footer), *(id(e) for e in _walk(footer))}
        for el in _walk(tree):
            if el.tag in _SKIP_TAGS or el.tag == "#document" or self._gone(el):
                continue
            inside = id(el) in in_footer
            if id(el) not in text_chain:  # the text's own containers hold it, they don't cover it
                d = self.decls(el)
                kinds = _positions(d)
                if "fixed" in kinds or (inside and el is not footer and "absolute" in kinds):
                    if not self._invisible(el, None):
                        yield _describe(el), d, el, None
            for which in ("before", "after"):
                pd = self.pseudo_decls(el, which)
                if not pd or not _pseudo_exists(pd):
                    continue
                kinds = _positions(pd)
                if "fixed" in kinds or (inside and "absolute" in kinds):
                    if any(p in _SUBTREE_PROPS and _subtree_hides(p, v) for p, v, _w in pd):
                        continue
                    if _box_hides(pd) or self._invisible(el, pd):
                        continue
                    yield f"{_describe(el)}::{which}", pd, el, which

    def _paints(self, decls: list, host: _El, pseudo: str | None):
        """(what it paints as words, background colours [(colour or None, note)], its own
        content or None, whether only a background/backdrop paints)."""
        what: list[str] = []
        colours: list[tuple[tuple | None, str]] = []
        plain = True
        for prop, value, where in decls:
            low = value.strip().lower()
            note = f"{prop}:{value} from {where}"
            if prop in _PAINT_PROPS:
                layers = self._paint(prop, value, host)
                if layers:
                    what.append(note)
                    colours.extend((c, note + extra) for c, extra in layers)
            elif prop in ("backdrop-filter", "-webkit-backdrop-filter"):
                if low not in _NO_PAINT:
                    what.append(note + " (blurs or recolours whatever is behind it)")
            elif prop == "box-shadow" or _border_paint(prop):
                if low in _NO_PAINT or (prop != "box-shadow" and _no_border(low)):
                    continue
                what.append(note)
                plain = False
                colours.extend(self._edge_colours(value, host, note))
        content = None
        if pseudo is not None:
            texts = [v for p, v, _w in decls if p == "content" and v not in _NO_CONTENT
                     and v.strip() not in ('""', "''")]
            if texts:
                content = f"its own content ({texts[0][:40]})"
        elif host.tag in _REPLACED or any(isinstance(k, _El) for k in host.kids) or _text(host).strip():
            content = "its own text or pictures"
        if content:
            what.append(content)
        return what, colours, content, plain

    def _edge_colours(self, value: str, host: _El, note: str) -> list[tuple[tuple | None, str]]:
        """The colours a `box-shadow`, `border` or `outline` paints (currentcolor if none named)."""
        out: list[tuple[tuple | None, str]] = []
        for layer in _split_top(value, ","):
            named = [c for c in (css_color.parse(t) for t in _split_top(layer, " ") if t.strip())
                     if c is not None]
            if named:
                out.extend((c, note) for c in named if c[3] > 0)
            elif "(" in layer or "#" in layer:
                out.append((None, note))  # a colour this check can't read
            else:
                out.extend((c, f"{note}, in {n}") for c, n in self._colors(host))
        return out

    def _level(self, chain: list[_El], own: list | None, highest: bool) -> float:
        """The layer something sits in, from the elements between it and the nearest element it
        shares with the other side (shallowest first). The first one that is positioned with a
        number for `z-index` makes a layer of its own and decides; with none, a positioned box
        uses its own `z-index` (`auto` is 0) and plain text sits under every positioned box
        (-0.5). `highest` picks the worst case for a box (the highest layer it may sit in), the
        text gets the lowest."""
        pick = max if highest else min
        for i, e in enumerate(chain):
            decls = self.decls(e)
            zs = _z_values(decls)
            positioned = _positions(decls) - {"static"}
            if not zs or not positioned:
                continue
            if None in zs:
                return float("inf") if highest else float("-inf")
            sure = (_positions(decls) == positioned and all(_UNSURE not in w for p, _v, w in decls
                                                             if p in ("position", "z-index")))
            here = pick(zs)
            if sure:
                return here
            rest = self._level(chain[i + 1:], own, highest)
            return pick(here, rest)
        if own is None:
            return -0.5
        zs = _z_values(own) or [0]
        if None in zs:
            return float("inf")
        return max(zs)

    def covered(self, tree: _El, footer: _El, text_el: _El) -> str | None:
        """Why a box drawn over (or under) the words in text_el keeps a visitor from reading
        them, or None."""
        text_path = [*reversed(list(text_el.ancestors())), text_el]
        text_path = [e for e in text_path if e.tag != "#document"]
        for desc, decls, host, pseudo in self._boxes(tree, footer, text_el):
            what, colours, content, plain = self._paints(decls, host, pseudo)
            if not what:
                continue  # an empty box paints nothing
            kinds = _positions(decls)
            fixed = "fixed" in kinds
            if fixed and _top_bar(decls):
                continue
            if plain and not content and _thin(decls):
                continue
            pos = next(f"position:{v} from {w}" for p, v, w in decls
                       if p == "position" and v.split()[:1] in (["fixed"], ["absolute"]))
            box_path = [*reversed(list(host.ancestors())), host]
            box_path = [e for e in box_path if e.tag != "#document"]
            shared = 0
            while (shared < len(text_path) and shared < len(box_path)
                   and text_path[shared] is box_path[shared]):
                shared += 1
            text_level = self._level(text_path[shared:], None, highest=False)
            below = box_path[shared:]
            if pseudo is None:
                below, own = below[:-1], decls  # the element itself is the box
            else:
                own = decls
            box_level = self._level(below, own, highest=True)
            where = ("fixed to the screen, so it sits over the end of the page" if fixed
                     else "placed inside the footer")
            if box_level >= text_level:
                return (f"covered: {desc} is drawn over the words ({what[0]}; {pos}, {where}). "
                        "Give it a negative z-index or move it away from the footer")
            if content:
                return (f"covered: {desc} sits under the words with {content}, so the two overlap "
                        f"({pos}, {where})")
            why = self._faint_over(text_el, desc, colours)
            if why:
                return why
        return None

    def _faint_over(self, text_el: _El, desc: str, colours: list) -> str | None:
        """Why the text is too faint over a box that sits behind it, or None."""
        texts = self._text_colors(text_el)
        worst = None
        for c, note in colours:
            if c is None:
                return (f"{note}: this check can't tell what colour {desc} puts behind the words, "
                        "so it counts as hidden")
            backs = [(c, note)] if c[3] >= 1 else [
                (css_color.over(c, b), f"{note}, over {bn}") for b, bn, _o in self._backdrops(text_el)
                if b is not None]
            for back, bnote in backs:
                back = (*back[:3], 1.0)
                for t, tnote in texts:
                    if t is None:
                        continue
                    seen = css_color.over(t, back)
                    ratio = round(css_color.contrast(seen, back), 2)
                    if worst is None or ratio < worst[0]:
                        worst = (ratio, seen, back, tnote, bnote)
        if worst is None or worst[0] >= MIN_CONTRAST:
            return None
        ratio, seen, back, tnote, bnote = worst
        return (f"too faint to read over {desc}, which sits behind the words: text "
                f"{css_color.hex_of(seen)} on {css_color.hex_of(back)} is {ratio:g}:1, needs "
                f"{MIN_CONTRAST:g}:1 ({tnote}; on {bnote})")


# v9: what counts as painting nothing, or as no box at all.
_NO_PAINT = {"none", "initial", "unset", "inherit", "revert", "revert-layer", ""}
_NO_CONTENT = {"none", "normal", "initial", "unset", "inherit", "revert", "revert-layer"}
_REPLACED = {"img", "svg", "video", "canvas", "iframe", "object", "embed", "picture", "input",
             "textarea", "select", "button", "progress", "meter", "audio"}
_BORDER_NOT_PAINT = {"border-radius", "border-collapse", "border-spacing", "border-color",
                     "border-top-color", "border-right-color", "border-bottom-color",
                     "border-left-color", "border-block-color", "border-inline-color",
                     "outline-color", "outline-offset", "border-start-start-radius",
                     "border-start-end-radius", "border-end-start-radius", "border-end-end-radius",
                     "border-top-left-radius", "border-top-right-radius",
                     "border-bottom-left-radius", "border-bottom-right-radius"}
THIN_PX = 2       # a box this thin (or thinner) can't hide a line of 12px text
TOP_BAR_PX = 200  # a bar fixed along the top: starts and ends within this of the top


def _describe(el: _El) -> str:
    cls = el.attrs.get("class", "").split()
    ident = el.attrs.get("id")
    return f"<{el.tag}{f' id={ident}' if ident else ''}{f' class={cls[0]}' if cls else ''}>"


def _positions(decls: list) -> set[str]:
    return {v.split()[0] for p, v, _w in decls if p == "position" and v.split()}


def _pseudo_exists(decls: list) -> bool:
    """A ::before/::after box exists only when `content` gives it something (`""` counts)."""
    return any(p == "content" and v.strip() not in _NO_CONTENT for p, v, _w in decls)


def _z_values(decls: list) -> list[float | None]:
    """The numbers `z-index` may be (auto is left out; None for one this check can't read)."""
    out: list[float | None] = []
    for p, v, _w in decls:
        if p != "z-index" or v.strip() in ("auto", "initial", "unset", "inherit", "revert",
                                           "revert-layer"):
            continue
        n = _number(v)
        out.append(n[0] if n is not None and n[1] == "" else None)
    return out


def _border_paint(prop: str) -> bool:
    return prop.startswith(("border", "outline")) and prop not in _BORDER_NOT_PAINT


def _no_border(value: str) -> bool:
    """`none`, `hidden` or a zero width: a border or outline that paints nothing."""
    return any(w in ("none", "hidden") or _zero(w) for w in _values(value))


def _screen_px(value: str) -> list[float] | None:
    """A length on a box fixed to the screen, in px at both screens (`%` of the screen
    height), or None if this check can't work it out."""
    out = []
    for w, h in _VIEWPORTS:
        f = _factors(w, h)
        f["%"] = h / 100
        v = value.strip()
        n = _number(v)
        try:
            if n is not None:
                if n[1] not in f:
                    return None
                out.append(n[0] * f[n[1]])
            elif v.split("(")[0] in _MATH_FUNCS:
                out.append(_math_eval(v, f))
            else:
                return None
        except (_MathError, OverflowError, ValueError, RecursionError):
            return None
    return out


def _small(value: str, limit: float) -> bool:
    px = _screen_px(value)
    return px is not None and all(p <= limit for p in px)


def _top_bar(decls: list) -> bool:
    """A box fixed along the top of the screen: it starts near the top, its bottom isn't
    pinned, it is short, and nothing moves, stretches or outlines it. When the page is scrolled
    to the end it sits over the top of the screen, away from the footer."""
    tops, bottoms, tall = [], [], []
    for p, v, _w in decls:
        if p in ("top", "inset-block-start"):
            tops.append(v)
        elif p in ("bottom", "inset-block-end"):
            bottoms.append(v)
        elif p == "inset":
            sides = _sides(v)
            tops.append(sides.get("top", "?"))
            bottoms.append(sides.get("bottom", "?"))
        elif p == "inset-block":
            start, end = _start_end(v)
            tops.append(start)
            bottoms.append(end)
        elif p in ("height", "min-height", "block-size", "min-block-size"):
            tall.append(v)
        elif p in ("padding", "padding-top", "padding-bottom", "padding-block",
                   "padding-block-start", "padding-block-end", "margin", "margin-top",
                   "margin-block", "margin-block-start"):
            tall.extend(w for w in _values(v) if w != "auto")
        elif p in ("transform", "translate", "rotate", "scale", "box-shadow"):
            if v.strip() not in _NO_PAINT:
                return False  # moved, turned, stretched or shadowed: it may reach the footer
        elif _border_paint(p) and v.strip() not in _NO_PAINT and not _no_border(v):
            return False
    if not tops or any(b.strip() != "auto" for b in bottoms):
        return False
    return (all(_small(t, TOP_BAR_PX) for t in tops)
            and all(t.strip() == "auto" or _small(t, TOP_BAR_PX) for t in tall))


def _thin(decls: list) -> bool:
    """A box at most `THIN_PX` high or wide (a rule line), with no padding to grow it."""
    for p, v, _w in decls:
        if p.startswith("padding") and any(not _zero(w) for w in _values(v)):
            return False
    for axis in (("height", "max-height", "block-size", "max-block-size"),
                 ("width", "max-width", "inline-size", "max-inline-size")):
        mins = [v for p, v, _w in decls if p == "min-" + axis[0]
                or p == "min-" + axis[2]]
        for prop in axis:
            values = [v for p, v, _w in decls if p == prop]
            if values and all(_small(v, THIN_PX) for v in values) \
                    and all(_small(v, THIN_PX) for v in mins):
                return True
    return False


_BLACK = (0.0, 0.0, 0.0, 1.0)
_WHITE = (255.0, 255.0, 255.0, 1.0)
# The text must stand out from what's behind it at least this much: WCAG's level AA for
# normal-size text (the disclaimer is 12px), the same bar `a11y_check` uses for every page.
MIN_CONTRAST = 4.5
MAX_COLOR_COMBOS = 4096
_COLOR_PROPS = {"color", "-webkit-text-fill-color", "filter", "opacity"} | _PAINT_PROPS
_GRADIENT = re.compile(r"(?:-[a-z]+-)?(?:repeating-)?(?:linear|radial|conic)-gradient")
_COLOR_FUNCS = {"rgb", "rgba", "hsl", "hsla", "hwb", "lab", "lch", "oklab", "oklch", "color",
                "color-mix", "light-dark", "device-cmyk", "contrast-color"}
_NOT_IMAGES = _MATH_FUNCS
# Words inside a gradient that aren't colours: directions, shapes, sizes, positions.
_GRADIENT_WORDS = {"to", "from", "at", "in", "left", "right", "top", "bottom", "center", "circle",
                   "ellipse", "closest-side", "closest-corner", "farthest-side", "farthest-corner",
                   "srgb", "srgb-linear", "oklab", "oklch", "lab", "lch", "hsl", "hwb",
                   "display-p3", "a98-rgb", "prophoto-rgb", "rec2020", "xyz", "xyz-d50", "xyz-d65",
                   "shorter", "longer", "increasing", "decreasing", "hue"}


def _gradient_colors(token: str) -> list[tuple[tuple | None, str]]:
    """Each colour stop of a gradient (any of them may end up behind a line of text); None
    for a stop this check can't read."""
    inner = token[token.index("(") + 1:token.rindex(")")] if token.endswith(")") else ""
    out: list[tuple[tuple | None, str]] = []
    for arg in _split_top(inner, ","):
        for word in (w.strip() for w in _split_top(arg, " ") if w.strip()):
            if word in _GRADIENT_WORDS or _number(word) is not None or re.fullmatch(
                    rf"({_NUM})(deg|grad|rad|turn|%|[a-z]+)", word) or word.split("(")[0] in _MATH_FUNCS:
                continue
            c = css_color.parse(word)
            out.append((c, f" (the gradient stop {word})" if c is None else ""))
    return out or [(None, f" (a gradient with no colour this check can read: {token[:60]})")]


def _marked_hidden(el: _El) -> bool:
    if el.tag in _SKIP_TAGS:
        return True
    if "hidden" in el.attrs:
        return True
    return el.attrs.get("aria-hidden", "").strip().lower() == "true"


def _footer_texts(tree: _El, vis: _Visibility | None, els: list | None = None) -> list[str]:
    """The visible text of each outermost <footer>; their elements go in `els`, same order."""
    footers: list[str] = []

    def collect(el: _El, parts: list[str]) -> None:
        parts.append(" ")
        for kid in el.kids:
            if isinstance(kid, str):
                if vis is not None and kid.strip():
                    why = (vis.text_hidden(el) or vis.text_faint(el) or vis.text_tiny(el)
                           or vis.text_piled(el))
                    if why:
                        vis.reasons.append(why)
                        vis.reason_texts.append(kid)
                        continue
                parts.append(kid)
            elif not _marked_hidden(kid):
                why = vis.element_hidden(kid) if vis is not None else None
                if why:
                    if _text(kid).strip():
                        vis.reasons.append(why)
                        vis.reason_texts.append(_text(kid))
                    continue
                collect(kid, parts)
        parts.append(" ")

    def find(el: _El) -> None:
        for kid in el.elements():
            if _marked_hidden(kid):
                continue
            why = vis.element_hidden(kid) if vis is not None else None
            if why:
                if any(e.tag == "footer" for e in [kid, *_walk(kid)]):
                    vis.reasons.append(why)
                    vis.reason_texts.append(_text(kid))
                continue
            if kid.tag == "footer":
                parts: list[str] = []
                collect(kid, parts)
                footers.append(normalize("".join(parts)))
                if els is not None:
                    els.append(kid)
            else:
                find(kid)

    find(tree)
    return footers


def footer_texts(html: str, page: str = "page.html", root: Path | None = None) -> list[str]:
    """The text a visitor sees in each outermost <footer>, styles applied."""
    tree = _parse(html)
    rules, _problems = page_rules(tree, page, root)
    return _footer_texts(tree, _Visibility(rules))


def _holder(footer: _El, approved: str) -> _El:
    """The innermost element in footer whose text holds all of the approved words."""
    el = footer
    while True:
        kid = next((k for k in el.elements() if approved in normalize(_text(k))), None)
        if kid is None:
            return el
        el = kid


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if s]


def check_page(page: str, html: str, approved: str, root: Path | None = None) -> tuple[bool, str]:
    """(passes, one-line reason) for one page against the approved words.

    `root` is the site folder, for reading the page's linked stylesheets; without it only the
    page's own <style> blocks and inline styles are read."""
    tree = _parse(html)
    rules, problems = page_rules(tree, page, root)
    vis = _Visibility(rules)
    footers: list[_El] = []
    seen = _footer_texts(tree, vis, footers)
    if any(approved in text for text in seen):
        if problems:
            return False, (f"{page}: footer carries the approved disclaimer, but {problems[0]}, so it "
                           f"can't tell whether a style hides it ({DOC.as_posix()}, {RULE})")
        # v9: the words are there and readable; is anything drawn over (or under) them?
        reasons = []
        for footer, text in zip(footers, seen):
            if approved not in text:
                continue
            why = vis.covered(tree, footer, _holder(footer, approved))
            if why is None:
                return True, f"{page}: footer carries the approved disclaimer"
            reasons.append(why)
        return False, (f"{page}: footer has the approved disclaimer, but a visitor can't see it: "
                       f"{reasons[0]} ({DOC.as_posix()}, {RULE})")
    unstyled = _footer_texts(tree, None)
    if any(approved in text for text in unstyled):
        # name what hid the disclaimer itself, not another line of the footer
        why = next((r for r, t in zip(vis.reasons, vis.reason_texts)
                    if normalize(t) and (normalize(t) in approved or approved in normalize(t))),
                   vis.reasons[0] if vis.reasons else "a style rule")
        return False, (f"{page}: footer has the approved disclaimer, but a visitor can't see it: "
                       f"{why} ({DOC.as_posix()}, {RULE})")
    if not unstyled:
        return False, (f"{page}: has no visible <footer>, so it doesn't carry the approved "
                       f"disclaimer ({DOC.as_posix()}, {RULE})")
    joined = " ".join(unstyled)
    missing = next((s for s in _sentences(approved) if s not in joined), None)
    if missing is None:
        why = "every sentence is there, but not together and in order"
    else:
        why = f"missing or reworded: \"{missing}\""
    return False, (f"{page}: footer doesn't carry the approved disclaimer word for word "
                   f"({why}; approved text in {DOC.as_posix()}, {RULE})")
