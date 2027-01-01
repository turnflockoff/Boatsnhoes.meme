"""Write `tests/tab_stops_chromium.json`: which elements the Tab key lands on in Chromium, in what
order, and which ones `element.focus()` takes.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_tab_stops_chromium.py

Not a test (pytest skips this file); `tests/test_a11y_tab_stops.py` replays the answers with no
browser needed. Until 0.5.318 `a11y_check._focusable` (used by the skip-link, `aria-hidden` and
scroll-box checks) knew only `<a href>`, `<button>`, `<select>`, `<textarea>`, `<input>` and a
`tabindex` of plain digits, so it missed `contenteditable` (the limit the 0.5.317 BUILD-LOG entry
wrote down), `<summary>`, `<iframe>`, `<audio controls>`, `<video controls>` and `tabindex="0abc"`,
and it counted disabled buttons and things inside `hidden`, `inert`, `<template>` or a closed
`<details>`. A first probe in Chromium 159 found:

- `tabindex` is read with HTML's rules for integers: spaces before it, a `+` or `-`, digits, and
  anything after the digits ignored (`"0abc"` and `"1.5"` count, `"-0"` is 0 and so a Tab stop,
  `"abc"`, `""` and `"- 1"` count as no `tabindex`). Below 0: never a Tab stop. Above 0: first.
- disabled `<button>`, `<input>`, `<select>` and `<textarea>` (the attribute's value doesn't
  matter) are never Tab stops, even with `tabindex`; so are those inside a `<fieldset disabled>`
  unless they sit in that fieldset's first `<legend>` child. Other elements there aren't disabled.
- `hidden`, `inert`, `<template>`, `<noscript>` (scripts on) and the inside of a closed
  `<details>` (all but its first `<summary>` child) take everything in them out.
- a `<details>` with no `<summary>` child is a Tab stop itself (its built-in summary); an
  `<area href>` only when an `<img usemap>` uses its `<map>`; `<input type="hidden">` only with
  exactly that word (any letter case, no spaces).

Each case is a small page: zero to two wrappers (`id="w.."`): a `<div>`, `<span>`, `<div hidden>`,
`<div inert>`, `<div aria-hidden="true">`, `<div contenteditable>`, `<fieldset disabled>` (with or
without a first `<legend>` holding the targets), a closed or open `<details>` (targets inside its
`<summary>` or after it) or a `<template>`; holding one to four targets (`id="t.."`) from a list of
links, controls, media, summaries, frames, editable boxes and plain elements, each with a
`tabindex` value or none and sometimes `disabled`, `hidden` or `inert`. Radio buttons are left
out on purpose (only one radio of a group is a Tab stop); since 0.5.319 they have their own
record, `tests/make_radio_groups_chromium.py`.

For each page this records the ids `Tab` lands on from the top of the page, in order, until it
leaves the page (an element without an id is recorded as its tag, such as `"<legend>"`; a
`<details>`' built-in summary is recorded as the `<details>` itself), which ids
`element.focus()` made `document.activeElement`, and for each element the id of the nearest
element above it in Chromium's DOM (`DOM.getDocument`), so the tests can check this checker's
HTML parser builds the same page. Each page gets a fresh tab: a page written over the last one
kept its Tab starting point, and Tab then skipped every positive `tabindex`. A page Chromium gives no answer for within `WAIT`
seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("tab_stops_chromium.json")
SEED = 20270103
GENERATED = 300
WAIT = 5
MAX_TABS = 80

# None: no attribute; anything else: written as tabindex="<value>"
TABINDEX = (None,) * 12 + ("0", "-1", "1", "2", " 0", "0 ", "0abc", "+0", "-0", "abc", "",
                           "1.5", "- 1", "-5", "00", "\t1")
EXTRA = ("",) * 14 + (" disabled", ' disabled="false"', " hidden", " inert")

# {id} the target's id, {a} its extra attributes, {s} a second id for a part of it, {m} a map name
TARGETS = (
    '<a id="{id}"{a}>x</a>',
    '<a href="#" id="{id}"{a}>x</a>',
    '<a href id="{id}"{a}>x</a>',
    '<button id="{id}"{a}>x</button>',
    '<input id="{id}"{a}>',
    '<input type="hidden" id="{id}"{a}>',
    '<input type="HIDDEN" id="{id}"{a}>',
    '<input type="hidden " id="{id}"{a}>',
    '<input type="checkbox" id="{id}"{a}>',
    '<select id="{id}"{a}><option>x</option></select>',
    '<textarea id="{id}"{a}></textarea>',
    '<details id="{id}"{a}><summary id="{s}">x</summary>y</details>',
    '<details open id="{id}"{a}><summary id="{s}">x</summary>y</details>',
    '<details id="{id}"{a}><span id="{s}">y</span></details>',
    '<summary id="{id}"{a}>x</summary>',
    '<iframe srcdoc="" title="f" id="{id}"{a}></iframe>',
    '<audio controls id="{id}"{a}></audio>',
    '<video controls id="{id}"{a}></video>',
    '<audio id="{id}"{a}></audio>',
    '<div id="{id}"{a}>x</div>',
    '<span id="{id}"{a}>x</span>',
    '<img src="data:," alt="" id="{id}"{a}>',
    '<label id="{id}"{a}>x</label>',
    '<div contenteditable id="{id}"{a}>x</div>',
    '<div contenteditable="false" id="{id}"{a}>x</div>',
    '<img src="data:," alt="" usemap="#{m}" id="{s}"><map name="{m}"><area href="#" alt="a" shape="rect" coords="0,0,5,5" id="{id}"{a}></map>',
    '<map name="{m}"><area href="#" alt="a" shape="rect" coords="0,0,5,5" id="{id}"{a}></map>',
)
# (opening, closing); {id} the wrapper's id, {s} a second id
WRAPS = (
    ('<div id="{id}">', "</div>"),
    ('<span id="{id}">', "</span>"),
    ('<div hidden id="{id}">', "</div>"),
    ('<div inert id="{id}">', "</div>"),
    ('<div aria-hidden="true" id="{id}">', "</div>"),
    ('<div contenteditable id="{id}">', "</div>"),
    ('<fieldset disabled id="{id}">', "</fieldset>"),
    ('<fieldset disabled id="{id}"><legend id="{s}">', "</legend></fieldset>"),
    ('<fieldset disabled id="{id}"><legend id="{s}">l</legend>', "</fieldset>"),
    ('<details id="{id}"><summary id="{s}">s</summary>', "</details>"),
    ('<details open id="{id}"><summary id="{s}">s</summary>', "</details>"),
    ('<details id="{id}"><summary id="{s}">', "</summary></details>"),
    ('<template id="{id}">', "</template>"),
)

HAND = [
    # the limit 0.5.317 wrote down: contenteditable alone makes a Tab stop
    '<div contenteditable id="t1">x</div><div contenteditable id="t2"><span contenteditable id="t3">y</span></div>',
    '<div aria-hidden="true" id="w1"><div contenteditable id="t1">x</div></div>',
    # tabindex read with HTML's integer rules
    '<div id="t1" tabindex="0abc">x</div><div id="t2" tabindex="+0">x</div><div id="t3" tabindex=" 0 ">x</div>'
    '<div id="t4" tabindex="abc">x</div><div id="t5" tabindex="">x</div><div id="t6" tabindex="-0">x</div>'
    '<div id="t7" tabindex="1.5">x</div><div id="t8" tabindex="- 1">x</div>',
    # positive tabindex goes first, lowest number first, then the page's order
    '<a href="#" id="t1">x</a><div id="t2" tabindex="2">x</div><div id="t3" tabindex="1">x</div><div id="t4" tabindex="2">x</div>',
    # disabled controls, even with tabindex; fieldset disabled but its first legend
    '<button id="t1" disabled tabindex="0">x</button><fieldset disabled id="w1"><div id="t2" tabindex="0">x</div>'
    '<a id="t3" href="#">x</a><legend id="w2"><input id="t4"></legend><button id="t5">x</button></fieldset>',
    '<fieldset disabled id="w1"><legend id="w2"><input id="t1"></legend><legend id="w3"><input id="t2"></legend></fieldset>',
    '<fieldset disabled id="w1"><fieldset id="w2"><legend id="w3"><input id="t1"></legend></fieldset></fieldset>',
    '<fieldset id="w1"><legend id="w2"><fieldset disabled id="w3"><input id="t1"></fieldset></legend></fieldset>',
    '<input id="t1" disabled="false"><button id="t2" disabled="">x</button>',
    # hidden, inert, template, noscript, closed details
    '<div hidden id="w1"><button id="t1">x</button></div><div inert id="w2"><button id="t2">x</button></div>'
    '<template id="w3"><button id="t3">x</button></template><noscript id="w4"><button id="t4">x</button></noscript>',
    '<details id="t1"><summary id="t2">x</summary><a id="t3" href="#">x</a></details>'
    '<details open id="t4"><summary id="t5">x</summary><a id="t6" href="#">x</a></details>',
    # a summary that isn't the first summary child; a details with no summary child
    '<details id="t1"><span id="t2">t</span><summary id="t3">x</summary><summary id="t4">y</summary></details>',
    '<details id="t1"><div id="w1"><summary id="t2">x</summary></div></details><summary id="t3">x</summary>',
    '<details open id="t1"><summary id="t2">x</summary><summary id="t3">y</summary></details>',
    # frames, media, image maps
    '<iframe srcdoc="" title="f" id="t1"></iframe><audio controls id="t2"></audio><video controls id="t3"></video>'
    '<audio id="t4"></audio><video id="t5"></video>',
    '<img src="data:," alt="" usemap="#m" id="t1"><map name="m"><area href="#" alt="a" shape="rect" coords="0,0,5,5" id="t2"></map>'
    '<map name="n"><area href="#" alt="a" id="t3"></map>',
    # type="hidden" only as exactly that word
    '<input id="t1" type="hidden"><input id="t2" type="HiDdEn"><input id="t3" type=" hidden"><input id="t4" type="hidden ">',
    # aria-hidden doesn't take anything out of the Tab order
    '<div aria-hidden="true" id="w1"><a href="#" id="t1">x</a><button id="t2" disabled>x</button></div>',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        def extra() -> str:
            ti = rng.choice(TABINDEX)
            return ("" if ti is None else f' tabindex="{ti}"') + rng.choice(EXTRA)

        opens, closes = [], []
        for _w in range(rng.randint(0, 2)):
            o, c = rng.choice(WRAPS)
            opens.append(o.format(id=nid("w"), s=nid("w")))
            closes.insert(0, c)
        inner = "".join(rng.choice(TARGETS).format(id=nid("t"), s=nid("t"), m=nid("m"), a=extra())
                        for _t in range(rng.randint(1, 4)))
        out.append("".join(opens) + inner + "".join(closes))
    return out


def cases() -> list[str]:
    return HAND + generated()


def _dom(doc: dict) -> dict:
    """{id attribute: the id of the nearest element above it that has one, or None} for every
    element in Chromium's document."""
    parents = {}
    stack = [(doc["root"], None)]
    while stack:
        d, up = stack.pop()
        a = d.get("attributes") or []
        me = dict(zip(a[::2], a[1::2])).get("id") if d.get("nodeType") == 1 else None
        if me is not None:
            parents[me] = up
        for k in d.get("children") or []:
            stack.append((k, up if me is None else me))   # nearest ancestor with an id
    return parents


FOCUS = """() => Array.from(document.querySelectorAll('[id]')).map(e => {
  e.focus(); const got = document.activeElement === e; if (got) e.blur(); return [e.id, got];
})"""
WHERE = """() => { const e = document.activeElement;
  return !e || e === document.body ? null : (e.id || ('<' + e.tagName.toLowerCase() + '>')); }"""


async def _tabs(page) -> list[str]:
    await page.evaluate("() => { if (document.activeElement) document.activeElement.blur(); window.getSelection().removeAllRanges(); }")
    seq: list[str] = []
    for _ in range(MAX_TABS):
        await page.keyboard.press("Tab")
        got = await page.evaluate(WHERE)
        if got is None:
            break
        if not seq or seq[-1] != got:   # media controls are several stops inside one element
            seq.append(got)
    return seq


async def _run(every: list[str] | None = None) -> dict:
    """Chromium's answers for `every` page (this file's own `cases()` when not given; since
    0.5.327 `tests/make_foreign_tab_stops_chromium.py` passes its own)."""
    from playwright.async_api import async_playwright
    every = cases() if every is None else every
    results = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()

        async def fresh():
            page = await browser.new_page()
            cdp = await page.context.new_cdp_session(page)
            return page, cdp

        for html in every:   # a fresh tab each time: a document written over the last one kept
            page, cdp = await fresh()   # its Tab starting point (positive tabindex was skipped)
            try:
                await asyncio.wait_for(page.set_content(
                    f'<!DOCTYPE html><html lang="en"><head><title>t</title></head><body>{html}</body></html>'), WAIT)
                doc = await asyncio.wait_for(cdp.send("DOM.getDocument", {"depth": -1, "pierce": False}), WAIT)
                tabs = await asyncio.wait_for(_tabs(page), WAIT * 4)
                focus = dict(await asyncio.wait_for(page.evaluate(FOCUS), WAIT))
                results.append({"tabs": tabs, "focus": focus, "parents": _dom(doc)})
            except asyncio.TimeoutError:
                results.append(None)
            await page.close()
        version = browser.version
        await browser.close()
    return {"chromium": version, "results": results, "cases": every}


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    got = asyncio.run(_run())
    out = [{"id": f"p{i}", "html": h, "chromium": got["results"][i]} for i, h in enumerate(got["cases"])]
    data = {"generator": "tests/make_tab_stops_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['focus']) for c in done)} elements, "
          f"{sum(len(c['chromium']['tabs']) for c in done)} Tab stops, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
