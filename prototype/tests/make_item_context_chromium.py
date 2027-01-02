"""Write `tests/item_context_chromium.json`: which list items, options and tree items Chromium
keeps as items, and which it reads as plain text, depending on what the page writes around them.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_item_context_chromium.py

Not a test (pytest skips this file); `tests/test_aria_item_context.py` replays the answers with
no browser needed. Each case is a small page: one or two containers (`role="list"`, `listbox`,
`tree`, `group`, `<ul>`, `<ol>`, `<menu>`), with items (`role="listitem"`, `option`,
`treeitem`) inside them, one to three wrappers deep. The wrappers are the things that decide
whether Chromium still counts the item (`ax_object.cc`: `IsOrphanedListItem`,
`IsOrphanedOption`, `IsOrphanedTreeItem`): plain `<div>`/`<span>`, custom elements, sectioning
and phrasing tags (`<section>`, `<article>`, `<p>`, `<b>`, `<label>`, a link), `<fieldset>`, `<li>`,
other items, and `<div>`s with `role="none"`, `"presentation"`, `"group"`, `"region"`, a
made-up role, `aria-label` or `tabindex`. Inside phrasing tags only phrasing tags are used, so
the browser builds the same tree the page writes, and an `<li>` never sits in another `<li>`
with only plain `<div>`s between them (the parser would close the first one). About a third of the pages also carry an
`aria-owns` that moves an item or a wrapper into another container.

For each element with an id this records Chromium's role (`Accessibility.getFullAXTree`; nodes
it leaves out are skipped) and the id of its parent element in Chromium's DOM
(`DOM.getDocument`), so the tests can check this checker's HTML parser builds the same page.
A page Chromium gives no answer for within `WAIT` seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("item_context_chromium.json")
SEED = 20261230
GENERATED = 400
WAIT = 5

ITEMS = ("listitem", "option", "treeitem")
CONTAINERS = ('<div role="list"{}>', '<div role="listbox"{}>', '<div role="tree"{}>', '<div role="group"{}>',
              "<ul{}>", "<ol{}>", "<menu{}>")
BLOCK = ("<div{}>", "<div{}>", "<section{}>", "<article{}>", "<fieldset{}>", "<li{}>", "<my-el{}>",
         '<div role="none"{}>', '<div role="presentation"{}>', '<div role="group"{}>',
         '<div role="region" aria-label="r"{}>', '<div role="foo"{}>', '<div aria-label="w"{}>',
         '<div tabindex="-1"{}>', '<div role="treeitem"{}>', '<div role="none" tabindex="0"{}>')
INLINE = ("<span{}>", "<span{}>", "<b{}>", "<em{}>", "<label{}>", '<a href="#"{}>', "<my-el{}>",
          '<span role="none"{}>', '<span role="group"{}>')
PARA = "<p{}>"   # holds phrasing only

HAND = [
    '<div role="list" id="a"><section id="s"><div role="listitem" id="x">x</div></section></div>',
    '<div role="list" id="a"><p id="s"><span role="listitem" id="x">x</span></p></div>',
    '<div role="list" id="a"><b id="s"><span role="listitem" id="x">x</span></b></div>',
    '<div role="list" id="a"><label id="s"><span role="listitem" id="x">x</span></label></div>',
    '<ul id="a"><section id="s"><div role="listitem" id="x">x</div></section></ul>',
    '<div role="listbox" id="a"><section id="s"><div role="option" id="x">x</div></section></div>',
    '<div role="list" id="a"><div role="none" id="s"><div role="listitem" id="x">x</div></div></div>',
    '<div role="list" id="a"><my-el id="s"><div role="listitem" id="x">x</div></my-el></div>',
    '<div role="list" id="a"><div role="foo" id="s"><div role="listitem" id="x">x</div></div></div>',
    '<div role="list" id="a"><fieldset id="s"><div role="listitem" id="x">x</div></fieldset></div>',
    '<div role="tree" id="a"><div role="treeitem" id="t">t<div role="treeitem" id="x">x</div></div></div>',
    '<div role="tablist" id="a"><section id="s"><div role="tab" id="x">x</div></section></div>',
    # the item itself owned by its list: kept; a wrapper around it owned: not kept
    '<div role="list" id="a" aria-owns="x"></div><div id="w"><div role="listitem" id="x">x</div></div>',
    '<div role="list" id="a" aria-owns="w"></div><div id="w"><div role="listitem" id="x">x</div></div>',
    # owned by a wrapper inside the list: not kept (the owner isn't the list)
    '<div role="list" id="a"><div id="w" aria-owns="x"></div></div><div role="listitem" id="x">x</div>',
    # moved out of its list: still kept (Chromium looks at the page as written)
    '<div role="list" id="a"><div role="listitem" id="x">x</div></div><div id="o" aria-owns="x"></div>',
    # a dropped item falls back to the role its own tag gives it
    '<div role="list" id="a"><section id="s"><button role="listitem" id="x">x</button></section></div>',
    '<a href="#" role="option" id="x">x</a>',
    '<h2 role="treeitem" id="x">x</h2>',
    # a wrapper's or container's role is the first real role word in its role attribute
    '<div role="list" id="a"><div role="none presentation" id="s"><div role="listitem" id="x">x</div></div></div>',
    '<div role="foo list" id="a"><div role="listitem" id="x">x</div></div>',
    '<div role="list" id="a"><div role="foo none" id="s"><div role="listitem" id="x">x</div></div></div>',
    # an option with no listbox, in a list: dropped, so the list doesn't hold an option
    '<div role="list" id="a"><div role="listitem" id="y">y</div><div role="option" id="x">x</div></div>',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]
        items: list[str] = []
        wraps: list[str] = []

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        def item(inline: bool) -> str:
            i = nid("i")
            items.append(i)
            tag = "span" if inline else "div"
            return f'<{tag} role="{rng.choice(ITEMS)}" id="{i}">{i}</{tag}>'

        def tagname(open_tag: str) -> str:
            return open_tag[1:].split(" ", 1)[0].split("{", 1)[0].rstrip(">")

        def nest(depth: int, inline: bool, in_a: bool, in_label: bool, in_li: bool = False) -> str:
            if depth == 0 or rng.random() < 0.3:
                return item(inline)
            if inline:
                choices = [t for t in INLINE if not (in_a and t.startswith("<a ")) and not (in_label and t.startswith("<label"))]
            else:
                choices = [t for t in BLOCK if not (in_li and t.startswith("<li"))] + list(INLINE[:3]) + [PARA]
            t = rng.choice(choices)
            w = nid("w")
            wraps.append(w)
            name = tagname(t)
            phrasing = inline or t in INLINE or t == PARA
            # the parser's list item scope: an open <li> is closed by a new one unless a tag other
            # than <div>, <p> or <address> sits between them (sectioning, <fieldset>, ...)
            li = name == "li" or (in_li and name in ("div", "span", "b", "em", "a", "label", "my-el", "p"))
            inner = "".join(nest(depth - 1, phrasing, in_a or name == "a", in_label or name == "label", li)
                            for _k in range(rng.randint(1, 2)))
            return t.format(f' id="{w}"') + inner + f"</{name}>"

        body = []
        conts = []
        for _c in range(rng.randint(1, 2)):
            t = rng.choice(CONTAINERS)
            c = nid("c")
            conts.append(c)
            name = tagname(t)
            inner = "".join(nest(3, False, False, False) for _k in range(rng.randint(1, 3)))
            body.append(t.format(f' id="{c}"') + inner + f"</{name}>")
        if rng.random() < 0.35 and (items or wraps):
            target = rng.choice(items + wraps)
            o = nid("o")
            kind = rng.choice(("list", "listbox", "tree", "group"))
            body.insert(rng.randint(0, len(body)), f'<div role="{kind}" id="{o}" aria-owns="{target}"></div>')
        else:
            body.append(item(False))   # one loose item, outside every container
        out.append("".join(body))
    return out


def cases() -> list[str]:
    return HAND + generated()


def _dom(doc: dict) -> tuple[dict, dict]:
    """({backendNodeId: id attribute}, {id attribute: the parent element's id or None})."""
    ids, parents = {}, {}
    stack = [(doc["root"], None)]
    while stack:
        d, up = stack.pop()
        a = d.get("attributes") or []
        attrs = dict(zip(a[::2], a[1::2]))
        me = attrs.get("id")
        if me is not None:
            ids[d["backendNodeId"]] = me
            parents[me] = up
        for k in d.get("children") or []:   # an element without an id (body) is a parent of None
            stack.append((k, me if d.get("nodeType") == 1 else up))
    return ids, parents


def _roles(nodes: list[dict], ids: dict) -> dict:
    out = {}
    for n in nodes:
        eid = ids.get(n.get("backendDOMNodeId"))
        if n.get("ignored") or eid is None:
            continue
        out[eid] = (n.get("role") or {}).get("value")
    return out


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
                    f'<!DOCTYPE html><html lang="en"><head><title>t</title></head><body>{html}</body></html>'), WAIT)
                tree = await asyncio.wait_for(cdp.send("Accessibility.getFullAXTree"), WAIT)
                doc = await asyncio.wait_for(cdp.send("DOM.getDocument", {"depth": -1}), WAIT)
                ids, parents = _dom(doc)
                results.append({"roles": _roles(tree["nodes"], ids), "parents": parents})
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
    data = {"generator": "tests/make_item_context_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
