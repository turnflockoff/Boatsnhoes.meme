"""Write `tests/list_item_roles_chromium.json`: when Chromium keeps an `<li>` a list item, and when
it drops it from its tree, inside a `<ul>`, `<ol>` or `<menu>` that has a role attribute.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_list_item_roles_chromium.py

Not a test (pytest skips this file); `tests/test_aria_list_item_roles.py` replays the answers with
no browser needed. axe-core gives every `<li>` the role `listitem` unless its list is
`role="none"`/`"presentation"`, so `<ul role="menu"><li><a role="menuitem">` fails its
required-children rule ("the menu holds list items"). A first probe in Chromium 159 found that
Chromium marks such an `<li>` ignored instead, so the menu's items are the menu items: it keeps an
`<li>` a list item only when its parent `<ul>`, `<ol>` or `<menu>` has no role attribute, an empty
one, or one that is, character for character, `list` or `directory` (`LIST`, `" list "` and
`list foo` all drop it, though Chromium reads each as a list). The `<li>`'s own focus or ARIA
attributes don't bring it back; a role word of its own Chromium takes (`listitem`, `tab`,
`group`, `generic`, ...) does.

Each case is a small page holding a label (`<span id="lbl">`) and one to three lists (`id="c.."`),
each a `<ul>`, `<ol>` or `<menu>` with a role attribute (or none), sometimes focus or a name of
its own, holding one to three `<li>` (`id="l.."`) with zero or one attribute and sometimes a role,
each holding text or an item (`id="i.."`) of the kind the list's role needs. A few hand-written
pages put a `<div>` between the list and its `<li>`, an `<li>` in another `<li>`'s list, an `<li>`
outside any list, or an `<li>` taken in by an `aria-owns`. For each element with an id this
records Chromium's role (`Accessibility.getFullAXTree`; an element marked ignored or left out is
`"none"`) and its parent element's id in Chromium's DOM (`DOM.getDocument`), so the tests can
check this checker's HTML parser builds the same page. A page Chromium gives no answer for within
`WAIT` seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("list_item_roles_chromium.json")
SEED = 20270101
GENERATED = 300
WAIT = 5

TAGS = ("ul", "ol", "menu")
# what each list role holds, for the item put inside an <li> (None: text only)
ITEM = {"menu": "menuitem", "menubar": "menuitem", "tablist": "tab", "tree": "treeitem",
        "listbox": "option", "radiogroup": "radio", "toolbar": "button", "list": "listitem",
        "directory": "listitem"}
LIST_ROLES = (
    None, None, "", " ", "list", "list", "LIST", "List", " list", "list ", "list list", "list foo",
    "foo list", "list menu", "directory", "DIRECTORY", "directory list", "menu", "menu", "menu list",
    "menubar", "tablist", "tablist", "tree", "listbox", "radiogroup", "toolbar", "group", "none",
    "presentation", "none list", "navigation", "region", "foo", "generic", "grid", "listitem")
LIST_EXTRA = ("",) * 6 + (' tabindex="0"', ' aria-label="n"', ' aria-describedby="lbl"')
LI_ATTRS = ("",) * 5 + (' tabindex="0"', ' tabindex="-1"', ' aria-label="n"', ' title="t"',
                         ' aria-describedby="lbl"', ' aria-hidden="false"', ' aria-current="false"')
LI_ROLES = (None,) * 8 + ("listitem", "LISTITEM", "listitem foo", "foo listitem", "none", "presentation",
                          "none listitem", "foo", "region", "generic", "group", "tab", "menuitem", "treeitem",
                          "option", "none tab")

HAND = [
    # the patterns that started it: menus, tab lists, trees and list boxes built from a list
    '<ul role="menu" id="c1"><li id="l1"><a href="#a" role="menuitem" id="i1">A</a></li><li id="l2"><a href="#b" role="menuitem" id="i2">B</a></li></ul>',
    '<ul role="tablist" id="c1"><li id="l1"><button role="tab" id="i1">A</button></li><li id="l2"><button role="tab" id="i2">B</button></li></ul>',
    '<ol role="tree" id="c1"><li id="l1"><span role="treeitem" id="i1">A</span></li></ol>',
    '<ul role="listbox" id="c1"><li id="l1"><div role="option" id="i1">A</div></li></ul>',
    '<ul role="menubar" id="c1"><li id="l1"><a href="#a" role="menuitem" id="i1">A</a></li></ul>',
    # the classic fix, role="none" on each <li>: the items count either way
    '<ul role="tablist" id="c1"><li role="none" id="l1"><button role="tab" id="i1">A</button></li></ul>',
    '<ol role="tree" id="c1"><li role="none" id="l1"><span role="treeitem" id="i1">A</span></li></ol>',
    # the role written exactly: list items; in any other spelling: none
    '<ul role="list" id="c1"><li id="l1">a</li><li id="l2">b</li></ul>',
    '<ul role="LIST" id="c1"><li id="l1">a</li><li id="l2">b</li></ul>',
    '<ul role="list " id="c1"><li id="l1">a</li></ul>',
    '<ol role=" list" id="c1"><li id="l1">a</li></ol>',
    '<menu role="list foo" id="c1"><li id="l1">a</li></menu>',
    '<ul role="directory" id="c1"><li id="l1">a</li></ul>',
    '<ul role="" id="c1"><li id="l1">a</li></ul>',
    '<ul role=" " id="c1"><li id="l1">a</li></ul>',
    # role="none" on the list, undone by focus or a name: the list is back, its items aren't
    '<ul role="none" tabindex="0" id="c1"><li id="l1">a</li></ul>',
    '<ul role="none" aria-label="n" id="c1"><li id="l1">a</li></ul>',
    # the <li>'s own focus or name doesn't bring it back; its own role does
    '<ul role="tablist" id="c1"><li tabindex="0" id="l1">a</li><li aria-label="n" id="l2">b</li><li role="tab" id="l3">c</li></ul>',
    '<ul role="menu" id="c1"><li role="listitem" id="l1">a</li><li role="none" tabindex="0" id="l2">b</li><li role="presentation" aria-label="n" id="l3">c</li></ul>',
    # only the <li> right inside the list is dropped
    '<ul role="tablist" id="c1"><div id="w1"><li id="l1">a</li></div></ul>',
    '<ul role="tablist" id="c1"><li id="l1"><ul id="c2"><li id="l2">a</li></ul></li></ul>',
    '<ul id="c1"><li id="l1"><ul role="menu" id="c2"><li id="l2"><span role="menuitem" id="i1">a</span></li></ul></li></ul>',
    # an <li> in a role="tablist" <div>, or in no list at all: still a list item
    '<div role="tablist" id="c1"><li id="l1">a</li></div>',
    '<li id="l1">a</li>',
    # an <li> taken into a tab list by aria-owns: still a list item
    '<ul role="tablist" aria-owns="l1" id="c1"></ul><li id="l1">owned</li>',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        body = ['<span id="lbl">label</span>']
        for _c in range(rng.randint(1, 3)):
            tag = rng.choice(TAGS)
            role = rng.choice(LIST_ROLES)
            attrs = "" if role is None else f' role="{role}"'
            attrs += rng.choice(LIST_EXTRA)
            words = (role or "").split()
            kind = next((ITEM[w] for w in words if w in ITEM), None)
            items = []
            for _i in range(rng.randint(1, 3)):
                li = rng.choice(LI_ATTRS)
                lr = rng.choice(LI_ROLES)
                if lr is not None:
                    li += f' role="{lr}"'
                inner = "x"
                if kind is not None and rng.random() < 0.6:
                    inner = f'<span role="{kind}" id="{nid("i")}">x</span>'
                items.append(f'<li id="{nid("l")}"{li}>{inner}</li>')
            body.append(f'<{tag} id="{nid("c")}"{attrs}>{"".join(items)}</{tag}>')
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
        me = dict(zip(a[::2], a[1::2])).get("id")
        if me is not None:
            ids[d["backendNodeId"]] = me
            parents[me] = up
        for k in d.get("children") or []:
            stack.append((k, me if d.get("nodeType") == 1 else up))
    return ids, parents


def _roles(nodes: list[dict], ids: dict) -> dict:
    """{id: role} for every element with an id in Chromium's tree ("none" when ignored)."""
    out = {}
    for n in nodes:
        eid = ids.get(n.get("backendDOMNodeId"))
        if eid is not None:
            out[eid] = "none" if n.get("ignored") else (n.get("role") or {}).get("value")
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
                roles = _roles(tree["nodes"], ids)
                for eid in parents:   # left out of the tree entirely: Chromium read it as none
                    roles.setdefault(eid, "none")
                results.append({"roles": roles, "parents": parents})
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
    data = {"generator": "tests/make_list_item_roles_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
