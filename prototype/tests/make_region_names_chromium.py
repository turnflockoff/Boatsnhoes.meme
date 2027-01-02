"""Write `tests/region_names_chromium.json`: what counts as a name when Chromium decides whether
to keep `role="region"` or `role="form"`.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_region_names_chromium.py

Not a test (pytest skips this file); `tests/test_aria_region_names.py` replays the answers with
no browser needed. Chromium keeps `region` or `form` only when the page wrote a name for the
element itself, and otherwise goes on to the next word of the role attribute (or the tag's own
role). Its rule (`ax_object.cc`: `DetermineAriaRole`, `IsNameFromAuthorAttribute`,
`IsNameFromAriaAttribute`, `HasAriaLabelledbyElements`) is: an `aria-labelledby`, or the
misspelled `aria-labeledby`, naming at least one id on the page; an `aria-label` holding
anything but ASCII whitespace (space, tab, line feed, vertical tab, form feed, carriage return);
a `title` attribute at all, even an empty one; or an `aria-roledescription` attribute at all.
A `<label for>`, the element's own text and `aria-describedby` don't count. The hand-written
pages also record which attributes make `role="none"` give way to the tag's own role
(`DoesUndoRolePresentation`): Chromium's list leaves out eight that axe-core counts as global
(aria-hidden, aria-disabled, aria-invalid, aria-haspopup, aria-errormessage, aria-dropeffect,
aria-grabbed, aria-actions) and holds aria-labeledby.

Each case is a small page holding a label (`<span id="lbl">`), an empty element
(`<span id="empty">`) and a few elements whose role lists `region` or `form` in front of (or
behind) another word, each with zero to two of the attributes above, drawn from values that
sit on either side of the rule. For each element with an id this records Chromium's role
(`Accessibility.getFullAXTree`); an element Chromium leaves out of the tree or marks ignored is
recorded as `"none"` when its role there is none, and the id of its parent element and its
role attribute in Chromium's DOM (`DOM.getDocument`), so the tests can check this checker's
HTML parser builds the same page and reads the same role text. A page Chromium gives no
answer for within `WAIT` seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("region_names_chromium.json")
SEED = 20261229
GENERATED = 300
WAIT = 5

# aria-label values: ASCII whitespace (not a name) and characters Python's str.strip() also
# removes but Chromium keeps (a name)
LABELS = (" ", "\t", "&#10;", "&#11;", "&#12;", "&#13;", "  \t ", "&#160;", "&#8195;", "&#133;",
          "&#28;", "&#31;", "&#8203;", "&#12288;", "&#173;", "n", "", " n ")
REFS = ("lbl", "empty", "missing", "missing lbl", "", " ", "LBL", "{self}")
NAMING = (
    [f' aria-label="{v}"' for v in LABELS]
    + [' title=""', " title", ' title=" "', ' title="&#160;"', ' title="t"']
    + [f' aria-labelledby="{v}"' for v in REFS]
    + [f' aria-labeledby="{v}"' for v in REFS]
    + [' aria-roledescription=""', " aria-roledescription", ' aria-roledescription="zone"']
    + [' aria-describedby="lbl"', ' aria-details="lbl"', ' aria-description="d"', ' name="n"', ' alt="a"']
)
NEEDS = ("region", "form")
NEXT = ("list", "button", "group", "none", "presentation", "foo", "listitem", "navigation", "img")
TAGS = ("div", "div", "div", "span", "button", 'a href="#"', "li")

HAND = [
    # a title at all is a name, even an empty one
    '<div role="region list" title="" id="x"></div>',
    '<div role="form list" title id="x"></div>',
    '<div role="region list" title=" " id="x"></div>',
    # aria-roledescription at all keeps region and form, with no name
    '<div role="region list" aria-roledescription="" id="x"></div>',
    '<div role="form list" aria-roledescription id="x"></div>',
    '<div role="region" aria-roledescription="zone" id="x">x</div>',
    '<button role="form none" aria-roledescription="r" id="x">b</button>',
    # the misspelled aria-labeledby counts when an id it names is on the page
    '<span id="lbl">L</span><div role="region list" aria-labeledby="lbl" id="x"></div>',
    '<div role="region list" aria-labeledby="missing" id="x"></div>',
    '<span id="lbl">L</span><div role="region list" aria-labelledby="missing" aria-labeledby="lbl" id="x"></div>',
    # only ASCII whitespace makes an aria-label empty
    '<div role="region list" aria-label="&#160;" id="x"></div>',
    '<div role="region list" aria-label="&#8195;" id="x"></div>',
    '<div role="region list" aria-label="&#133;" id="x"></div>',
    '<div role="region list" aria-label="&#28;" id="x"></div>',
    '<div role="region list" aria-label="&#11;" id="x"></div>',
    '<div role="region list" aria-label="&#12;&#13;&#9;&#10; " id="x"></div>',
    # an id on the page is enough, even an empty element or the element itself
    '<span id="e"></span><div role="region list" aria-labelledby="e" id="x"></div>',
    '<div role="region list" aria-labelledby="x" id="x"></div>',
    # these don't name it
    '<label for="x">L</label><div role="region list" id="x">text</div>',
    '<div role="region list" id="x">own text</div>',
    '<div role="region list" aria-describedby="x" id="x"></div>',
    '<span id="lbl">L</span><div role="region list" aria-labelledby="LBL" id="x"></div>',
    # with no word after it, the tag's own role
    '<div role="region" title="" id="x"></div>',
    '<div role="region" id="x"></div>',
    '<ul><li role="form" title="" id="x">x</li></ul>',
    '<ul><li role="form" id="x">x</li></ul>',
    # role="none" gives way to the tag's own role only for focus or Chromium's global attributes:
    # not these eight, which axe-core counts
    '<ul><li role="none" aria-hidden="false" id="x">x</li></ul>',
    '<ul><li role="none" aria-disabled="true" id="x">x</li></ul>',
    '<ul><li role="none" aria-invalid="true" id="x">x</li></ul>',
    '<ul><li role="none" aria-haspopup="true" id="x">x</li></ul>',
    '<span id="lbl">L</span><ul><li role="none" aria-errormessage="lbl" id="x">x</li></ul>',
    '<ul><li role="none" aria-dropeffect="copy" id="x">x</li></ul>',
    '<h2 role="presentation" aria-grabbed="true" id="x">x</h2>',
    '<span id="lbl">L</span><h2 role="presentation" aria-actions="lbl" id="x">x</h2>',
    # but these, and the misspelled aria-labeledby, even naming no id on the page
    '<ul><li role="none" aria-labeledby="missing" id="x">x</li></ul>',
    '<h2 role="presentation" aria-description="d" id="x">x</h2>',
    '<ul><li role="none" aria-braillelabel="b" id="x">x</li></ul>',
    '<ul><li role="none" aria-label="" id="x">x</li></ul>',
    '<ul><li role="none" aria-atomic="true" id="x">x</li></ul>',
    '<ul><li role="none" aria-foo="x" id="x">x</li></ul>',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        body = ['<span id="lbl">label</span>', '<span id="empty"></span>']
        for k in range(rng.randint(2, 4)):
            eid = f"e{k + 1}"
            need = rng.choice(NEEDS)
            r = rng.random()
            if r < 0.15:
                role = need
            elif r < 0.25:
                role = f"{rng.choice(NEEDS)} {need} {rng.choice(NEXT)}"
            elif r < 0.35:
                role = f"{rng.choice(NEXT)} {need}"
            else:
                role = f"{need} {rng.choice(NEXT)}"
            attrs = "".join(rng.choice(NAMING) for _n in range(rng.choice((0, 1, 1, 1, 2))))
            attrs = attrs.replace("{self}", eid)
            tag = rng.choice(TAGS)
            name = tag.split(" ", 1)[0]
            el = f'<{tag} role="{role}" id="{eid}"{attrs}>{eid}</{name}>'
            if name == "li":
                el = f"<ul>{el}</ul>"
            if rng.random() < 0.1:
                el = f'<label for="{eid}">L</label>{el}'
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
    data = {"generator": "tests/make_region_names_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
