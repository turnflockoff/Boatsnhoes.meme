"""Write `tests/display_tab_stops_chromium.json`: which elements the Tab key lands on in Chromium
when `display` takes things out of the page, in what order, and which ones `element.focus()` takes.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_display_tab_stops_chromium.py

Not a test (pytest skips this file); `tests/test_a11y_display_tab_stops.py` replays the answers
with no browser needed. It reuses `tests/make_tab_stops_chromium.py`'s recorder (`_run`, a fresh
tab per page, the same three answers per page) with pages of its own. Until 0.5.328 the Tab order
(`a11y_check.tab_order`) read no `display` at all, and the 0.5.327 BUILD-LOG entry wrote down that
"`display:none` in `style` still doesn't take anything out of the Tab order, HTML or SVG". A first
probe in Chromium 159 (about 60 pages, the hand part below) found:

- `display: none` in the `style` attribute takes the element and everything inside it out, in HTML,
  SVG and MathML, and a `display: block` further in doesn't bring anything back. The last valid
  `display` wins and `!important` beats the rest (`aria-v24`'s reading); an invalid one is skipped.
- a closed `<dialog>` and a `<datalist>` hold no Tab stops (the browser's own stylesheet gives them
  `display: none`), unless `style` gives them another `display`; `hidden` with `style="display:
  block"` or `display: revert` is shown again, with `revert-layer` it stays hidden.
- `hidden="until-found"` keeps the element (a `tabindex` on it works) and takes out what it holds,
  but only on a box that can hide it: on a `<span>`, or `style="display:inline"`, nothing is hidden.
- `display: contents` takes the element itself out, not what it holds; for replaced elements
  (`<input>`, `<select>`, `<textarea>`, `<iframe>`, `<video>`, `<img>`, ...), MathML, and SVG
  elements other than `<g>`, `<use>`, `<tspan>` and a nested `<svg>` it works like `none`. A
  `<details>` with no `<summary>` keeps its built-in summary's stop.
- SVG elements also read their own `display` attribute (any letter case, spaces around it ignored;
  `style` beats it); HTML and MathML elements ignore a `display` attribute.
- an `<area>` follows its image: its own `display`, and its `<map>`'s, don't count; an image with
  `display: none` or `contents` takes the area out.
- a checked radio that isn't drawn leaves its group as if nothing were checked.
- a `<use>` pointing at a focusable element gets a Tab stop for its copy (Tab lands inside the
  `<use>`'s own shadow tree, recorded as the `<use>`), whatever the `<use>`'s own `display`; not
  modelled, so every `<use>` here points at nothing.
- `visibility: hidden` takes an element out too and `visibility: visible` inside it brings it back;
  not modelled when this was recorded (a limit written down in the log), so no page here uses it.
  Since 0.5.331 it is, with its own record (`tests/make_visibility_chromium.py`).

The rest are generated from a fixed seed: zero to two HTML wrappers (plain, `display` in `style`,
`hidden` with or without a `display`, `hidden="until-found"`, a `<dialog>`, a `<datalist>`, an open
`<details>`) around one to four targets (links, controls, frames, media, `<details>`, elements with
`tabindex`), each with a `display` in `style` or not and sometimes `hidden`; or an `<svg>` and an
inner `<g>` with `display` in `style` or the attribute around SVG targets. Every element inside a
target has an id of its own: the shared recorder writes an element with no id as its tag and
counts two such stops in a row as one (it does so for a `<video>`'s own controls).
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

OUT = Path(__file__).with_name("display_tab_stops_chromium.json")
SEED = 20270105
GENERATED = 300
_IMG = 'src="data:," width="9" height="9"'

HAND = [
    # the limit 0.5.327 wrote down: display:none in style
    '<div style="display:none" id="w1"><a href="#" id="t1">x</a></div><a href="#" id="t2">x</a>',
    '<a href="#" style="display:none" id="t1">x</a><button style="display: none !important" id="t2">x</button>',
    '<div style="display:none;display:block" id="w1"><a href="#" id="t1">x</a></div>',
    '<div style="display:none !important;display:block" id="w1"><a href="#" id="t1">x</a></div>',
    '<div style="DISPLAY : NONE" id="w1"><a href="#" id="t1">x</a></div><div style="display:bogus" id="w2"><a href="#" id="t2">x</a></div>',
    '<div style="display:none" id="w1"><div style="display:block" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<div style="display:none" tabindex="1" id="t1"></div><a href="#" tabindex="2" id="t2">x</a><a href="#" style="display:contents" tabindex="1" id="t3">x</a>',
    '<details id="w1" style="display:none"><summary id="t1">s</summary></details><details id="t2" style="display:none"></details>',
    '<select style="display:none" id="t1"><option>x</option></select><input type="radio" name="r" style="display:none" id="t2" checked><input type="radio" name="r" id="t3">',
    '<input type="radio" name="r" id="t1"><input type="radio" name="r" style="display:none" id="t2" checked><input type="radio" name="r" id="t3">',
    '<iframe style="display:none" srcdoc="" title="f" id="t1"></iframe><div contenteditable style="display:none" id="t2">x</div>',
    '<div display="none" id="w1"><a href="#" id="t1">x</a></div>',
    # hidden, and a display that shows it again
    '<div hidden style="display:block" id="w1"><a href="#" id="t1">x</a></div>',
    '<div hidden style="display:revert" id="w1"><a href="#" id="t1">x</a></div>',
    '<div hidden style="display:revert-layer" id="w1"><a href="#" id="t1">x</a></div>',
    '<div hidden style="display:contents" tabindex="0" id="t1"><a href="#" id="t2">x</a></div>',
    # the browser's own stylesheet: <dialog> and <datalist>
    '<dialog id="w1"><button id="t1">x</button></dialog>',
    '<dialog open id="w1"><button id="t1">x</button></dialog>',
    '<dialog style="display:block" id="w1"><button id="t1">x</button></dialog>',
    '<dialog tabindex="0" id="t0"><button id="t1">x</button></dialog>',
    '<dialog open style="display:none" id="w1"><button id="t1">x</button></dialog><dialog style="display:revert" id="w2"><button id="t2">x</button></dialog>',
    '<dialog style="display:contents" id="w1"><button id="t1">x</button></dialog><dialog style="display:inherit" id="w2"><button id="t2">x</button></dialog>',
    '<div style="display:contents" id="w1"><dialog style="display:inherit" id="w2"><button id="t1">x</button></dialog></div>',
    '<datalist id="w1"><option tabindex="0" id="t1">x</option><a href="#" id="t2">y</a></datalist>',
    '<datalist style="display:block" id="w1"><a href="#" id="t2">y</a></datalist>',
    # hidden="until-found"
    '<div hidden="until-found" id="w1"><a href="#" id="t1">x</a></div>',
    '<span hidden="until-found" id="w1"><a href="#" id="t1">x</a></span>',
    '<div hidden="until-found" tabindex="0" id="t0"><a href="#" id="t1">x</a></div>',
    '<div hidden="until-found" style="display:inline" id="w1"><a href="#" id="t1">x</a></div><span hidden="until-found" style="display:block" id="w2"><a href="#" id="t2">x</a></span>',
    '<div hidden="UNTIL-FOUND" id="w1"><a href="#" id="t1">x</a></div><div hidden="until-found" style="display:none" tabindex="0" id="t2"><a href="#" id="t3">x</a></div>',
    '<button hidden="until-found" id="t1">x<a href="#" id="t2">y</a></button><details hidden="until-found" open id="t3"><summary id="t4">s</summary></details>',
    # display: contents
    '<div style="display:contents" id="w1"><a href="#" id="t1">x</a></div>',
    '<button style="display:contents" id="t1">x</button><div tabindex="0" style="display:contents" id="t2">x</div><a href="#" style="display:contents" id="t3">x</a>',
    '<details style="display:contents" id="t1"><summary id="t2">s</summary>y</details><details style="display:contents" id="t3">y</details>',
    '<details style="display:contents" tabindex="0" id="t1">y</details><details style="display:contents" tabindex="0" id="t2"><summary id="t3">s</summary></details>',
    '<details open id="w1"><summary style="display:contents" id="t1">s</summary><a href="#" id="t2">x</a></details>',
    '<select style="display:contents" id="t1"><option>x</option></select><input style="display:contents" id="t2"><textarea style="display:contents" id="t3"></textarea>',
    '<iframe style="display:contents" srcdoc="" title="f" id="t1"></iframe><video controls style="display:contents" id="t2"></video><div contenteditable style="display:contents" id="t3">x</div>',
    '<a href="#" style="display:inherit" id="t1">x</a><div style="display:contents" id="w1"><a href="#" style="display:inherit" id="t2">x</a><span tabindex="0" style="display:initial" id="t3">x</span></div>',
    '<noscript style="display:block" id="w1"><a href="#" id="t1">x</a></noscript><template style="display:block" id="w2"><a href="#" id="t2">x</a></template>',
    # <area> follows its image
    '<map name="m" id="w1" style="display:none"><area href="#" id="t1"></map><img usemap="#m" ' + _IMG + ' id="i1">',
    '<map name="m" id="w1"><area href="#" id="t1" style="display:none"></map><img usemap="#m" ' + _IMG + ' id="i1">',
    '<map name="m" id="w1"><area href="#" id="t1"></map><img usemap="#m" ' + _IMG + ' style="display:none" id="i1">',
    '<map name="m" id="w1"><area href="#" id="t1"></map><img usemap="#m" ' + _IMG + ' style="display:contents" id="i1">',
    '<div style="display:none" id="w1"><map name="m" id="w2"><area href="#" id="t1"></map></div><img usemap="#m" ' + _IMG + ' id="i1">',
    '<map name="m" id="w1"><area href="#" id="t1" style="display:contents"></map><img usemap="#m" ' + _IMG + ' id="i1">',
    '<map name="m" id="w1"><area href="#" id="t1"></map><div style="display:none" id="w2"><img usemap="#m" ' + _IMG + ' id="i1"></div>',
    # SVG: style, and its own display attribute
    '<svg id="w1"><a href="#" style="display:none" id="t1"><text>x</text></a><g style="display:none" id="w2"><rect tabindex="0" id="t2"/></g><rect tabindex="0" display="none" id="t3"/></svg>',
    '<svg style="display:none" id="w1"><a href="#" id="t1"><text>x</text></a></svg>',
    '<svg id="w1"><rect tabindex="0" display="none" id="t1"/><g display="none" id="w2"><rect tabindex="0" id="t2"/></g><rect tabindex="0" id="t3"/></svg>',
    '<svg id="w1"><rect tabindex="0" display="none" style="display:inline" id="t1"/><rect tabindex="0" display="inline" style="display:none" id="t2"/><rect tabindex="0" display="NONE" id="t3"/></svg>',
    '<svg id="w1"><rect tabindex="0" display=" none " id="t1"/><rect tabindex="0" display="bogus" id="t2"/><rect tabindex="0" display="contents" id="t3"/></svg>',
    '<svg display="none" id="w1"><rect tabindex="0" id="t1"/></svg><div display="none" id="w2"><a href="#" id="t2">x</a></div>',
    '<svg id="w1"><rect tabindex="0" display="inherit" id="t1"/><g style="display:none" id="w2"><rect tabindex="0" display="inline" id="t2"/></g><rect tabindex="0" display="none" style="display:revert" id="t3"/></svg>',
    '<svg id="w1"><foreignObject width="50" height="50" style="display:none" id="w2"><button id="t1">x</button></foreignObject></svg>',
    '<svg id="w1"><foreignObject width="50" height="50" display="none" id="w2"><button id="t1">x</button></foreignObject><foreignObject width="50" height="50" id="w3"><div style="display:none" id="w4"><button id="t2">x</button></div></foreignObject></svg>',
    '<svg id="w1"><a href="#" style="display:contents" id="t1"><text>x</text></a><g tabindex="0" style="display:contents" id="t2"><rect tabindex="0" id="t3"/></g></svg>',
    '<svg id="w1"><rect tabindex="0" style="display:contents" id="t1"/><rect tabindex="0" style="display:block" id="t2"/></svg>',
    '<svg style="display:contents" tabindex="0" id="t1"><rect tabindex="0" id="t2"/></svg>',
    '<svg id="w1"><svg style="display:contents" tabindex="0" id="t1"><rect tabindex="0" id="t2"/></svg><use style="display:contents" tabindex="0" id="t3" href="#none"/></svg>',
    '<svg id="w1"><text id="w2"><tspan style="display:contents" tabindex="0" id="t1"><a href="#" id="t2">y</a></tspan><a href="#" style="display:contents" id="t3">z</a></text></svg>',
    '<svg id="w1"><g display="contents" tabindex="0" id="t1"><rect tabindex="0" id="t2"/></g><switch style="display:contents" id="w2"><rect tabindex="0" id="t3"/></switch></svg>',
    '<svg id="w1"><foreignObject width="50" height="50" style="display:contents" id="w2"><button id="t1">x</button></foreignObject></svg>',
    # found by two fresh runs: a <details> with display: contents has no tabindex; a <details>
    # with no <summary> and hidden="until-found" loses its built-in stop; flex and grid make an
    # inline until-found box a block ("blockify"), -webkit-box doesn't
    '<a href="#" id="t0">x</a><details style="display:contents" tabindex="1" id="t1">y</details><a href="#" tabindex="2" id="t2">x</a>',
    '<a href="#" id="t0">x</a><details open style="display:contents" tabindex="1" id="w1"><summary id="t1">s</summary></details><a href="#" tabindex="2" id="t2">x</a>',
    '<a href="#" id="t0">x</a><details open style="display:contents" tabindex="-1" id="w1"><summary id="t1">s</summary><a href="#" id="t3">x</a></details>',
    '<a href="#" id="t0">x</a><details open tabindex="1" id="w1"><summary id="t1">s</summary></details><a href="#" tabindex="2" id="t2">x</a>',
    '<details hidden="until-found" id="t1">y</details><details hidden="until-found" tabindex="0" id="t2">y</details><details hidden="until-found" style="display:inline" id="t3">y</details>',
    '<div style="display:flex" id="w1"><span hidden="until-found" id="w2"><a href="#" id="t1">x</a></span></div>',
    '<div style="display:grid" id="w1"><span hidden="until-found" id="w2"><a href="#" id="t1">x</a></span></div>',
    '<span style="display:inline-flex" id="w1"><span hidden="until-found" id="w2"><a href="#" id="t1">x</a></span></span>',
    '<span style="display:-webkit-inline-flex" id="w1"><span hidden="until-found" id="w2"><a href="#" id="t1">x</a></span></span><div style="display:inline grid" id="w3"><span hidden="until-found" id="w4"><a href="#" id="t2">x</a></span></div>',
    '<div style="display:flex" id="w1"><div style="display:contents" id="w2"><span hidden="until-found" id="w3"><a href="#" id="t1">x</a></span></div></div>',
    '<div style="display:flex" id="w1"><span hidden="until-found" style="display:inline-table" id="w2"><a href="#" id="t1">x</a></span><span hidden="until-found" style="display:table-row" id="w3"><a href="#" id="t2">x</a></span></div>',
    '<div style="display:-webkit-box" id="w1"><span hidden="until-found" id="w2"><a href="#" id="t1">x</a></span></div><div style="display:block" id="w3"><span hidden="until-found" id="w4"><a href="#" id="t2">x</a></span></div>',
    '<div style="display:flex" id="w1"><a href="#" hidden="until-found" id="t1">x<span tabindex="0" id="t2">y</span></a></div>',
    '<ul style="display:flex" id="w1"><li hidden="until-found" style="display:inline list-item" id="w2"><a href="#" id="t1">x</a></li></ul>',
    '<div style="display:flex" id="w1"><svg id="w2"><a href="#" id="t1"><text>x</text></a></svg><math id="w3"><mi tabindex="0" id="t2">x</mi></math></div>',
    # a deliberate break (SVG's `inherit` read as `inline`) changed nothing the record held
    '<svg id="w1"><g style="display:contents" id="w2"><rect tabindex="0" style="display:inherit" id="t1"/><rect tabindex="0" id="t2"/></g></svg>',
    '<div style="display:contents" id="w1"><svg style="display:inherit" tabindex="0" id="t1"><rect tabindex="0" id="t2"/></svg></div><a href="#" id="t3">x</a>',
    # MathML: style only
    '<math id="w1"><mi style="display:none" tabindex="0" id="t1">x</mi><mi tabindex="0" id="t2">x</mi></math>',
    '<math id="w1"><mi style="display:contents" tabindex="0" id="t1">x</mi><mrow style="display:contents" id="w2"><mi tabindex="0" id="t2">x</mi></mrow></math>',
    '<math style="display:contents" tabindex="0" id="t1"><mi tabindex="0" id="t2">x</mi></math><math display="none" id="w1"><mi tabindex="0" id="t3">x</mi></math>',
    '<math id="w1"><mi display="none" tabindex="0" id="t1">x</mi><mi id="w2"><span style="display:none" id="w3"><a href="#" id="t2">x</a></span></mi></math>',
]

# None: no style attribute; anything else: written as style="<value>"
STYLES = (None,) * 8 + ("display:none", "display:contents", "display:block", "display:inline",
                        "display:inherit", "display:none !important;display:block",
                        "display:block;display:none", "display:bogus", "DISPLAY:NONE",
                        "display:revert", "display:revert-layer", "display: flex")
EXTRA = ("",) * 10 + (" hidden", ' hidden="until-found"', ' tabindex="0"', ' tabindex="1"', ' tabindex="-1"')

# (opening, closing); {id} the wrapper's id
OUTER = (
    ('<div id="{id}">', "</div>"),
    ('<div style="display:none" id="{id}">', "</div>"),
    ('<div style="display:contents" id="{id}">', "</div>"),
    ('<div style="display:block;display:none" id="{id}">', "</div>"),
    ('<div hidden id="{id}">', "</div>"),
    ('<div hidden style="display:block" id="{id}">', "</div>"),
    ('<div hidden style="display:revert" id="{id}">', "</div>"),
    ('<div hidden style="display:revert-layer" id="{id}">', "</div>"),
    ('<div hidden style="display:contents" id="{id}">', "</div>"),
    ('<div hidden="until-found" id="{id}">', "</div>"),
    ('<span hidden="until-found" id="{id}">', "</span>"),
    ('<div hidden="until-found" style="display:inline" id="{id}">', "</div>"),
    ('<section style="display:flex" id="{id}">', "</section>"),
    ('<dialog id="{id}">', "</dialog>"),
    ('<dialog open id="{id}">', "</dialog>"),
    ('<dialog style="display:block" id="{id}">', "</dialog>"),
    ('<datalist id="{id}">', "</datalist>"),
    ('<details open id="{id}"><summary id="{id}s">s</summary>', "</details>"),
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
    '<video controls id="{id}"{a}></video>',
    '<div contenteditable id="{id}"{a}>x</div>',
    '<dialog id="{id}"{a}><a href="#" id="{id}a">y</a></dialog>',
)
SVG_DISPLAY = ("",) * 6 + (' style="display:none"', ' display="none"', ' style="display:contents"',
                           ' display="contents"', ' display="none" style="display:inline"',
                           ' display="inline" style="display:none"', ' display="NONE"', ' style="display:block"')
SVG_TARGETS = (
    '<rect tabindex="0" width="5" height="5" id="{id}"{a}/>',
    '<a href="#" id="{id}"{a}><text>x</text></a>',
    '<text tabindex="0" id="{id}"{a}>x</text>',
    '<use tabindex="0" href="#x" id="{id}"{a}/>',
    '<g tabindex="0" id="{id}"{a}><rect tabindex="0" width="5" height="5" id="{id}r"/></g>',
    '<foreignObject width="50" height="50" id="{id}"{a}><button id="{id}b">x</button></foreignObject>',
)


def _html_page(rng: random.Random, nid) -> str:
    opens, closes = [], []
    for _w in range(rng.randint(0, 2)):
        o, c = rng.choice(OUTER)
        opens.append(o.format(id=nid("w")))
        closes.insert(0, c)

    def extra() -> str:
        s = rng.choice(STYLES)
        return ("" if s is None else f' style="{s}"') + rng.choice(EXTRA)

    inner = "".join(rng.choice(TARGETS).format(id=nid("t"), a=extra()) for _t in range(rng.randint(1, 4)))
    return "".join(opens) + inner + "".join(closes)


def _svg_page(rng: random.Random, nid) -> str:
    out = f'<svg id="{nid("w")}"{rng.choice(SVG_DISPLAY)}>'
    if rng.random() < 0.6:
        out += f'<g id="{nid("w")}"{rng.choice(SVG_DISPLAY)}>'
        close = "</g></svg>"
    else:
        close = "</svg>"
    inner = "".join(rng.choice(SVG_TARGETS).format(id=nid("t"), a=rng.choice(SVG_DISPLAY))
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
    data = {"generator": "tests/make_display_tab_stops_chromium.py", "chromium": got["chromium"],
            "seed": SEED, "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['focus']) for c in done)} elements, "
          f"{sum(len(c['chromium']['tabs']) for c in done)} Tab stops, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
