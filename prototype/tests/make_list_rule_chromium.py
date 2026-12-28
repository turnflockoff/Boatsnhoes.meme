"""Write `tests/list_rule_chromium.json`: what Chromium's tree says about the elements
`a11y_check`'s own list rule (`name-role-v1`, `list-v2` since 0.5.315) looks at: a `<ul>`,
`<ol>` or `<menu>` and what it holds, an `<li>` with or without a role of its own, and the element
around an `<li>`.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_list_rule_chromium.py

Not a test (pytest skips this file); `tests/test_a11y_list_rule.py` replays the answers with no
browser needed. Until 0.5.314 the rule lowercased the role attribute and compared it with `list`,
the way axe-core reads a whole attribute as one word, so `<div role=" list"><li>`,
`<div role="directory"><li>` and `<ul><li role="foo">` failed, though Chromium reads each `<li>`
as a list item in a list, and a `<ul role="directory">` holding a `<div>` passed, though Chromium
reads it as a list.

Each case is a small page of one to three containers (`id="c.."`): a `<ul>`, `<ol>`, `<menu>`,
`<div>`, `<span>`, `<section>`, `<nav>` or `<article>` with a role attribute (or none) and
sometimes focus or a name, holding one to three children: an `<li>` (`id="l.."`) with or without a
role and one attribute, another element (`id="o.."`), or a `<div>` (`id="w.."`) wrapped around an
`<li>`. For each element with an id this records Chromium's role (`Accessibility.getFullAXTree`;
an element marked ignored or left out is `"none"`) and its parent element's id in Chromium's DOM
(`DOM.getDocument`), so the tests can check this checker's HTML parser builds the same page. A
page Chromium gives no answer for within `WAIT` seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("list_rule_chromium.json")
SEED = 20270102
GENERATED = 300
WAIT = 5

TAGS = ("ul", "ol", "menu", "ul", "ol", "div", "span", "section", "nav", "article")
ROLES = (None, None, None, "", " ", "list", "list", "LIST", "List", " list", "list ", "list foo",
         "foo list", "directory", "DIRECTORY", "none", "presentation", "none list", "menu",
         "tablist", "group", "foo", "listitem", "region", "generic")
EXTRA = ("",) * 6 + (' tabindex="0"', ' aria-label="n"', ' title="t"')
LI_ROLES = (None,) * 8 + ("", "listitem", "LISTITEM", "listitem foo", "foo listitem", "foo", "none",
                          "presentation", "none listitem", "group", "region", "generic", "tab",
                          "option", "menuitem", "list", "button")
LI_EXTRA = ("",) * 5 + (' tabindex="0"', ' tabindex="-1"', ' aria-label="n"', ' title="t"',
                         ' aria-describedby="lbl"')
OTHER = ("div", "span", "p", "a", "button", "script", "template", "section")

HAND = [
    # 0.5.314's false failures: an <li> Chromium reads as a list item in a list
    '<div role=" list" id="c1"><li id="l1">a</li></div>',
    '<div role="list " id="c1"><li id="l1">a</li></div>',
    '<div role="list foo" id="c1"><li id="l1">a</li></div>',
    '<div role="foo list" id="c1"><li id="l1">a</li></div>',
    '<div role="directory" id="c1"><li id="l1">a</li></div>',
    '<div role="DIRECTORY" id="c1"><li id="l1">a</li></div>',
    '<ul id="c1"><li role="foo" id="l1">a</li></ul>',
    '<ul id="c1"><li role="listitem foo" id="l1">a</li></ul>',
    '<ul id="c1"><li role="foo listitem" id="l1">a</li></ul>',
    '<ul id="c1"><li role="none" tabindex="0" id="l1">a</li></ul>',
    '<ul id="c1"><li role="presentation" aria-label="n" id="l1">a</li></ul>',
    # 0.5.314's false passes: a list Chromium reads as a list holding something else
    '<ul role="directory" id="c1"><li id="l1">a</li><div id="o1">x</div></ul>',
    '<ol role="none" tabindex="0" id="c1"><p id="o1">x</p></ol>',
    '<menu role="none" aria-label="n" id="c1"><span id="o1">x</span></menu>',
    # right before and after: the homepage carousel's slides, a stray <li>, a plain list
    '<ul id="c1"><li role="group" aria-label="1 of 2" id="l1">a</li><li role="group" aria-label="2 of 2" id="l2">b</li></ul>',
    '<div id="c1"><li id="l1">a</li></div>',
    '<li id="l1">a</li>',
    '<ul id="c1"><li id="l1">a</li><li role="listitem" id="l2">b</li><script id="o1"></script></ul>',
    '<ul id="c1"><li role="none" id="l1">a</li></ul>',
    '<ul id="c1"><li role="LISTITEM" id="l1">a</li></ul>',
    '<ul id="c1"><div id="w1"><li id="l1">a</li></div></ul>',
    '<div role="list" id="c1"><li id="l1">a</li></div>',
    '<div role="LIST" id="c1"><li id="l1">a</li></div>',
    '<span role="list" id="c1"><li id="l1">a</li></span>',
    '<ul role="tablist" id="c1"><li role="tab" id="l1">A</li><li role="tab" id="l2">B</li></ul>',
    '<ul role="LIST" id="c1"><li id="l1">a</li><div id="o1">x</div></ul>',
    '<ul role="none" id="c1"><li id="l1">a</li><div id="o1">x</div></ul>',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        def li() -> str:
            role = rng.choice(LI_ROLES)
            attrs = rng.choice(LI_EXTRA) + ("" if role is None else f' role="{role}"')
            return f'<li id="{nid("l")}"{attrs}>x</li>'

        body = ['<span id="lbl">label</span>']
        for _c in range(rng.randint(1, 3)):
            tag = rng.choice(TAGS)
            role = rng.choice(ROLES)
            attrs = ("" if role is None else f' role="{role}"') + rng.choice(EXTRA)
            kids = []
            for _k in range(rng.randint(1, 3)):
                pick = rng.random()
                if pick < 0.7:
                    kids.append(li())
                elif pick < 0.85:
                    kids.append(f'<div id="{nid("w")}">{li()}</div>')
                else:
                    o = rng.choice(OTHER)
                    inner = "" if o in ("script", "template") else "x"
                    href = ' href="#a"' if o == "a" else ""
                    kids.append(f'<{o} id="{nid("o")}"{href}>{inner}</{o}>')
            body.append(f'<{tag} id="{nid("c")}"{attrs}>{"".join(kids)}</{tag}>')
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
    data = {"generator": "tests/make_list_rule_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
