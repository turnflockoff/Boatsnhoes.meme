"""Write `tests/visibility_chromium.json`: which elements the Tab key lands on in Chromium when
`visibility` hides things, in what order, and which ones `element.focus()` takes.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_visibility_chromium.py

Not a test (pytest skips this file); `tests/test_a11y_visibility.py` replays the answers with no
browser needed. It reuses `tests/make_tab_stops_chromium.py`'s recorder (`_run`, a fresh tab per
page at Playwright's default 1280 x 720 window, the same three answers per page) with pages of its
own. Until 0.5.331 the Tab order (`a11y_check.tab_order`) read no `visibility` at all, the limit the
0.5.328 and 0.5.329 BUILD-LOG entries wrote down ("`visibility` still isn't read"). A first probe
in Chromium 159 (the hand part below) found:

- `visibility: hidden` or `collapse` takes the element out of the Tab order and `element.focus()`
  doesn't take it, but it takes nothing else out: `visibility` is inherited, and `visibility:
  visible` on an element inside brings that one back (a `<summary>` inside a hidden `<details>`,
  a link inside a hidden `contenteditable` box, an SVG link inside a hidden `<div>`).
- `inherit`, `unset` and `revert` take the parent's value, `initial` is `visible`; the last valid
  declaration wins, `!important` first; a comment inside the word breaks it (`vis/**/ibility`).
- stylesheets count, with the same cascade as `display`: `!important` in `style`, `!important` in
  a sheet, `style`, then a sheet (by specificity, then order); `revert-layer` in `style` goes back
  to the sheet's value.
- SVG elements read their own `visibility` attribute too (any letter case, spaces ignored; `style`
  and sheet rules beat it); HTML and MathML elements ignore it.
- an `<area>` follows its image's `visibility`, not its own.
- a checked radio with `visibility: hidden` leaves its group as if nothing were checked.
- one difference between Tab and `element.focus()`: a `<video controls>` with `visibility:
  hidden` takes `focus()` but Tab skips it. Only the Tab order is modelled (a limit in the log).
- a `contenteditable` box that is itself hidden by `visibility` is a trap for this recorder: with a
  visible `<button>`, `<select>` or `tabindex` element inside it, Tab leaves the last stop before
  it for no element at all (`document.activeElement` is the `<body>`), so the recorder stops there
  and never sees the stops after it; a visible `<input>` or `<textarea>` inside is a stop. Not
  modelled, so no page here puts an element inside a hidden editing box (a test keeps it so).

The rest are generated from a fixed seed: zero to two HTML wrappers (plain, or with `visibility`
in `style`, sometimes with `display` too) around one to four targets, each with a `visibility` in
`style` or a class a `<style>` at the top gives one; or an `<svg>` and an inner `<g>` with the
`visibility` attribute or `style`. No `@media` (one window size), no `<use>` pointing at anything.
Every element inside a target has an id of its own (the shared recorder folds two id-less stops
in a row into one).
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

OUT = Path(__file__).with_name("visibility_chromium.json")
SEED = 20270106
GENERATED = 300
_IMG = 'src="data:," width="9" height="9"'

HAND = [
    # the limit 0.5.328 and 0.5.329 wrote down: visibility
    '<div style="visibility:hidden" id="w1"><a href="#" id="t1">x</a></div><a href="#" id="t2">x</a>',
    '<div style="visibility:hidden" id="w1"><a href="#" style="visibility:visible" id="t1">x</a></div>',
    '<div style="visibility:collapse" id="w1"><a href="#" id="t1">x</a></div>',
    '<a href="#" style="visibility:hidden" id="t1">x</a><button style="visibility:hidden" id="t2">x</button>',
    '<div style="visibility:hidden" id="w1"><div style="visibility:inherit" id="w2"><a href="#" id="t1">x</a></div><div style="visibility:initial" id="w3"><a href="#" id="t2">x</a></div><div style="visibility:unset" id="w4"><a href="#" id="t3">x</a></div><div style="visibility:revert" id="w5"><a href="#" id="t4">x</a></div></div>',
    '<div style="visibility:hidden;visibility:bogus" id="w1"><a href="#" id="t1">x</a></div><div style="visibility:hidden !important;visibility:visible" id="w2"><a href="#" id="t2">x</a></div>',
    '<div style="visibility:visible;visibility:hidden" id="w1"><a href="#" id="t1">x</a></div><div style="visibility:Hidden" id="w2"><a href="#" id="t2">x</a></div>',
    '<div style="vis/**/ibility:hidden" id="w1"><a href="#" id="t1">x</a></div><div style="visibility:/**/hidden" id="w2"><a href="#" id="t2">x</a></div>',
    '<div style="visibilit\\79:hidden" id="w1"><a href="#" id="t1">x</a></div><div style="VISIBILITY : HIDDEN" id="w2"><a href="#" id="t2">x</a></div>',
    '<details open style="visibility:hidden" id="w1"><summary id="t1">s</summary><a href="#" style="visibility:visible" id="t2">x</a></details>',
    '<details style="visibility:hidden" id="t1">y</details><details style="visibility:hidden" id="t2"><summary style="visibility:visible" id="t3">s</summary></details>',
    '<div style="visibility:hidden" tabindex="0" id="t1"><span tabindex="0" style="visibility:visible" id="t2">x</span></div>',
    '<a href="#" id="t0">x</a><a href="#" tabindex="1" style="visibility:hidden" id="t1">x</a><a href="#" tabindex="2" id="t2">x</a>',
    '<div style="visibility:hidden" id="w1"><div style="display:none" id="w2"><a href="#" style="visibility:visible" id="t1">x</a></div></div>',
    '<div style="visibility:hidden" id="w1"><div hidden="until-found" id="w2"><a href="#" style="visibility:visible" id="t1">x</a></div><div hidden="until-found" tabindex="0" style="visibility:visible" id="t2"></div></div>',
    '<dialog open style="visibility:hidden" id="w1"><button id="t1">x</button><button style="visibility:visible" id="t2">x</button></dialog>',
    '<div style="display:contents;visibility:hidden" id="w1"><a href="#" id="t1">x</a></div>',
    '<div style="visibility:hidden" id="w1"><div style="display:contents;visibility:visible" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<input type="radio" name="r" id="t1"><input type="radio" name="r" style="visibility:hidden" id="t2" checked><input type="radio" name="r" id="t3">',
    '<input type="radio" name="r" style="visibility:hidden" id="t1"><input type="radio" name="r" id="t2"><input type="radio" name="q" style="visibility:hidden" id="t3"><input type="radio" name="q" style="visibility:hidden" id="t4">',
    '<iframe style="visibility:hidden" srcdoc="" title="f" id="t1"></iframe><video controls style="visibility:hidden" id="t2"></video><div contenteditable style="visibility:hidden" id="t3">x</div>',
    '<select style="visibility:hidden" id="t1"><option style="visibility:visible">x</option></select><a href="#" id="t2">y</a><textarea style="visibility:collapse" id="t3"></textarea><input style="visibility:hidden" id="t4">',
    '<div visibility="hidden" id="w1"><a href="#" id="t1">x</a></div>',
    # <area> follows its image
    '<map name="m" id="w1"><area href="#" id="t1" style="visibility:hidden"></map><img usemap="#m" ' + _IMG + ' id="i1"><map name="n" id="w2"><area href="#" id="t2"></map><img usemap="#n" ' + _IMG + ' style="visibility:hidden" id="i2">',
    '<div style="visibility:hidden" id="w1"><map name="m" id="w2"><area href="#" id="t1"></map></div><img usemap="#m" ' + _IMG + ' id="i1">',
    '<div style="visibility:hidden" id="w1"><img usemap="#m" ' + _IMG + ' id="i1"></div><map name="m" id="w2"><area href="#" style="visibility:visible" id="t1"></map>',
    # SVG: its own visibility attribute; MathML: style only
    '<svg id="w1"><rect tabindex="0" visibility="hidden" id="t1"/><g visibility="hidden" id="w2"><rect tabindex="0" id="t2"/><rect tabindex="0" visibility="visible" id="t3"/></g><rect tabindex="0" style="visibility:hidden" id="t4"/></svg>',
    '<svg id="w1"><rect tabindex="0" visibility="hidden" style="visibility:visible" id="t1"/><rect tabindex="0" visibility="HIDDEN" id="t2"/><rect tabindex="0" visibility=" hidden " id="t3"/><rect tabindex="0" visibility="collapse" id="t4"/></svg>',
    '<svg id="w1"><rect tabindex="0" visibility="bogus" id="t1"/><g visibility="hidden" id="w2"><rect tabindex="0" visibility="inherit" id="t2"/><rect tabindex="0" visibility="initial" id="t3"/></g></svg>',
    '<svg visibility="hidden" id="w1"><a href="#" id="t1"><text>x</text></a><a href="#" visibility="visible" id="t2"><text>y</text></a></svg>',
    '<div style="visibility:hidden" id="w1"><svg id="w2"><a href="#" id="t1"><text>x</text></a><a href="#" visibility="visible" id="t2"><text>y</text></a></svg></div>',
    '<svg id="w1"><g visibility="hidden" id="w2"><foreignObject width="50" height="50" id="w3"><button id="t1">x</button><button style="visibility:visible" id="t2">y</button></foreignObject></g></svg>',
    '<math id="w1"><mi style="visibility:hidden" tabindex="0" id="t1">x</mi><mi visibility="hidden" tabindex="0" id="t2">x</mi></math>',
    '<math style="visibility:hidden" id="w1"><mi tabindex="0" id="t1">x</mi><mi style="visibility:visible" tabindex="0" id="t2">x</mi></math>',
    # stylesheets
    '<style>.h{visibility:hidden}</style><div class="h" id="w1"><a href="#" id="t1">x</a><a href="#" style="visibility:visible" id="t2">x</a></div>',
    '<style>#t1{visibility:hidden !important}</style><a href="#" id="t1" style="visibility:visible">x</a><a href="#" id="t2">x</a>',
    '<style>a{visibility:hidden}</style><a href="#" id="t1" style="visibility:visible">x</a><a href="#" id="t2">x</a>',
    '<style>#t1{visibility:visible} a{visibility:hidden}</style><a href="#" id="t1">x</a><a href="#" id="t2">x</a>',
    '<style>a{visibility:hidden} a{visibility:visible}</style><a href="#" id="t1">x</a><style>.z{visibility:hidden}</style><a href="#" class="z" id="t2">x</a>',
    '<style>a{visibility:hidden !important}</style><a href="#" id="t1" style="visibility:visible">x</a><a href="#" id="t2" style="visibility:visible !important">x</a>',
    '<style>rect{visibility:visible}</style><svg id="w1"><rect tabindex="0" visibility="hidden" id="t1"/></svg><svg id="w2"><rect tabindex="0" visibility="hidden" style="visibility:hidden" id="t2"/></svg>',
    '<style>#t1{visibility:visible}</style><div style="visibility:hidden" id="w1"><a href="#" style="visibility:revert-layer" id="t1">x</a><a href="#" style="visibility:revert-layer" id="t2">x</a></div>',
    '<style>#t1{visibility:revert-layer}#t2{visibility:revert}</style><div style="visibility:hidden" id="w1"><a href="#" id="t1">x</a><a href="#" id="t2">x</a></div>',
    '<style>.off > a{visibility:hidden}</style><div class="off" id="w1"><a href="#" id="t1">x</a><span id="w2"><a href="#" id="t2">x</a></span></div>',
    '<style>div a:first-child{visibility:hidden} [data-h]{visibility:collapse}</style><div id="w1"><a href="#" id="t1">x</a><a href="#" id="t2">x</a><a href="#" data-h id="t3">x</a></div>',
    '<style>:root{visibility:hidden} body *{visibility:visible}</style><a href="#" id="t1">x</a>',
    '<style>.h{visibility:hidden}</style><map name="m" id="w1"><area href="#" class="h" id="t1"></map><img usemap="#m" ' + _IMG + ' id="i1"><map name="n" id="w2"><area href="#" id="t2"></map><img usemap="#n" ' + _IMG + ' class="h" id="i2">',
    '<style>a:hover{visibility:hidden} a:focus{visibility:hidden}</style><a href="#" id="t1">x</a>',
]

# None: no style attribute; anything else: written as style="<value>"
STYLES = (None,) * 8 + ("visibility:hidden", "visibility:collapse", "visibility:visible",
                        "visibility:inherit", "visibility:initial", "visibility:unset",
                        "visibility:revert", "visibility:hidden !important;visibility:visible",
                        "visibility:visible;visibility:hidden", "visibility:bogus",
                        "VISIBILITY:HIDDEN", "visibility:hidden;display:contents")
CLASSES = ("",) * 6 + (' class="h"', ' class="v"', ' class="hi"')
EXTRA = ("",) * 10 + (" hidden", ' tabindex="0"', ' tabindex="1"', ' tabindex="-1"')
SHEET = "<style>.h{visibility:hidden}.v{visibility:visible}.hi{visibility:hidden !important}</style>"

# (opening, closing); {id} the wrapper's id, {c} a class
OUTER = (
    ('<div id="{id}"{c}>', "</div>"),
    ('<div style="visibility:hidden" id="{id}"{c}>', "</div>"),
    ('<div style="visibility:collapse" id="{id}"{c}>', "</div>"),
    ('<div style="visibility:visible" id="{id}"{c}>', "</div>"),
    ('<div style="visibility:hidden;display:contents" id="{id}"{c}>', "</div>"),
    ('<div style="display:contents" id="{id}"{c}>', "</div>"),
    ('<div style="visibility:hidden" tabindex="0" id="{id}"{c}>', "</div>"),
    ('<section style="visibility:hidden;display:flex" id="{id}"{c}>', "</section>"),
    ('<details open style="visibility:hidden" id="{id}"{c}><summary id="{id}s">s</summary>', "</details>"),
    ('<details open id="{id}"{c}><summary style="visibility:hidden" id="{id}s">s</summary>', "</details>"),
    ('<dialog open style="visibility:hidden" id="{id}"{c}>', "</dialog>"),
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
)
SVG_VIS = ("",) * 6 + (' style="visibility:hidden"', ' visibility="hidden"', ' visibility="collapse"',
                       ' style="visibility:visible"', ' visibility="visible"', ' visibility="HIDDEN"',
                       ' visibility="hidden" style="visibility:visible"',
                       ' visibility="visible" style="visibility:hidden"', ' visibility="inherit"')
SVG_TARGETS = (
    '<rect tabindex="0" width="5" height="5" id="{id}"{a}/>',
    '<a href="#" id="{id}"{a}><text>x</text></a>',
    '<text tabindex="0" id="{id}"{a}>x</text>',
    '<g tabindex="0" id="{id}"{a}><rect tabindex="0" width="5" height="5" id="{id}r"/></g>',
    '<foreignObject width="50" height="50" id="{id}"{a}><button id="{id}b">x</button></foreignObject>',
)


def _html_page(rng: random.Random, nid) -> str:
    opens, closes = [], []
    for _w in range(rng.randint(0, 2)):
        o, c = rng.choice(OUTER)
        opens.append(o.format(id=nid("w"), c=rng.choice(CLASSES)))
        closes.insert(0, c)

    def extra() -> str:
        s = rng.choice(STYLES)
        return ("" if s is None else f' style="{s}"') + rng.choice(CLASSES) + rng.choice(EXTRA)

    inner = "".join(rng.choice(TARGETS).format(id=nid("t"), a=extra()) for _t in range(rng.randint(1, 4)))
    return SHEET + "".join(opens) + inner + "".join(closes)


def _svg_page(rng: random.Random, nid) -> str:
    out = f'<svg id="{nid("w")}"{rng.choice(SVG_VIS)}>'
    if rng.random() < 0.6:
        out += f'<g id="{nid("w")}"{rng.choice(SVG_VIS)}>'
        close = "</g></svg>"
    else:
        close = "</svg>"
    inner = "".join(rng.choice(SVG_TARGETS).format(id=nid("t"), a=rng.choice(SVG_VIS))
                    for _t in range(rng.randint(1, 4)))
    return out + inner + close


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        out.append(_svg_page(rng, nid) if rng.random() < 0.25 else _html_page(rng, nid))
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
    data = {"generator": "tests/make_visibility_chromium.py", "chromium": got["chromium"],
            "seed": SEED, "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['focus']) for c in done)} elements, "
          f"{sum(len(c['chromium']['tabs']) for c in done)} Tab stops, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
