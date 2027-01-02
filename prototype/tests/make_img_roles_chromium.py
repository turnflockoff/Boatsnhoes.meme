"""Write `tests/img_roles_chromium.json`: when Chromium reads an `<img alt="">` as an image and when
as decoration (left out of its accessibility tree).

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_img_roles_chromium.py

Not a test (pytest skips this file); `tests/test_aria_img_roles.py` replays the answers with no
browser needed. Until 0.5.320 `aria_check.implicit_role` (axe-core's rule) kept an `<img alt="">`
an image only for a global ARIA attribute, focus or its own `contenteditable`, so
`<div role="list"><img alt="" title="Logo"></div>` was taken to hold nothing (0.5.317 saw the
`title` case in a probe and wrote it down). A first probe in Chromium 159 found:

- a `title` attribute with anything in it keeps the image, even one space, a tab or a newline;
  `title=""` doesn't. The attribute's letter case doesn't matter (HTML lowercases it).
- an `onclick`, `onmousedown` or `onmouseup` attribute keeps it, even empty; `ondblclick`,
  `onkeydown`, `onmouseover` and `onpointerdown` don't.
- `role="none"`/`"presentation"` on the image still wins over both: neither undoes it.
- an `alt` that is only spaces is a name, so that image stays an image.

Each case is a small page: no wrapper or one (`id="w.."`): a `<div>`, a `<div role="list">`, a
`<div role="menu">`, an `<a href>`, a `<div contenteditable>` or an `<ul>`, holding one to three
`<img>` targets (`id="t.."`, a real 1x1 GIF) with an `alt` (none, empty, a space or a word), a
`title` (none, empty, a word, a space, a tab or a newline, the name sometimes in capitals), an
event attribute or none, and sometimes an ARIA attribute, a `tabindex` or a `role`. For each
element with an id this records Chromium's role (`Accessibility.getFullAXTree`; an element marked
ignored or left out is `"none"`) and its parent element's id in Chromium's DOM
(`DOM.getDocument`), so the tests can check this checker's HTML parser builds the same page. A
page Chromium gives no answer for within `WAIT` seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("img_roles_chromium.json")
SEED = 20270104
GENERATED = 300
WAIT = 5
GIF = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"

ALTS = ("", ' alt=""', ' alt=""', ' alt=""', ' alt=" "', ' alt="Logo"')
TITLES = ("", "", ' title=""', ' title="Logo"', ' title=" "', ' title="&#9;"', ' title="&#10;"',
          ' TITLE="Logo"')
EVENTS = ("",) * 4 + (' onclick="go()"', " onclick", ' onclick=""', ' ONCLICK="go()"',
                      ' onmousedown="go()"', ' onmouseup="go()"', ' ondblclick="go()"',
                      ' onkeydown="go()"', ' onmouseover="go()"', ' onpointerdown="go()"')
EXTRA = ("",) * 8 + (' aria-label=""', ' aria-hidden="false"', ' aria-describedby="d"',
                     ' tabindex="-1"', ' tabindex="0"', ' role="none"', ' role="presentation"',
                     ' role="img"')
WRAPS = (None, None, '<div id="{id}">', '<div role="list" id="{id}">', '<div role="menu" id="{id}">',
         '<a href="#x" id="{id}">', '<div contenteditable id="{id}">', '<ul id="{id}">')

HAND = [
    # the case 0.5.317 wrote down
    f'<img alt="" title="Logo" src="{GIF}" id="t1">',
    f'<img alt="" title="" src="{GIF}" id="t1">',
    f'<img alt="" title=" " src="{GIF}" id="t1">',
    f'<img alt="" title="&#10;" src="{GIF}" id="t1">',
    f'<img alt="" TITLE="Logo" src="{GIF}" id="t1">',
    # click handlers keep it; other handlers don't
    f'<img alt="" onclick="go()" src="{GIF}" id="t1">',
    f'<img alt="" onclick src="{GIF}" id="t1">',
    f'<img alt="" onmousedown="go()" src="{GIF}" id="t1">',
    f'<img alt="" onmouseup="go()" src="{GIF}" id="t1">',
    f'<img alt="" ondblclick="go()" src="{GIF}" id="t1">',
    f'<img alt="" onkeydown="go()" src="{GIF}" id="t1">',
    f'<img alt="" onpointerdown="go()" src="{GIF}" id="t1">',
    # role="none" still wins
    f'<img alt="" title="Logo" role="none" src="{GIF}" id="t1">',
    f'<img alt="" onclick="go()" role="presentation" src="{GIF}" id="t1">',
    # what a checker sees: a list or a menu that holds an image
    f'<div role="list" id="w1"><img alt="" title="Logo" src="{GIF}" id="t1"></div>',
    f'<div role="menu" id="w1"><img alt="" onclick="go()" src="{GIF}" id="t2"></div>',
    f'<div role="list" id="w1"><img alt="" src="{GIF}" id="t1"><div role="listitem" id="t2">x</div></div>',
    # a spaces-only alt is a name; a plain empty alt is decoration
    f'<img alt=" " src="{GIF}" id="t1">',
    f'<img alt="" src="{GIF}" id="t1">',
    f'<div contenteditable id="w1"><img alt="" title="Logo" src="{GIF}" id="t1"></div>',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        wrap = rng.choice(WRAPS)
        opener = closer = ""
        if wrap is not None:
            opener = wrap.format(id=nid("w"))
            closer = f"</{opener[1:].split()[0].rstrip('>')}>"
        inner = "".join(
            f'<img{rng.choice(ALTS)}{rng.choice(TITLES)}{rng.choice(EVENTS)}{rng.choice(EXTRA)}'
            f' src="{GIF}" id="{nid("t")}">'
            for _t in range(rng.randint(1, 3)))
        out.append(opener + inner + closer + '<p id="d">about</p>')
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
    data = {"generator": "tests/make_img_roles_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
