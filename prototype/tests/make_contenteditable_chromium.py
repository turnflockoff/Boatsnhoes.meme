"""Write `tests/contenteditable_chromium.json`: when `contenteditable` makes an element focusable in
Chromium, and what that does to `role="none"`, an `<img alt="">` and a `role="separator"`.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_contenteditable_chromium.py

Not a test (pytest skips this file); `tests/test_aria_contenteditable.py` replays the answers with
no browser needed. Until 0.5.317 `aria_check._focusable` turned a bare or empty `contenteditable`
into `"x"` before comparing it with a list that held `""`, so `<nav role="none" contenteditable>`
counted as not focusable; and it read only the element's own attribute, so
`<div contenteditable><nav role="none" contenteditable="true">` counted as focusable. A first
probe in Chromium 159 found:

- an element is focusable through `contenteditable` only when it is an editing host: its own
  attribute is bare, empty, `true` or `plaintext-only` (any letter case; `" true"`, `"yes"`,
  `"inherit"` and `"false"` aren't), and its parent isn't editable. An element is editable when
  its own attribute says `true`/`plaintext-only`, not when it says `false`, and otherwise (no
  attribute, or a value HTML doesn't know) when its parent is.
- such an editing host undoes `role="none"`/`"presentation"` the way `tabindex` does, and a
  `role="separator"` that is one is focusable.
- an `<img alt="">` is read as an image whenever its own `contenteditable` is bare, empty, `true`
  or `plaintext-only`, even inside an editable parent where it isn't focusable.

Each case is a small page: zero to three wrappers (`<div>`/`<span>`, `id="w.."`) each with a
`contenteditable` value or none, holding one to four targets (`id="t.."`): `<nav role="none">`,
`<ul role="none"><li>`, `<h2 role="presentation">`, `<img alt="">` or `<div role="separator">`,
each with a `contenteditable` value or none and sometimes a `tabindex`. For each element with an id
this records Chromium's role (`Accessibility.getFullAXTree`; an element marked ignored or left
out is `"none"`), whether `element.focus()` made it `document.activeElement`, and its parent
element's id in Chromium's DOM (`DOM.getDocument`), so the tests can check this checker's HTML
parser builds the same page. A page Chromium gives no answer for within `WAIT` seconds is
recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("contenteditable_chromium.json")
SEED = 20270102
GENERATED = 300
WAIT = 5

# None: no attribute; "": the bare attribute; anything else: written with that value
VALUES = (None, None, None, "", '=""', "true", "TRUE", "True", "plaintext-only", "PlainText-Only",
          "false", "FALSE", "inherit", "foo", "yes", " true", "true ", "1")
WRAPS = ("div", "span")
TARGETS = (
    '<nav role="none" id="{id}"{a}>x</nav>',
    '<ul role="none" id="{id}"{a}><li>x</li></ul>',
    '<h2 role="presentation" id="{id}"{a}>x</h2>',
    '<img alt="" src="data:," id="{id}"{a}>',
    '<div role="separator" id="{id}"{a}></div>',
)
EXTRA = ("",) * 7 + (' tabindex="-1"', ' tabindex="0"')

HAND = [
    # the bug that started it: a bare or empty contenteditable is "true"
    '<nav role="none" id="t1" contenteditable>x</nav>',
    '<ul role="none" id="t1" contenteditable=""><li>x</li></ul>',
    '<img alt="" src="data:," id="t1" contenteditable>',
    '<div role="separator" id="t1" contenteditable></div>',
    # any letter case; no spaces; false, inherit and unknown values don't count
    '<nav role="none" id="t1" contenteditable="TRUE">x</nav>',
    '<nav role="none" id="t1" contenteditable="PlainText-Only">x</nav>',
    '<nav role="none" id="t1" contenteditable=" true">x</nav>',
    '<nav role="none" id="t1" contenteditable="false">x</nav>',
    '<nav role="none" id="t1" contenteditable="inherit">x</nav>',
    # inside an editable parent: no longer an editing host, so not focusable
    '<div contenteditable id="w1"><nav role="none" id="t1" contenteditable="true">x</nav></div>',
    '<div contenteditable id="w1"><img alt="" src="data:," id="t1" contenteditable="true"></div>',
    '<div contenteditable id="w1"><div role="separator" id="t1" contenteditable></div></div>',
    # a false or an editable-again break in between
    '<div contenteditable id="w1"><span contenteditable="false" id="w2"><nav role="none" id="t1" contenteditable>x</nav></span></div>',
    '<div contenteditable id="w1"><span contenteditable="foo" id="w2"><nav role="none" id="t1" contenteditable>x</nav></span></div>',
    '<div contenteditable="false" id="w1"><span contenteditable="true" id="w2"><nav role="none" id="t1" contenteditable>x</nav></span></div>',
    # tabindex still makes it focusable inside an editable parent
    '<div contenteditable id="w1"><nav role="none" id="t1" tabindex="0">x</nav></div>',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        def ce() -> str:
            v = rng.choice(VALUES)
            if v is None:
                return ""
            if v == "" or v == '=""':
                return " contenteditable" + ("" if v == "" else v)
            return f' contenteditable="{v}"'

        opens, closes = [], []
        for _w in range(rng.randint(0, 3)):
            tag = rng.choice(WRAPS)
            opens.append(f'<{tag} id="{nid("w")}"{ce()}>')
            closes.insert(0, f"</{tag}>")
        inner = "".join(rng.choice(TARGETS).format(id=nid("t"), a=ce() + rng.choice(EXTRA))
                        for _t in range(rng.randint(1, 4)))
        out.append("".join(opens) + inner + "".join(closes))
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


FOCUS = """() => Array.from(document.querySelectorAll('[id]')).map(e => {
  e.focus(); const got = document.activeElement === e; if (got) e.blur(); return [e.id, got];
})"""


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
                focus = dict(await asyncio.wait_for(page.evaluate(FOCUS), WAIT))
                results.append({"roles": roles, "focus": focus, "parents": parents})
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
    data = {"generator": "tests/make_contenteditable_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
