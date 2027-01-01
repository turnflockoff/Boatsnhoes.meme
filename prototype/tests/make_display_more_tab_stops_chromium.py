"""Write `tests/display_more_tab_stops_chromium.json`: which elements the Tab key lands on in
Chromium when a `style` attribute (or SVG's `display` attribute) sets `display`, in what order, and
which ones `element.focus()` takes: a second, wider record beside `display_tab_stops_chromium.json`.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_display_more_tab_stops_chromium.py

Not a test (pytest skips this file); `tests/test_a11y_display_more_tab_stops.py` replays the
answers with no browser needed. It reuses `tests/make_tab_stops_chromium.py`'s recorder (`_run`, a
fresh tab per page, the same three answers per page) with pages of its own. It was made for the
same limit as the first display record (the 0.5.327 BUILD-LOG entry: "`display:none` in `style`
still doesn't take anything out of the Tab order, HTML or SVG"), by a session that ran at the same
time, and asks about more: columns, boxes that always keep their inside, `<col>`, a `<dialog>`, HTML
in maths and what a `<details>` holds, SVG's attribute read as CSS, and the parser's `<button>` in
`<button>` and `<li>` in `<li>`. `display-v1` (0.5.328) gave 58 of its 2,085 elements the wrong
Tab answer and put 10 under the wrong parent; `display-v2` (0.5.330) reads them all the way
Chromium does. Five probes in Chromium 159 found:

- `display: none` takes an element and everything in it out, the last valid `display` winning and
  `!important` beating the rest (the same reading as `aria_check.inline_display`). The browser's
  own sheet gives `display: none` to `hidden` (not `hidden="until-found"`), a `<dialog>` without
  `open` and a `<datalist>`, so a button in a closed dialog is no stop, and a `display` in `style`
  shows all three again (not `revert-layer`; `revert` shows a `hidden` element but not a dialog).
- `display: contents` leaves an element with no box: it's never a Tab stop itself (not even a link,
  a button or an editable box), but what it holds is. On images, frames, media, form fields,
  `<meter>`, `<progress>`, `<canvas>`, `<object>` and `<embed>` it works like `none`. A `<details>`
  with it keeps its built-in summary.
- `hidden="until-found"` keeps the element (with `tabindex` it's a stop) and takes out what it
  holds, but only when its box can hide it (a block, list item, table cell, inline-block button;
  not an inline `<span>`, `display: inline` or `contents`).
- `display: table-column` draws nothing of what it holds (the element itself is still a stop) and
  `table-column-group` draws only its columns, looking through `display: contents`. A `<button>`,
  a `<fieldset>` and a fieldset's first `<legend>` draw what they hold whatever `display` says
  (but `none` and `contents`), and they, form fields and replaced elements are never a column
  group's columns. A `<col>` is drawn only as a column (`display: block` on one takes
  it out).
- SVG reads `display` from `style`, else from its own `display` attribute (read as CSS: any letter
  case, spaces and comments allowed, `none;` and `!important` not). Only `none` and `contents`
  count in SVG, and `contents` works like `none` except on a `<g>`, `<use>`, `<tspan>` or an
  `<svg>` inside another. MathML reads `display` only from `style` (its own `display` attribute
  means block or inline maths); `contents` works like `none` on every MathML tag, columns do
  nothing inside maths, and a `<math>` that is a column draws nothing of what it holds.
- an `<area>` takes no notice of its own `display` or its `<map>`'s, only its image's.
- a checked radio with `display: none` leaves its group as if nothing were checked.
- a flex or grid item is made block-level (`-webkit-box` doesn't count): a `table-column` or an
  `inline` box in a flex box is a block, so what it holds is drawn, or hidden by
  `hidden="until-found"`.
- a `<dialog>` is always block-level (the browser's sheet positions it), and so is an HTML box
  right inside MathML drawn as maths (`<mtext>` without a `display` of its own). What a
  `<details>` holds (but its summary) sits in the details' content slot, a block: it's never a
  flex item of the details, a column group details draws none of it, and `display: inherit` there
  is `block`.
- a `<button>` start tag closes an open `<button>` unless a table cell, `<object>`,
  `<marquee>` or an SVG or MathML doorway sits between them (the HTML parser's "in scope"); an
  `<li>` closes an open `<li>` unless one of the parser's "special" elements (a `<ul>`,
  `<section>`, `<button>`, a table cell, a `<foreignObject>`, ...; not `<address>`, `<div>` or
  `<p>`) sits between them.

The hand pages are those probes (the fourth and fifth, and the parser's `<button>` and `<li>`
pages, were asked for after generated pages found them); the rest are generated from a fixed seed: zero to two wrappers
(a `<div>`, `<span>`, closed or open `<dialog>`, `<datalist>`, `hidden` or `hidden="until-found"`
box, `<button>`, `<fieldset>`, rendered `<legend>`, `<li>`, open `<details>`, an `<svg>` `<g>` or
`<foreignObject>`, or a MathML text tag), each with a `display` in `style` or none, holding one to
four targets (links, controls, frames, media, editable and `tabindex` boxes, image maps, and SVG
and MathML shapes in their own `<svg>` or `<math>`), each with a `display` of its own or none.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

if str(Path(__file__).parent) not in sys.path:   # run as a script; pytest has it already
    sys.path.insert(0, str(Path(__file__).parent))
import make_tab_stops_chromium as base  # noqa: E402  (the recorder this file reuses)

OUT = Path(__file__).with_name("display_more_tab_stops_chromium.json")
SEED = 20270106
GENERATED = 300

# None: no style attribute; anything else: written as style="<value>"
DISPLAYS = (None,) * 10 + (
    "display:none", "display:block", "display:contents", "display:inline", "display:inline-block",
    "display:flex", "display:list-item", "display:table-cell", "display:table-column",
    "display:table-column-group", "display:revert", "display:revert-layer", "display:initial",
    "display:unset", "display:inherit", "display:none;display:block", "display:none!important;display:block",
    "display:bogus", "DISPLAY: NONE", "display:/**/none", "display:'none'")
# SVG's own attribute; None: not written
SVG_ATTR = (None,) * 6 + ("none", "NONE", " none ", "inline", "contents", "none;", "bogus")

# {id} the target's id, {s} a second id, {m} a map name, {st} its style, {sv} an SVG display attribute
TARGETS = (
    '<a href="#" id="{id}"{st}>x</a>',
    '<button id="{id}"{st}>x</button>',
    '<input id="{id}"{st}>',
    '<select id="{id}"{st}><option>x</option></select>',
    '<textarea id="{id}"{st}></textarea>',
    '<div tabindex="0" id="{id}"{st}>x</div>',
    '<span tabindex="0" id="{id}"{st}>x</span>',
    '<div contenteditable id="{id}"{st}>x</div>',
    '<iframe srcdoc="" title="f" id="{id}"{st}></iframe>',
    '<video controls id="{id}"{st}></video>',
    '<details id="{id}"{st}><span>y</span></details>',
    '<details open id="{id}"{st}><summary id="{s}">x</summary>y</details>',
    '<img src="data:," alt="" usemap="#{m}" id="{s}"{st}><map name="{m}"><area href="#" alt="a" shape="rect" coords="0,0,5,5" id="{id}"></map>',
    '<svg id="{s}"><rect tabindex="0" width="5" height="5" id="{id}"{st}{sv}/></svg>',
    '<svg id="{s}"{st}{sv}><a href="#" id="{id}"><text>x</text></a></svg>',
    '<svg id="{s}"><g id="{id}" tabindex="0"{st}{sv}><rect width="5" height="5"/></g></svg>',
    '<math id="{s}"><mi tabindex="0" id="{id}"{st}>x</mi></math>',
    '<math id="{s}"{st}><mi tabindex="0" id="{id}">x</mi></math>',
)
# (opening, closing); {id} the wrapper's id, {s} a second id, {st} its style, {sv} an SVG attribute
WRAPS = (
    ('<div id="{id}"{st}>', "</div>"),
    ('<span id="{id}"{st}>', "</span>"),
    ('<dialog id="{id}"{st}>', "</dialog>"),
    ('<dialog open id="{id}"{st}>', "</dialog>"),
    ('<datalist id="{id}"{st}>', "</datalist>"),
    ('<div hidden id="{id}"{st}>', "</div>"),
    ('<div hidden="until-found" id="{id}"{st}>', "</div>"),
    ('<span hidden="until-found" id="{id}"{st}>', "</span>"),
    ('<button id="{id}"{st}>', "</button>"),
    ('<fieldset id="{id}"{st}>', "</fieldset>"),
    ('<fieldset id="{s}"><legend id="{id}"{st}>', "</legend></fieldset>"),
    ('<li id="{id}"{st}>', "</li>"),
    ('<details open id="{id}"{st}><summary id="{s}">s</summary>', "</details>"),
    ('<svg id="{s}"><g id="{id}"{st}{sv}><foreignObject width="50" height="50">', "</foreignObject></g></svg>"),
    ('<svg id="{s}"><foreignObject id="{id}" width="50" height="50"{st}{sv}>', "</foreignObject></svg>"),
    ('<math id="{s}"><mtext id="{id}"{st}>', "</mtext></math>"),
)

HAND = [
    # first probe: display:none, the browser's own sheet (hidden, a closed <dialog>, <datalist>), contents, until-found, SVG's display attribute, MathML, image maps, details, radios
    '<button id="t1" style="display:none">x</button><button id="t2">y</button>',
    '<div style="display:none" id="w1"><button id="t1">x</button></div>',
    '<div hidden style="display:block" id="w1"><button id="t1">x</button></div>',
    '<button hidden style="display:inline-block" id="t1">x</button>',
    '<div hidden style="display:revert" id="w1"><button id="t1">x</button></div>',
    '<div hidden style="display:revert-layer" id="w1"><button id="t1">x</button></div>',
    '<div style="display:none;display:block" id="w1"><button id="t1">x</button></div>',
    '<div style="display:none!important;display:block" id="w1"><button id="t1">x</button></div>',
    '<div style="display:bogus" hidden id="w1"><button id="t1">x</button></div>',
    '<dialog id="w1"><button id="t1">x</button></dialog>',
    '<dialog open id="w1"><button id="t1">x</button></dialog>',
    '<dialog style="display:block" id="w1"><button id="t1">x</button></dialog>',
    '<dialog style="display:revert" id="w1"><button id="t1">x</button></dialog>',
    '<dialog tabindex="0" id="t1">x</dialog>',
    '<dialog open style="display:none" id="w1"><button id="t1">x</button></dialog>',
    '<datalist id="w1"><button id="t1">x</button></datalist>',
    '<datalist style="display:block" id="w1"><button id="t1">x</button></datalist>',
    '<div style="display:contents" tabindex="0" id="t1">x</div>',
    '<button style="display:contents" id="t1">x</button>',
    '<a href="#" style="display:contents" id="t1">x</a>',
    '<div style="display:contents" id="w1"><button id="t1">x</button></div>',
    '<div hidden="until-found" id="w1"><button id="t1">x</button></div>',
    '<div hidden="until-found" tabindex="0" id="t1">x</div>',
    '<span hidden="until-found" id="w1"><button id="t1">x</button></span>',
    '<span hidden="until-found" tabindex="0" id="t1">x</span>',
    '<div hidden="until-found" style="display:inline" id="w1"><button id="t1">x</button></div>',
    '<svg id="w1"><a href="#" id="t1" style="display:none"><text>x</text></a></svg>',
    '<svg id="w1"><g style="display:none" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg id="w1"><g display="none" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg id="w1"><g display="none" style="display:inline" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg id="w1"><rect display="none" tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg id="w1"><rect display="NONE" tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg id="w1"><rect display=" none " tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg id="w1"><rect display="none !important" tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg style="display:none" id="w1"><a href="#" id="t1"><text>x</text></a></svg>',
    '<svg display="none" id="w1"><a href="#" id="t1"><text>x</text></a></svg>',
    '<svg id="w1"><foreignObject display="none" width="50" height="50" id="w2"><button id="t1">x</button></foreignObject></svg>',
    '<svg id="w1"><foreignObject width="50" height="50" id="w2"><div style="display:none" id="w3"><button id="t1">x</button></div></foreignObject></svg>',
    '<div display="none" id="w1"><button id="t1">x</button></div>',
    '<math id="w1"><mi style="display:none" tabindex="0" id="t1">x</mi></math>',
    '<math id="w1"><mi display="none" tabindex="0" id="t1">x</mi></math>',
    '<math style="display:none" id="w1"><mi tabindex="0" id="t1">x</mi></math>',
    '<math display="none" id="w1"><mi tabindex="0" id="t1">x</mi></math>',
    '<img src="data:," alt="" usemap="#m" id="t1" style="display:none"><map name="m"><area href="#" alt="a" shape="rect" coords="0,0,5,5" id="t2"></map>',
    '<img src="data:," alt="" usemap="#m" id="t1"><map name="m" style="display:none" id="w1"><area href="#" alt="a" shape="rect" coords="0,0,5,5" id="t2"></map>',
    '<img src="data:," alt="" usemap="#m" id="t1"><map name="m"><area href="#" alt="a" shape="rect" coords="0,0,5,5" id="t2" style="display:none"></map>',
    '<details open id="t1" style="display:none"><summary id="t2">x</summary><a href="#" id="t3">y</a></details>',
    '<details open id="t1"><summary id="t2" style="display:none">x</summary><a href="#" id="t3">y</a></details>',
    '<details id="t1"><summary id="t2" style="display:none">x</summary><a href="#" id="t3">y</a></details>',
    '<details open id="t1"><summary id="t2">x</summary><a href="#" id="t3" style="display:none">y</a></details>',
    '<details style="display:none" id="t1"><span id="t2">y</span></details>',
    '<input type="radio" name="g" id="t1" checked style="display:none"><input type="radio" name="g" id="t2"><input type="radio" name="g" id="t3">',
    '<iframe srcdoc="" title="f" style="display:none" id="t1"></iframe>',
    '<video controls style="display:none" id="t1"></video>',
    '<div contenteditable style="display:none" id="t1">x</div>',
    '<div contenteditable style="display:contents" id="t1">x</div>',
    '<div contenteditable id="w1"><span style="display:none" contenteditable id="t1">x</span></div>',
    '<button id="t1" style="DISPLAY: NONE">x</button>',
    '<button id="t1" style="display:/**/none">x</button>',
    '<button id="t1" style="display:no\\ne">x</button>',
    '<button id="t1" style="display:\'none\'">x</button>',
    '<button id="t1" style="display:inherit">x</button>',
    '<div style="display:none" id="w1"><div style="display:block" id="w2"><button id="t1">x</button></div></div>',
    '<button id="t1" style="display:none" tabindex="1">x</button><button id="t2" tabindex="2">y</button>',
    '<select style="display:none" id="t1"><option>x</option></select>',
    '<template shadowrootmode="open"><button>x</button></template>',
    '<noscript style="display:block"><button id="t1">x</button></noscript>',
    '<div inert style="display:block" id="w1"><button id="t1">x</button></div>',
    '<button id="t1" style="display:table-column">x</button>',
    '<div style="display:table-column" id="w1"><button id="t1">x</button></div>',
    '<table><colgroup style="display:none"><col tabindex="0" id="t1"></colgroup></table>',
    '<table><col tabindex="0" id="t1"></table>',
    '<div style="display:table-column-group" tabindex="0" id="t1">x</div>',
    '<div style="display:table-row" tabindex="0" id="t1">x</div>',
    '<button style="display:ruby-text" id="t1">x</button>',
    '<div style="display:none" id="w1"><svg id="w2"><a href="#" id="t1"><text>x</text></a></svg></div>',
    # second probe: which tags can't be a bare box, contents on SVG and MathML, until-found's box, the initial/unset/inherit/revert words
    '<div style="display:table-column" tabindex="0" id="t1">x</div>',
    '<div style="display:table-column-group" id="w1"><button id="t1">x</button></div>',
    '<div style="display:table-column-group" id="w1"><div style="display:table-column" tabindex="0" id="t1">x</div></div>',
    '<table><col style="display:block" tabindex="0" id="t1"></table>',
    '<table><colgroup tabindex="0" id="t1"><col tabindex="0" id="t2"></colgroup></table>',
    '<span style="display:table-column" id="w1"><a href="#" id="t1">x</a></span>',
    '<div style="display:table-column" id="w1"><div style="display:block" id="w2"><button id="t1">x</button></div></div>',
    '<button style="display:table-column" id="w1"><span tabindex="0" id="t1">x</span></button>',
    '<select style="display:table-column" id="t1"><option>x</option></select>',
    '<input style="display:table-column" id="t1">',
    '<div contenteditable style="display:table-column" id="t1">x</div>',
    '<a href="#" style="display:table-column-group" id="t1">x</a>',
    '<div style="display:contents" hidden id="w1"><button id="t1">x</button></div>',
    '<div style="display:contents" id="w1"><div style="display:inherit" tabindex="0" id="t1">x</div></div>',
    '<button style="display:initial" id="t1">x</button>',
    '<button style="display:unset" id="t1">x</button>',
    '<img src="data:," alt="" usemap="#m" id="t1" style="display:contents"><map name="m"><area href="#" alt="a" shape="rect" coords="0,0,5,5" id="t2"></map>',
    '<iframe srcdoc="" title="f" style="display:contents" id="t1"></iframe>',
    '<input style="display:contents" id="t1">',
    '<select style="display:contents" id="t1"><option>x</option></select>',
    '<textarea style="display:contents" id="t1"></textarea>',
    '<video controls style="display:contents" id="t1"></video>',
    '<audio controls style="display:contents" id="t1"></audio>',
    '<button style="display:contents" id="w1"><span tabindex="0" id="t1">x</span></button>',
    '<details open id="t1"><summary id="t2" style="display:contents">x</summary><a href="#" id="t3">y</a></details>',
    '<details id="t1"><summary id="t2" style="display:contents">x</summary><a href="#" id="t3">y</a></details>',
    '<details style="display:contents" id="t1"><summary id="t2">x</summary><a href="#" id="t3">y</a></details>',
    '<details open style="display:contents" id="t1"><summary id="t2">x</summary><a href="#" id="t3">y</a></details>',
    '<details style="display:contents" id="t1"><span id="t2">y</span></details>',
    '<dialog open style="display:contents" id="w1"><button id="t1">x</button></dialog>',
    '<dialog style="display:contents" id="w1"><button id="t1">x</button></dialog>',
    '<svg id="w1"><g style="display:contents" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg id="w1"><a href="#" style="display:contents" id="t1"><rect width="5" height="5"/></a></svg>',
    '<svg id="w1"><a href="#" style="display:contents" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></a></svg>',
    '<svg id="w1"><rect style="display:contents" tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg id="w1"><use href="#x" style="display:contents" tabindex="0" id="t1"/></svg>',
    '<svg id="w1"><svg style="display:contents" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></svg></svg>',
    '<svg id="w1"><svg style="display:contents" tabindex="0" id="t1"><rect width="5" height="5"/></svg></svg>',
    '<svg style="display:contents" id="w1"><rect tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg style="display:contents" tabindex="0" id="t1"><rect width="5" height="5"/></svg>',
    '<svg id="w1"><g display="contents" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg id="w1"><switch style="display:contents" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></switch></svg>',
    '<svg id="w1"><foreignObject style="display:contents" width="50" height="50" id="w2"><button id="t1">x</button></foreignObject></svg>',
    '<svg id="w1"><text id="w2"><tspan style="display:contents" tabindex="0" id="t1">x</tspan></text></svg>',
    '<svg id="w1"><text id="w2"><a href="#" style="display:none" id="t1">x</a><a href="#" id="t2">y</a></text></svg>',
    '<svg id="w1"><text style="display:contents" id="w2"><a href="#" id="t1">x</a></text></svg>',
    '<svg id="w1"><g display="inline" style="display:none" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg id="w1"><g display="block" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg id="w1"><g display="bogus" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg id="w1"><g display="inherit" id="w2"><rect display="inherit" tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg id="w1"><rect display="none;" tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg id="w1"><rect display="/**/none" tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg id="w1"><rect display="no\\ne" tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg id="w1"><rect DISPLAY="none" tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg id="w1"><rect display="" tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<math style="display:contents" id="w1"><mi tabindex="0" id="t1">x</mi></math>',
    '<math id="w1"><mrow style="display:contents" id="w2"><mi tabindex="0" id="t1">x</mi></mrow></math>',
    '<math id="w1"><mi style="display:contents" tabindex="0" id="t1">x</mi></math>',
    '<math id="w1"><mi style="display:block" tabindex="0" id="t1">x</mi></math>',
    '<math style="display:block math" tabindex="0" id="t1"><mi>x</mi></math>',
    '<math id="w1"><mtext id="w2"><span style="display:none" id="w3"><button id="t1">x</button></span></mtext></math>',
    '<div style="display:list-item" tabindex="0" id="t1">x</div>',
    '<div style="display:none" hidden id="w1"><button id="t1">x</button></div>',
    '<div hidden style="display:contents" tabindex="0" id="t1">x</div>',
    '<div hidden style="display:initial" id="w1"><button id="t1">x</button></div>',
    '<dialog style="display:initial" id="w1"><button id="t1">x</button></dialog>',
    '<dialog style="display:inherit" id="w1"><button id="t1">x</button></dialog>',
    '<dialog style="display:unset" id="w1"><button id="t1">x</button></dialog>',
    '<dialog style="display:revert-layer" id="w1"><button id="t1">x</button></dialog>',
    '<div hidden style="display:unset" id="w1"><button id="t1">x</button></div>',
    '<div hidden style="display:inherit" id="w1"><button id="t1">x</button></div>',
    '<div hidden="until-found" style="display:contents" id="w1"><button id="t1">x</button></div>',
    '<div hidden="until-found" style="display:none" id="w1"><button id="t1">x</button></div>',
    '<div hidden="until-found" id="w1"><div style="display:contents" id="w2"><button id="t1">x</button></div></div>',
    '<table><tr><td hidden="until-found" id="w1"><button id="t1">x</button></td></tr></table>',
    '<li hidden="until-found" id="w1"><button id="t1">x</button></li>',
    '<button hidden="until-found" id="w1"><span tabindex="0" id="t1">x</span></button>',
    '<button hidden="until-found" id="t1">x</button>',
    '<details open hidden="until-found" id="t1"><summary id="t2">x</summary><a href="#" id="t3">y</a></details>',
    '<svg id="w1"><foreignObject width="50" height="50" id="w2"><div hidden="until-found" id="w3"><button id="t1">x</button></div></foreignObject></svg>',
    '<input type="radio" name="g" id="t1" checked><input type="radio" name="g" id="t2"><div style="display:none"><input type="radio" name="g" id="t3"></div>',
    # third probe: columns and column groups, what keeps its inside whatever display says, contents on more tags
    '<svg id="w1"><text id="w2"><tspan style="display:contents" id="w3"><a href="#" id="t1">x</a></tspan></text></svg>',
    '<svg id="w1"><text id="w2"><a href="#" style="display:contents" id="w3"><tspan tabindex="0" id="t1">x</tspan></a></text></svg>',
    '<svg id="w1"><g style="display:table-column" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg id="w1"><rect style="display:table-column" tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg style="display:table-column" id="w1"><rect tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg style="display:table-column" tabindex="0" id="t1"><rect width="5" height="5"/></svg>',
    '<math id="w1"><mrow style="display:table-column" id="w2"><mi tabindex="0" id="t1">x</mi></mrow></math>',
    '<math id="w1"><mi style="display:table-column" tabindex="0" id="t1">x</mi></math>',
    '<math style="display:table-column" id="w1"><mi tabindex="0" id="t1">x</mi></math>',
    '<fieldset style="display:table-column" id="w1"><span tabindex="0" id="t1">x</span></fieldset>',
    '<fieldset id="w0"><legend style="display:table-column" id="w1"><span tabindex="0" id="t1">x</span></legend></fieldset>',
    '<details open style="display:table-column" id="w1"><summary id="t1">x</summary><span tabindex="0" id="t2">x</span></details>',
    '<details open id="w1"><summary style="display:table-column" id="t1"><span tabindex="0" id="t2">x</span></summary></details>',
    '<li style="display:table-column" id="w1"><span tabindex="0" id="t1">x</span></li>',
    '<select style="display:table-column-group" id="t1"><option>x</option></select>',
    '<button style="display:table-column-group" id="w1"><span tabindex="0" id="t1">x</span></button>',
    '<div style="display:table-column-group" id="w1"><div style="display:contents" id="w2"><div style="display:table-column" tabindex="0" id="t1">x</div></div></div>',
    '<div style="display:table-column-group" id="w1"><span style="display:table-column" tabindex="0" id="t1">x</span><span tabindex="0" id="t2">y</span></div>',
    '<div style="display:table-column-group" id="w1">text<div style="display:table-column" tabindex="0" id="t1">x</div></div>',
    '<div style="display:table-column-group" tabindex="0" id="t1"><a href="#" style="display:table-column-group" id="t2">x</a></div>',
    '<div style="display:table-column" id="w1"><div style="display:table-column" tabindex="0" id="t1">x</div></div>',
    '<div style="display:table-column" id="w1"><div style="display:contents" id="w2"><button id="t1">x</button></div></div>',
    '<table><colgroup id="w1"><col tabindex="0" id="t1"></colgroup></table>',
    '<table><colgroup style="display:block" id="w1"><col tabindex="0" id="t1"></colgroup></table>',
    '<table><col style="display:none" tabindex="0" id="t1"></table>',
    '<table><col style="display:table-column" tabindex="0" id="t1"><col style="display:inline" tabindex="0" id="t2"><col style="display:contents" tabindex="0" id="t3"><col style="display:table-cell" tabindex="0" id="t4"></table>',
    '<table><colgroup style="display:contents" id="w1"><col tabindex="0" id="t1"></colgroup></table>',
    '<table><colgroup style="display:table-column" id="w1"><col tabindex="0" id="t1"></colgroup></table>',
    '<div style="display:contents" id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<div style="display:table-column" id="w1"><div style="display:inherit" tabindex="0" id="t1">x</div></div>',
    '<div style="display:table-column-group" id="w1"><div style="display:inherit" tabindex="0" id="t1">x</div></div>',
    '<button style="display:flex" id="w1"><span tabindex="0" id="t1">x</span></button>',
    '<button style="display:contents" tabindex="0" id="t1">x</button>',
    '<legend style="display:contents" tabindex="0" id="t1">x</legend>',
    '<meter style="display:contents" id="w1"><span tabindex="0" id="t1">x</span></meter>',
    '<progress style="display:contents" id="w1"><span tabindex="0" id="t1">x</span></progress>',
    '<canvas style="display:contents" id="w1"><button id="t1">x</button></canvas>',
    '<canvas id="w1"><button id="t1">x</button></canvas>',
    '<object style="display:contents" id="w1"><button id="t1">x</button></object>',
    '<object id="w1"><button id="t1">x</button></object>',
    '<embed style="display:contents" tabindex="0" id="t1">',
    '<marquee style="display:contents" id="w1"><button id="t1">x</button></marquee>',
    '<fieldset style="display:contents" id="w1"><button id="t1">x</button></fieldset>',
    '<slot style="display:contents" id="w1"><button id="t1">x</button></slot>',
    '<span style="display:none" id="w1"><svg id="w2"><a href="#" id="t1"><text>x</text></a></svg></span>',
    '<div hidden id="w1"><svg id="w2"><a href="#" id="t1"><text>x</text></a></svg></div>',
    # fourth probe: flex and grid items are block-level, whatever display says
    '<div style="display:flex" id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<div style="display:inline-flex" id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<div style="display:grid" id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<div style="display:inline-grid" id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<div style="display:-webkit-box" id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<div style="display:-webkit-inline-flex" id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<div style="display:flex" id="w1"><div style="display:table-column-group" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<div style="display:flex" id="w1"><div style="display:contents" id="w2"><div style="display:table-column" id="w3"><a href="#" id="t1">x</a></div></div></div>',
    '<div style="display:flex" id="w1"><span id="w2"><div style="display:table-column" id="w3"><a href="#" id="t1">x</a></div></span></div>',
    '<div style="display:flex" id="w1"><details id="t1" style="display:table-column"><span>y</span></details></div>',
    '<div style="display:grid" id="w1"><div hidden="until-found" style="display:inline" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<div style="display:flex" id="w1"><span hidden="until-found" id="w2"><a href="#" id="t1">x</a></span></div>',
    '<div style="display:flex" id="w1"><div hidden="until-found" style="display:table" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<button id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></button>',
    '<button style="display:block" id="w1"><div style="display:table-column" id="w2"><span tabindex="0" id="t1">x</span></div></button>',
    '<button style="display:flex" id="w1"><div style="display:table-column" id="w2"><span tabindex="0" id="t1">x</span></div></button>',
    '<fieldset id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></fieldset>',
    '<fieldset style="display:flex" id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></fieldset>',
    '<fieldset style="display:grid" id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></fieldset>',
    '<div style="display:flex" id="w1"><li style="display:table-column" id="w2"><a href="#" id="t1">x</a></li></div>',
    '<div style="display:flex" id="w1"><div style="display:table-column-group" id="w2"><div style="display:table-column" tabindex="0" id="t1">x</div><a href="#" id="t2">y</a></div></div>',
    '<div style="display:flex" id="w1"><div style="display:table-column" id="w2"><div style="display:table-column" id="w3"><a href="#" id="t1">x</a></div></div></div>',
    '<div style="display:flex" id="w1"><div style="display:table-column" hidden="until-found" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<div style="display:flex" id="w1"><div style="display:inherit" id="w2"><div style="display:table-column" id="w3"><a href="#" id="t1">x</a></div></div></div>',
    '<div style="display:flex" id="w1"><svg id="w2" style="display:table-column"><a href="#" id="t1"><text>x</text></a></svg></div>',
    '<div style="display:flex" id="w1"><math id="w2" style="display:table-column"><mi tabindex="0" id="t1">x</mi></math></div>',
    '<ul style="display:flex" id="w1"><li style="display:table-cell" hidden="until-found" id="w2"><a href="#" id="t1">x</a></li></ul>',
    # MathML tags named like SVG's bare boxes are still MathML: contents works like none
    '<math id="w1"><g style="display:contents" id="w2"><mi tabindex="0" id="t1">x</mi></g></math>',
    '<math id="w1"><tspan style="display:contents" id="w2"><mi tabindex="0" id="t1">x</mi></tspan></math>',
    # fifth probe (found by fresh seeds): a <dialog> is always a block, so are HTML boxes in maths,
    # and what a <details> holds sits in a block (its content slot), inheriting from it
    '<dialog open style="display:table-column" id="w1"><button id="t1">x</button></dialog>',
    '<dialog open style="display:table-column-group" id="w1"><button id="t1">x</button></dialog>',
    '<dialog style="display:table-column" id="w1"><button id="t1">x</button></dialog>',
    '<dialog open style="display:inline" hidden="until-found" id="w1"><button id="t1">x</button></dialog>',
    '<dialog open id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></dialog>',
    '<math id="w0"><mtext id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></mtext></math>',
    '<math id="w0"><mtext id="w1"><datalist style="display:table-column-group" id="w2"><a href="#" id="t1">x</a></datalist></mtext></math>',
    '<math id="w0"><mtext id="w1"><span hidden="until-found" id="w2"><a href="#" id="t1">x</a></span></mtext></math>',
    '<math id="w0"><mtext id="w1" style="display:block"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></mtext></math>',
    '<math id="w0"><mtext id="w1" style="display:flex"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></mtext></math>',
    '<math id="w0"><mtext id="w1" style="display:table-cell"><span hidden="until-found" id="w2"><a href="#" id="t1">x</a></span></mtext></math>',
    '<details open style="display:contents" id="w1"><summary id="w2">s</summary><span tabindex="0" id="t1" style="display:inherit">x</span></details>',
    '<details open id="w1"><summary id="w2">s</summary><span tabindex="0" id="t1" style="display:inherit">x</span></details>',
    '<details open style="display:flex" id="w1"><summary id="w2">s</summary><div style="display:table-column" id="w3"><a href="#" id="t1">x</a></div></details>',
    '<details open style="display:flex" id="w1"><summary id="w2" style="display:table-column">s</summary></details>',
    '<details open style="display:flex" id="w1"><summary id="w2" style="display:inline" hidden="until-found"><span tabindex="0" id="t1">x</span></summary></details>',
    '<details open style="display:table-column-group" id="w1"><summary id="w2" style="display:table-column">s</summary></details>',
    '<details open id="w1"><summary id="w2">s</summary><div style="display:table-column-group" id="w3"><div style="display:inherit" tabindex="0" id="t1">x</div></div></details>',
    '<details open id="w1"><summary id="w2" style="display:contents">s</summary><span tabindex="0" id="t1" style="display:inherit">x</span></details>',
    '<details open id="w1"><summary id="w2"><span tabindex="0" id="t1" style="display:inherit">x</span></summary></details>',
    '<details open style="display:contents" id="w1"><summary id="w2">s</summary><select id="t1" style="display:inherit"><option>x</option></select></details>',
    '<select style="display:contents" id="t1"><option>x</option></select>',
    '<div style="display:contents" id="w1"><select id="t1" style="display:inherit"><option>x</option></select></div>',
    '<div style="display:contents" id="w1"><input id="t1" style="display:inherit"></div>',
    '<div style="display:contents" id="w1"><a href="#" id="t1" style="display:inherit">x</a></div>',
    '<div style="display:none" id="w1"><a href="#" id="t1" style="display:inherit">x</a></div>',
    '<details open style="display:table-column-group" id="w1"><summary id="w2">s</summary><div style="display:table-column" tabindex="0" id="t1">x</div></details>',
    '<details open style="display:table-column-group" id="w1"><summary id="w2" style="display:table-column">s</summary><div style="display:table-column" tabindex="0" id="t1">x</div></details>',
    '<details style="display:table-column" id="t1"><span>y</span></details>',
    '<details style="display:table-column-group" id="t1"><span>y</span></details>',
    # a form control, button or fieldset that says table-column is no column (found by a fresh seed)
    '<div style="display:table-column-group" id="w1"><button style="display:table-column" id="t1">x</button></div>',
    '<div style="display:table-column-group" id="w1"><fieldset style="display:table-column" tabindex="0" id="t1">x</fieldset></div>',
    '<span hidden="until-found" style="display:table-column-group" id="w1"><div style="display:table-column" tabindex="0" id="t1">x</div></span>',
    '<div style="display:table-column-group" id="w1"><select style="display:table-column" id="t1"><option>x</option></select></div>',
    '<div style="display:table-column-group" id="w1"><input style="display:table-column" id="t1"></div>',
    # a <math> inside maths is made block-level too (found by a fresh seed)
    '<math id="w0"><mtext id="w1"><math id="w2" style="display:table-column-group"><mi tabindex="0" id="t1">x</mi></math></mtext></math>',
    '<math id="w0"><mtext id="w1" style="display:block"><math id="w2" style="display:table-column-group"><mi tabindex="0" id="t1">x</mi></math></mtext></math>',
    # a <button> closes an open <button> (the parser; found by the generated pages)
    '<button id="a"><button id="b">x</button></button>',
    '<button id="a"><span id="s"><button id="b">x</button></span></button>',
    '<button id="a"><table><tr><td id="c"><button id="b">x</button></td></tr></table></button>',
    '<button id="a"><svg><foreignObject id="f"><button id="b">x</button></foreignObject></svg></button>',
    '<button id="a"><math><mtext id="m"><button id="b">x</button></mtext></math></button>',
    '<button id="a"><object id="o"><button id="b">x</button></object></button>',
    '<button id="a"><marquee id="q"><button id="b">x</button></marquee></button>',
    '<button id="a"><math><annotation-xml id="x"><button id="b">x</button></annotation-xml></math></button>',
    '<button id="a"><svg><desc id="e"><button id="b">x</button></desc></svg></button>',
    '<button id="a" style="display:flex"><div style="display:table-column" id="w1"><button id="b">x</button></div></button>',
    # an <li> closes an open <li> unless a special element other than <address>, <div> or <p>
    # sits between them (the parser; found by the generated pages)
    '<li id="a"><li id="b"><a href="#" id="t1">x</a></li></li>',
    '<li id="a"><div id="d"><li id="b"><a href="#" id="t1">x</a></li></div></li>',
    '<li id="a"><span id="s"><li id="b"><a href="#" id="t1">x</a></li></span></li>',
    '<li id="a"><p id="p"><li id="b"><a href="#" id="t1">x</a></li></p></li>',
    '<li id="a"><ul id="u"><li id="b"><a href="#" id="t1">x</a></li></ul></li>',
    '<li id="a"><button id="c"><li id="b">x</li></button></li>',
    '<li id="a"><address id="d"><li id="b"><a href="#" id="t1">x</a></li></address></li>',
    '<li id="a"><section id="d"><li id="b"><a href="#" id="t1">x</a></li></section></li>',
    '<li id="a"><svg id="v"><foreignObject id="f"><li id="b"><a href="#" id="t1">x</a></li></foreignObject></svg></li>',
    '<li id="a"><table><tr><td id="c"><li id="b"><a href="#" id="t1">x</a></li></td></tr></table></li>',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        def st() -> str:
            d = rng.choice(DISPLAYS)
            return "" if d is None else f' style="{d}"'

        def sv() -> str:
            d = rng.choice(SVG_ATTR)
            return "" if d is None else f' display="{d}"'

        opens, closes = [], []
        for _w in range(rng.randint(0, 2)):
            o, c = rng.choice(WRAPS)
            opens.append(o.format(id=nid("w"), s=nid("w"), st=st(), sv=sv()))
            closes.insert(0, c)
        inner = "".join(rng.choice(TARGETS).format(id=nid("t"), s=nid("t"), m=nid("m"), st=st(), sv=sv())
                        for _t in range(rng.randint(1, 4)))
        out.append("".join(opens) + inner + "".join(closes))
    return out


def cases() -> list[str]:
    return HAND + generated()


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    every = cases()
    got = asyncio.run(base._run(every))
    out = [{"id": f"p{i}", "html": h, "chromium": got["results"][i]} for i, h in enumerate(every)]
    data = {"generator": "tests/make_display_more_tab_stops_chromium.py", "chromium": got["chromium"],
            "seed": SEED, "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['focus']) for c in done)} elements, "
          f"{sum(len(c['chromium']['tabs']) for c in done)} Tab stops, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
