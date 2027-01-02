"""Write `tests/visibility_ax_chromium.json`: what Chromium's accessibility tree keeps or leaves out
when `visibility` hides an element, for `aria_check.screen_hidden` (`aria-v26`).

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_visibility_ax_chromium.py
    python tests/make_visibility_ax_chromium.py --seed 26001 --count 600 --out /tmp/fresh.json

Not a test (pytest skips this file); `tests/test_aria_visibility.py` replays the answers with no
browser needed. 0.5.331 and 0.5.332 wrote down that "`aria_check`'s own `visibility` reading (for
the accessibility tree: the `style` attribute, the element itself, no inheritance) is unchanged".
Until this pass `aria_check` hid an element when `visibility:hidden` or `visibility:collapse` sat
anywhere in its own `style` (so `visibility:hidden;visibility:visible` hid it too), and never hid
what such an element holds. First probes in Chromium 159 (the hand pages below) found:

- `visibility` is inherited: everything inside a hidden element is left out of the tree too,
  unless it says `visibility: visible` itself, which brings that one element back;
- `inherit`, `unset`, `revert` and `revert-layer` (and an invalid value) take the parent's value,
  `initial` is `visible`; the last valid declaration wins, `!important` first; escapes and
  comments are read the way CSS reads them;
- SVG elements read their own `visibility` attribute (a `style` declaration beats it, and
  `revert-layer` in `style` goes back to it); HTML elements ignore the attribute.

Each generated page nests one to three "box" elements (`<div>`, `<span>`, a named `<section>`,
`<ul>`/`<li>`, an `<svg>` with `<g>`), each with zero to two `visibility` declarations in `style`
(valid or not, sometimes `!important`, with a comment, an escape or capitals) and, in SVG,
sometimes a `visibility` attribute, holding targets (`id="t.."`) that may declare their own. For
each element with an id this records Chromium's role and name and its parent element's id, as
`make_tag_roles_chromium.py` does. A page Chromium gives no answer for within `WAIT` seconds is
recorded as `null`.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from make_tag_roles_chromium import WAIT, _answers, _dom  # noqa: E402

OUT = Path(__file__).with_name("visibility_ax_chromium.json")
SEED = 20270126
GENERATED = 300

VALUES = ("hidden", "hidden", "hidden", "visible", "visible", "collapse", "inherit", "initial", "unset",
          "revert", "revert-layer", "HIDDEN", "Visible", "hid/**/den", "hid\\64 en", "'hidden'", "bogus",
          "hidden visible", "", "none")
NAMES = ("visibility",) * 5 + ("VISIBILITY", "vis\\ibility", "visibility ", "color")
HTML_TARGETS = ('<p id="{t}">x</p>', '<button id="{t}">b</button>', '<h2 id="{t}">h</h2>',
                '<a href="#" id="{t}">a</a>', '<img alt="A" src="data:," id="{t}">',
                '<section aria-label="S2" id="{t}">s</section>', '<input aria-label="I" id="{t}">',
                '<span role="note" id="{t}">n</span>')
SVG_TARGETS = ('<rect aria-label="R" width="5" height="5" id="{t}"/>',
               '<g aria-label="G2" id="{t}"><rect width="5" height="5"/></g>',
               '<circle r="3" id="{t}"><title>C</title></circle>')
SVG_ATTR = ("",) * 4 + (' visibility="hidden"', ' visibility="visible"', ' visibility="collapse"',
                        ' visibility="inherit"', ' visibility="HIDDEN"', ' visibility=" hidden "',
                        ' visibility="bogus"', ' visibility="hidden !important"')

HAND = [
    # inherited: what a hidden box holds is left out too, unless it says visible itself
    '<div style="visibility:hidden" id="h1"><p id="t1">x</p></div>',
    '<div style="visibility:hidden" id="h1"><p style="visibility:visible" id="t1">x</p></div>',
    '<div style="visibility:hidden" id="h1"><div><button id="t1">b</button></div></div>',
    '<div style="visibility:collapse" id="h1"><p id="t1">x</p></div>',
    '<section aria-label="S" style="visibility:hidden" id="h1"><button style="visibility:visible" id="t1">b</button></section>',
    '<section aria-label="S" style="visibility:visible" id="h1"><p style="visibility:hidden" id="t1">x</p></section>',
    '<ul style="visibility:hidden" id="h1"><li id="t1">a</li><li style="visibility:visible" id="t2">b</li></ul>',
    '<div style="display:contents;visibility:hidden" id="h1"><p id="t1">x</p></div>',
    # the element itself
    '<button style="visibility:hidden" id="t1">b</button>',
    '<button style="visibility:hidden" tabindex="0" aria-label="B" id="t1">b</button>',
    '<button style="visibility:hidden" aria-hidden="false" id="t1">b</button>',
    '<img alt="A" src="data:," style="visibility:hidden" id="t1">',
    '<a href="#" style="visibility:collapse" id="t1">a</a>',
    # the last valid declaration wins, !important first, invalid ones skipped
    '<button style="visibility:hidden;visibility:visible" id="t1">b</button>',
    '<button style="visibility:visible;visibility:hidden" id="t1">b</button>',
    '<button style="visibility:hidden !important;visibility:visible" id="t1">b</button>',
    '<button style="visibility:visible !important;visibility:hidden" id="t1">b</button>',
    '<button style="visibility:hidden;visibility:bogus" id="t1">b</button>',
    '<button style="visibility:hid/**/den" id="t1">b</button>',
    '<button style="vis\\ibility:hid\\64 en" id="t1">b</button>',
    '<button style="VISIBILITY : Hidden" id="t1">b</button>',
    '<button style="visibility:\'hidden\'" id="t1">b</button>',
    '<button style="visibility:hidden /*c*/" id="t1">b</button>',
    # the CSS-wide words: initial is visible, the rest take the parent's value
    '<div style="visibility:hidden" id="h1"><p style="visibility:initial" id="t1">x</p></div>',
    '<div style="visibility:hidden" id="h1"><p style="visibility:inherit" id="t1">x</p></div>',
    '<div style="visibility:hidden" id="h1"><p style="visibility:unset" id="t1">x</p></div>',
    '<div style="visibility:hidden" id="h1"><p style="visibility:revert" id="t1">x</p></div>',
    '<div style="visibility:hidden" id="h1"><p style="visibility:revert-layer" id="t1">x</p></div>',
    '<div style="visibility:hidden" id="h1"><p style="visibility:bogus" id="t1">x</p></div>',
    '<p style="visibility:inherit" id="t1">x</p>',
    # HTML ignores a visibility attribute
    '<div visibility="hidden" id="h1"><p id="t1">x</p></div>',
    '<button visibility="hidden" id="t1">b</button>',
    # SVG reads it, style beats it, revert-layer goes back to it
    '<svg><g visibility="hidden" aria-label="G" id="t1"><rect aria-label="R" width="5" height="5" id="t2"/></g></svg>',
    '<svg><g visibility="hidden" aria-label="G" id="t1"><rect visibility="visible" aria-label="R" width="5" height="5" id="t2"/></g></svg>',
    '<svg><g visibility="hidden" style="visibility:visible" aria-label="G" id="t1"><rect aria-label="R" width="5" height="5" id="t2"/></g></svg>',
    '<svg><g visibility="hidden" style="visibility:revert-layer" aria-label="G" id="t1"></g></svg>',
    '<svg><g visibility="hidden" style="visibility:revert" aria-label="G" id="t1"></g></svg>',
    '<svg><g visibility="HIDDEN" aria-label="G" id="t1"></g></svg>',
    '<svg><g visibility="hidden !important" aria-label="G" id="t1"></g></svg>',
    '<svg><g visibility="hid\\64 en" aria-label="G" id="t1"></g></svg>',
    '<svg><g visibility="hidden /*x*/" aria-label="G" id="t1"></g></svg>',
    '<svg visibility="hidden" aria-label="Pic" id="t1"><rect aria-label="R" width="5" height="5" id="t2"/></svg>',
    '<div style="visibility:hidden" id="h1"><svg><rect visibility="visible" aria-label="R" width="5" height="5" id="t1"/></svg></div>',
    '<svg><foreignObject visibility="hidden" width="9" height="9" id="h1"><p id="t1">x</p></foreignObject></svg>',
    '<svg><foreignObject width="9" height="9" id="h1"><div visibility="hidden"><p id="t1">x</p></div></foreignObject></svg>',
    # a hidden element is looked through: what it holds with `visibility: visible` is still an item
    '<div role="list" id="h1"><div style="visibility:hidden" id="h2"><span role="listitem" style="visibility:visible" id="t1">a</span></div></div>',
    '<ul id="h1"><div style="visibility:hidden" id="h2"><li style="visibility:visible" id="t1">a</li></div></ul>',
    '<div role="list" id="h1"><span role="listitem" style="visibility:hidden" id="t1">a</span></div>',
    '<svg id="h1"><g style="visibility:hidden" id="h2"><g aria-label="G" style="visibility:visible" id="t1"></g></g></svg>',
    '<svg id="h1"><g style="visibility:hidden" id="h2"><rect aria-label="R" width="5" height="5" id="t1"/></g></svg>',
    # not modelled (see the test): a visible cell in a hidden table row
    '<table id="h1"><tbody><tr style="visibility:hidden" id="h2"><td style="visibility:visible" id="t1">c</td></tr></tbody></table>',
]


def _style(rng: random.Random) -> str:
    decls = []
    for _d in range(rng.choice((0, 0, 1, 1, 1, 2))):
        name = rng.choice(NAMES)
        value = "red" if name == "color" else rng.choice(VALUES)
        if rng.random() < 0.15:
            value += rng.choice((" !important", "!important", " ! IMPORTANT"))
        if rng.random() < 0.08:
            value += " /*c*/"
        decls.append(f"{name}{rng.choice((':', ': ', ' : '))}{value}")
    return f' style="{";".join(decls)}"' if decls else ""


def _svg_part(rng: random.Random, nid, depth: int) -> str:
    if depth and rng.random() < 0.5:
        inner = "".join(_svg_part(rng, nid, depth - 1) for _k in range(rng.randint(1, 2)))
        label = ' aria-label="G"' if rng.random() < 0.5 else ""
        return f'<g{label}{rng.choice(SVG_ATTR)}{_style(rng)} id="{nid("h")}">{inner}</g>'
    t = rng.choice(SVG_TARGETS).replace("{t}", nid("t"))
    extra = rng.choice(SVG_ATTR) + _style(rng)
    return t.replace(" id=", f"{extra} id=", 1)


def _html_part(rng: random.Random, nid, depth: int) -> str:
    if depth and rng.random() < 0.6:
        kind = rng.choice(("div", "div", "span", "section", "ul", "svg"))
        if kind == "svg":
            inner = "".join(_svg_part(rng, nid, 2) for _k in range(rng.randint(1, 2)))
            return f'<svg{rng.choice(SVG_ATTR)}{_style(rng)} id="{nid("h")}">{inner}</svg>'
        if kind == "ul":
            items = "".join(f'<li{_style(rng)} id="{nid("t")}">{_html_part(rng, nid, depth - 1)}</li>'
                            for _k in range(rng.randint(1, 2)))
            return f'<ul{_style(rng)} id="{nid("h")}">{items}</ul>'
        label = ' aria-label="S"' if kind == "section" else ""
        attr = ' visibility="hidden"' if rng.random() < 0.08 else ""
        inner = "".join(_html_part(rng, nid, depth - 1) for _k in range(rng.randint(1, 2)))
        return f'<{kind}{label}{attr}{_style(rng)} id="{nid("h")}">{inner}</{kind}>'
    t = rng.choice(HTML_TARGETS).replace("{t}", nid("t"))
    return t.replace(" id=", f"{_style(rng)} id=", 1)


def generated(seed: int = SEED, count: int = GENERATED) -> list[str]:
    rng = random.Random(seed)
    out = []
    for _ in range(count):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        out.append("".join(_html_part(rng, nid, 3) for _p in range(rng.randint(1, 2))))
    return out


def cases(seed: int = SEED, count: int = GENERATED, hand: bool = True) -> list[str]:
    return (HAND if hand else []) + generated(seed, count)


async def _run(every: list[str]) -> dict:
    from playwright.async_api import async_playwright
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
    return {"chromium": version, "results": results}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--count", type=int, default=GENERATED)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    fresh = (args.seed, args.count) != (SEED, GENERATED)
    every = cases(args.seed, args.count, hand=not fresh)
    got = asyncio.run(_run(every))
    out = [{"id": f"p{i}", "html": h, "chromium": got["results"][i]} for i, h in enumerate(every)]
    data = {"generator": "tests/make_visibility_ax_chromium.py", "chromium": got["chromium"], "seed": args.seed,
            "hand": 0 if fresh else len(HAND), "generated": args.count, "cases": out}
    args.out.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {args.out} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
