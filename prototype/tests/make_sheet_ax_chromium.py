"""Write `tests/sheet_ax_chromium.json`: what Chromium's accessibility tree keeps or leaves out when
a stylesheet (not the `style` attribute) gives an element `display` or `visibility`, at a laptop
and a phone window, for `aria_check.screen_hidden` (`aria-v27`).

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_sheet_ax_chromium.py
    python tests/make_sheet_ax_chromium.py --seed 27001 --count 600 --out /tmp/fresh.json

Not a test (pytest skips this file); `tests/test_aria_sheets.py` replays the answers with no browser
needed. 0.5.329 to 0.5.334 wrote down that "`aria_check` still reads no stylesheets (only
`a11y_check` does, for the Tab order)". Until this pass a `.links{display:none}` rule inside
`@media (max-width:760px)` (this site's closed phone menu) left the links in `aria_check`'s
accessibility tree at every width. First probes in Chromium 159 (the hand pages below) found that a
sheet's `display: none` or `visibility: hidden` hides an element from the tree exactly as the same
declaration in `style` does, with CSS's order between them (`!important` in `style`, then
`!important` in a sheet, then `style`, then a sheet; between sheet rules the higher specificity,
then the later rule), that `@media` decides per window, that a sheet's `display: block` shows a
`hidden` element (the attribute is mapped like a presentational hint) but not past `!important`, and
that `revert-layer` in `style` goes back to the sheet.

Each generated page has one `<style>` with one to four rules (a class, a tag, an id, `[hidden]`,
a descendant or a child selector; `display` or `visibility`, sometimes `!important`, sometimes
inside `@media (max-width: 760px)`, `(min-width: 761px)` or `print`) and one or two nested boxes
(`<div>`, `<span>`, a named `<section>`, `<ul>`/`<li>`, `<nav>`) with classes, sometimes `hidden` or
a `style` declaration, holding targets (`id="t.."`). Each page is opened at 1280 x 720 and at
390 x 844; for each element with an id and each width this records Chromium's role and name and its
parent element's id, as `make_tag_roles_chromium.py` does. A page Chromium gives no answer for within
`WAIT` seconds is recorded as `null`.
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

OUT = Path(__file__).with_name("sheet_ax_chromium.json")
SEED = 20270127
GENERATED = 300
WIDTHS = ((1280, 720), (390, 844))   # `a11y_check.SHEET_WIDTHS`

DISPLAY = ("none", "none", "none", "block", "block", "inline", "revert", "revert-layer", "initial",
           "unset", "inherit")
VISIBILITY = ("hidden", "hidden", "visible", "visible", "collapse", "inherit", "initial", "unset")
MEDIA = ("",) * 5 + ("@media (max-width: 760px)", "@media (min-width: 761px)", "@media print",
                     "@media screen and (max-width: 760px)")
HTML_TARGETS = ('<p{c} id="{t}">x</p>', '<button{c} id="{t}">b</button>', '<h2{c} id="{t}">h</h2>',
                '<a href="#"{c} id="{t}">a</a>', '<img alt="A" src="data:,"{c} id="{t}">',
                '<section aria-label="S2"{c} id="{t}">s</section>', '<span role="note"{c} id="{t}">n</span>')

HAND = [
    # a sheet hides like `style` does, and what it holds with it
    ('.x{display:none}', '<div class="x" id="h1"><p id="t1">x</p></div>'),
    ('.x{visibility:hidden}', '<div class="x" id="h1"><p id="t1">x</p></div>'),
    ('.x{visibility:hidden}', '<div class="x" id="h1"><p style="visibility:visible" id="t1">x</p></div>'),
    ('.x{visibility:hidden} .y{visibility:visible}', '<div class="x" id="h1"><p class="y" id="t1">x</p></div>'),
    ('.x{display:none} .y{display:block}', '<div class="x" id="h1"><p class="y" id="t1">x</p></div>'),
    ('button{display:none}', '<button id="t1">b</button><p id="t2">x</p>'),
    ('#t1{display:none}', '<button id="t1">b</button>'),
    # this site's phone menu: hidden at one width, shown at the other
    ('.menu{display:none} @media(max-width:760px){.menu{display:block}.links{display:none}.links.open{display:flex}}',
     '<nav id="h1"><button class="menu" id="t1">Menu</button><ul class="links" id="t2"><li id="t3"><a href="#" id="t4">a</a></li></ul></nav>'),
    ('@media(max-width:760px){.links{display:none}.links.open{display:flex}}',
     '<ul class="links open" id="t2"><li id="t3"><a href="#" id="t4">a</a></li></ul>'),
    ('@media (min-width: 761px){.x{visibility:hidden}}', '<p class="x" id="t1">x</p>'),
    ('@media print{.x{display:none}}', '<p class="x" id="t1">x</p>'),
    # the order between `style` and sheets, and between sheet rules
    ('.x{display:none}', '<p class="x" style="display:block" id="t1">x</p>'),
    ('.x{display:none !important}', '<p class="x" style="display:block" id="t1">x</p>'),
    ('.x{display:block}', '<p class="x" style="display:none" id="t1">x</p>'),
    ('.x{display:block !important}', '<p class="x" style="display:none" id="t1">x</p>'),
    ('.x{display:none !important}', '<p class="x" style="display:block !important" id="t1">x</p>'),
    ('.x{display:none}', '<p class="x" style="display:revert-layer" id="t1">x</p>'),
    ('.x{display:none}', '<p class="x" style="display:revert" id="t1">x</p>'),
    ('.x{visibility:hidden}', '<p class="x" style="visibility:revert-layer" id="t1">x</p>'),
    ('.x{visibility:hidden}', '<p class="x" style="visibility:visible" id="t1">x</p>'),
    ('.x{visibility:hidden !important}', '<p class="x" style="visibility:visible" id="t1">x</p>'),
    ('#t1{display:none} .x{display:block}', '<p class="x" id="t1">x</p>'),
    ('.x{display:block} p{display:none}', '<p class="x" id="t1">x</p>'),
    ('.x{display:none} .x{display:block}', '<p class="x" id="t1">x</p>'),
    ('.x{display:block} .x{display:none}', '<p class="x" id="t1">x</p>'),
    ('.x{display:none !important} #t1{display:block}', '<p class="x" id="t1">x</p>'),
    # the `hidden` attribute, a closed dialog and a datalist against a sheet
    ('.x{display:block}', '<p class="x" hidden id="t1">x</p>'),
    ('[hidden]{display:none !important} .x{display:block}', '<p class="x" hidden id="t1">x</p>'),
    ('.x{display:revert}', '<p class="x" hidden id="t1">x</p>'),
    ('.x{display:revert-layer}', '<p class="x" hidden id="t1">x</p>'),
    ('dialog{display:block}', '<dialog id="t1"><p id="t2">x</p></dialog>'),
    ('dialog{display:revert}', '<dialog id="t1"><p id="t2">x</p></dialog>'),
    ('.x{display:block}', '<p class="x" hidden="until-found" id="t1">x</p>'),
    # descendant and child selectors
    ('.x p{display:none}', '<div class="x" id="h1"><div><p id="t1">x</p></div></div><p id="t2">y</p>'),
    ('.x > p{display:none}', '<div class="x" id="h1"><div><p id="t1">x</p></div><p id="t2">y</p></div>'),
    # what it holds is looked through: a visible item in a hidden box is still the list's item
    ('.x{visibility:hidden} .y{visibility:visible}',
     '<ul id="h1"><div class="x" id="h2"><li class="y" id="t1">a</li></div></ul>'),
    ('.x{display:none}', '<ul id="h1"><li class="x" id="t1">a</li><li id="t2">b</li></ul>'),
    # not modelled (see the test), in `style` as in a sheet: a `display` that makes a box a list item
    ('', '<ul id="h1"><li id="t1"><div style="display:inherit" id="t2">x</div></li></ul>'),
    ('.x{display:list-item}', '<ul id="h1"><div class="x" id="t1">x</div></ul>'),
]


def _rule(rng: random.Random, classes: list[str], nid_max: int) -> str:
    kind = rng.choice(("class",) * 5 + ("tag", "tag", "id", "hidden", "desc", "child", "compound"))
    c = rng.choice(classes)
    sel = {"class": f".{c}", "tag": rng.choice(("p", "li", "button", "section", "span", "ul", "a", "h2")),
           "id": f"#t{rng.randint(1, max(1, nid_max))}", "hidden": "[hidden]",
           "desc": f".{c} {rng.choice(('p', 'li', 'a', 'button'))}",
           "child": f".{c} > {rng.choice(('p', 'li', 'div', 'span'))}",
           "compound": f"{rng.choice(('div', 'ul', 'span', 'li'))}.{c}"}[kind]
    if rng.random() < 0.5:
        decl = f"display:{rng.choice(DISPLAY)}"
    else:
        decl = f"visibility:{rng.choice(VISIBILITY)}"
    if rng.random() < 0.15:
        decl += " !important"
    media = rng.choice(MEDIA)
    return f"{media}{{{sel}{{{decl}}}}}" if media else f"{sel}{{{decl}}}"


def _attrs(rng: random.Random, classes: list[str]) -> str:
    out = ""
    picked = [c for c in classes if rng.random() < 0.35]
    if picked:
        out += f' class="{" ".join(picked)}"'
    r = rng.random()
    if r < 0.08:
        out += " hidden"
    elif r < 0.2:
        out += rng.choice((' style="display:block"', ' style="display:none"', ' style="visibility:visible"',
                           ' style="visibility:hidden"', ' style="display:revert-layer"',
                           ' style="display:block !important"'))
    return out


def _html_part(rng: random.Random, nid, classes: list[str], depth: int) -> str:
    if depth and rng.random() < 0.6:
        kind = rng.choice(("div", "div", "span", "section", "ul", "nav"))
        if kind == "ul":
            items = "".join(f'<li{_attrs(rng, classes)} id="{nid("t")}">{_html_part(rng, nid, classes, depth - 1)}</li>'
                            for _k in range(rng.randint(1, 2)))
            return f'<ul{_attrs(rng, classes)} id="{nid("h")}">{items}</ul>'
        label = ' aria-label="S"' if kind == "section" else ""
        inner = "".join(_html_part(rng, nid, classes, depth - 1) for _k in range(rng.randint(1, 2)))
        return f'<{kind}{label}{_attrs(rng, classes)} id="{nid("h")}">{inner}</{kind}>'
    return rng.choice(HTML_TARGETS).replace("{t}", nid("t")).replace("{c}", _attrs(rng, classes))


def generated(seed: int = SEED, count: int = GENERATED) -> list[tuple[str, str]]:
    rng = random.Random(seed)
    out = []
    for _ in range(count):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        classes = ["a", "b", "c", "d"][:rng.randint(1, 4)]
        body = "".join(_html_part(rng, nid, classes, 3) for _p in range(rng.randint(1, 2)))
        css = " ".join(_rule(rng, classes, n[0]) for _r in range(rng.randint(1, 4)))
        out.append((css, body))
    return out


def cases(seed: int = SEED, count: int = GENERATED, hand: bool = True) -> list[tuple[str, str]]:
    return (HAND if hand else []) + generated(seed, count)


def page(css: str, body: str) -> str:
    """The whole page as Chromium gets it (the replay test parses the same text)."""
    return ('<!DOCTYPE html><html lang="en"><head><title>t</title>'
            f'<style>{css}</style></head><body><p id="L">From L</p>{body}</body></html>')


async def _run(every: list[tuple[str, str]]) -> dict:
    from playwright.async_api import async_playwright
    results = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()

        async def fresh():
            p = await browser.new_page()
            cdp = await p.context.new_cdp_session(p)
            await cdp.send("Accessibility.enable")
            return p, cdp

        tab, cdp = await fresh()
        for css, body in every:
            one = {}
            try:
                for w, h in WIDTHS:
                    await tab.set_viewport_size({"width": w, "height": h})
                    await asyncio.wait_for(tab.set_content(page(css, body)), WAIT)
                    tree = await asyncio.wait_for(cdp.send("Accessibility.getFullAXTree"), WAIT)
                    doc = await asyncio.wait_for(cdp.send("DOM.getDocument", {"depth": -1}), WAIT)
                    ids, parents = _dom(doc)
                    roles, names = _answers(tree["nodes"], ids)
                    for eid in parents:   # left out of the tree entirely: Chromium read it as none
                        roles.setdefault(eid, "none")
                        names.setdefault(eid, None)
                    one[str(w)] = {"roles": roles, "names": names, "parents": parents}
                results.append(one)
            except asyncio.TimeoutError:
                results.append(None)
                await tab.close()
                tab, cdp = await fresh()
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
    out = [{"id": f"p{i}", "css": c, "html": h, "chromium": got["results"][i]} for i, (c, h) in enumerate(every)]
    data = {"generator": "tests/make_sheet_ax_chromium.py", "chromium": got["chromium"], "seed": args.seed,
            "hand": 0 if fresh else len(HAND), "generated": args.count, "widths": [w for w, _h in WIDTHS],
            "cases": out}
    args.out.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {args.out} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['1280']['roles']) for c in done)} elements per width, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
