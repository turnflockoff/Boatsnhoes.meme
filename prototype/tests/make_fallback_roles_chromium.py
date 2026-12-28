"""Write `tests/fallback_roles_chromium.json`: which role Chromium gives an element whose `role`
attribute lists more than one word (a "fallback" role list, `role="listitem button"`).

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_fallback_roles_chromium.py

Not a test (pytest skips this file); `tests/test_aria_fallback_roles.py` replays the answers with
no browser needed. Chromium reads the words in order and takes the first one it knows and that
fits: it skips made-up words, abstract roles (`widget`, `structure`, ...), axe-core's `text`, a
`region` or `form` with no name, and a list item, option or tree item that isn't inside its
container (`ax_object.cc`: `FirstValidRoleInRoleString`, `IsOrphanedListItem`, ...). Each case is a
small page: one or two containers (lists, listboxes, trees, tab lists, menus, groups) holding
items, sometimes inside a `<div>` or `<section>`, a loose item or two outside every container,
and a few lone elements (`<div>`, `<span>`, `<button>`, `<h2>`, a link) that may be focusable or
named. Most role attributes list two or three words, drawn from the role the element is meant
to have and from words Chromium skips or keeps; the words are joined by spaces, tabs, line
breaks or a vertical tab, and now and then glued by a comma or a no-break space (which don't
separate words), in mixed case.

For each element with an id this records Chromium's role (`Accessibility.getFullAXTree`); an
element Chromium leaves out of the tree or marks ignored is recorded as `"none"` when its role
there is none, and the id of its parent element and its role attribute in Chromium's DOM (`DOM.getDocument`),
so the tests can check this checker's HTML parser builds the same page and reads the same role
text. A page Chromium gives no answer
for within `WAIT` seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("fallback_roles_chromium.json")
SEED = 20261228
GENERATED = 400
WAIT = 5

# words Chromium skips or keeps in front of (or behind) the role an element is meant to have
OTHER = ("foo", "lsit", "buton", "widget", "structure", "landmark", "section", "text", "generic",
         "region", "form", "none", "presentation", "doc-chapter", "doc-foo", "directory", "img",
         "button", "link", "group", "list", "listitem", "option", "treeitem")
CONTAINERS = ("list", "listbox", "tree", "tablist", "menu", "group")
ITEM_OF = {"list": ("listitem",), "listbox": ("option",), "tree": ("treeitem",), "tablist": ("tab",),
           "menu": ("menuitem",), "group": ("listitem", "option", "treeitem")}
LOOSE = ("listitem", "option", "treeitem", "tab", "menuitem")
LONE = ("button", "link", "heading", "checkbox", "switch", "img", "navigation", "region", "form",
        "none", "presentation", "generic")
LONE_TAGS = ("div", "div", "span", "button", "h2", 'a href="#"', "li")
SEPARATORS = (" ", " ", " ", "  ", "\t", "\n", "&#11;", "&#12;")
GLUE = (",", "&#160;")
NAMES = ("", "", "", ' aria-label="n"', ' title="t"', ' aria-labelledby="lbl"', ' aria-labelledby="missing"',
         ' aria-label=""', ' aria-label=" "')
FOCUS = ("", "", "", ' tabindex="0"', ' tabindex="-1"', ' aria-describedby="lbl"')

HAND = [
    # the first word Chromium knows wins, in any case
    '<div role="foo list" id="x"><div role="listitem" id="y">y</div></div>',
    '<div role="Foo LiSt" id="x"><div role="listitem" id="y">y</div></div>',
    '<div role="tablist x" id="x"></div>',
    '<div role="widget button" id="x">x</div>',
    '<div role="text button" id="x">x</div>',
    '<div role="doc-chapter button" id="x">x</div>',
    '<div role="doc-foo button" id="x">x</div>',
    '<div role="directory button" id="x">x</div>',
    '<div role="generic button" id="x">x</div>',
    # a region or form needs a name, or Chromium goes on to the next word
    '<div role="region button" id="x">x</div>',
    '<div role="region button" aria-label="n" id="x">x</div>',
    '<div role="form button" title="t" id="x">x</div>',
    '<div role="region button" aria-labelledby="missing" id="x">x</div>',
    # a list item, option or tree item outside its container: the next word
    '<main><div role="listitem button" id="x">x</div></main>',
    '<main><div role="listitem option" id="x">x</div></main>',
    '<div role="listbox"><div role="listitem option" id="x">x</div></div>',
    '<div role="list"><div role="listitem button" id="x">x</div></div>',
    '<main><section><div role="treeitem link" id="x">x</div></section></main>',
    # none with focus or a global attribute: the tag's own role, not the next word
    '<div role="none button" tabindex="0" id="x">x</div>',
    '<button role="none link" id="x">x</button>',
    '<ul role="foo none" id="x"><li id="y">y</li></ul>',
    # only whitespace separates words
    '<div role="toolbar,button" id="x">x</div>',
    '<div role="&#160;button" id="x">x</div>',
    '<div role="foo&#11;button" id="x">x</div>',
    # a container read through its fallback holds and counts its items
    '<table role="foo grid" id="x"><tbody id="b"><tr id="r"><td id="y">y</td></tr></tbody></table>',
    '<div role="lsit list" id="x"><div role="option" id="y">y</div></div>',
]


def _case(rng: random.Random, word: str) -> str:
    return "".join(c.upper() if rng.random() < 0.25 else c for c in word) if rng.random() < 0.2 else word


def _roles(rng: random.Random, meant: str) -> str:
    """A role attribute meant to give `meant`: usually two or three words, `meant` among them."""
    if rng.random() < 0.25:
        return _case(rng, meant)
    words = [meant] + [rng.choice(OTHER) for _ in range(rng.randint(1, 2))]
    if rng.random() < 0.6:
        rng.shuffle(words)
    out = _case(rng, words[0])
    for w in words[1:]:
        sep = rng.choice(GLUE) if rng.random() < 0.08 else rng.choice(SEPARATORS)
        out += sep + _case(rng, w)
    return out


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        def extras() -> str:
            return rng.choice(NAMES) + rng.choice(FOCUS)

        body = ['<span id="lbl">label</span>']
        for _c in range(rng.randint(1, 2)):
            kind = rng.choice(CONTAINERS)
            c = nid("c")
            inner = []
            for _k in range(rng.randint(0, 3)):
                i = nid("i")
                item = f'<div role="{_roles(rng, rng.choice(ITEM_OF[kind]))}" id="{i}"{extras()}>{i}</div>'
                r = rng.random()
                if r < 0.2:
                    item = f'<div id="{nid("w")}">{item}</div>'
                elif r < 0.3:
                    item = f'<section id="{nid("w")}">{item}</section>'
                inner.append(item)
            body.append(f'<div role="{_roles(rng, kind)}" id="{c}"{extras()}>{"".join(inner)}</div>')
        for _k in range(rng.randint(0, 2)):
            i = nid("l")
            body.append(f'<div role="{_roles(rng, rng.choice(LOOSE))}" id="{i}"{extras()}>{i}</div>')
        for _k in range(rng.randint(1, 3)):
            i = nid("e")
            tag = rng.choice(LONE_TAGS)
            name = tag.split(" ", 1)[0]
            el = f'<{tag} role="{_roles(rng, rng.choice(LONE))}" id="{i}"{extras()}>{i}</{name}>'
            if name == "li":
                el = f'<ul id="{nid("u")}">{el}</ul>'
            body.append(el)
        rng.shuffle(body)
        out.append("".join(body))
    return out


def cases() -> list[str]:
    return HAND + generated()


def _dom(doc: dict) -> tuple[dict, dict, dict]:
    """({backendNodeId: id attribute}, {id attribute: the parent element's id or None},
    {id attribute: the role attribute as Chromium's DOM holds it})."""
    ids, parents, written = {}, {}, {}
    stack = [(doc["root"], None)]
    while stack:
        d, up = stack.pop()
        a = d.get("attributes") or []
        attrs = dict(zip(a[::2], a[1::2]))
        me = attrs.get("id")
        if me is not None:
            ids[d["backendNodeId"]] = me
            parents[me] = up
            if "role" in attrs:
                written[me] = attrs["role"]
        for k in d.get("children") or []:
            stack.append((k, me if d.get("nodeType") == 1 else up))
    return ids, parents, written


def _ax_roles(nodes: list[dict], ids: dict) -> dict:
    out = {}
    for n in nodes:
        eid = ids.get(n.get("backendDOMNodeId"))
        if eid is None:
            continue
        role = (n.get("role") or {}).get("value")
        if n.get("ignored"):
            if role == "none":
                out[eid] = "none"
            continue
        out[eid] = role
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
                ids, parents, written = _dom(doc)
                roles = _ax_roles(tree["nodes"], ids)
                for eid in parents:   # left out of the tree entirely: Chromium read it as none
                    roles.setdefault(eid, "none")
                results.append({"roles": roles, "parents": parents, "role_attrs": written})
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
    data = {"generator": "tests/make_fallback_roles_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
