"""Write `tests/list_item_box_chromium.json`: which elements Chromium calls a `listitem` because
`display` makes their box a list item, at a laptop and a phone window, for `aria_check.box_item`
(`aria-v28`).

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_list_item_box_chromium.py
    python tests/make_list_item_box_chromium.py --seed 28001 --count 600 --out /tmp/fresh.json

Not a test (pytest skips this file); `tests/test_aria_list_item_box.py` replays the answers with no
browser needed. 0.5.335 wrote down that "a `display` that makes a box other than an `<li>` a list
item (`display: list-item`, or `inherit` from an `<li>`) gets Chromium's `listitem` role; the
checker still reads the tag". First probes in Chromium 159 (the hand pages below) found that every
`list-item` display (`list-item`, `inline list-item`, `list-item block`, `flow-root list-item`,
`inherit` from an `<li>` or from another list-item box) makes a `listitem` of a `<div>`, `<span>`,
`<pre>`, `<b>`, `<i>`, `<small>` and about thirty more tags, and of a tag HTML doesn't know, in any
place (no list needed), whenever no role word Chromium uses is written; but never of a tag that has
a role of its own (`<p>`, `<nav>`, `<h2>`), a word of Chromium's own (`<label>`, `<abbr>`), or a
`generic` Chromium gives on purpose (`<a>` with no `href`, an unnamed `<section>`, a `<summary>`
outside a `<details>`, an `<aside>` inside an `<article>` or `<nav>`). A list (`role="list"`,
`"menu"`, `"listbox"`) holds such boxes as `listitem` children.

The hand pages sweep every HTML tag in five places, role attributes on seven tags, the `display`
values, stylesheet rules (with `@media` at each width) and lists holding such boxes. Each generated
page nests one to three boxes from a mixed pool (tags, roles, a `display` in `style` or in a rule)
inside random containers. Each page is opened at 1280 x 720 and at 390 x 844; for each element with
an id and each width this records Chromium's role and name, its parent element's id, and, for an
element Chromium reads as a list, menu or list box, the roles of the items it holds (looking through
ignored and `generic` nodes, skipping text and list markers). A page Chromium gives no answer for
within `WAIT` seconds is recorded as `null`.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from make_sheet_ax_chromium import page  # noqa: E402
from make_tag_roles_chromium import WAIT, _answers, _dom  # noqa: E402

OUT = Path(__file__).with_name("list_item_box_chromium.json")
SEED = 20270128
GENERATED = 300
WIDTHS = ((1280, 720), (390, 844))   # `a11y_check.SHEET_WIDTHS`
SETS = ("list", "menu", "listbox", "tree", "tablist", "menubar", "radiogroup", "grid")
SKIP = ("StaticText", "ListMarker", "InlineTextBox", "LineBreak")

VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
                  "track", "wbr", "param", "keygen"})
TAGS = """a abbr acronym address applet area article aside audio b basefont bdi bdo big blink blockquote
br button canvas center cite code data datalist dd del details dfn dialog dir div dl dt em embed fieldset
figcaption figure font footer form h1 h2 h3 h4 h5 h6 header hgroup hr i iframe img input ins kbd keygen
label legend li listing main map mark marquee menu meter multicol nav nobr noembed noframes object ol
optgroup option output p param picture pre progress q rb rp rt rtc ruby s samp search section select
slot small source span strike strong sub summary sup table template textarea time tt u ul var video wbr
xmp foo my-el""".split()
PLACES = ('{x}', '<ul id="h">{x}</ul>', '<article id="h">{x}</article>', '<nav id="h">{x}</nav>',
          '<div role="list" id="h">{x}</div>')
ROLE_TAGS = ("div", "span", "a", "section", "pre", "p", "b")
ATTRS = ('', ' role="generic"', ' role="none"', ' role="none" tabindex="0"',
         ' role="presentation" aria-live="polite"', ' role="bogus"', ' role="listitem"', ' role="region"',
         ' role="form"', ' role="none" aria-label="x"', ' role="directory"', ' role="list"',
         ' role="listitem none"', ' role="bogus listitem"', ' hidden', ' aria-hidden="true"',
         ' contenteditable="true"', ' role="option"', ' role="treeitem"')
DISPLAYS = ("list-item", "inline list-item", "list-item block", "flow-root list-item",
            "list-item inline flow-root", "block list-item", "block", "inline", "flex", "inline-block",
            "contents", "table", "grid", "initial", "unset", "revert", "revert-layer")
DISPLAY_TAGS = ("div", "span", "pre", "b", "a", "p", "section", "my-el")


def _el(tag: str, attrs: str, style: str = "display:list-item", eid: str = "t", inner: str = "x") -> str:
    s = f' style="{style}"' if style else ""
    return f"<{tag}{attrs}{s} id=\"{eid}\">" if tag in VOID else f"<{tag}{attrs}{s} id=\"{eid}\">{inner}</{tag}>"


# lists, menus and list boxes holding such boxes (and a few boxes near them)
SET_PAGES = (
    '<div role="list" id="h"><div style="display:list-item" id="t">a</div><div style="display:list-item" id="t2">b</div></div>',
    '<div role="list" id="h"><div id="w"><span style="display:list-item" id="t">a</span></div></div>',
    '<div role="list" id="h"><p id="w"><span style="display:list-item" id="t">a</span></p></div>',
    '<div role="list" id="h"><div style="display:list-item" role="none" id="t">a</div></div>',
    '<div role="list" id="h"><div style="display:list-item" role="generic" id="t">a</div></div>',
    '<div role="list" id="h"><div style="display:list-item" role="none" tabindex="0" id="t">a</div></div>',
    '<div role="list" id="h"><div style="display:list-item" hidden id="t">a</div></div>',
    '<div role="list" id="h"><div style="display:list-item;visibility:hidden" id="t">a</div></div>',
    '<div role="list" id="h"><div style="display:block" id="t">a</div></div>',
    '<div role="list" id="h"><a style="display:list-item" id="t">a</a></div>',
    '<div role="list" id="h"><section style="display:list-item" id="t">a</section></div>',
    '<div role="list" id="h"><div style="display:list-item" id="t"><span role="listitem" id="t2">a</span></div></div>',
    '<div role="list" id="h"><my-el style="display:list-item" id="t">a</my-el></div>',
    '<div role="menu" id="h"><div style="display:list-item" id="t">a</div></div>',
    '<div role="menu" id="h"><div style="display:list-item" id="t">a</div><div role="menuitem" id="t2">b</div></div>',
    '<div role="listbox" id="h"><div style="display:list-item" id="t">a</div></div>',
    '<div role="tree" id="h"><div style="display:list-item" id="t">a</div></div>',
    '<div role="tablist" id="h"><span style="display:list-item" id="t">a</span></div>',
    '<ul role="list" id="h"><div style="display:list-item" id="t">a</div></ul>',
    '<ol id="h"><span style="display:list-item" id="t">a</span><li id="t2">b</li></ol>',
    '<div role="list" aria-owns="t" id="h"></div><div style="display:list-item" id="t">a</div>',
    '<ul id="h"><div style="display:list-item" id="w"><span role="listitem" id="t">x</span></div></ul>',
    '<div style="display:list-item" id="h"><span role="listitem" id="t">x</span></div>',
    '<svg id="h"><g style="display:list-item" id="t"><circle r="1"/></g></svg>',
    '<datalist style="display:block" id="t"><option>a</option></datalist>',
    '<datalist style="display:list-item" id="t"><option id="t2">a</option></datalist>',
)


def hand() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    # every tag HTML knows (and two it doesn't), in five places
    for tag in TAGS:
        for p in PLACES:
            out.append(("", p.replace("{x}", _el(tag, ""))))
    # role attributes on seven tags
    for tag in ROLE_TAGS:
        for a in ATTRS:
            for p in (PLACES[0], PLACES[1], PLACES[4]):
                out.append(("", p.replace("{x}", _el(tag, a))))
    # every kind of `display`, in `style`, and `inherit` from an item or from a plain box
    for d in DISPLAYS:
        for tag in DISPLAY_TAGS:
            for p in PLACES[:2]:
                out.append(("", p.replace("{x}", _el(tag, "", f"display:{d}"))))
    for tag in DISPLAY_TAGS:
        for up in ('<ul id="h"><li id="h2">{x}</li></ul>', '<div id="h"><li id="h2">{x}</li></div>',
                   '<ul id="h"><div style="display:list-item" id="h2">{x}</div></ul>',
                   '<ul id="h"><div id="h2">{x}</div></ul>', '<ul id="h"><li style="display:block" id="h2">{x}</li></ul>'):
            out.append(("", up.replace("{x}", _el(tag, "", "display:inherit"))))
    # stylesheet rules, `@media` at each width, the cascade against `style`
    sheet = (
        ('.x{display:list-item}', '<div class="x" id="t">a</div><span class="x" id="t2">b</span><p class="x" id="t3">c</p>'),
        ('@media (max-width: 760px){.x{display:list-item}}', '<div class="x" id="t">a</div><span class="x" id="t2">b</span>'),
        ('@media (min-width: 761px){.x{display:list-item}}', '<div class="x" id="t">a</div><span class="x" id="t2">b</span>'),
        ('@media print{.x{display:list-item}}', '<div class="x" id="t">a</div>'),
        ('.x{display:list-item} .x{display:block}', '<div class="x" id="t">a</div>'),
        ('.x{display:block} .x{display:list-item}', '<div class="x" id="t">a</div>'),
        ('.x{display:list-item}', '<div class="x" style="display:block" id="t">a</div>'),
        ('.x{display:list-item !important}', '<div class="x" style="display:block" id="t">a</div>'),
        ('.x{display:list-item}', '<div class="x" style="display:revert-layer" id="t">a</div>'),
        ('.x{display:list-item}', '<div class="x" style="display:revert" id="t">a</div>'),
        ('.x{display:block}', '<div class="x" style="display:list-item" id="t">a</div>'),
        ('div{display:list-item} .y{display:inline}', '<div id="t">a</div><div class="y" id="t2">b</div>'),
        ('.x > span{display:list-item}', '<div class="x" id="h"><span id="t">a</span><b><span id="t2">b</span></b></div>'),
        ('.x span{display:list-item}', '<div class="x" id="h"><b id="h2"><span id="t">a</span></b></div>'),
        ('li{display:block}', '<ul id="h"><li id="t">a</li></ul>'),
        ('li{display:inline}', '<ul id="h"><li id="t">a</li></ul>'),
        ('.x{display:list-item}', '<div hidden class="x" id="t">a</div>'),
        ('[hidden]{display:none !important} .x{display:list-item}', '<div hidden class="x" id="t">a</div>'),
        ('.x{display:list-item;visibility:hidden}', '<div class="x" id="t">a</div>'),
        ('.x{display:list-item}', '<span role="generic" class="x" id="t">a</span><span role="none" class="x" id="t2">b</span>'),
        ('.x{display:list-item}', '<span role="none" tabindex="-1" class="x" id="t">a</span>'),
        ('.x{display:list-item}', '<a class="x" id="t">a</a><a href="#" class="x" id="t2">b</a>'),
        ('.x{display:list-item}', '<section class="x" id="t">a</section><section aria-label="S" class="x" id="t2">b</section>'),
        ('.x{display:list-item}', '<details id="h"><summary class="x" id="t">s</summary>x</details><summary class="x" id="t2">s</summary>'),
        ('.x{display:list-item}', '<article id="h"><aside class="x" id="t">a</aside></article><aside class="x" id="t2">b</aside>'),
    )
    out.extend(sheet)
    # lists, menus and list boxes holding such boxes
    out.extend(("", s) for s in SET_PAGES)
    out.append((".x{display:list-item}", '<div role="list" id="h"><div class="x" id="t">a</div><span class="x" id="t2">b</span></div>'))
    out.append(("@media (max-width: 760px){.x{display:list-item}}", '<div role="list" id="h"><div class="x" id="t">a</div></div>'))
    return out


HAND = hand()

# what the generated pages are made of: tags the checker names in full, a `display`, a role
G_TAGS = ("div", "div", "span", "span", "pre", "b", "i", "a", "a href", "p", "section", "section named",
          "my-el", "li", "button", "h2", "nav", "label")
G_DISPLAY = ("list-item", "list-item", "list-item", "inline list-item", "flow-root list-item", "block",
             "inline", "flex", "inherit", "revert", "none", "contents")
G_ROLES = ("",) * 8 + (' role="none"', ' role="generic"', ' role="listitem"', ' role="bogus"',
                       ' role="none" tabindex="0"', ' role="region"', ' role="button"', ' role="option"',
                       ' aria-label="L"', ' tabindex="0"', ' hidden')
G_HOLDERS = ("ul", "ol", "div", "div", "list", "menu", "listbox", "nav", "section named", "li", "span")
G_MEDIA = ("",) * 5 + ("@media (max-width: 760px)", "@media (min-width: 761px)", "@media print")


def _open(kind: str, attrs: str, eid: str) -> tuple[str, str]:
    tag = kind.split()[0]
    extra = {"a href": ' href="#"', "section named": ' aria-label="S"'}.get(kind, "")
    if kind in ("list", "menu", "listbox"):
        tag, extra = "div", f' role="{kind}"'
    return f"<{tag}{extra}{attrs} id=\"{eid}\">", f"</{tag}>"


def _part(rng: random.Random, nid, classes: list[str], depth: int) -> str:
    attrs = rng.choice(G_ROLES)
    picked = [c for c in classes if rng.random() < 0.35]
    if picked:
        attrs += f' class="{" ".join(picked)}"'
    if rng.random() < 0.45:
        attrs += f' style="display:{rng.choice(G_DISPLAY)}"'
    if depth and rng.random() < 0.55:
        start, end = _open(rng.choice(G_HOLDERS), attrs, nid("h"))
        return start + "".join(_part(rng, nid, classes, depth - 1) for _k in range(rng.randint(1, 3))) + end
    start, end = _open(rng.choice(G_TAGS), attrs, nid("t"))
    return f"{start}x{end}"


def _rule(rng: random.Random, classes: list[str]) -> str:
    sel = rng.choice([f".{c}" for c in classes] + ["div", "span", "li", "ul > div", "[hidden]", "pre", "a"])
    decl = f"display:{rng.choice(G_DISPLAY)}" + (" !important" if rng.random() < 0.15 else "")
    media = rng.choice(G_MEDIA)
    return f"{media}{{{sel}{{{decl}}}}}" if media else f"{sel}{{{decl}}}"


def generated(seed: int = SEED, count: int = GENERATED) -> list[tuple[str, str]]:
    rng = random.Random(seed)
    out = []
    for _ in range(count):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        classes = ["a", "b", "c"][:rng.randint(1, 3)]
        body = "".join(_part(rng, nid, classes, 3) for _p in range(rng.randint(1, 2)))
        css = " ".join(_rule(rng, classes) for _r in range(rng.randint(0, 3)))
        out.append((css, body))
    return out


def cases(seed: int = SEED, count: int = GENERATED, hand: bool = True) -> list[tuple[str, str]]:
    return (HAND if hand else []) + generated(seed, count)


def _items(node: dict, byid: dict) -> list[str]:
    """The roles of the items Chromium puts in `node`, looking through ignored and `generic` nodes."""
    out = []
    for k in node.get("childIds") or []:
        c = byid.get(k)
        if c is None:
            continue
        role = (c.get("role") or {}).get("value")
        if c.get("ignored") or role in ("generic", "none"):
            out.extend(_items(c, byid))
        elif role not in SKIP:
            out.append(role)
    return out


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
                    byid = {n["nodeId"]: n for n in tree["nodes"]}
                    items = {}
                    for n in tree["nodes"]:
                        eid = ids.get(n.get("backendDOMNodeId"))
                        if eid and not n.get("ignored") and (n.get("role") or {}).get("value") in SETS:
                            items[eid] = _items(n, byid)
                    one[str(w)] = {"roles": roles, "names": names, "parents": parents, "items": items}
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
    data = {"generator": "tests/make_list_item_box_chromium.py", "chromium": got["chromium"], "seed": args.seed,
            "hand": 0 if fresh else len(HAND), "generated": args.count, "widths": [w for w, _h in WIDTHS],
            "cases": out}
    args.out.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {args.out} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['1280']['roles']) for c in done)} elements per width, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
