"""Write `tests/none_names_chromium.json`: what Chromium does with an element whose role is
`none` or `presentation` and which also has a name attribute (`aria-label`, `aria-labelledby`).

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_none_names_chromium.py

Not a test (pytest skips this file); `tests/test_aria_none_names.py` replays the answers with no
browser needed. ARIA lists `aria-label` and `aria-labelledby` as prohibited on `none` and
`presentation`, and until 0.5.321 `aria_check` said so with "(screen readers ignore it there)".
0.5.316 wrote down that Chromium contradicts that. A first probe in Chromium 159 (about 90 pages)
found:

- an `aria-label` or `aria-labelledby` attribute at all (even empty, only spaces, or naming an id
  that isn't on the page) undoes `role="none"`: the element keeps its own role (`<ul>` a list,
  `<nav>` navigation, `<h2>` a heading, `<div>` generic);
- when the label holds text (or names an id that is there), Chromium uses it as the name, so it
  isn't ignored at all; an empty one leaves the name to the element's content as usual;
- a `<section>` comes back as a region only when the label gives it a name; otherwise generic.

Each case is a small page holding one to three targets (`id="t.."`): a tag (a list, a landmark,
a heading, an image, a table, a paragraph, a button, a link, a plain `<div>` or `<span>`, ...),
a role (`none`, `presentation`, in capitals, or after or before another word such as
`region none` or `foo none`), a name attribute or none, and sometimes focus, `aria-describedby`
or `aria-roledescription`; and a `<p id="L">` that `aria-labelledby="L"` names. For each element
with an id this records Chromium's role and name (`Accessibility.getFullAXTree`; an element
marked ignored or left out is role `"none"`, name `null`) and its parent element's id in
Chromium's DOM (`DOM.getDocument`), so the tests can check this checker's HTML parser builds the
same page. A page Chromium gives no answer for within `WAIT` seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("none_names_chromium.json")
SEED = 20270105
GENERATED = 300
WAIT = 5
GIF = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"

# a tag around `{a}` (the attributes) and some content; `{k}` is a child's id
TAGS = ('<ul{a}><li id="{k}">x</li></ul>', '<ol{a}><li id="{k}">x</li></ol>', '<nav{a}>n</nav>',
        '<div{a}>d</div>', '<span{a}>s</span>', '<h2{a}>h</h2>', f'<img alt="pic" src="{GIF}"{{a}}>',
        f'<img alt="" src="{GIF}"{{a}}>', '<table{a}><tr><td id="{k}">c</td></tr></table>',
        '<section{a}>s</section>', '<p{a}>p</p>', '<button{a}>b</button>', '<a href="#x"{a}>l</a>',
        '<a{a}>l</a>', '<article{a}>a</article>', '<aside{a}>a</aside>', '<form{a}>f</form>',
        '<main{a}>m</main>', '<input type="text"{a}>', '<header{a}>h</header>')
ROLES = (' role="none"',) * 3 + (' role="presentation"',) * 2 + (
    ' role="NONE"', ' role="foo none"', ' role="region none"', ' role="form none"', ' role="none region"',
    ' role=" none "')
NAMES = ("",) * 2 + (' aria-label="Lbl"',) * 3 + (
    ' aria-label=""', ' aria-label=" "', ' aria-label="&#160;"', ' aria-labelledby="L"', ' aria-labelledby="L"',
    ' aria-labelledby="zz"', ' aria-labelledby="zz L"', ' aria-labelledby=""', ' aria-label="Lbl" aria-labelledby="L"',
    ' aria-labeledby="L"', ' title="T"', ' ARIA-LABEL="Lbl"')
EXTRA = ("",) * 6 + (' tabindex="0"', ' tabindex="-1"', ' aria-describedby="L"', ' aria-roledescription="x"')

HAND = [
    # the case 0.5.316 wrote down: the name is what brings the list back
    '<ul role="none" aria-label="Lbl" id="t1"><li id="k1">x</li></ul>',
    '<ul role="presentation" aria-labelledby="L" id="t1"><li id="k1">x</li></ul>',
    '<ul role="none" id="t1"><li id="k1">x</li></ul>',
    # any label undoes it, even an empty one or one naming a missing id
    '<nav role="none" aria-label="Lbl" id="t1">n</nav>',
    '<nav role="none" aria-label="" id="t1">n</nav>',
    '<nav role="none" aria-label=" " id="t1">n</nav>',
    '<nav role="none" aria-labelledby="zz" id="t1">n</nav>',
    '<div role="none" aria-label="Lbl" id="t1">d</div>',
    '<h2 role="none" aria-label="Lbl" id="t1">h</h2>',
    '<h2 role="none" aria-label="" id="t1">h</h2>',
    # a section needs the name to be a region
    '<section role="none" aria-label="Lbl" id="t1">s</section>',
    '<section role="none" aria-labelledby="zz" id="t1">s</section>',
    f'<img alt="pic" role="none" aria-label="Lbl" src="{GIF}" id="t1">',
    '<table role="none" aria-label="Lbl" id="t1"><tr><td id="k1">c</td></tr></table>',
    '<button role="none" aria-label="Lbl" id="t1">b</button>',
    # a role word passed over for want of a name, then none
    '<nav role="region none" aria-labelledby="zz" id="t1">n</nav>',
    '<nav role="form none" aria-label=" " id="t1">n</nav>',
    '<nav role="foo none" aria-label="Lbl" id="t1">n</nav>',
    # Unicode space is a name to Chromium
    '<nav role="none" aria-label="&#160;" id="t1">n</nav>',
    '<div role="none" title="T" id="t1">d</div>',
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
            attrs = f"{rng.choice(ROLES)}{rng.choice(NAMES)}{rng.choice(EXTRA)} id=\"{nid('t')}\""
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
    data = {"generator": "tests/make_none_names_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
