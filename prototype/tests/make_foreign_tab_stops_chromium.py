"""Write `tests/foreign_tab_stops_chromium.json`: which elements the Tab key lands on in Chromium
when SVG and MathML sit in the page, in what order, and which ones `element.focus()` takes.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_foreign_tab_stops_chromium.py

Not a test (pytest skips this file); `tests/test_a11y_foreign_tab_stops.py` replays the answers
with no browser needed. It reuses `tests/make_tab_stops_chromium.py`'s recorder (`_run`, a fresh
tab per page, the same three answers per page) with pages of its own. Until 0.5.327 the Tab order
(`a11y_check.tab_order`) read every element as HTML, and the 0.5.326 BUILD-LOG entry wrote down
that it "still treats `hidden` on an `<svg>` as hiding what it holds". A first probe in Chromium
159 found:

- `hidden` and `inert` do nothing on SVG or MathML elements (`<svg hidden><a href>` is a Tab
  stop), but still work on HTML inside a `<foreignObject>` and on HTML around the `<svg>`.
- inside SVG or MathML, HTML's tag names are that language's tags, not HTML's: `<svg><button>`,
  `<svg><input>` and `<math><a href>` are never Tab stops, and `<svg><input>` isn't empty (what
  follows sits inside it). A few HTML tags (`<div>`, `<span>`, `<img>`, `<p>`, ...) close the
  `<svg>` and land after it. HTML comes back inside `<foreignObject>`, `<title>`, `<desc>`, a
  MathML text tag (`<mi>`, `<mo>`, `<mn>`, `<ms>`, `<mtext>`) and `<annotation-xml
  encoding="text/html">`.
- an SVG `<a>` is a Tab stop with `href` or `xlink:href` (any value, even empty); `tabindex`
  works on any drawn SVG or MathML element; `contenteditable` does nothing on them.
- SVG draws only what a container (`<svg>`, `<g>`, `<a>`, `<switch>`, `<foreignObject>`) holds; a
  shape (`<rect>`, `<circle>`, `<use>`, `<image>`, ...) takes focus but nothing inside it does;
  `<tspan>`, `<textPath>` and an `<a>` are drawn inside a `<text>` (no `<a>` in an `<a>` there),
  nothing else is; `<switch>` draws its first child; `<defs>`, `<symbol>`, `<title>`, `<desc>`,
  `<clipPath>`, `<mask>`, `<pattern>`, `<marker>`, gradients, filters, animations, `<script>`,
  `<style>` and unknown tags (`<svg><template>` included) draw neither themselves nor anything
  inside them.
- MathML draws every tag (unknown ones too) but `<mphantom>` and what an `<mspace>` holds; HTML in
  MathML is drawn only inside a text tag.

The hand pages are that probe; the rest are generated from a fixed seed: an optional HTML wrapper,
an `<svg>` or `<math>` with or without `hidden`, `inert`, `tabindex`, `contenteditable` or
`aria-hidden`, zero to two inner wrappers (SVG, MathML or HTML) and one to four targets (SVG,
MathML or HTML, some of them tags that break out), each with a `tabindex` value or none and
sometimes `hidden`, `inert`, `disabled`, `href` or `xlink:href`.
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

OUT = Path(__file__).with_name("foreign_tab_stops_chromium.json")
SEED = 20270104
GENERATED = 300

_SVG_TAGS = ("a animate animateMotion animateTransform circle clipPath defs desc ellipse feBlend "
             "feFlood feImage filter foreignObject g image line linearGradient marker mask metadata "
             "mpath path pattern polygon polyline radialGradient rect script set stop style svg "
             "switch symbol text textPath title tspan use view discard foo font").split()
_MATH_TAGS = ("math mi mo mn ms mtext mrow mfrac msqrt mroot mstyle merror mpadded mphantom msub "
              "msup msubsup munder mover munderover mmultiscripts mprescripts none mtable mtr mtd "
              "semantics annotation annotation-xml maction mspace mglyph foo").split()

HAND = [
    # the limit 0.5.326 wrote down: hidden on an <svg> hides nothing
    '<svg hidden id="w1"><a href="#" id="t1"><text>x</text></a></svg>',
    '<svg hidden id="w1"><rect tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg id="w1"><g hidden id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg hidden id="w1"><foreignObject id="w2" width="50" height="50"><button id="t1">x</button></foreignObject></svg>',
    '<svg id="w1"><foreignObject hidden id="w2" width="50" height="50"><button id="t1">x</button></foreignObject></svg>',
    '<svg id="w1"><foreignObject id="w2" width="50" height="50"><div hidden id="w3"><button id="t1">x</button></div></foreignObject></svg>',
    '<div hidden id="w1"><svg id="w2"><a href="#" id="t1"><text>x</text></a></svg></div>',
    '<svg hidden="until-found" id="w1"><a href="#" id="t1"><text>x</text></a></svg>',
    '<svg id="w1"><foreignObject id="w2" width="50" height="50"><svg hidden id="w3"><a href="#" id="t1"><text>x</text></a></svg></foreignObject></svg>',
    '<svg id="w1" tabindex="0"><svg hidden id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></svg></svg>',
    # inert is HTML's too
    '<svg inert id="w1"><a href="#" id="t1"><text>x</text></a></svg>',
    '<svg id="w1"><g inert id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg inert id="w1"><foreignObject id="w2" width="50" height="50"><button id="t1">x</button></foreignObject></svg>',
    '<div inert id="w1"><svg id="w2"><a href="#" id="t1"><text>x</text></a></svg></div>',
    # SVG links
    '<svg id="w1"><a id="t1"><text>x</text></a><a xlink:href="#" id="t2"><text>x</text></a><a href="#" id="t3"><text>x</text></a></svg>',
    '<svg id="w1" width="0" height="0"><rect tabindex="0" id="t1" width="5" height="5"/><a href="" id="t2"><text>x</text></a><a href id="t3"><text>x</text></a></svg>',
    '<svg id="w1"><a xlink:href="" id="t1"><text>x</text></a><a href="#" xlink:href="#" id="t2"></a><a HREF="#" id="t3"></a></svg>',
    '<svg id="w1"><a href="#" tabindex="-1" id="t1"><text>x</text></a><rect tabindex="1" id="t2" width="5" height="5"/></svg>',
    # HTML's tags inside SVG are SVG's unknown tags
    '<svg id="w1"><button id="t1">x</button><iframe id="t2"></iframe><input id="t3"><select id="t4"></select><textarea id="t5"></textarea></svg>',
    '<svg id="w1"><summary id="t1">x</summary><details id="t2"></details><video controls id="t3"></video><audio controls id="t4"></audio></svg>',
    '<svg id="w1"><button tabindex="0" id="t1">x</button><foo tabindex="0" id="t2">x</foo><input tabindex="0" id="t3"/></svg>',
    '<svg id="w1"><input id="t1"><rect tabindex="0" id="t2"/></input></svg><button id="t3">x</button>',
    '<svg id="w1"><template id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></template><noscript id="w3"><rect tabindex="0" id="t2" width="5" height="5"/></noscript></svg>',
    '<svg id="w1"><details id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></details><fieldset disabled id="w3"><rect tabindex="0" id="t2" width="5" height="5"/></fieldset></svg>',
    '<svg id="w1"><details tabindex="-1" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></details></svg>',
    # tags that close the <svg>
    '<svg id="w1"><img id="t1" tabindex="0"><div tabindex="0" id="t2">x</div></svg>',
    '<svg id="w1"><g id="w2"><span tabindex="0" id="t1">x</span><rect tabindex="0" id="t2"/></g></svg>',
    '<svg id="w1"><font color="red" tabindex="0" id="t1">x</font><font tabindex="0" id="t2">x</font></svg>',
    '<svg id="w1"><foreignObject id="w2" width="50" height="50"><div tabindex="0" id="t1">x</div></foreignObject></svg>',
    # contenteditable
    '<svg id="w1"><text contenteditable id="t1">x</text><rect hidden tabindex="0" id="t2" width="5" height="5"/></svg>',
    '<div contenteditable id="w1"><svg id="w2"><a href="#" id="t1"><text>x</text></a><rect tabindex="1" id="t2"/></svg></div>',
    # what SVG doesn't draw
    '<svg id="w1"><defs id="w2"><a href="#" id="t1"><text>x</text></a></defs><symbol id="w3"><rect tabindex="0" id="t2" width="5" height="5"/></symbol></svg>',
    '<svg id="w1"><title tabindex="0" id="t1">x</title><desc tabindex="0" id="t2">x</desc><metadata tabindex="0" id="t3"></metadata></svg>',
    '<svg id="w1"><title id="w2"><button id="t1">x</button></title><desc id="w3"><a href="#" id="t2">x</a></desc></svg>',
    '<svg id="w1"><clipPath id="w2"><rect tabindex="0" id="t1"/></clipPath><mask id="w3"><rect tabindex="0" id="t2"/></mask><pattern id="w4"><rect tabindex="0" id="t3"/></pattern></svg>',
    '<svg id="w1"><marker id="w2"><rect tabindex="0" id="t1"/></marker><linearGradient id="w3" tabindex="0"><stop tabindex="0" id="t2"/></linearGradient><filter id="w4" tabindex="0"><feFlood tabindex="0" id="t3"/></filter></svg>',
    '<svg id="w1"><defs id="w2"><foreignObject id="w3" width="9" height="9"><button id="t1">x</button></foreignObject></defs></svg>',
    '<svg id="w1"><switch id="w2"><rect tabindex="0" id="t1" width="5" height="5"/><rect tabindex="0" id="t2" width="5" height="5"/></switch></svg>',
    '<svg id="w1"><switch id="w2"><title id="w3">t</title><rect tabindex="0" id="t1" width="5" height="5"/><rect tabindex="0" id="t2"/></switch></svg>',
    '<svg id="w1"><switch id="w2">text<g id="w3"><a href="#" id="t1"><text>x</text></a></g><a href="#" id="t2"><text>x</text></a></switch></svg>',
    '<svg id="w1"><g id="w2"><svg id="w3"><a href="#" id="t1"><text>x</text></a></svg></g><image tabindex="0" id="t2" width="5" height="5" href="data:,"/><use tabindex="0" id="t3" href="#t2"/></svg>',
    '<svg id="w1"><rect tabindex="0" id="t1"/><text tabindex="0" id="t2"></text><g tabindex="0" id="t3"></g></svg>',
    '<svg id="w1"><a id="w2"><a href="#" id="t1"><rect width="5" height="5"/></a></a><text id="w3"><a id="w4"><tspan><a href="#" id="t2">y</a></tspan></a></text></svg>',
    '<svg id="w1"><text id="w2"><tspan id="w3"><tspan tabindex="0" id="t1">x</tspan><textPath href="#p" id="w4"><a href="#" id="t2">y</a></textPath></tspan></text></svg>',
    '<svg id="w1"><text id="w2"><a href="#" id="t1">x</a><rect tabindex="0" id="t2"/><g id="w3"><a href="#" id="t3">y</a></g></text></svg>',
    # MathML
    '<math hidden id="w1"><mi tabindex="0" id="t1">x</mi></math>',
    '<math id="w1"><mi tabindex="0" id="t1">x</mi><mrow hidden id="w2"><mi tabindex="0" id="t2">x</mi></mrow></math>',
    '<math inert id="w1"><mi tabindex="0" id="t1">x</mi></math>',
    '<math id="w1"><mi href="#" id="t1">x</mi><mrow href="#" id="t2"><mi>x</mi></mrow><a href="#" id="t3">x</a></math>',
    '<math id="w1"><mi contenteditable id="t1">x</mi></math>',
    '<math id="w1"><mi id="w2"><button id="t1">x</button><input id="t2"></mi></math>',
    '<math id="w1"><mtext id="w2"><span hidden id="w3"><button id="t1">x</button></span></mtext></math>',
    '<math id="w1"><annotation-xml encoding="text/html" id="w2"><button id="t1">x</button></annotation-xml></math>',
    '<math id="w1"><annotation-xml id="w2"><button id="t1">x</button></annotation-xml></math>',
    '<math id="w1"><mi id="w2"><mglyph tabindex="0" id="t1"></mglyph><svg id="w3"><a href="#" id="t2"><text>x</text></a></svg></mi></math>',
    '<math id="w1"><template id="w2"><mi tabindex="0" id="t1">x</mi></template><details id="w3"><mi tabindex="0" id="t2">x</mi></details></math>',
    '<math id="w1"><mrow id="w2"><mi id="w3"><a href="#" id="t1">x</a></mi><mphantom id="w4"><mi id="w5"><a href="#" id="t2">x</a></mi></mphantom></mrow></math>',
    '<fieldset disabled id="w1"><math id="w2"><mi id="w3"><button id="t1">x</button></mi><mi tabindex="0" id="t2">x</mi></math></fieldset>',
    '<math id="w1"><fieldset disabled id="w2"><mi id="w3"><button id="t1">x</button></mi></fieldset></math>',
    '<details id="w1"><summary id="w2">s</summary><svg id="w3"><a href="#" id="t1"><text>x</text></a></svg></details>',
    # found by the first record: no <a> right inside an <a>; <textPath> only right inside <text>;
    # <semantics> draws its first child; contenteditable on SVG or MathML turns nothing on;
    # `/>` closes nothing in HTML; <title> inside SVG or MathML holds elements
    '<svg id="w1"><a id="w2"><g id="w3"><a href="#" id="t1"><rect width="5" height="5"/></a></g></a><a href="#" id="w4"><a xlink:href="#" id="t2"></a></a></svg>',
    '<svg id="w1"><text id="w2"><a id="w3"><textPath href="#p" id="w4"><a href="#" id="t1">y</a></textPath></a><textPath href="#p" id="w5"><textPath href="#p" id="w6"><a href="#" id="t2">y</a></textPath></textPath></text></svg>',
    '<math id="w1"><semantics id="w2"><mi tabindex="0" id="t1">x</mi><mi tabindex="0" id="t2">x</mi><annotation tabindex="0" id="t3">x</annotation></semantics></math>',
    '<math id="w1"><semantics id="w2">x<mrow id="w3"><mi tabindex="0" id="t1">x</mi></mrow><mi tabindex="0" id="t2">x</mi></semantics></math>',
    '<math contenteditable id="w1"><mi tabindex="1" id="t1">x</mi><mi id="w2"><a href="#" id="t2">x</a></mi></math>',
    '<svg contenteditable id="w1"><foreignObject width="50" height="50" id="w2"><div contenteditable id="t1">x</div><a href="#" id="t2">x</a></foreignObject><g tabindex="1" id="t3"></g></svg>',
    '<div id="w1"><rect id="w2"/><button id="t1">x</button></div><section id="w3"/><a href="#" id="t2">x</a>',
    '<svg id="w1"><title id="w2"><rect tabindex="0" id="t1"/></title><rect tabindex="0" id="t2"/></svg><math id="w3"><mi id="w4"><textarea id="t3"><b>x</b></textarea></mi></math>',
    '<div id="w1"><svg id="w2"><title id="w3"><b id="w4"></div><a href="#" id="t1">x</a></b></title></svg></div><a href="#" id="t2">x</a>',
    '<div id="w1"><math id="w2"><mi id="w3"><b id="w4"></div><a href="#" id="t1">x</a></b></mi></math></div><a href="#" id="t2">x</a>',
] + [
    # every SVG tag, on its own and inside a <text>; every MathML tag
    f'<svg id="w1"><{t} tabindex="0" id="t1"><rect tabindex="0" id="t2" width="5" height="5"/></{t}></svg>'
    for t in _SVG_TAGS
] + [
    f'<svg id="w1"><text id="w2"><{t} tabindex="0" id="t1">x<a href="#" id="t2">y</a></{t}></text></svg>'
    for t in _SVG_TAGS
] + [
    f'<math id="w1"><{t} tabindex="0" id="t1"><mi tabindex="0" id="t2">x</mi></{t}></math>'
    for t in _MATH_TAGS
]

TABINDEX = (None,) * 10 + ("0", "-1", "1", "2", " 0", "0abc", "abc", "-0")
EXTRA = ("",) * 12 + (" hidden", " inert", " disabled", ' contenteditable', ' aria-hidden="true"')
ROOT_EXTRA = ("",) * 4 + (" hidden", " inert", ' tabindex="0"', " contenteditable", ' aria-hidden="true"')

# (opening, closing); {id} the wrapper's id
OUTER = (
    ('<div id="{id}">', "</div>"),
    ('<div hidden id="{id}">', "</div>"),
    ('<div inert id="{id}">', "</div>"),
    ('<div contenteditable id="{id}">', "</div>"),
    ('<details id="{id}"><summary>s</summary>', "</details>"),
    ('<fieldset disabled id="{id}">', "</fieldset>"),
)
ROOTS = (('<svg id="{id}"{a}>', "</svg>"),) * 3 + (('<math id="{id}"{a}>', "</math>"),) * 2
INNER = (
    # SVG containers and what SVG doesn't draw
    ('<g id="{id}">', "</g>"), ('<g hidden id="{id}">', "</g>"), ('<g inert id="{id}">', "</g>"),
    ('<a id="{id}">', "</a>"), ('<a href="#" id="{id}">', "</a>"), ('<switch id="{id}">', "</switch>"),
    ('<svg id="{id}">', "</svg>"), ('<text id="{id}">', "</text>"), ('<tspan id="{id}">', "</tspan>"),
    ('<foreignObject width="50" height="50" id="{id}">', "</foreignObject>"),
    ('<defs id="{id}">', "</defs>"), ('<symbol id="{id}">', "</symbol>"),
    ('<clipPath id="{id}">', "</clipPath>"), ('<title id="{id}">', "</title>"),
    ('<rect width="5" height="5" id="{id}">', "</rect>"), ('<button id="{id}">', "</button>"),
    ('<template id="{id}">', "</template>"),
    # MathML
    ('<mrow id="{id}">', "</mrow>"), ('<mrow hidden id="{id}">', "</mrow>"), ('<mi id="{id}">', "</mi>"),
    ('<mtext id="{id}">', "</mtext>"), ('<mphantom id="{id}">', "</mphantom>"),
    ('<mspace id="{id}">', "</mspace>"), ('<annotation-xml encoding="text/html" id="{id}">', "</annotation-xml>"),
    ('<semantics id="{id}">', "</semantics>"),
    # HTML (HTML where HTML comes back; MathML or SVG tags elsewhere)
    ('<section hidden id="{id}">', "</section>"), ('<section inert id="{id}">', "</section>"),
    ('<section id="{id}">', "</section>"), ('<details id="{id}">', "</details>"),
)
# {id} the target's id, {a} its extra attributes
TARGETS = (
    '<rect id="{id}"{a} width="5" height="5"/>',
    '<circle id="{id}"{a} r="3"/>',
    '<a href="#" id="{id}"{a}><text>x</text></a>',
    '<a xlink:href="#" id="{id}"{a}><text>x</text></a>',
    '<a id="{id}"{a}><text>x</text></a>',
    '<a href="#" id="{id}"{a}>x</a>',
    '<text id="{id}"{a}>x</text>',
    '<tspan id="{id}"{a}>x</tspan>',
    '<g id="{id}"{a}></g>',
    '<use href="#x" id="{id}"{a}/>',
    '<mi id="{id}"{a}>x</mi>',
    '<mrow id="{id}"{a}><mn>1</mn></mrow>',
    '<button id="{id}"{a}>x</button>',
    '<input id="{id}"{a}>',
    '<select id="{id}"{a}><option>x</option></select>',
    '<textarea id="{id}"{a}></textarea>',
    '<section id="{id}"{a}>x</section>',
    '<label id="{id}"{a}>x</label>',
    '<iframe srcdoc="" title="f" id="{id}"{a}></iframe>',
    '<span id="{id}"{a}>x</span>',
)


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        def extra() -> str:
            ti = rng.choice(TABINDEX)
            return ("" if ti is None else f' tabindex="{ti}"') + rng.choice(EXTRA)

        opens, closes = [], []
        if rng.random() < 0.3:
            o, c = rng.choice(OUTER)
            opens.append(o.format(id=nid("w")))
            closes.insert(0, c)
        o, c = rng.choice(ROOTS)
        opens.append(o.format(id=nid("w"), a=rng.choice(ROOT_EXTRA)))
        closes.insert(0, c)
        for _w in range(rng.randint(0, 2)):
            o, c = rng.choice(INNER)
            opens.append(o.format(id=nid("w")))
            closes.insert(0, c)
        inner = "".join(rng.choice(TARGETS).format(id=nid("t"), a=extra()) for _t in range(rng.randint(1, 4)))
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
    data = {"generator": "tests/make_foreign_tab_stops_chromium.py", "chromium": got["chromium"],
            "seed": SEED, "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['focus']) for c in done)} elements, "
          f"{sum(len(c['chromium']['tabs']) for c in done)} Tab stops, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
