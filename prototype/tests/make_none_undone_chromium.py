"""Write `tests/none_undone_chromium.json`: what Chromium does with an element whose role is
`none` or `presentation` when something other than a label with text undoes it.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_none_undone_chromium.py

Not a test (pytest skips this file); `tests/test_aria_none_undone.py` replays the answers with no
browser needed. 0.5.321 wrote down that "a blank label (`aria-label=""`) also undoes
`role="none"` in Chromium, silently, and the checker still says nothing about it". A first probe
in Chromium 159 (216 pages: eight tags, 27 attributes) found:

- every attribute in `aria_check._UNDOES_NONE` undoes `role="none"` even when it is empty
  (`aria-label=""`, `aria-labelledby=" "`, `aria-describedby=""`, `aria-live=""`, ...): the
  element keeps its own role (`<nav>` navigation, `<h2>` a heading, `<table>` a table);
- so does focus (`tabindex="0"`, `tabindex="-1"`, `contenteditable`), but not `tabindex=""` or
  `tabindex="x"`, and not on a `disabled` button, which Chromium doesn't focus even with a
  `tabindex` (there `role="none"` holds);
- `aria-hidden`, `aria-disabled`, `aria-invalid`, `aria-haspopup` and `title=""` don't undo it;
- a `<button>` or a link with `href` stays itself whatever is on it.

Each case is a small page holding one to three targets (`id="t.."`): a tag (a list, a landmark,
a heading, a table, a paragraph, a button or other control, some of them `disabled` or inside a
`<fieldset disabled>`, a link, a plain `<div>` or `<span>`, ...), a role (`none`, `presentation`,
in capitals, or after or before another word), and zero to two attributes from the ones that
undo `none` (empty or not), the ones that don't, focus, or a label with text. A `<p id="L">` is
there for the ones that name an id. For each element with an id this records Chromium's role
and name (`Accessibility.getFullAXTree`; an element marked ignored or left out is role `"none"`,
name `null`) and its parent element's id in Chromium's DOM (`DOM.getDocument`), so the tests can
check this checker's HTML parser builds the same page. A page Chromium gives no answer for within
`WAIT` seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("none_undone_chromium.json")
SEED = 20270101
GENERATED = 300
WAIT = 5
GIF = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"

# a tag around `{a}` (the attributes) and some content; `{k}` is a child's id
TAGS = ('<ul{a}><li id="{k}">x</li></ul>', '<nav{a}>n</nav>', '<div{a}>d</div>', '<span{a}>s</span>',
        '<h2{a}>h</h2>', '<table{a}><tr><td id="{k}">c</td></tr></table>', '<section{a}>s</section>',
        '<p{a}>p</p>', '<button{a}>b</button>', '<button disabled{a}>b</button>',
        '<input type="text"{a}>', '<input type="checkbox" disabled{a}>', '<select{a}><option>o</option></select>',
        '<textarea disabled{a}></textarea>', '<a href="#x"{a}>l</a>', '<a{a}>l</a>', '<aside{a}>a</aside>',
        '<article{a}>a</article>', '<main{a}>m</main>', '<header{a}>h</header>',
        f'<img alt="pic" src="{GIF}"{{a}}>', f'<img alt="" src="{GIF}"{{a}}>',
        '<fieldset disabled><button{a}>b</button></fieldset>',
        '<fieldset disabled><legend><button{a}>b</button></legend></fieldset>',
        '<details open><summary{a}>s</summary>d</details>', '<li{a}>x</li>')
ROLES = (' role="none"',) * 4 + (' role="presentation"',) * 3 + (
    ' role="NONE"', ' role="foo none"', ' role="region none"', ' role="none region"', ' role=" none "')
UNDO = ("aria-atomic", "aria-busy", "aria-controls", "aria-current", "aria-describedby", "aria-description",
        "aria-details", "aria-flowto", "aria-keyshortcuts", "aria-label", "aria-labeledby", "aria-labelledby",
        "aria-live", "aria-owns", "aria-relevant", "aria-roledescription", "aria-braillelabel",
        "aria-brailleroledescription")
VALUES = {"aria-atomic": "true", "aria-busy": "false", "aria-controls": "L", "aria-current": "page",
          "aria-describedby": "L", "aria-description": "D", "aria-details": "L", "aria-flowto": "L",
          "aria-keyshortcuts": "Alt+X", "aria-label": "Lbl", "aria-labeledby": "L", "aria-labelledby": "L",
          "aria-live": "polite", "aria-owns": "zz", "aria-relevant": "text", "aria-roledescription": "R",
          "aria-braillelabel": "B", "aria-brailleroledescription": "BR"}
NOT_UNDO = (' aria-hidden="false"', ' aria-disabled="true"', ' aria-invalid="true"', ' aria-haspopup="true"',
            ' aria-errormessage="L"', ' aria-dropeffect="copy"', ' aria-grabbed="false"', ' title=""',
            ' data-x="1"', ' aria-foo="1"', ' tabindex=""', ' tabindex="x"', ' contenteditable="false"')
FOCUS = (' tabindex="0"', ' tabindex="-1"', ' tabindex="0abc"', ' contenteditable', ' contenteditable="true"',
         ' contenteditable="plaintext-only"')


def _one(rng: random.Random) -> str:
    pick = rng.random()
    if pick < 0.45:
        a = rng.choice(UNDO)
        return f' {a}=""' if rng.random() < 0.5 else (f' {a}=" "' if rng.random() < 0.3 else f' {a}="{VALUES[a]}"')
    if pick < 0.75:
        return rng.choice(NOT_UNDO)
    if pick < 0.95:
        return rng.choice(FOCUS)
    return ' disabled'


HAND = [
    # the case 0.5.321 wrote down: a blank label undoes none, with nothing said
    '<nav role="none" aria-label="" id="t1">n</nav>',
    '<h2 role="presentation" aria-labelledby="" id="t1">h</h2>',
    '<ul role="none" aria-label=" " id="t1"><li id="k1">x</li></ul>',
    # other attributes Chromium counts, empty or not
    '<nav role="none" aria-describedby="L" id="t1">n</nav>',
    '<table role="none" aria-live="" id="t1"><tr><td id="k1">c</td></tr></table>',
    '<h2 role="none" aria-busy="false" id="t1">h</h2>',
    '<nav role="none" aria-roledescription="" id="t1">n</nav>',
    # focus
    '<h2 role="none" tabindex="-1" id="t1">h</h2>',
    '<nav role="none" contenteditable id="t1">n</nav>',
    '<button role="none" id="t1">b</button>',
    '<a href="#x" role="none" id="t1">l</a>',
    # a disabled control isn't focused, so none holds there
    '<button disabled role="none" id="t1">b</button>',
    '<button disabled role="none" tabindex="0" id="t1">b</button>',
    '<fieldset disabled><input role="none" id="t1"></fieldset>',
    '<fieldset disabled><legend><button role="none" id="t1">b</button></legend></fieldset>',
    # attributes Chromium doesn't count
    '<nav role="none" aria-hidden="false" id="t1">n</nav>',
    '<h2 role="none" aria-disabled="true" tabindex="" id="t1">h</h2>',
    # a none reached over an unnamed region sticks
    '<nav role="region none" aria-describedby="L" id="t1">n</nav>',
    # a label with text: aria-v20's message, not this one
    '<nav role="none" aria-label="Lbl" aria-describedby="L" id="t1">n</nav>',
    '<div role="none" aria-label="" id="t1">d</div>',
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
            extra = "".join(_one(rng) for _e in range(rng.choice((0, 1, 1, 1, 2))))
            attrs = f"{rng.choice(ROLES)}{extra} id=\"{nid('t')}\""
            parts.append(rng.choice(TAGS).replace("{a}", attrs).replace("{k}", nid("k")))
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
    data = {"generator": "tests/make_none_undone_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
