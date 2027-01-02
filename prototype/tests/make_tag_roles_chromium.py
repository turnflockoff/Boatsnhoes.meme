"""Write `tests/tag_roles_chromium.json`: the role Chromium gives a `<p>` and a `<form>`, with and
without a role attribute, a name, focus or something that undoes `role="none"`.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_tag_roles_chromium.py

Not a test (pytest skips this file); `tests/test_aria_tag_roles.py` replays the answers with no
browser needed. 0.5.321 wrote down that "`chromium_role` reads a plain `<p>` as no role where
Chromium says `paragraph` (28 elements), a `<form>` with no name as no role where Chromium 159 says
`form` (16)". A first probe in Chromium 159 (38 pages) found:

- a `<p>` is a `paragraph` wherever its tag decides the role: no role attribute, an empty one, a
  word Chromium doesn't know (`role="foo"`), `role="region"` or `"form"` with no name (passed
  over), an item role outside its container (`<p role="listitem">` with no list around it), or
  `role="none"` undone by focus or an attribute such as `aria-describedby=""`; an empty `<p>` too;
- a `<form>` is a `form` in the same places, with or without a name (`<form role="form">` with no
  name is a `form`, though `<div role="form">` with no name is `generic`);
- `role="none"` with nothing undoing it hides both, and so does a `none` reached by passing over
  an unnamed `form` or `region` (`<p role="form none" tabindex="0">`), as `none_sticks` says;
- `role="generic"` makes both `generic`.

Each case is a small page holding one to three targets (`id="t.."`), each a `<p>` or a `<form>`,
sometimes inside a wrapper (a `role="list"`, a `<ul>`, a list item, a table cell, a `<button>`, a
`<label>`, ...), with a role (none, or one of the words above) and zero to two attributes (a name,
one that undoes `none`, focus, or one that doesn't). A `<p id="L">` is there for the ones that
name an id. For each element with an id this records Chromium's role and name
(`Accessibility.getFullAXTree`; an element marked ignored or left out is role `"none"`, name
`null`) and its parent element's id in Chromium's DOM (`DOM.getDocument`), so the tests can check
this checker's HTML parser builds the same page. A page Chromium gives no answer for within `WAIT`
seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("tag_roles_chromium.json")
SEED = 20270102
GENERATED = 300
WAIT = 5

# the target around `{a}` (the attributes)
TAGS = ('<p{a}>p</p>',) * 3 + ('<p{a}></p>', '<p{a}><b>b</b> text</p>') + ('<form{a}>f</form>',) * 3 + (
    '<form{a}></form>', '<form{a}><input aria-label="i"></form>')
# what holds the target (`{t}`); `{k}` is another element's id
WRAPS = ('{t}',) * 6 + ('<div role="list">{t}</div>', '<ul>{t}</ul>', '<div role="list"><span role="listitem">{t}</span></div>',
         '<table><tr><td id="{k}">{t}</td></tr></table>', '<button id="{k}">{t}</button>', '<label id="{k}">{t}</label>',
         '<div role="listbox">{t}</div>', '<div role="none" id="{k}">{t}</div>', '<section aria-label="S">{t}</section>')
ROLES = ('',) * 6 + (' role="none"',) * 4 + (' role="presentation"', ' role=""', ' role=" "', ' role="foo"',
         ' role="region"', ' role="form"', ' role="generic"', ' role="listitem"', ' role="option"',
         ' role="form none"', ' role="region none"', ' role="foo none"', ' role="NONE"', ' role="paragraph"',
         ' role="note"', ' role="form listitem"', ' role="treeitem"')
NAMES = (' aria-label="Lbl"', ' aria-label=""', ' aria-labelledby="L"', ' aria-labelledby="zz"', ' title="T"',
         ' title=""', ' aria-roledescription="R"')
UNDO = (' aria-describedby=""', ' aria-describedby="L"', ' aria-live="polite"', ' aria-busy="false"',
        ' aria-owns="zz"', ' aria-current="page"', ' aria-keyshortcuts="Alt+X"')
FOCUS = (' tabindex="0"', ' tabindex="-1"', ' contenteditable', ' contenteditable="true"')
NOT_UNDO = (' aria-hidden="false"', ' aria-disabled="true"', ' data-x="1"', ' tabindex=""', ' class="c"',
            ' lang="en"', ' dir="rtl"', ' contenteditable="false"')


def _one(rng: random.Random) -> str:
    pick = rng.random()
    group = NAMES if pick < 0.3 else UNDO if pick < 0.55 else FOCUS if pick < 0.75 else NOT_UNDO
    return rng.choice(group)


HAND = [
    # the cases 0.5.321 wrote down: a plain <p>, a <form> with no name
    '<p id="t1">p</p>',
    '<form id="t1">f</form>',
    '<p id="t1"></p>',
    '<form id="t1"><input aria-label="i"></form>',
    # a role word Chromium passes over leaves the tag to decide
    '<p role="foo" id="t1">p</p>',
    '<p role="region" id="t1">p</p>',
    '<form role="form" id="t1">f</form>',
    '<div role="form" id="t1">d</div>',
    '<p role="listitem" id="t1">p</p>',
    # a name on a <form> changes nothing in Chromium
    '<form aria-label="F" id="t1">f</form>',
    # role="none" hides both, unless something undoes it
    '<p role="none" id="t1">p</p>',
    '<form role="presentation" id="t1">f</form>',
    '<p role="none" tabindex="-1" id="t1">p</p>',
    '<form role="none" aria-live="polite" id="t1">f</form>',
    '<p role="none" aria-label="Lbl" id="t1">p</p>',
    '<form role="none" aria-describedby="" id="t1">f</form>',
    # a none reached over an unnamed form sticks
    '<p role="form none" tabindex="0" id="t1">p</p>',
    # generic is generic, a list item in a list is a list item
    '<p role="generic" id="t1">p</p>',
    '<div role="list"><p role="listitem" id="t1">p</p></div>',
    '<div role="list"><p id="t1">p</p></div>',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        parts = []
        for _t in range(rng.randint(1, 3)):
            extra = "".join(_one(rng) for _e in range(rng.choice((0, 0, 1, 1, 2))))
            attrs = f"{rng.choice(ROLES)}{extra} id=\"{nid('t')}\""
            target = rng.choice(TAGS).replace("{a}", attrs)
            parts.append(rng.choice(WRAPS).replace("{t}", target).replace("{k}", nid("k")))
        out.append("".join(parts))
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


def _answers(nodes: list[dict], ids: dict) -> tuple[dict, dict]:
    """({id: role}, {id: name}) for every element with an id in Chromium's tree (role "none" and
    name None when ignored)."""
    roles, names = {}, {}
    for n in nodes:
        eid = ids.get(n.get("backendDOMNodeId"))
        if eid is None:
            continue
        if n.get("ignored"):
            roles[eid], names[eid] = "none", None
        else:
            roles[eid] = (n.get("role") or {}).get("value")
            names[eid] = (n.get("name") or {}).get("value")
    return roles, names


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
    data = {"generator": "tests/make_tag_roles_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
