"""Write `tests/visibility_tab_stops_chromium.json`: which elements the Tab key lands on in Chromium
when `visibility` hides them, in what order, and which ones `element.focus()` takes.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_visibility_tab_stops_chromium.py [--seed N --count N --out FILE]

Not a test (pytest skips this file); `tests/test_a11y_visibility_tab_stops.py` replays the answers
with no browser needed. It reuses `tests/make_tab_stops_chromium.py`'s recorder (`_run`, a fresh
tab per page, the same three answers per page) with pages of its own. 0.5.328's recorder wrote
down "`visibility: hidden` takes an element out too and `visibility: visible` inside it brings it
back; not modelled". Two sessions took that at the same time: 0.5.331 (`visibility-v1`,
`tests/make_visibility_chromium.py`, stylesheets too) shipped first, and this second record, made
beside it, is kept as a cross-check (`visibility-v2`, 0.5.332). Two probes in Chromium 159 (the hand
part below, 33 pages) found:

- `visibility: hidden` and `collapse` (any letter case) in `style` take the element out of the Tab
  order and `element.focus()`; `visibility: visible` on an element inside brings it back, in HTML,
  SVG, MathML and HTML inside SVG (`<foreignObject>`). `collapse` on a table, row or cell hides too.
- the last valid value wins, `!important` first, an invalid one (`bogus`, `hidden visible`) is
  skipped, escapes and comments are read as CSS reads them (in the name too).
- `initial` is `visible`; `inherit`, `unset`, `revert` and `revert-layer` take the parent's.
- SVG elements read their own `visibility` attribute as CSS (escapes, comments, CSS-wide keywords;
  `hidden !important` is invalid there); `style` beats it, and `revert-layer` in `style` goes back
  to it. HTML and MathML elements ignore the attribute.
- an `<area>` follows its image's `visibility` (its own and its `<map>`'s don't count).
- a hidden `<details>` loses its built-in summary's stop (and its own `tabindex`); a `<summary>`
  or content with `visibility: visible` inside it stays.
- a hidden checked radio leaves its group as if nothing were checked, and the arrow keys skip a
  hidden radio (not in this record, which holds Tab and `focus()` only; see the test file).
  0.5.331 read the SVG attribute without escapes or comments and `revert-layer` as the parent's
  value; `visibility-v2` reads both as above.
- `hidden`, `inert`, `<template>`, a closed `<details>`, `tabindex="-1"` and `disabled` still win
  over `visibility: visible` inside them.
- a `<video controls>` with `visibility: hidden` takes `element.focus()` but no Tab stop (written
  down, not modelled: only the Tab order is).

The rest are generated from a fixed seed: zero to two HTML wrappers (plain, or a `visibility` in
`style`, sometimes with `display: contents`, `hidden`, a `<table>` or an open `<details>`) around
one to four targets (links, controls, frames, `<details>`, elements with `tabindex`, radios), each
with a `visibility` in `style` or not; or an `<svg>` and an inner `<g>` with `visibility` in `style`
or the attribute around SVG targets, sometimes inside an HTML wrapper with a `visibility`. Every
element inside a target has an id of its own (the shared recorder folds two id-less stops in a row
into one), and no page uses `<video>` (see above).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
from pathlib import Path

if str(Path(__file__).parent) not in sys.path:   # run as a script; pytest has it already
    sys.path.insert(0, str(Path(__file__).parent))
import make_tab_stops_chromium as base  # noqa: E402  (the recorder this file reuses)

OUT = Path(__file__).with_name("visibility_tab_stops_chromium.json")
SEED = 20270331
GENERATED = 300

HAND = [
    '<div style="visibility:hidden" id="w1"><a href="#" id="t1">x</a><a href="#" style="visibility:visible" id="t2">x</a></div><a href="#" id="t3">x</a>',
    '<a href="#" style="visibility:collapse" id="t1">x</a><button style="visibility:hidden" id="t2">x</button><button style="visibility: HIDDEN" id="t3">x</button>',
    '<a href="#" style="visibility:hidden;visibility:visible" id="t1">x</a><a href="#" style="visibility:hidden !important;visibility:visible" id="t2">x</a><a href="#" style="visibility:hidden;visibility:bogus" id="t3">x</a>',
    '<div style="visibility:hidden" id="w1"><a href="#" style="visibility:initial" id="t1">x</a><a href="#" style="visibility:unset" id="t2">x</a><a href="#" style="visibility:inherit" id="t3">x</a><a href="#" style="visibility:revert" id="t4">x</a><a href="#" style="visibility:revert-layer" id="t5">x</a></div>',
    '<div style="visibility:hidden" tabindex="0" id="t1"><span tabindex="0" style="visibility:visible" id="t2">x</span></div>',
    '<div visibility="hidden" id="w1"><a href="#" id="t1">x</a></div>',
    '<svg id="w1"><rect tabindex="0" visibility="hidden" id="t1"/><g visibility="hidden" id="w2"><rect tabindex="0" id="t2"/><rect tabindex="0" visibility="visible" id="t3"/></g><rect tabindex="0" visibility="hidden" style="visibility:visible" id="t4"/><rect tabindex="0" visibility=" HIDDEN " id="t5"/></svg>',
    '<svg id="w1"><a href="#" visibility="collapse" id="t1"><text>x</text></a><a href="#" style="visibility:hidden" id="t2"><text>x</text></a><rect tabindex="0" visibility="bogus" id="t3"/><rect tabindex="0" visibility="inherit" id="t4"/></svg>',
    '<math id="w1"><mi tabindex="0" style="visibility:hidden" id="t1">x</mi><mi tabindex="0" visibility="hidden" id="t2">x</mi></math>',
    '<map name="m" id="w1"><area href="#" id="t1" style="visibility:hidden"></map><img usemap="#m" src="data:," width="9" height="9" id="i1">',
    '<map name="m" id="w1" style="visibility:hidden"><area href="#" id="t1"></map><img usemap="#m" src="data:," width="9" height="9" id="i1">',
    '<map name="m" id="w1"><area href="#" id="t1"></map><img usemap="#m" src="data:," width="9" height="9" style="visibility:hidden" id="i1">',
    '<details style="visibility:hidden" id="t1">y</details><details style="visibility:hidden" open id="w1"><summary id="t2">s</summary><a href="#" id="t3">x</a></details><details style="visibility:hidden" open id="w2"><summary style="visibility:visible" id="t4">s</summary><a href="#" style="visibility:visible" id="t5">x</a></details>',
    '<details style="visibility:hidden" tabindex="0" id="t1">y</details><details open id="w1"><summary style="visibility:hidden" id="t2">s</summary></details>',
    '<input type="radio" name="r" id="t1"><input type="radio" name="r" style="visibility:hidden" id="t2" checked><input type="radio" name="r" id="t3">',
    '<iframe style="visibility:hidden" srcdoc="" title="f" id="t1"></iframe><video controls style="visibility:hidden" id="t2"></video><select style="visibility:hidden" id="t3"><option>x</option></select>',
    '<div contenteditable style="visibility:hidden" id="t1">x<span style="visibility:visible" id="w1">y</span></div><div contenteditable id="t2">x<a href="#" style="visibility:hidden" tabindex="0" id="t3">y</a></div>',
    '<div style="display:contents;visibility:hidden" id="w1"><a href="#" id="t1">x</a></div><div style="visibility:hidden" id="w2"><div style="display:contents" id="w3"><a href="#" style="visibility:visible" id="t2">x</a></div></div>',
    '<div style="visibility:hidden" id="w1"><svg id="w2"><a href="#" id="t1"><text>x</text></a><a href="#" visibility="visible" id="t2"><text>x</text></a></svg></div>',
    '<svg visibility="hidden" id="w1"><foreignObject width="50" height="50" id="w2"><button id="t1">x</button><button style="visibility:visible" id="t2">x</button></foreignObject></svg>',
    '<dialog open style="visibility:hidden" id="w1"><button id="t1">x</button></dialog><table style="visibility:collapse" id="w2"><tr><td><a href="#" id="t2">x</a></td></tr></table>',
    '<table id="w1"><tr style="visibility:collapse" id="w2"><td><a href="#" id="t1">x</a></td></tr><tr><td style="visibility:collapse" id="w3"><a href="#" id="t2">x</a></td></tr></table>',
    '<div style="visibility:hidden" id="w1"><input type="radio" name="q" id="t1" checked></div><input type="radio" name="q" id="t2"><input type="radio" name="q" id="t3">',
    '<button style="visibility:hidden" id="t1">x<span tabindex="0" style="visibility:visible" id="t2">y</span></button><fieldset style="visibility:hidden" id="w1"><legend style="visibility:visible" id="w2"><a href="#" id="t3">x</a></legend></fieldset>',
    '<svg id="w1"><g visibility="hidden" id="w2"><rect tabindex="0" visibility="inherit" id="t1"/><rect tabindex="0" visibility="initial" id="t2"/><rect tabindex="0" visibility="unset" id="t3"/><rect tabindex="0" visibility="revert" id="t4"/></g></svg>',
    '<svg id="w1"><rect tabindex="0" visibility="hidden" style="visibility:revert-layer" id="t1"/><rect tabindex="0" visibility="hidden" style="visibility:revert" id="t2"/><rect tabindex="0" visibility="hidden" style="visibility:inherit" id="t3"/><rect tabindex="0" visibility="hidden" style="visibility:bogus" id="t4"/></svg>',
    '<svg id="w1"><rect tabindex="0" visibility="hid\\64 en" id="t1"/><rect tabindex="0" visibility="hidden /*x*/" id="t2"/><rect tabindex="0" visibility="hidden !important" id="t3"/><rect tabindex="0" style="visibility:hid\\64 en" id="t4"/></svg>',
    '<div style="visibility:hidden" id="w1"><svg id="w2"><rect tabindex="0" visibility="visible" id="t1"/><rect tabindex="0" style="visibility:initial" id="t2"/></svg></div>',
    '<div style="visibility:hidden" id="w1"><math id="w2"><mi tabindex="0" style="visibility:visible" id="t1">x</mi><mi tabindex="0" id="t2">x</mi></math></div>',
    '<a href="#" style="visibility : hidden" id="t1">x</a><a href="#" style="/*c*/visibility:hidden" id="t2">x</a><a href="#" style="visibility:hidden visible" id="t3">x</a><a href="#" style="vis\\69 bility:hidden" id="t4">x</a>',
    '<div hidden id="w1"><a href="#" style="visibility:visible" id="t1">x</a></div><template id="w2"><a href="#" style="visibility:visible" id="t2">x</a></template><details id="w3"><summary id="t3">s</summary><a href="#" style="visibility:visible" id="t4">x</a></details>',
    '<div style="visibility:hidden" id="w1"><div inert id="w2"><a href="#" style="visibility:visible" id="t1">x</a></div><a href="#" tabindex="-1" style="visibility:visible" id="t2">x</a><button disabled style="visibility:visible" id="t3">x</button></div>',
    '<a href="#" id="t0">x</a><a href="#" tabindex="2" style="visibility:hidden" id="t1">x</a><a href="#" tabindex="1" id="t2">x</a><div style="visibility:hidden" id="w1"><a href="#" tabindex="1" style="visibility:visible" id="t3">x</a></div>',
]

VIS = ("visibility:hidden", "visibility:collapse", "visibility:visible", "visibility:inherit",
       "visibility:initial", "visibility:unset", "visibility:revert", "visibility:revert-layer",
       "VISIBILITY: HIDDEN", "visibility:hidden !important;visibility:visible",
       "visibility:visible;visibility:hidden", "visibility:hidden;visibility:bogus",
       "visibility:hidden visible", "vis\\69 bility:hidden", "/*c*/visibility:collapse")
STYLES = (None,) * 8 + VIS
EXTRA = ("",) * 10 + (' tabindex="0"', ' tabindex="1"', ' tabindex="-1"', " hidden", " disabled")

# (opening, closing); {id} the wrapper's id, {s} a style attribute or nothing
OUTER = (
    ('<div id="{id}"{s}>', "</div>"),
    ('<div id="{id}"{s}>', "</div>"),
    ('<span id="{id}"{s}>', "</span>"),
    ('<section style="display:contents" id="{id}">', "</section>"),
    ('<div style="display:contents;visibility:hidden" id="{id}">', "</div>"),
    ('<div hidden id="{id}"{s}>', "</div>"),
    ('<fieldset id="{id}"{s}>', "</fieldset>"),
    ('<table id="{id}"{s}><tr><td>', "</td></tr></table>"),
    ('<table id="{id}"><tr{s}><td>', "</td></tr></table>"),
    ('<details open id="{id}"{s}><summary id="{id}s">s</summary>', "</details>"),
    ('<dialog open id="{id}"{s}>', "</dialog>"),
    ('<form id="{id}"{s}>', "</form>"),
)
# {id} the target's id, {a} its extra attributes
TARGETS = (
    '<a href="#" id="{id}"{a}>x</a>',
    '<button id="{id}"{a}>x</button>',
    '<input id="{id}"{a}>',
    '<select id="{id}"{a}><option>x</option></select>',
    '<textarea id="{id}"{a}></textarea>',
    '<div tabindex="0" id="{id}"{a}>x</div>',
    '<span id="{id}"{a}>x</span>',
    '<details id="{id}"{a}>y</details>',
    '<details open id="{id}"{a}><summary id="{id}s">s</summary><a href="#" id="{id}a">y</a></details>',
    '<iframe srcdoc="" title="f" id="{id}"{a}></iframe>',
    '<div contenteditable id="{id}"{a}>x</div>',
    '<input type="radio" name="g" id="{id}"{a}>',
    '<input type="radio" name="g" checked id="{id}"{a}>',
    '<button id="{id}"{a}>x<span tabindex="0" style="visibility:visible" id="{id}v">y</span></button>',
)
SVG_VIS = ("",) * 6 + (' style="visibility:hidden"', ' visibility="hidden"', ' visibility="collapse"',
                       ' visibility="visible"', ' style="visibility:visible"', ' visibility="inherit"',
                       ' visibility="initial"', ' visibility="unset"', ' visibility=" HIDDEN "',
                       ' visibility="hidden" style="visibility:visible"',
                       ' visibility="visible" style="visibility:hidden"',
                       ' visibility="hidden" style="visibility:revert-layer"',
                       ' visibility="hidden" style="visibility:revert"',
                       ' visibility="hidden !important"', ' visibility="bogus"')
SVG_TARGETS = (
    '<rect tabindex="0" width="5" height="5" id="{id}"{a}/>',
    '<a href="#" id="{id}"{a}><text>x</text></a>',
    '<text tabindex="0" id="{id}"{a}>x</text>',
    '<g tabindex="0" id="{id}"{a}><rect tabindex="0" width="5" height="5" id="{id}r"/></g>',
    '<foreignObject width="50" height="50" id="{id}"{a}><button id="{id}b">x</button>'
    '<button style="visibility:visible" id="{id}c">x</button></foreignObject>',
)
HTML_AROUND_SVG = ("", "", ' style="visibility:hidden"', ' style="visibility:collapse"', ' style="visibility:visible"')
_MAP = '<map name="m{n}" id="{id}m"{ms}><area href="#" id="{id}"{a}></map><img usemap="#m{n}" src="data:," width="9" height="9" id="{id}i"{s}>'


def _style(rng: random.Random) -> str:
    s = rng.choice(STYLES)
    return "" if s is None else f' style="{s}"'


def _html_page(rng: random.Random, nid) -> str:
    opens, closes = [], []
    for _w in range(rng.randint(0, 2)):
        o, c = rng.choice(OUTER)
        opens.append(o.format(id=nid("w"), s=_style(rng)))
        closes.insert(0, c)
    inner = ""
    for _t in range(rng.randint(1, 4)):
        if rng.random() < 0.08:
            i = nid("t")
            inner += _MAP.format(n=i, id=i, a=_style(rng), ms=_style(rng), s=_style(rng))
        else:
            inner += rng.choice(TARGETS).format(id=nid("t"), a=_style(rng) + rng.choice(EXTRA))
    return "".join(opens) + inner + "".join(closes)


def _svg_page(rng: random.Random, nid) -> str:
    around = rng.choice(HTML_AROUND_SVG)
    out = (f'<div id="{nid("w")}"{around}>' if around else "") + f'<svg id="{nid("w")}"{rng.choice(SVG_VIS)}>'
    if rng.random() < 0.6:
        out += f'<g id="{nid("w")}"{rng.choice(SVG_VIS)}>'
        close = "</g></svg>"
    else:
        close = "</svg>"
    inner = "".join(rng.choice(SVG_TARGETS).format(id=nid("t"), a=rng.choice(SVG_VIS))
                    for _t in range(rng.randint(1, 4)))
    return out + inner + close + ("</div>" if around else "")


def generated(seed: int = SEED, count: int = GENERATED) -> list[str]:
    rng = random.Random(seed)
    out = []
    for _ in range(count):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        out.append(_svg_page(rng, nid) if rng.random() < 0.3 else _html_page(rng, nid))
    return out


def cases(seed: int = SEED, count: int = GENERATED) -> list[str]:
    return HAND + generated(seed, count)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Record Chromium's Tab stops on pages that use `visibility`.")
    ap.add_argument("--seed", type=int, default=SEED, help="seed for the generated pages (a fresh run: another seed)")
    ap.add_argument("--count", type=int, default=GENERATED, help="how many generated pages")
    ap.add_argument("--out", type=Path, default=OUT, help="where to write the record")
    a = ap.parse_args(argv)
    every = cases(a.seed, a.count)
    got = asyncio.run(base._run(every))
    out = [{"id": f"p{i}", "html": h, "chromium": got["results"][i]} for i, h in enumerate(every)]
    data = {"generator": "tests/make_visibility_tab_stops_chromium.py", "chromium": got["chromium"],
            "seed": a.seed, "hand": len(HAND), "generated": a.count, "cases": out}
    a.out.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {a.out} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['focus']) for c in done)} elements, "
          f"{sum(len(c['chromium']['tabs']) for c in done)} Tab stops, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
