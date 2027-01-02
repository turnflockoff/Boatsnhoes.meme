"""Write `tests/wrapper_attrs_chromium.json`: which elements with no role Chromium looks through
when it counts the items of a list, tab list, menu, list box or tree.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_wrapper_attrs_chromium.py

Not a test (pytest skips this file); `tests/test_aria_wrapper_attrs.py` replays the answers with
no browser needed. axe-core's required-children rule looks through an element with no role only
when it has none of axe-core's global ARIA attributes and can't take focus; anything else counts
as a child "with no role". Chromium counts a set's items (`ui/accessibility/ax_tree.cc`,
`RecursivelyPopulateOrderedSetItemsMap`) by walking down through every child that
`AXNode::IsIgnoredContainerForOrderedSet()` (`ax_node.cc`): ignored nodes and, among others,
every `kGenericContainer`, whatever attributes it has. So what decides is the role Chromium's
tree gives the element, which this records.

Each case is a small page holding a label (`<span id="lbl">`) and one to three containers
(`list`, `tablist`, `menu`, `listbox`, `tree`), each holding items of its own kind or another,
buttons, text and wrappers: elements of tags Chromium calls `generic` (`<div>`, `<span>`, `<b>`,
a custom element, ...) and a few it gives a role of its own (`<em>`, `<label>`, `<p>`), each
with zero to two attributes drawn from axe-core's global ARIA attributes, Chromium's own list,
`tabindex` and `title`, sometimes a role Chromium passes over to the tag, sometimes one inside
another. No `aria-owns` names anything and nothing is hidden, so only the wrappers decide. For
each element with an id this records Chromium's role (`Accessibility.getFullAXTree`; an element
left out or marked ignored is `"none"`), and the id of the nearest element above it in
Chromium's tree that the count doesn't look through: a role other than `generic`, `none` or,
since 0.5.312, `LabelText` (its "context", `null` when there is none; until 0.5.312 a `<label>`
was a context, though the count walks through it; since 0.5.313 a `<details>` isn't either), and
its parent element's id in Chromium's DOM (`DOM.getDocument`), so the tests can check
this checker's HTML parser builds the same page. A page Chromium gives no answer for within
`WAIT` seconds is recorded as `null`.

Since 0.5.313 an element Chromium gives the internal role `kDetails` is recorded as `"Details"`.
The DevTools protocol names it `group`, the same as a real `role="group"` (`kGroup`, which the
count stops at), but its `chromeRole` (Chromium's raw role number) differs. The run first opens a
page holding a bare `<details>` and a `<div role="group">`, takes the `<details>`'s number (34 in
Chromium 159, just before `<dialog>`'s 35, as in Chromium's alphabetical role list) and refuses
to go on if the two are the same.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("wrapper_attrs_chromium.json")
SEED = 20261231
GENERATED = 400
WAIT = 5

KINDS = {"list": "listitem", "tablist": "tab", "menu": "menuitem", "listbox": "option", "tree": "treeitem"}
# (`<p>` and `<a>` close or split around the block items this puts in them, so they are only in
# the hand-written cases, holding a `<span>`)
GENERIC = ("div", "div", "div", "span", "span", "x-wrap", "b", "i", "pre", "section", "strike", "kbd")
OWN_ROLE = ("em", "label", "strong", "code")
ATTRS = (
    ' aria-label="n"', ' aria-label=""', ' aria-hidden="false"', ' aria-invalid="false"',
    ' aria-disabled="false"', ' aria-haspopup="false"', ' aria-describedby="lbl"', ' aria-busy="false"',
    ' aria-live="off"', ' aria-atomic="false"', ' aria-current="false"', ' aria-roledescription="x"',
    ' aria-keyshortcuts="a"', ' aria-errormessage="lbl"', ' aria-dropeffect="none"', ' aria-grabbed="false"',
    ' aria-controls="lbl"', ' aria-details="lbl"', ' aria-flowto="lbl"', ' aria-relevant="all"',
    ' aria-description="d"', ' aria-braillelabel="b"', ' aria-brailleroledescription="b"',
    ' aria-labelledby="lbl"', ' aria-labeledby="lbl"', ' title="t"', ' tabindex="-1"', ' tabindex="0"',
    ' lang="fr"',
)
ROLES = (None,) * 8 + ("none", "presentation", "foo", "none foo")
# Roles `AXNode::IsIgnoredContainerForOrderedSet()` (`ax_node.cc`) looks through that these pages
# hold: a generic, an ignored node, since 0.5.312 a `<label>` (`kLabelText`) and since 0.5.313 a
# `<details>` (`kDetails`, recorded as "Details"). Its other roles (cell, row, grid cell, list
# item, scroll view, the layout-table ones, unknown) hold no items here: every item on these pages
# is a leaf. `IsEmbeddedGroup()` (a `kGroup` right under a set) is on that list too, but no page
# here puts a group right under a set.
THROUGH = ("generic", "none", "LabelText", "Details")

HAND = [
    # a wrapper with nothing on it: looked through by both
    '<div role="list" id="c"><div role="listitem" id="i1">a</div><div id="w"><div role="listitem" id="i2">b</div></div></div>',
    # the same wrapper with one global attribute, or focus: still generic to Chromium
    '<div role="list" id="c"><div role="listitem" id="i1">a</div><div id="w" aria-hidden="false"><div role="listitem" id="i2">b</div></div></div>',
    '<div role="list" id="c"><div role="listitem" id="i1">a</div><div id="w" aria-invalid="false"><div role="listitem" id="i2">b</div></div></div>',
    '<div role="list" id="c"><div role="listitem" id="i1">a</div><div id="w" aria-describedby="lbl"><div role="listitem" id="i2">b</div></div></div>',
    '<div role="list" id="c"><div role="listitem" id="i1">a</div><div id="w" aria-label="n"><div role="listitem" id="i2">b</div></div></div>',
    '<div role="list" id="c"><div role="listitem" id="i1">a</div><div id="w" tabindex="0"><div role="listitem" id="i2">b</div></div></div>',
    '<div role="list" id="c"><div role="listitem" id="i1">a</div><div id="w" tabindex="-1"><div role="listitem" id="i2">b</div></div></div>',
    # a tab list whose only tab sits in a focusable span
    '<div role="tablist" id="c"><span id="w" tabindex="0"><span role="tab" id="i1">a</span></span></div>',
    # a menu whose items sit in a custom element with a live region attribute
    '<div role="menu" id="c"><x-wrap id="w" aria-live="off"><div role="menuitem" id="i1">a</div><div role="menuitem" id="i2">b</div></x-wrap></div>',
    # a wrapper holding only text: the list is empty either way
    '<div role="list" id="c"><div id="w" aria-hidden="false">text</div></div>',
    # a wrapper holding a button: the button is the stray child either way
    '<div role="list" id="c"><div role="listitem" id="i1">a</div><div id="w" tabindex="0"><button id="b1">b</button></div></div>',
    # role="none" with a global attribute Chromium counts: the tag's role, a generic
    '<div role="list" id="c"><div id="w" role="none" aria-describedby="lbl"><div role="listitem" id="i1">a</div></div></div>',
    # a <section> with no name is generic; with a name it is a region and stops the walk
    '<div role="list" id="c"><section id="w" tabindex="0"><div role="listitem" id="i1">a</div></section></div>',
    '<div role="list" id="c"><section id="w" aria-label="n"><div role="listitem" id="i1">a</div></section></div>',
    # a link with no href is generic; with one it is a link
    '<div role="list" id="c"><a id="w" tabindex="0"><div role="listitem" id="i1">a</div></a></div>',
    '<div role="list" id="c"><a id="w" href="#c"><div role="listitem" id="i1">a</div></a></div>',
    # a tag with a role of its own: Chromium stops there, flagged or not
    '<div role="list" id="c"><p id="w" tabindex="0"><span role="listitem" id="i1">a</span></p></div>',
    '<div role="list" id="c"><p id="w"><span role="listitem" id="i1">a</span></p></div>',
    '<div role="list" id="c"><em id="w" aria-hidden="false"><span role="listitem" id="i1">a</span></em></div>',
    # role="none" reached by passing over a region with no name sticks, even with focus
    '<div role="list" id="c"><em id="w" role="region none" tabindex="0"><span role="listitem" id="i1">a</span></em></div>',
    # two wrappers, one inside the other, both flagged
    '<div role="tree" id="c"><div id="w1" aria-current="false"><span id="w2" title="t"><div role="treeitem" id="i1">a</div></span></div></div>',
    # a <label> is `LabelText` to Chromium, which its count looks through too, flagged or not
    # (added 0.5.312, after the 21 above and before the generated pages)
    '<div role="tablist" id="c"><label id="w" tabindex="0"><span role="tab" id="i1">a</span><span role="tab" id="i2">b</span></label></div>',
    '<div role="menu" id="c"><div role="menuitem" id="i1">a</div><label id="w" aria-busy="false"><div role="menuitem" id="i2">b</div></label></div>',
    '<div role="tree" id="c"><label id="w" aria-describedby="lbl"><div id="w2" aria-current="false"><div role="treeitem" id="i1">a</div></div></label></div>',
    '<div role="list" id="c"><div role="listitem" id="i1">a</div><label id="w" aria-hidden="false"><div role="listitem" id="i2">b</div></label></div>',
    '<div role="tablist" id="c"><div role="tab" id="i1">a</div><label id="w" aria-live="off"><button id="b1">b</button></label></div>',
    '<div role="tablist" id="c"><label id="w" role="presentation" tabindex="0"><span role="tab" id="i1">a</span></label></div>',
    # a <details> is `kDetails` to Chromium (the protocol says "group"), which its count walks
    # through too, flagged or not; its <summary> is a `DisclosureTriangle`, which it stops at
    # (added 0.5.313, after the 27 above and before the generated pages)
    '<div role="tablist" id="c"><div role="tab" id="i1">a</div><details id="w" open><span role="tab" id="i2">b</span><span role="tab" id="i3">c</span></details></div>',
    '<div role="tablist" id="c"><details id="w" open><summary id="s1">s</summary><span role="tab" id="i1">a</span></details></div>',
    '<div role="tablist" id="c"><details id="w"><summary id="s1">s</summary><span role="tab" id="i1">a</span></details></div>',
    '<div role="menu" id="c"><details id="w" open aria-label="n" tabindex="0"><div role="menuitem" id="i1">a</div><div role="menuitem" id="i2">b</div></details></div>',
    '<div role="tree" id="c"><details id="w" open title="t" aria-describedby="lbl"><div role="treeitem" id="i1">a</div></details></div>',
    '<div role="tablist" id="c"><details id="w" open role="foo"><span role="tab" id="i1">a</span></details></div>',
    '<div role="tablist" id="c"><details id="w" open role="region"><span role="tab" id="i1">a</span></details></div>',
    '<div role="menu" id="c"><details id="w" open role="none" tabindex="0"><div role="menuitem" id="i1">a</div></details></div>',
    '<div role="tablist" id="c"><div id="w0"><details id="w" open role="group"><span role="tab" id="i1">a</span></details></div></div>',
    '<div role="tablist" id="c"><div id="w0"><details id="w" open role="foo group"><span role="tab" id="i1">a</span></details></div></div>',
    '<div role="list" id="c"><div role="listitem" id="i1">a</div><details id="w" open><div role="listitem" id="i2">b</div></details></div>',
    '<div role="listbox" id="c"><div role="option" id="i1">a</div><details id="w" open><div role="option" id="i2">b</div></details></div>',
    '<div role="tablist" id="c"><label id="w0" tabindex="0"><details id="w" open><div id="w2" aria-live="off"><span role="tab" id="i1">a</span></div></details></label></div>',
    '<div role="tablist" id="c"><details id="w" open aria-hidden="false"><button id="b1">b</button></details></div>',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        def item(kind: str) -> str:
            return f'<div role="{kind}" id="{nid("i")}">x</div>'

        def wrapper(kind: str, depth: int) -> str:
            tag = rng.choice(GENERIC) if rng.random() < 0.85 else rng.choice(OWN_ROLE)
            attrs = "".join(rng.choice(ATTRS) for _a in range(rng.choice((0, 1, 1, 1, 2))))
            role = rng.choice(ROLES)
            if role is not None:
                attrs += f' role="{role}"'
            inner = "".join(child(kind, depth + 1) for _c in range(rng.randint(0, 2))) if depth < 2 else item(kind)
            return f'<{tag} id="{nid("w")}"{attrs}>{inner}</{tag}>'

        def child(kind: str, depth: int) -> str:
            r = rng.random()
            if r < 0.4:
                return item(kind)
            if r < 0.48:
                return item(rng.choice(list(KINDS.values())))
            if r < 0.53:
                return f'<button id="{nid("b")}">b</button>'
            if r < 0.57:
                return "text"
            return wrapper(kind, depth)

        body = ['<span id="lbl">label</span>']
        for _c in range(rng.randint(1, 3)):
            role = rng.choice(list(KINDS))
            inner = "".join(child(KINDS[role], 0) for _i in range(rng.randint(1, 4)))
            body.append(f'<div role="{role}" id="{nid("c")}">{inner}</div>')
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


def _role(n: dict, details) -> str | None:
    """The role the protocol gives, or "Details" for Chromium's raw `kDetails` (0.5.313)."""
    if (n.get("chromeRole") or {}).get("value") == details:
        return "Details"
    return (n.get("role") or {}).get("value")


def _elements(nodes: list[dict], ids: dict, details=None) -> dict:
    """{id: [role, context id]} for every element with an id in Chromium's tree."""
    by = {n["nodeId"]: n for n in nodes}

    def plain(n) -> bool:   # what `IsIgnoredContainerForOrderedSet()` looks through, of the roles here
        return n.get("ignored") or _role(n, details) in THROUGH

    out = {}
    for n in nodes:
        eid = ids.get(n.get("backendDOMNodeId"))
        if eid is None:
            continue
        role = "none" if n.get("ignored") else _role(n, details)
        up, ctx = by.get(n.get("parentId")), None
        while up is not None:
            if not plain(up):
                ctx = ids.get(up.get("backendDOMNodeId"))
                break
            up = by.get(up.get("parentId"))
        out[eid] = [role, ctx]
    return out


async def _details_role(page, cdp):
    """Chromium's raw role number for a bare `<details>` (`kDetails`), checked against a real
    `role="group"` (`kGroup`), which must differ."""
    await page.set_content('<!DOCTYPE html><html lang="en"><head><title>t</title></head><body>'
                           '<details id="d" open>x</details><div role="group" id="g">x</div></body></html>')
    tree = await cdp.send("Accessibility.getFullAXTree")
    ids, _parents = _dom(await cdp.send("DOM.getDocument", {"depth": -1}))
    raw = {ids.get(n.get("backendDOMNodeId")): (n.get("chromeRole") or {}).get("value") for n in tree["nodes"]}
    if raw.get("d") is None or raw.get("d") == raw.get("g"):
        raise SystemExit(f"this Chromium doesn't tell a <details> from a group: {raw.get('d')!r} {raw.get('g')!r}")
    return raw["d"]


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
        details = await _details_role(page, cdp)
        for html in every:
            try:
                await asyncio.wait_for(page.set_content(
                    f'<!DOCTYPE html><html lang="en"><head><title>t</title></head><body>{html}</body></html>'), WAIT)
                tree = await asyncio.wait_for(cdp.send("Accessibility.getFullAXTree"), WAIT)
                doc = await asyncio.wait_for(cdp.send("DOM.getDocument", {"depth": -1}), WAIT)
                ids, parents = _dom(doc)
                elements = _elements(tree["nodes"], ids, details)
                for eid in parents:   # left out of the tree entirely: Chromium read it as none
                    elements.setdefault(eid, ["none", None])
                results.append({"elements": elements, "parents": parents})
            except asyncio.TimeoutError:
                results.append(None)
                await page.close()
                page, cdp = await fresh()
        version = browser.version
        await browser.close()
    return {"chromium": version, "results": results, "cases": every, "details": details}


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    got = asyncio.run(_run())
    out = [{"id": f"p{i}", "html": h, "chromium": got["results"][i]} for i, h in enumerate(got["cases"])]
    data = {"generator": "tests/make_wrapper_attrs_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "details_role": got["details"], "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['elements']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
