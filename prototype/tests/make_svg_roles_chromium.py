"""Write `tests/svg_roles_chromium.json`: the role Chromium gives SVG drawn inside a page, an
`<svg>` and what it holds, with and without `role="none"`, names, focus, a `<title>`, the
`hidden` attribute and `contenteditable`.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_svg_roles_chromium.py

Not a test (pytest skips this file); `tests/test_aria_svg_roles.py` replays the answers with no
browser needed. 0.5.324 wrote down that "an `<svg role="none" tabindex="-1">` becomes an `image`
in Chromium and no role here". First probes in Chromium 159 (about 120 pages, kept below as the
hand-written cases) found:

- an `<svg>` in the page is an `image` when it holds any element (even an empty `<g>`, a
  `<title>` or a `<style>`) or has a name, focus or a global attribute, and is left out when it
  holds nothing; it becomes Chromium's own `SvgRoot` (no ARIA role) as soon as something inside it
  is kept: text in a `<text>`, a link, anything named, focusable, holding a `<title>` or given a
  role, or content in a `<foreignObject>`;
- `role="none"` on it is undone by `tabindex` and by the global attributes (even empty), not by
  `focusable="true"` or `contenteditable`, and it then reads as `image` or `SvgRoot` as above;
- inside it, a `<g>` or another `<svg>` is a `group`, a shape a `graphics-symbol`, a `<use>` a
  `graphics-object` and an `<image>` an `image`, but only when named (even `aria-label=" "`, or
  an `aria-labelledby` naming nothing), focusable, holding a `<title>` (even empty) or carrying a
  global attribute; otherwise left out;
- the `hidden` attribute and `hidden="until-found"` do nothing on any SVG element (they are
  HTML's), while `display:none` in `style` and `aria-hidden="true"` hide as usual.

Each generated page holds one `<svg>` (`id="t.."`), sometimes inside an HTML wrapper (a link, a
button, an editable `<div>`), with a role word and zero to three attributes, holding zero to three
parts: a `<g>`, nested `<svg>`, shape, `<use>`, `<image>`, `<text>`, `<a>`, `<defs>`, `<symbol>`
or `<foreignObject>`, each with its own id, role word, attributes, sometimes a `<title>`, and
sometimes a part inside it. For each element with an id this records Chromium's role and name and
its parent element's id, as `make_tag_roles_chromium.py` does. A page Chromium gives no answer for
within `WAIT` seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from make_tag_roles_chromium import WAIT, _answers, _dom  # noqa: E402

OUT = Path(__file__).with_name("svg_roles_chromium.json")
SEED = 20270105
GENERATED = 300

ROLES = ("",) * 6 + (' role="none"',) * 4 + (' role="presentation"', ' role="img"', ' role="foo"',
                                             ' role="foo none"', ' role="region none"', ' role="group"',
                                             ' role="none img"')
ATTRS = (' tabindex="-1"', ' tabindex="0"', ' tabindex="x"', ' aria-label="A"', ' aria-label=""',
         ' aria-label=" "', ' aria-labelledby="L"', ' aria-labelledby="nope"', ' aria-describedby="L"',
         ' aria-live="polite"', ' aria-hidden="true"', ' aria-hidden="false"', " hidden",
         ' hidden="until-found"', ' style="display:none"', ' style="display:block"', " contenteditable",
         ' focusable="true"', ' data-x="1"', ' class="c"')
PARTS = ("g", "g", "svg", "circle", "rect", "path", "use", "image", "text", "text", "a", "defs",
         "symbol", "foreignObject")
WRAPS = ("",) * 8 + ('<a href="#">{}</a>', "<button>{}</button>", "<div contenteditable>{}</div>",
                     '<div hidden>{}</div>', "<p>{}</p>")


HAND = [
    '<svg id="t1"></svg>',
    '<svg id="t1"><circle r="5"/></svg>',
    '<svg id="t1"><title>T</title></svg>',
    '<svg aria-label="A" id="t1"></svg>',
    '<svg role="none" id="t1"></svg>',
    '<svg role="none" tabindex="-1" id="t1"></svg>',
    '<svg role="none" tabindex="-1" id="t1"><title>T</title></svg>',
    '<svg role="none" aria-live="polite" id="t1"></svg>',
    '<svg role="presentation" tabindex="0" id="t1"></svg>',
    '<svg role="img" id="t1"></svg>',
    '<svg role="none" focusable="true" id="t1"></svg>',
    '<svg role="none" contenteditable id="t1"></svg>',
    '<svg role="foo" id="t1"></svg>',
    '<svg role="foo" tabindex="-1" id="t1"></svg>',
    '<svg tabindex="-1" id="t1"></svg>',
    '<svg role="none" tabindex="-1" id="t1"><g id="t2"><text id="t3">hi</text></g></svg>',
    '<svg id="t1"><g id="t2"><text id="t3">hi</text></g></svg>',
    '<svg id="t1"><svg id="t2" role="none" tabindex="-1"></svg></svg>',
    '<svg id="t1"><a href="#" id="t2"><text>x</text></a></svg>',
    '<svg role="graphics-document" id="t1"></svg>',
    '<svg id="t1"><desc>D</desc></svg>',
    '<svg role="none" aria-label="A" id="t1"></svg>',
    '<svg style="display:none" role="none" tabindex="-1" id="t1"></svg>',
    '<svg aria-hidden="true" id="t1"></svg>',
    '<svg role="none" tabindex="-1" aria-hidden="true" id="t1"></svg>',
    '<svg id="t1"><g id="t2"></g></svg>',
    '<svg id="t1"> </svg>',
    '<svg id="t1"><!-- c --></svg>',
    '<svg id="t1"><defs><circle r="5"/></defs></svg>',
    '<svg id="t1"><rect width="5" height="5"/></svg>',
    '<svg id="t1"><text>hi</text></svg>',
    '<svg id="t1"><text> </text></svg>',
    '<svg id="t1"><text></text></svg>',
    '<svg id="t1"><g aria-label="x" id="t2"></g></svg>',
    '<svg id="t1"><g id="t2"><circle r="3"/></g></svg>',
    '<svg id="t1"><circle role="img" aria-label="c" id="t2"/></svg>',
    '<svg id="t1"><circle aria-label="c" id="t2"/></svg>',
    '<svg id="t1"><circle tabindex="-1" id="t2"/></svg>',
    '<svg id="t1"><circle id="t2"><title>C</title></circle></svg>',
    '<svg width="0" height="0" id="t1"><circle r="5"/></svg>',
    '<svg id="t1"><foreignObject><p id="t2">x</p></foreignObject></svg>',
    '<svg id="t1"><style>x{}</style></svg>',
    '<svg id="t1"><script></script></svg>',
    '<svg id="t1"><svg id="t2"></svg></svg>',
    '<svg id="t1"><svg id="t2"><circle r="3"/></svg></svg>',
    '<svg id="t1"><svg id="t2" aria-label="in"></svg></svg>',
    '<svg id="t1"><svg id="t2" tabindex="-1"></svg></svg>',
    '<svg id="t1"><svg id="t2" role="none"><circle r="3"/></svg></svg>',
    '<svg id="t1"><g role="none" tabindex="-1" id="t2"></g></svg>',
    '<svg id="t1"><g role="none" aria-label="x" id="t2"></g></svg>',
    '<svg id="t1"><g tabindex="-1" id="t2"></g></svg>',
    '<svg id="t1"><g role="none" contenteditable id="t2"><text>x</text></g></svg>',
    '<svg role="none" id="t1"><circle r="5"/></svg>',
    '<svg role="none" tabindex="-1" id="t1"><circle r="5"/></svg>',
    '<svg role="none" id="t1"><title>T</title></svg>',
    '<svg role="none" aria-describedby="L" id="t1"></svg>',
    '<svg role="none" aria-hidden="false" id="t1"></svg>',
    '<svg role="none" tabindex="x" id="t1"></svg>',
    '<svg role="none" tabindex=" 0" id="t1"></svg>',
    '<svg role="presentation" aria-label="" id="t1"></svg>',
    '<svg role="none img" tabindex="-1" id="t1"></svg>',
    '<svg role="foo none" tabindex="-1" id="t1"></svg>',
    '<svg role="region none" tabindex="-1" id="t1"></svg>',
    '<svg role="none" tabindex="-1" id="t1"><text>hi</text></svg>',
    '<svg role="none" tabindex="-1" id="t1"><a href="#"><text>x</text></a></svg>',
    '<div contenteditable><svg role="none" id="t1"></svg></div>',
    '<div contenteditable><svg role="none" tabindex="-1" id="t1"></svg></div>',
    '<a href="#"><svg role="none" tabindex="-1" id="t1"></svg></a>',
    '<button><svg role="none" tabindex="-1" id="t1"></svg></button>',
    '<svg id="t1"><title></title></svg>',
    '<svg id="t1"><title> </title></svg>',
    '<svg hidden id="t1"><circle r="5"/></svg>',
    '<svg role="none" aria-live="" id="t1"></svg>',
    '<svg id="t1"><circle id="t2"><title> </title></circle></svg>',
    '<svg id="t1"><circle id="t2"><title></title></circle></svg>',
    '<svg id="t1"><g aria-describedby="L" id="t2"></g></svg>',
    '<svg id="t1"><g aria-labelledby="L" id="t2"></g></svg>',
    '<svg id="t1"><g aria-labelledby="nope" id="t2"></g></svg>',
    '<svg id="t1"><g aria-label=" " id="t2"></g></svg>',
    '<svg id="t1"><g aria-live="polite" id="t2"></g></svg>',
    '<svg id="t1"><g role="img" id="t2"></g></svg>',
    '<svg id="t1"><g role="img" aria-label="x" id="t2"></g></svg>',
    '<svg id="t1"><g role="foo" id="t2"></g></svg>',
    '<svg id="t1"><use aria-label="u" id="t2"/></svg>',
    '<svg id="t1"><image aria-label="u" id="t2"/></svg>',
    '<svg id="t1"><path aria-label="p" id="t2"/></svg>',
    '<svg id="t1"><text aria-label="p" id="t2"></text></svg>',
    '<svg id="t1"><text id="t2">hi</text></svg>',
    '<svg id="t1"><tspan id="t2">hi</tspan></svg>',
    '<svg id="t1"><g hidden id="t2"><text id="t3">hi</text></g></svg>',
    '<svg id="t1"><circle hidden aria-label="c" id="t2"/></svg>',
    '<svg hidden style="display:none" id="t1"><circle/></svg>',
    '<svg style="display:none" id="t1"><circle/></svg>',
    '<svg hidden="until-found" id="t1"><text id="t2">hi</text></svg>',
    '<svg id="t1"><g role="none" aria-live="polite" id="t2"></g></svg>',
    '<svg id="t1"><circle role="presentation" tabindex="-1" id="t2"/></svg>',
    '<svg id="t1"><a id="t2"><text>x</text></a></svg>',
    '<svg id="t1"><a href="#" id="t2"></a></svg>',
    '<svg id="t1"><a href="#" role="none" id="t2"><text>x</text></a></svg>',
    '<svg id="t1"><g aria-hidden="true" tabindex="-1" id="t2"></g></svg>',
    '<svg aria-hidden="true" id="t1"><g tabindex="-1" id="t2"></g></svg>',
    '<svg id="t1"><defs><g aria-label="x" id="t2"></g></defs></svg>',
    '<svg id="t1"><symbol aria-label="x" id="t2"></symbol></svg>',
    '<svg id="t1"><title>T</title><g aria-label="x" id="t2"></g></svg>',
    '<svg id="t1"><foreignObject id="t2"></foreignObject></svg>',
    '<svg id="t1"><foreignObject id="t2"> </foreignObject></svg>',
    '<svg id="t1"><foreignObject id="t2">text</foreignObject></svg>',
    '<svg id="t1"><foreignObject id="t2"><div id="t3"></div></foreignObject></svg>',
    '<svg id="t1"><foreignObject id="t2"><div hidden id="t3">x</div></foreignObject></svg>',
    '<svg id="t1"><foreignObject id="t2"><div role="none" id="t3" hidden></div></foreignObject></svg>',
    '<svg id="t1"><g id="t2"><g id="t3"><circle aria-label="x" id="t4"/></g></g></svg>',
    '<svg id="t1"><switch id="t2"><text>x</text></switch></svg>',
    '<svg id="t1"><clipPath id="t2"><text>x</text></clipPath></svg>',
    '<svg id="t1"><mask id="t2"><text>x</text></mask></svg>',
    '<svg id="t1"><marker id="t2"><text>x</text></marker></svg>',
    '<svg id="t1"><pattern id="t2"><text>x</text></pattern></svg>',
    '<svg id="t1"><linearGradient id="t2"><stop/></linearGradient></svg>',
    '<svg id="t1"><desc>D</desc><circle tabindex="0" id="t2"/></svg>',
    '<svg role="img" id="t1"><text id="t2">x</text></svg>',
    '<svg role="img" aria-label="A" id="t1"><g aria-label="x" id="t2"></g></svg>',
    '<svg aria-label="A" id="t1"><text id="t2">hi</text></svg>',
    '<svg role="group" id="t1"></svg>',
    '<svg role="none" tabindex="-1" id="t1"><g aria-label="x" id="t2"></g></svg>',
    # hidden="until-found" does nothing on SVG even where it draws a block (it hides a <div>'s contents)
    '<svg hidden="until-found" style="display:block" id="t1"><text id="t2">hi</text></svg>',
    '<svg id="t1"><g hidden="until-found" style="display:block" id="t2"><text id="t3">hi</text></g></svg>',
]


def _attrs(rng: random.Random, most: int = 3) -> str:
    return rng.choice(ROLES) + "".join(rng.choice(ATTRS) for _a in range(rng.randint(0, most)))


def _part(rng: random.Random, nid, depth: int) -> str:
    tag = rng.choice(PARTS)
    attrs = _attrs(rng, 2)
    if tag == "a" and rng.random() < 0.7:
        attrs += ' href="#"'
    inner = ""
    if rng.random() < 0.2 and tag not in ("foreignObject",):
        inner += rng.choice(("<title>T</title>", "<title></title>", "<title> </title>"))
    if tag == "text" or (tag == "a" and rng.random() < 0.5):
        inner += rng.choice(("hi", " ", "", '<tspan>hi</tspan>')) if tag == "text" else "<text>x</text>"
    elif tag == "foreignObject":
        inner += rng.choice(("", " ", "words", '<div id="{}"></div>', '<p id="{}">x</p>',
                             '<div hidden id="{}">x</div>', '<button id="{}">b</button>'))
        inner = inner.replace("{}", nid("t"))
    elif depth < 2 and tag in ("g", "svg", "defs", "symbol", "a") and rng.random() < 0.5:
        inner += _part(rng, nid, depth + 1)
    return f"<{tag}{attrs} id=\"{nid('t')}\">{inner}</{tag}>"


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        root = nid("t")
        kids = "".join(_part(rng, nid, 0) for _k in range(rng.choice((0, 0, 1, 1, 1, 2, 3))))
        if rng.random() < 0.15:
            kids = rng.choice(("<title>T</title>", "<desc>D</desc>", "<circle r=\"3\"/>")) + kids
        svg = f"<svg{_attrs(rng)} id=\"{root}\">{kids}</svg>"
        out.append(rng.choice(WRAPS).format(svg) if rng.random() < 0.9 else svg)
    return out


def cases() -> list[str]:
    return HAND + generated()


async def _run() -> dict:
    from playwright.async_api import async_playwright
    every = cases()
    results = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()

        async def fresh():
            page = await browser.new_page()
            cdp = await page.context.new_cdp_session(page)
            await cdp.send("Accessibility.enable")
            return page, cdp

        page, cdp = await fresh()
        for html in every:
            try:
                await asyncio.wait_for(page.set_content(
                    '<!DOCTYPE html><html lang="en"><head><title>t</title></head><body>'
                    f'<p id="L">From L</p>{html}</body></html>'), WAIT)
                tree = await asyncio.wait_for(cdp.send("Accessibility.getFullAXTree"), WAIT)
                doc = await asyncio.wait_for(cdp.send("DOM.getDocument", {"depth": -1}), WAIT)
                ids, parents = _dom(doc)
                roles, names = _answers(tree["nodes"], ids)
                for eid in parents:   # left out of the tree entirely: Chromium read it as none
                    roles.setdefault(eid, "none")
                    names.setdefault(eid, None)
                results.append({"roles": roles, "names": names, "parents": parents})
            except asyncio.TimeoutError:
                results.append(None)
                await page.close()
                page, cdp = await fresh()
        version = browser.version
        await browser.close()
    return {"chromium": version, "results": results, "cases": every}


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    got = asyncio.run(_run())
    out = [{"id": f"p{i}", "html": h, "chromium": got["results"][i]} for i, h in enumerate(got["cases"])]
    data = {"generator": "tests/make_svg_roles_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
