"""Write `tests/owned_roles_chromium.json`: where Chromium puts list items, tabs, menu items,
options and tree items once `aria-owns` has moved things.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_owned_roles_chromium.py

Not a test (pytest skips this file); `tests/test_aria_owned_roles.py` replays the answers with
no browser needed. Each case is a small page of two or three containers (`list`, `tablist`,
`menu`, `listbox`, `tree`), each holding items of its own kind or another, plain `<div>`
wrappers, `role="group"`s and buttons, plus items and wrappers loose on the page. Containers,
wrappers and groups carry `aria-owns` listing other elements' ids; some elements are `hidden`.
On most generated pages no id is owned by two elements; on the rest anything goes. Every
element has an `id` and nothing else that names it, so names don't change what Chromium keeps.

For each element in Chromium's accessibility tree (`Accessibility.getFullAXTree`, nodes it
leaves out skipped) this records its role and the id of the nearest element above it with a
role other than `generic`/`none` (its "context"): what `aria_check.parent_problem` and
`children_problem` (`aria-v8`) must agree with. Ids come from `DOM.getDocument`. A page
Chromium gives no answer for within `WAIT` seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("owned_roles_chromium.json")
SEED = 20261229
GENERATED = 400
WAIT = 5
TIDY = 0.7

KINDS = {"list": "listitem", "tablist": "tab", "menu": "menuitem", "listbox": "option", "tree": "treeitem"}

HAND = [
    # a list gives its only item to another list: the first is now empty
    '<div role="list" id="a"><div role="listitem" id="x">x</div></div><div role="list" id="b" aria-owns="x"></div>',
    # a hidden list owns an item: nothing moves, and the item has no list
    '<div role="list" id="a" hidden aria-owns="x"></div><div role="listitem" id="x">x</div>',
    # a list takes a button out of another list
    '<div role="list" id="a"><div role="listitem" id="y">y</div><button id="btn">b</button></div><div id="w" aria-owns="btn"></div>',
    # a tab moved out of its tablist into a plain div
    '<div role="tablist" id="a"><div role="tab" id="t1">t</div></div><div id="w" aria-owns="t1"></div>',
    # a list owns a wrapper: the wrapper's items come with it
    '<div role="list" id="a" aria-owns="w"></div><div id="w"><div role="listitem" id="x">x</div></div>',
    # a group in a menu takes a menu item from outside
    '<div role="menu" id="m"><div role="group" id="g" aria-owns="i2"><div role="menuitem" id="i1">a</div></div></div><div role="menuitem" id="i2">b</div>',
    # a listbox owns its own option: it moves to the end, still inside
    '<div role="listbox" id="lb" aria-owns="o1"><div role="option" id="o1">a</div><div role="option" id="o2">b</div></div>',
    # a list naming itself: ignored
    '<div role="list" id="a" aria-owns="a"><div role="listitem" id="x">x</div></div>',
    # a tree item owned by a tree from inside a wrapper in another tree
    '<div role="tree" id="t1"><div id="w"><div role="treeitem" id="i1">a</div></div></div><div role="tree" id="t2" aria-owns="i1"></div>',
    # an item owned by a hidden wrapper inside a list: nothing moves
    '<div role="list" id="a"><div id="w" hidden aria-owns="x"></div></div><div role="listitem" id="x">x</div>',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        tidy = rng.random() < TIDY
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        parts: list[list] = []   # [id, open tag text before aria-owns, inner html, kind] filled in later

        def hidden() -> str:
            return " hidden" if rng.random() < 0.08 else ""

        def item(kind: str) -> str:
            i = nid("i")
            ids.append(i)
            return f'<div role="{kind}" id="{i}"{hidden()}>{i}</div>'

        def child(kind: str, depth: int) -> str:
            r = rng.random()
            if r < 0.45:
                return item(kind)
            if r < 0.6:
                return item(rng.choice(list(KINDS.values())))
            if r < 0.7:
                b = nid("b")
                ids.append(b)
                return f'<button id="{b}">{b}</button>'
            w = nid("w" if r < 0.85 else "g")
            ids.append(w)
            owners.append(w)
            role = ' role="group"' if w.startswith("g") else ""
            inner = "".join(child(kind, depth + 1) for _ in range(rng.randint(0, 2))) if depth < 2 else item(kind)
            return f'<div{role} id="{w}"{hidden()} @{w}@>{inner}</div>'

        ids: list[str] = []
        owners: list[str] = []
        body = []
        for _c in range(rng.randint(2, 3)):
            role = rng.choice(list(KINDS))
            c = nid("c")
            ids.append(c)
            owners.append(c)
            inner = "".join(child(KINDS[role], 0) for _ in range(rng.randint(0, 3)))
            body.append(f'<div role="{role}" id="{c}"{hidden()} @{c}@>{inner}</div>')
        for _l in range(rng.randint(0, 3)):
            body.append(child(rng.choice(list(KINDS.values())), 1))
        rng.shuffle(body)
        html = "".join(body)
        free = set(ids)
        for o in owners:
            pool = [i for i in ids if i in free and i != o] if tidy else ids
            if pool and rng.random() < 0.5:
                pick = rng.sample(pool, min(len(pool), rng.randint(1, 2)))
                if tidy:
                    free.difference_update(pick)
                html = html.replace(f" @{o}@", f' aria-owns="{" ".join(pick)}"')
            else:
                html = html.replace(f" @{o}@", "")
        out.append(html)
    return out


def cases() -> list[str]:
    return HAND + generated()


def _ids(doc: dict) -> dict:
    """{backendNodeId: id attribute} for every element in `DOM.getDocument`'s answer."""
    out, stack = {}, [doc["root"]]
    while stack:
        d = stack.pop()
        a = d.get("attributes") or []
        attrs = dict(zip(a[::2], a[1::2]))
        if "id" in attrs:
            out[d["backendNodeId"]] = attrs["id"]
        stack.extend(d.get("children") or [])
    return out


def _contexts(nodes: list[dict], ids: dict) -> dict:
    """{element id: [Chromium's role, id of the nearest element above with a real role]}."""
    by = {n["nodeId"]: n for n in nodes}
    role = lambda n: (n.get("role") or {}).get("value")
    out = {}
    for n in nodes:
        eid = ids.get(n.get("backendDOMNodeId"))
        if n.get("ignored") or eid is None:
            continue
        up, p = None, by.get(n.get("parentId"))
        while p is not None:
            if not p.get("ignored") and role(p) not in ("generic", "none") and ids.get(p.get("backendDOMNodeId")):
                up = ids[p["backendDOMNodeId"]]
                break
            p = by.get(p.get("parentId"))
        out[eid] = [role(n), up]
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
                results.append(_contexts(tree["nodes"], _ids(doc)))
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
    out = [{"id": f"p{i}", "html": h, "elements": got["results"][i]} for i, h in enumerate(got["cases"])]
    data = {"generator": "tests/make_owned_roles_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["elements"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['elements']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
