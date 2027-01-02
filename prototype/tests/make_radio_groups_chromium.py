"""Write `tests/radio_groups_chromium.json`: where Tab, Shift+Tab and the arrow keys land on pages
full of radio buttons in Chromium.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_radio_groups_chromium.py

Not a test (pytest skips this file); `tests/test_a11y_radio_groups.py` replays the answers with
no browser needed. Until 0.5.319 `a11y_check.tab_order` counted every radio as a Tab stop (the
limit the 0.5.318 BUILD-LOG entry wrote down) and the `aria-hidden` check didn't know the arrow
keys reach radios Tab skips. A first probe in Chromium 159 (about 30 pages) found:

- radios with the same non-empty `name` (case and spaces count) and the same form owner are one
  group: Tab lands on its checked radio, else on the first radio of the group Tab reaches
  (Shift+Tab: the last), and not on the others, even with other stops between them;
- a checked radio Tab can't land on (disabled, hidden, inert, `tabindex="-1"`, inside a closed
  `<details>` or a `<template>`) leaves the group as if nothing were checked;
- the form owner is the `<form>` named by the `form` attribute (a missing id or one that isn't a
  `<form>`: no owner at all, even inside a form), else the nearest `<form>` around it;
- from the group's stop, the arrow keys go round every radio of the group in page order,
  skipping disabled and hidden ones but not `tabindex="-1"` or `aria-hidden` ones.

Each case is a small page of three to seven parts in a row: a radio, a button, a checkbox sharing
a group's name, or a wrapper (`<form id="f..">`, `<div>`, `<div hidden>`, `<div inert>`,
`<div aria-hidden="true">`, `<fieldset disabled>`, a closed or open `<details>` with a summary,
or a `<template>`) holding one to three radios or a second wrapper (never a second `<form>`).
Each radio gets a name from a few (some differing only by case or a space, some empty or none),
sometimes `checked`, `disabled`, `hidden`, `inert`, a `tabindex`, a `form` attribute naming a
form written before it (or no form at all) and a `type` written another way. Editable content is
left out (Shift+Tab into it lands on the editable box first, which `tab_order` doesn't read).

For each page this records the ids Tab lands on from the top until it leaves the page, the ids
Shift+Tab lands on from the bottom, for each radio Tab landed on the ids `ArrowDown` reaches
from it (a fresh tab each time, since an arrow key checks the radio it lands on), which radios
are checked when the page loads, which ids `element.focus()` took, and the nearest element with
an id above each element (`DOM.getDocument`), so the tests can check this checker's HTML parser
builds the same page. Each page gets a fresh tab. A page Chromium gives no answer for within
`WAIT` seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("radio_groups_chromium.json")
SEED = 20270104
GENERATED = 300
WAIT = 5
MAX_TABS = 40

NAMES = ("g",) * 4 + ("h",) * 3 + ("G", "g ", "", None)
TYPES = ("radio",) * 12 + ("RADIO", "Radio", " radio")
TABINDEX = (None,) * 8 + ("0", "-1", "1", "2")
EXTRA = ("",) * 6 + (" checked",) * 3 + (" disabled", " hidden", " inert", ' checked="false"')
# (opening, closing); {id} the wrapper's id, {s} a second id
WRAPS = (
    ('<div id="{id}">', "</div>"),
    ('<div hidden id="{id}">', "</div>"),
    ('<div inert id="{id}">', "</div>"),
    ('<div aria-hidden="true" id="{id}">', "</div>"),
    ('<fieldset disabled id="{id}">', "</fieldset>"),
    ('<details id="{id}"><summary id="{s}">s</summary>', "</details>"),
    ('<details open id="{id}"><summary id="{s}">s</summary>', "</details>"),
    ('<template id="{id}">', "</template>"),
)

HAND = [
    # the limit 0.5.318 wrote down: one Tab stop per group
    '<input type="radio" name="g" id="t1"><input type="radio" name="g" id="t2"><input type="radio" name="g" id="t3"><button id="b1">b</button>',
    '<input type="radio" name="g" id="t1"><input type="radio" name="g" id="t2" checked><input type="radio" name="g" id="t3"><button id="b1">b</button>',
    # other stops between them don't split the group
    '<input type="radio" name="g" id="t1"><button id="b1">b</button><input type="radio" name="g" id="t2">',
    # no name, or an empty one: each radio its own group; name case and spaces count
    '<input type="radio" id="t1"><input type="radio" id="t2"><input type="radio" name="" id="t3"><input type="radio" name="" id="t4">',
    '<input type="radio" name="g" id="t1"><input type="radio" name="G" id="t2"><input type="radio" name="g " id="t3">',
    # a checked radio Tab can't land on leaves the group unchecked; the last checked wins
    '<input type="radio" name="g" id="t1"><input type="radio" name="g" id="t2" checked disabled><input type="radio" name="g" id="t3">',
    '<input type="radio" name="g" id="t1"><input type="radio" name="g" id="t2" checked tabindex="-1"><input type="radio" name="g" id="t3">',
    '<input type="radio" name="g" id="t1" checked><input type="radio" name="g" id="t2" checked><input type="radio" name="g" id="t3">',
    '<input type="radio" name="g" id="t1" checked><input type="radio" name="g" id="t2" checked disabled><input type="radio" name="g" id="t3">',
    # form owners: nearest form, the form attribute, a form attribute naming no form
    '<form id="f1"><input type="radio" name="g" id="t1"></form><form id="f2"><input type="radio" name="g" id="t2"></form>',
    '<form id="f1"><input type="radio" name="g" id="t1"></form><input type="radio" name="g" id="t2" form="f1"><input type="radio" name="g" id="t3">',
    '<form id="f1"><input type="radio" name="g" id="t1" form="nope"><input type="radio" name="g" id="t2"></form><input type="radio" name="g" id="t3">',
    '<div id="w1"></div><input type="radio" name="g" id="t1" form="w1"><input type="radio" name="g" id="t2">',
    # positive tabindex: the group's first stop in Tab's order, not in the page's
    '<input type="radio" name="g" id="t1"><button id="b1">b</button><input type="radio" name="g" id="t2" tabindex="1"><input type="radio" name="g" id="t3" tabindex="1">',
    # the arrow keys reach tabindex="-1" and aria-hidden radios, not disabled or hidden ones
    '<input type="radio" name="g" id="t1"><input type="radio" name="g" id="t2" disabled><input type="radio" name="g" id="t3" tabindex="-1">'
    '<div hidden id="w1"><input type="radio" name="g" id="t4"></div><div aria-hidden="true" id="w2"><input type="radio" name="g" id="t5"></div>'
    '<div inert id="w3"><input type="radio" name="g" id="t6"></div><input type="radio" name="g" id="t7">',
    # a group with no Tab stop: nothing to arrow from
    '<input type="radio" name="g" id="t1" tabindex="-1"><input type="radio" name="g" id="t2" tabindex="-1"><button id="b1">b</button>',
    # type read as one word, any case; a checkbox with the group's name isn't in it
    '<input type="RADIO" name="g" id="t1"><input type="Radio" name="g" id="t2"><input type=" radio" name="g" id="t3">',
    '<input type="radio" name="g" id="t1"><input type="checkbox" name="g" id="t2"><input type="radio" name="g" id="t3">',
    # checked in a closed details or a template doesn't count
    '<input type="radio" name="g" id="t1"><details id="w1"><summary id="w2">s</summary><input type="radio" name="g" id="t2" checked></details>',
    '<input type="radio" name="g" id="t1"><template id="w1"><input type="radio" name="g" id="t2" checked></template><input type="radio" name="g" id="t3">',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]
        forms: list[str] = []

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        def radio() -> str:
            name = rng.choice(NAMES)
            ti = rng.choice(TABINDEX)
            r = rng.random()
            form = ""
            if forms and r < 0.15:
                form = f' form="{rng.choice(forms)}"'   # only forms already written
            elif r < 0.2:
                form = ' form="nope"'
            return (f'<input type="{rng.choice(TYPES)}"' + ("" if name is None else f' name="{name}"')
                    + f' id="{nid("t")}"' + ("" if ti is None else f' tabindex="{ti}"')
                    + rng.choice(EXTRA) + form + ">")

        def part(depth: int, in_form: bool) -> str:
            r = rng.random()
            if r < 0.45 or depth >= 2:
                return radio()
            if r < 0.55:
                return f'<button id="{nid("b")}">b</button>'
            if r < 0.6:
                return f'<input type="checkbox" name="{rng.choice(("g", "h"))}" id="{nid("c")}">'
            if not in_form and depth == 0 and r < 0.75:
                fid = nid("f")
                inner = "".join(part(depth + 1, True) for _k in range(rng.randint(1, 3)))
                forms.append(fid)
                return f'<form id="{fid}">{inner}</form>'
            o, c = rng.choice(WRAPS)
            inner = "".join(part(depth + 1, in_form) for _k in range(rng.randint(1, 3)))
            return o.format(id=nid("w"), s=nid("w")) + inner + c

        out.append("".join(part(0, False) for _p in range(rng.randint(3, 7))))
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
            stack.append((k, up if me is None else me))
    return parents


FOCUS = """() => Array.from(document.querySelectorAll('[id]')).map(e => {
  e.focus(); const got = document.activeElement === e; if (got) e.blur(); return [e.id, got];
})"""
CHECKED = "() => Array.from(document.querySelectorAll('input:checked')).map(e => e.id)"
WHERE = """() => { const e = document.activeElement;
  return !e || e === document.body ? null : (e.id || ('<' + e.tagName.toLowerCase() + '>')); }"""


async def _keys(page, key: str, most: int) -> list[str]:
    seq: list[str] = []
    for _ in range(most):
        await page.keyboard.press(key)
        got = await page.evaluate(WHERE)
        if got is None:
            break
        seq.append(got)
    return seq


async def _run() -> dict:
    from playwright.async_api import async_playwright
    every = cases()
    results = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()

        async def load(html):
            page = await browser.new_page()
            await asyncio.wait_for(page.set_content(
                f'<!DOCTYPE html><html lang="en"><head><title>t</title></head><body>{html}</body></html>'), WAIT)
            return page

        for html in every:
            pages = []
            try:
                page = await load(html)
                pages.append(page)
                cdp = await page.context.new_cdp_session(page)
                doc = await asyncio.wait_for(cdp.send("DOM.getDocument", {"depth": -1, "pierce": False}), WAIT)
                checked = await page.evaluate(CHECKED)
                tabs = await asyncio.wait_for(_keys(page, "Tab", MAX_TABS), WAIT * 4)
                focus = dict(await asyncio.wait_for(page.evaluate(FOCUS), WAIT))
                page = await load(html)
                pages.append(page)
                back = await asyncio.wait_for(_keys(page, "Shift+Tab", MAX_TABS), WAIT * 4)
                arrows = {}
                for stop in tabs:
                    is_radio = await page.evaluate(
                        "(i) => { const e = document.getElementById(i); return !!e && e.type === 'radio'; }", stop)
                    if not is_radio:
                        continue
                    page = await load(html)
                    pages.append(page)
                    await page.evaluate("(i) => document.getElementById(i).focus()", stop)
                    arrows[stop] = await asyncio.wait_for(_keys(page, "ArrowDown", 12), WAIT * 4)
                results.append({"tabs": tabs, "back": back, "arrows": arrows, "checked": checked,
                                "focus": focus, "parents": _dom(doc)})
            except asyncio.TimeoutError:
                results.append(None)
            for p in pages:
                await p.close()
        version = browser.version
        await browser.close()
    return {"chromium": version, "results": results, "cases": every}


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    got = asyncio.run(_run())
    out = [{"id": f"p{i}", "html": h, "chromium": got["results"][i]} for i, h in enumerate(got["cases"])]
    data = {"generator": "tests/make_radio_groups_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['focus']) for c in done)} elements, "
          f"{sum(len(c['chromium']['tabs']) for c in done)} Tab stops, "
          f"{sum(len(c['chromium']['arrows']) for c in done)} arrow walks, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
