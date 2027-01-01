"""Write `tests/display_flow_chromium.json`: which elements the Tab key lands on in Chromium when a
floated or absolutely positioned box changes what `display` hides, and when HTML's parser drops a
table tag written outside a table.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_display_flow_chromium.py [--seed N --count N --out FILE]

Not a test (pytest skips this file); `tests/test_a11y_display_flow.py` replays the answers with no
browser needed. It reuses `tests/make_tab_stops_chromium.py`'s recorder (`_run`, a fresh tab per
page, the same three answers per page) with pages of its own. 0.5.330 wrote down two limits this
record covers (`display-v3`, 0.5.333). A probe in Chromium 159 (the hand part below) found:

- `float: left`, `right`, `inline-start` and `inline-end` (any letter case) and `position: absolute`
  and `fixed` make a box block-level, so a `display: table-column` box draws what it holds again
  and an inline `hidden="until-found"` box hides what it holds. `float: none`, `position: relative`
  and `sticky` don't. An HTML element and a `<math>` both follow this.
- the last valid value wins, `!important` first, an invalid one (`float: center`) is skipped,
  escapes and comments are read as CSS reads them; `initial` and `unset` give `none` and `static`
  (neither property is inherited); `inherit` takes the parent's. Stylesheet rules count.
- `display: contents` stays `contents` when floated; inside a flex box nothing changes.
- start tags for table parts (`<td>`, `<th>`, `<tr>`, `<caption>`, `<thead>`, `<tbody>`,
  `<tfoot>`, `<colgroup>`, `<col>`) with no `<table>` open, `<frame>`, and `<head>` in the body are
  dropped by the parser: their `tabindex` and `id` go with them and what they held stays where it
  was. The same inside a `<select>` and a MathML `<mi>`. Inside a `<table>` they're kept.

The rest are generated from a fixed seed: zero to two HTML wrappers (a `<span>`, `<div>` or `<math>`
with a `display` of `table-column`, `table-column-group`, `contents`, `flex` or none, or a
`hidden="until-found"` span), each floated, positioned, both or neither (in `style`, or from a
class a `<style>` at the top of the page sets), around one to four targets (links, buttons, `tabindex`
boxes, a floated column inside a column group), and now and then a stray table tag with a `tabindex`
around a target. No page puts a table tag inside a `<table>` (table modes aren't modelled).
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

OUT = Path(__file__).with_name("display_flow_chromium.json")
SEED = 20270333
GENERATED = 300

HAND = [
    '<span style="display:table-column;float:left" id="w1"><a href="#" id="t1">x</a></span><span style="display:table-column" id="w2"><a href="#" id="t2">x</a></span>',
    '<span style="display:table-column;position:absolute" id="w1"><a href="#" id="t1">x</a></span><span style="display:table-column;position:fixed" id="w2"><a href="#" id="t2">x</a></span><span style="display:table-column;position:relative" id="w3"><a href="#" id="t3">x</a></span><span style="display:table-column;position:sticky" id="w4"><a href="#" id="t4">x</a></span>',
    '<span style="display:table-column;float:right" id="w1"><a href="#" id="t1">x</a></span><span style="display:table-column;float:inline-start" id="w2"><a href="#" id="t2">x</a></span><span style="display:table-column;float:inline-end" id="w3"><a href="#" id="t3">x</a></span><span style="display:table-column;float:none" id="w4"><a href="#" id="t4">x</a></span>',
    '<span style="display:table-column;float:LEFT" id="w1"><a href="#" id="t1">x</a></span><span style="display:table-column;float:left;float:center" id="w2"><a href="#" id="t2">x</a></span><span style="display:table-column;float:left !important;float:none" id="w3"><a href="#" id="t3">x</a></span><span style="display:table-column;float:left;float:none" id="w4"><a href="#" id="t4">x</a></span>',
    '<div style="float:left" id="w0"><span style="float:inherit;display:table-column" id="w1"><a href="#" id="t1">x</a></span></div><div style="position:absolute" id="w2"><span style="position:inherit;display:table-column" id="w3"><a href="#" id="t2">x</a></span></div>',
    '<span hidden="until-found" style="float:left" id="w1"><a href="#" id="t1">x</a></span><span hidden="until-found" style="position:absolute" id="w2"><a href="#" id="t2">x</a></span><span hidden="until-found" id="w3"><a href="#" id="t3">x</a></span>',
    '<div style="display:table-column-group;float:left" id="w1"><a href="#" id="t1">x</a><span style="display:table-column" id="w2"><a href="#" id="t2">x</a></span></div>',
    '<span style="display:table-column;float:left;position:absolute" id="w1"><a href="#" id="t1">x</a></span><span style="display:contents;float:left" id="w2"><a href="#" id="t2">x</a></span>',
    '<span style="display:table-column;float:initial" id="w1"><a href="#" id="t1">x</a></span><span style="display:table-column;position:unset" id="w2"><a href="#" id="t2">x</a></span><span style="display:table-column;fl\\6f at:left" id="w3"><a href="#" id="t3">x</a></span><span style="display:table-column;/*c*/position:absolute" id="w4"><a href="#" id="t4">x</a></span>',
    '<math style="display:table-column;position:absolute" id="w1"><mi tabindex="0" id="t1">x</mi></math><math style="display:table-column;float:left" id="w2"><mi tabindex="0" id="t2">x</mi></math><math style="display:table-column" id="w3"><mi tabindex="0" id="t3">x</mi></math>',
    '<style>.f{float:left}.p{position:absolute}</style><span class="f" style="display:table-column" id="w1"><a href="#" id="t1">x</a></span><span class="p" style="display:table-column" id="w2"><a href="#" id="t2">x</a></span>',
    '<div style="display:flex" id="w0"><span style="display:table-column;float:left" id="w1"><a href="#" id="t1">x</a></span></div><span style="display:table-column" id="w2"><span style="float:left" id="w3"><a href="#" id="t2">x</a></span></span>',
    '<style>.n{float:none !important}.f{float:left}</style><span class="n" style="display:table-column;float:left" id="w1"><a href="#" id="t1">x</a></span><span class="f" style="display:table-column;float:revert-layer" id="w2"><a href="#" id="t2">x</a></span><span class="f" style="display:table-column;float:revert" id="w3"><a href="#" id="t3">x</a></span>',
    '<details open id="w1"><summary id="t1">s</summary><span style="display:table-column;float:left" id="w2"><a href="#" id="t2">x</a></span><span style="display:table-column" id="w3"><a href="#" id="t3">x</a></span></details>',
    '<span style="display:table-column;float:left" id="w1"><span style="display:inherit" id="w2"><a href="#" id="t1">x</a></span></span><span style="display:table-column" id="w3"><span style="display:table-column;position:absolute" id="w4"><a href="#" id="t2">x</a></span></span>',
    '<div id="w1"><td tabindex="0" id="t1">x</td><th tabindex="0" id="t2">y</th><tr tabindex="0" id="t3">z</tr><caption tabindex="0" id="t4">c</caption></div>',
    '<div id="w1"><thead tabindex="0" id="t1">x</thead><tbody tabindex="0" id="t2">x</tbody><tfoot tabindex="0" id="t3">x</tfoot><colgroup tabindex="0" id="t4">x</colgroup><col tabindex="0" id="t5"><frame tabindex="0" id="t6"><head tabindex="0" id="t7">h</head></div>',
    '<span id="w1"><tr id="w2"><td id="w3"><button id="t1">x</button></td></tr></span>',
    '<button id="t1">a<caption id="w1"><button id="t2">b</button></caption></button>',
    '<table id="w1"><tr><td tabindex="0" id="t1">x</td></tr></table>',
    '<select id="t1"><td tabindex="0" id="t2">x</td><option>y</option></select>',
    '<math id="w1"><mi id="w2"><td tabindex="0" id="t1">x</td></mi></math>',
    '<div id="w1"><td id="w2"><a href="#" id="t1">x</a></td></div><a href="#" id="t2">y</a>',
    '<svg id="w1"><td tabindex="0" id="t1"></td></svg><a href="#" id="t2">y</a>',
]

FLOW = ("float:left", "float:right", "float:inline-start", "float:none", "position:absolute",
        "position:fixed", "position:relative", "position:sticky", "float:left;position:absolute",
        "FLOAT:LEFT", "float:left !important;float:none", "float:left;float:center", "float:initial",
        "position:unset", "float:inherit", "position:inherit", "fl\\6f at:right", "/*c*/position:fixed")
CLASSES = ".fl{float:left}.fr{float:right !important}.pa{position:absolute}.pr{position:relative}.fn{float:none}"
CLASS_NAMES = ("fl", "fr", "pa", "pr", "fn")
DISPLAYS = ("display:table-column", "display:table-column", "display:table-column-group",
            "display:contents", "display:flex", None, None)
TARGETS = (
    '<a href="#" id="{id}">x</a>',
    '<button id="{id}">x</button>',
    '<div tabindex="0" id="{id}">x</div>',
    '<span style="display:table-column;{f}" id="{id}w"><a href="#" id="{id}">x</a></span>',
    '<span hidden="until-found" style="{f}" id="{id}w"><a href="#" id="{id}">x</a></span>',
)
STRAY = ("td", "th", "tr", "caption", "thead", "tbody", "tfoot", "colgroup")


def _flow(rng: random.Random, classes: list[bool]) -> tuple[str, str]:
    """(style text, class attribute) for a floated, positioned, both or neither box."""
    r = rng.random()
    if r < 0.2 and classes[0]:
        return "", f' class="{rng.choice(CLASS_NAMES)}"'
    if r < 0.75:
        return rng.choice(FLOW), ""
    return "", ""


def _page(rng: random.Random, nid) -> str:
    classes = [rng.random() < 0.3]
    head = f"<style>{CLASSES}</style>" if classes[0] else ""
    opens, closes = [], []
    for _w in range(rng.randint(0, 2)):
        f, cls = _flow(rng, classes)
        r = rng.random()
        if r < 0.15:
            opens.append(f'<span hidden="until-found" style="{f}" id="{nid("w")}"{cls}>')
            closes.insert(0, "</span>")
            continue
        if r < 0.25:
            d = rng.choice(("display:table-column", None))
            s = ";".join(x for x in (d, f) if x)
            opens.append(f'<math id="{nid("w")}"{cls}' + (f' style="{s}"' if s else "") + '><mi id="' + nid("w") + '">')
            closes.insert(0, "</mi></math>")
            continue
        tag = rng.choice(("span", "div"))
        s = ";".join(x for x in (rng.choice(DISPLAYS), f) if x)
        opens.append(f'<{tag} id="{nid("w")}"{cls}' + (f' style="{s}"' if s else "") + ">")
        closes.insert(0, f"</{tag}>")
    inner = ""
    for _t in range(rng.randint(1, 4)):
        t = rng.choice(TARGETS).format(id=nid("t"), f=rng.choice(FLOW + ("",) * 6))
        if rng.random() < 0.15:
            s = rng.choice(STRAY)
            t = f'<{s} tabindex="0" id="{nid("s")}">{t}</{s}>'
        inner += t
    return head + "".join(opens) + inner + "".join(closes)


def generated(seed: int = SEED, count: int = GENERATED) -> list[str]:
    rng = random.Random(seed)
    out = []
    for _ in range(count):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        out.append(_page(rng, nid))
    return out


def cases(seed: int = SEED, count: int = GENERATED) -> list[str]:
    return HAND + generated(seed, count)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Record Chromium's Tab stops on floated and positioned boxes and stray table tags.")
    ap.add_argument("--seed", type=int, default=SEED, help="seed for the generated pages (a fresh run: another seed)")
    ap.add_argument("--count", type=int, default=GENERATED, help="how many generated pages")
    ap.add_argument("--out", type=Path, default=OUT, help="where to write the record")
    a = ap.parse_args(argv)
    every = cases(a.seed, a.count)
    got = asyncio.run(base._run(every))
    out = [{"id": f"p{i}", "html": h, "chromium": got["results"][i]} for i, h in enumerate(every)]
    data = {"generator": "tests/make_display_flow_chromium.py", "chromium": got["chromium"],
            "seed": a.seed, "hand": len(HAND), "generated": a.count, "cases": out}
    a.out.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {a.out} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['focus']) for c in done)} elements, "
          f"{sum(len(c['chromium']['tabs']) for c in done)} Tab stops, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
