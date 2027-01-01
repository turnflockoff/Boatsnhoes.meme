"""Write `tests/ua_hidden_chromium.json`: what Chromium shows or hides when the browser's own
stylesheet hides an element (the `hidden` attribute, a `<dialog>` without `open`, a `<datalist>`)
and a `style` attribute sets `display`, and what role it gives an `<option>` or `<optgroup>` with
`role="none"` inside a `<select>`.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_ua_hidden_chromium.py

Not a test (pytest skips this file); `tests/test_aria_ua_hidden.py` replays the answers with no
browser needed. 0.5.324 wrote down that "a closed `<dialog>` is left out of Chromium's tree while
the checker says `dialog`; an `<option>`/`<optgroup>` with `role="none" tabindex="-1"` is hidden
by Chromium but kept here". First probes in Chromium 159 (about 150 pages) found:

- a `<dialog>` without `open`, and a `<datalist>`, are left out with everything inside, like the
  `hidden` attribute, because the browser's stylesheet gives them `display: none`;
- so a `display` in the `style` attribute shows any of them again, with any value CSS accepts
  except `none` and `revert-layer` (and `revert`, for the dialog and the datalist); an invalid
  value (`bogus`, `'block'`, `bl/**/ock`, `run-in`) doesn't; the last valid one wins, and
  `!important` beats the rest;
- an `<option>` or `<optgroup>` inside a drop-down `<select>` (no `multiple`, `size` 1 or less)
  never takes focus, so `tabindex` or `contenteditable` doesn't undo its `role="none"`, while
  `aria-live`, `aria-label` and the other global attributes still do; in a list box the same
  holds only for a disabled option, a disabled optgroup or an option inside one;
- `hidden="until-found"` (exactly, any letter case) keeps the element itself and leaves out what
  it holds, but only when it draws a block-like box (block, inline-block, flex, grid, list item,
  table cell), from its tag or from `display` in `style`; an inline `<span>`, `display: contents`
  or `inline` keeps its contents;
- an `<optgroup>` in a drop-down `<select role="listbox">` or `role="menu"` is left out, even
  with `role="group"` (recorded by hand, not modelled);
- a `<select>` is a list box when `size`, read with HTML's integer rules, is above 1 (`" 2"`,
  `"+2"` and `"2x"` count).

Each case is a small page holding one to three parts. A "hider" part is a `<dialog>`,
`<datalist>`, `<div>`, `<span>` or named `<section>` (`id="h.."`) with or without `open` or a
`hidden` attribute and zero to two `display` declarations in `style` (valid or not, sometimes
`!important`, sometimes with a comment, an escape or capitals), holding a `<p>` or a `<button>`
target (`id="t.."`). A "select" part is a `<select>` (drop-down or list box, sometimes disabled, never `role="listbox"`,
sometimes in a `<fieldset disabled>`) holding options and optgroups as targets, with a role word
and zero to two attributes (focus, a global attribute, `disabled`, or one that does nothing). For
each element with an id this records Chromium's role and name and its parent element's id, as
`make_tag_roles_chromium.py` does. A page Chromium gives no answer for within `WAIT` seconds is
recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from make_tag_roles_chromium import WAIT, _answers, _dom  # noqa: E402

OUT = Path(__file__).with_name("ua_hidden_chromium.json")
SEED = 20270104
GENERATED = 300

HIDERS = ("dialog", "dialog", "datalist", "div", "span", "section")
HIDDEN = ("",) * 5 + (" hidden", ' hidden=""', ' hidden="hidden"', ' hidden="until-found"',
                      ' hidden="UNTIL-FOUND"', ' hidden="until-found "')
OPEN = ("", "", " open", ' open=""', " OPEN")
DISPLAYS = ("block", "none", "inline", "contents", "flex", "grid", "inline-block", "flow-root",
            "table", "table-cell", "ruby", "math", "-webkit-box", "initial", "unset", "inherit",
            "revert", "revert-layer", "block flow", "inline flex", "flex inline", "inline list-item",
            "block block", "none block", "bogus", "run-in", "grid-lanes", "'block'", "", "bl/**/ock",
            "bl\\ock", "BLOCK", "None", "block}")
INNER = ('<p id="{t}">x</p>', '<button id="{t}">b</button>', '<p id="{t}">x</p><p>y</p>')
SELECTS = ("", "", " multiple", ' size="1"', ' size="2"', ' size=" 3"', ' size="+2"', ' size="2x"',
           ' size="0"', ' size="-3"', ' role="combobox"', " disabled", " multiple disabled",
           ' aria-label="S"')
OPT_ROLES = ("",) * 3 + (' role="none"',) * 4 + (' role="presentation"', ' role="foo none"',
                                                  ' role="foo"', ' role="generic"', ' role="region none"')
OPT_EXTRA = (' tabindex="-1"', ' tabindex="-1"', ' tabindex="0"', " contenteditable", ' aria-live="polite"',
             ' aria-label="Lbl"', ' aria-describedby="L"', " disabled", ' data-x="1"', ' class="c"')


HAND = [
    # a closed dialog and a datalist are hidden with what they hold; an open dialog isn't
    '<dialog id="h1"><p id="t1">x</p></dialog>',
    '<dialog open id="h1"><p id="t1">x</p></dialog>',
    '<dialog role="none" tabindex="-1" id="h1"><p id="t1">x</p></dialog>',
    '<dialog open role="none" tabindex="-1" id="h1"><p id="t1">x</p></dialog>',
    '<dialog aria-label="D" tabindex="0" id="h1"><button id="t1">b</button></dialog>',
    '<datalist id="h1"><p id="t1">x</p></datalist>',
    '<dialog open hidden id="h1"><p id="t1">x</p></dialog>',
    # a display in style shows them again, unless it's none, revert or revert-layer
    '<dialog style="display:block" id="h1"><p id="t1">x</p></dialog>',
    '<dialog style="display: contents" id="h1"><p id="t1">x</p></dialog>',
    '<dialog style="display:revert" id="h1"><p id="t1">x</p></dialog>',
    '<dialog style="display:revert-layer" id="h1"><p id="t1">x</p></dialog>',
    '<datalist style="display:block" id="h1"><p id="t1">x</p></datalist>',
    '<div hidden style="display:block" id="h1"><p id="t1">x</p></div>',
    '<div hidden style="display:revert" id="h1"><p id="t1">x</p></div>',
    '<div hidden style="display:revert-layer" id="h1"><p id="t1">x</p></div>',
    # the last valid one wins, !important beats the rest, invalid ones are skipped
    '<div style="display:none;display:block" id="h1"><p id="t1">x</p></div>',
    '<div style="display:block;display:none" id="h1"><p id="t1">x</p></div>',
    '<div style="display:none;display:bogus" id="h1"><p id="t1">x</p></div>',
    '<div hidden style="display:block !important;display:none" id="h1"><p id="t1">x</p></div>',
    '<div style="display:none !important;display:block" id="h1"><p id="t1">x</p></div>',
    '<div hidden style="display:bl/**/ock" id="h1"><p id="t1">x</p></div>',
    '<div hidden style="dis\\play:bl\\ock" id="h1"><p id="t1">x</p></div>',
    '<div hidden style="display:\'block\'" id="h1"><p id="t1">x</p></div>',
    '<div hidden style="DISPLAY : Block" id="h1"><p id="t1">x</p></div>',
    # hidden="until-found" keeps the element and hides what a block-like box holds; with a space
    # after it, it's the plain hidden attribute
    '<div hidden="until-found" id="h1"><p id="t1">x</p></div>',
    '<div hidden="Until-Found" id="h1"><p id="t1">x</p></div>',
    '<div hidden="until-found " id="h1"><p id="t1">x</p></div>',
    '<section aria-label="S" hidden="until-found" id="h1"><button id="t1">b</button></section>',
    '<section aria-label="S" hidden="until-found" style="display:contents" id="h1"><p id="t1">x</p></section>',
    '<section aria-label="S" hidden="until-found" style="display:inline" id="h1"><p id="t1">x</p></section>',
    '<section aria-label="S" hidden="until-found" style="display:flex" id="h1"><p id="t1">x</p></section>',
    '<section aria-label="S" hidden="until-found" style="display:none" id="h1"><p id="t1">x</p></section>',
    '<span hidden="until-found" id="h1"><button id="t1">b</button></span>',
    '<span hidden="until-found" style="display:inline-block" id="h1"><button id="t1">b</button></span>',
    '<span hidden="until-found" style="display:inherit" id="h1"><button id="t1">b</button></span>',
    '<ul><li hidden="until-found" id="t1"><button id="t2">b</button></li></ul>',
    # in a drop-down select, focus doesn't undo role="none" on an option; a global attribute does
    '<select><option role="none" tabindex="-1" id="t1">o</option></select>',
    '<select><option role="none" contenteditable id="t1">o</option></select>',
    '<select><option role="none" aria-live="polite" id="t1">o</option></select>',
    '<select><option role="none" aria-label="Lbl" id="t1">o</option></select>',
    '<select><optgroup label="g" role="none" tabindex="-1" id="t1"><option id="t2">o</option></optgroup></select>',
    '<select role="listbox"><option role="none" tabindex="-1" id="t1">o</option></select>',
    '<select size="0"><option role="none" tabindex="-1" id="t1">o</option></select>',
    # in a list box, it does, except on a disabled option or optgroup
    '<select multiple><option role="none" tabindex="-1" id="t1">o</option></select>',
    '<select size="2"><option role="none" tabindex="-1" id="t1">o</option></select>',
    '<select size=" 2"><option role="none" tabindex="-1" id="t1">o</option></select>',
    '<select multiple><option disabled role="none" tabindex="-1" id="t1">o</option></select>',
    '<select multiple><optgroup disabled label="g" id="t1"><option role="none" tabindex="-1" id="t2">o</option></optgroup></select>',
    '<select multiple disabled><option role="none" tabindex="-1" id="t1">o</option></select>',
    '<fieldset disabled><select multiple><option role="none" tabindex="-1" id="t1">o</option></select></fieldset>',
    # outside a select the option takes focus
    '<option role="none" tabindex="-1" id="t1">o</option>',
    '<div role="listbox"><option role="none" tabindex="-1" id="t1">o</option></div>',
    # how a select's size is read
    '<select size=" 2" id="t1"><option>o</option></select>',
    '<select size="2x" id="t1"><option>o</option></select>',
    '<select size="-3" id="t1"><option>o</option></select>',
    # not modelled (see the test): an optgroup in a drop-down select with role="listbox" or "menu"
    '<select role="listbox"><optgroup label="g" id="t1"><option id="t2">o</option></optgroup></select>',
    '<select role="menu"><optgroup label="g" role="group" id="t1"><option id="t2">o</option></optgroup></select>',
]


def _style(rng: random.Random) -> str:
    decls = []
    for _d in range(rng.choice((0, 1, 1, 1, 2))):
        name = rng.choice(("display", "display", "display", "DISPLAY", "dis\\play", "color"))
        value = "red" if name == "color" else rng.choice(DISPLAYS)
        if rng.random() < 0.15:
            value += rng.choice((" !important", "!important", " ! IMPORTANT"))
        if rng.random() < 0.1:
            value += " /*c*/"
        decls.append(f"{name}{rng.choice((':', ': ', ' : '))}{value}")
    return f' style="{";".join(decls)}"' if decls else ""


def _hider(rng: random.Random, nid) -> str:
    tag = rng.choice(HIDERS)
    attrs = rng.choice(HIDDEN) + _style(rng)
    if tag == "dialog":
        attrs = rng.choice(OPEN) + attrs
    if tag == "section":
        attrs = ' aria-label="S"' + attrs
    inner = rng.choice(INNER).replace("{t}", nid("t"))
    return f"<{tag}{attrs} id=\"{nid('h')}\">{inner}</{tag}>"


def _opt_attrs(rng: random.Random, nid) -> str:
    extra = "".join(rng.choice(OPT_EXTRA) for _e in range(rng.choice((0, 1, 1, 2))))
    return f"{rng.choice(OPT_ROLES)}{extra} id=\"{nid('t')}\""


def _select(rng: random.Random, nid) -> str:
    kids = []
    for _k in range(rng.randint(1, 3)):
        if rng.random() < 0.3:
            kids.append(f'<optgroup label="g"{_opt_attrs(rng, nid)}><option{_opt_attrs(rng, nid)}>o</option></optgroup>')
        else:
            kids.append(f"<option{_opt_attrs(rng, nid)}>o</option>")
    sel = f"<select{rng.choice(SELECTS)}>{''.join(kids)}</select>"
    return f"<fieldset disabled>{sel}</fieldset>" if rng.random() < 0.1 else sel


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        n = [0]

        def nid(prefix: str) -> str:
            n[0] += 1
            return f"{prefix}{n[0]}"

        parts = [(_hider if rng.random() < 0.55 else _select)(rng, nid) for _p in range(rng.randint(1, 3))]
        out.append("".join(parts))
    return out


def cases() -> list[str]:
    return HAND + generated()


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
    data = {"generator": "tests/make_ua_hidden_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
