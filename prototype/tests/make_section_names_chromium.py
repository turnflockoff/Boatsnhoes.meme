"""Write `tests/section_names_chromium.json`: when Chromium reads a `<section>` tag as a region,
and what it calls a `<form>` tag.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_section_names_chromium.py

Not a test (pytest skips this file); `tests/test_aria_section_names.py` replays the answers with
no browser needed. Chromium's source (`ax_object.cc`, `DetermineRoleValue`: "Treat a named
<section> as role="region"") makes a `<section>` a region only when `IsNameFromAuthorAttribute()`:
the same name rule `tests/make_region_names_chromium.py` recorded for `role="region"` (an
`aria-label` holding anything but ASCII whitespace, a `title` attribute at all, an
`aria-labelledby` or `aria-labeledby` naming an id on the page), but with no exception for
`aria-roledescription`. Otherwise it is a section with no name, `generic` in the tree. A `<form>`
is always `kForm` (`ax_node_object.cc`: "Each platform decides how to expose named vs unnamed
forms"), so the tree says `form` named or not.

Each case is a small page holding a label (`<span id="lbl">`), an empty element
(`<span id="empty">`) and a few `<section>` and `<form>` elements, some inside each other, with
no role or a role Chromium may pass over to the tag (an unnamed `region`, a made-up word, `none`),
each with zero to two naming attributes drawn from both sides of the rule, sometimes made
focusable. For each element with an id this records Chromium's role
(`Accessibility.getFullAXTree`; an element left out or marked ignored is `"none"` when its role
there is none), the id of its parent element and its role attribute in Chromium's DOM
(`DOM.getDocument`), so the tests can check this checker's HTML parser builds the same page and
reads the same role text. A page Chromium gives no answer for within `WAIT` seconds is recorded
as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("section_names_chromium.json")
SEED = 20261230
GENERATED = 300
WAIT = 5

LABELS = (" ", "\t", "&#11;", "&#12;&#13;", "&#160;", "&#8195;", "&#133;", "&#8203;", "", "n", " n ")
REFS = ("lbl", "empty", "missing", "missing lbl", "", "LBL", "{self}")
NAMING = (
    [f' aria-label="{v}"' for v in LABELS]
    + [' title=""', " title", ' title=" "', ' title="t"']
    + [f' aria-labelledby="{v}"' for v in REFS]
    + [f' aria-labeledby="{v}"' for v in REFS]
    + [' aria-roledescription=""', ' aria-roledescription="zone"']
    + [' aria-describedby="lbl"', ' aria-description="d"', ' name="n"']
)
ROLES = (None, None, None, None, None, "region", "form", "foo", "none", "presentation", "region foo")
TAGS = ("section", "section", "form")

HAND = [
    # a title at all names a <section>, even an empty one
    '<section id="x">t</section>',
    '<section title="" id="x">t</section>',
    '<section title id="x">t</section>',
    '<section title=" " id="x">t</section>',
    # only ASCII whitespace makes an aria-label empty
    '<section aria-label=" " id="x">t</section>',
    '<section aria-label="&#11;" id="x">t</section>',
    '<section aria-label="&#160;" id="x">t</section>',
    '<section aria-label="&#8195;" id="x">t</section>',
    # an id on the page is enough, even an empty element; a missing id isn't
    '<span id="e"></span><section aria-labelledby="e" id="x">t</section>',
    '<section aria-labelledby="missing" id="x">t</section>',
    '<span id="lbl">L</span><section aria-labeledby="lbl" id="x">t</section>',
    # these don't name it, and aria-roledescription doesn't keep it (unlike role="region")
    '<section aria-roledescription="zone" id="x">t</section>',
    '<section aria-describedby="x" id="x">t</section>',
    '<section name="n" id="x">t</section>',
    '<section id="x"><h2>own heading</h2></section>',
    '<label for="x">L</label><section id="x">t</section>',
    '<section tabindex="0" id="x">t</section>',
    # a role Chromium passes over falls back to the tag, and the tag's rule
    '<section role="region" id="x">t</section>',
    '<section role="region" title="" id="x">t</section>',
    '<section role="region" aria-roledescription="zone" id="x">t</section>',
    '<section role="foo" title="" id="x">t</section>',
    '<section role="none" aria-label="n" id="x">t</section>',
    '<section role="none" title="t" id="x">t</section>',
    '<section role="none" tabindex="0" id="x">t</section>',
    # inside sectioning content and inside each other
    '<article><section title="" id="x">t</section></article>',
    '<section title="" id="o"><section id="x">t</section></section>',
    # a <form> is a form to Chromium's tree, named or not
    '<form id="x">t</form>',
    '<form title="" id="x">t</form>',
    '<form aria-label="n" id="x">t</form>',
    '<form aria-labelledby="missing" id="x">t</form>',
    '<form role="region" id="x">t</form>',
    '<form role="none" id="x">t</form>',
    '<form role="none" tabindex="0" id="x">t</form>',
    '<form role="foo" id="x">t</form>',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        body = ['<span id="lbl">label</span>', '<span id="empty"></span>']
        for k in range(rng.randint(2, 4)):
            eid = f"e{k + 1}"
            tag = rng.choice(TAGS)
            role = rng.choice(ROLES)
            attrs = "".join(rng.choice(NAMING) for _n in range(rng.choice((0, 1, 1, 1, 2))))
            if role is not None:
                attrs += f' role="{role}"'
            if rng.random() < 0.15:
                attrs += ' tabindex="0"'
            attrs = attrs.replace("{self}", eid)
            el = f'<{tag} id="{eid}"{attrs}>{eid}</{tag}>'
            if tag == "section" and body and rng.random() < 0.2:
                el = f'<{tag} id="{eid}"{attrs}>{body.pop()}</{tag}>'   # wrap the one before
            elif rng.random() < 0.1:
                el = f"<article>{el}</article>"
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
    data = {"generator": "tests/make_section_names_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
