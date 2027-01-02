"""Write `tests/more_tag_roles_chromium.json`: the role Chromium gives fourteen tags that axe-core's
table gives no role (`<blockquote>`, `<caption>`, `<code>`, `<del>`, `<s>`, `<em>`, `<hgroup>`,
`<address>`, `<ins>`, `<mark>`, `<strong>`, `<sub>`, `<sup>`, `<time>`), with and without a role
attribute, a name, focus or something that undoes `role="none"`.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_more_tag_roles_chromium.py

Not a test (pytest skips this file); `tests/test_aria_more_tag_roles.py` replays the answers with
no browser needed. 0.5.323 wrote down that "other tags Chromium gives a role that axe-core's table
doesn't (`<blockquote>`, `<code>`, `<strong>`, `<em>`, `<time>`, `<del>`, `<ins>`, `<sub>`, `<sup>`,
`<caption>`, ...) weren't recorded and are still read as no role". A first probe in Chromium 159
(about 80 tags, each plain, with `role="none" tabindex="-1"` and with `role="foo"`) found these
fourteen read as an ARIA role wherever the tag decides: `blockquote`, `caption`, `code`,
`deletion` (`<del>` and `<s>`), `emphasis`, `group` (`<hgroup>` and `<address>`), `insertion`,
`mark`, `strong`, `subscript`, `superscript` and `time`. Other tags got a Chromium-only word
(`Abbr`, `DescriptionList`, `Figcaption`, `Legend`, `LabelText`, `Ruby`, `Canvas`, `Video`, ...)
that isn't an ARIA role; they aren't recorded here.

The pages are built the way `make_tag_roles_chromium.py` builds them (same wrappers, role words
and attributes, imported from it), with these tags as the targets. A `<caption>` target sits in
its own small `<table>`. For each element with an id this records Chromium's role and name and
its parent element's id, as that recorder does. A page Chromium gives no answer for within `WAIT`
seconds is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from make_tag_roles_chromium import (FOCUS, NAMES, NOT_UNDO, ROLES, UNDO, WAIT, WRAPS,  # noqa: E402
                                     _answers, _dom)

OUT = Path(__file__).with_name("more_tag_roles_chromium.json")
SEED = 20270103
GENERATED = 300

# the fourteen tags, and the role Chromium 159 gave each in the first probe
PROBED = {"blockquote": "blockquote", "caption": "caption", "code": "code", "del": "deletion",
          "s": "deletion", "em": "emphasis", "hgroup": "group", "address": "group",
          "ins": "insertion", "mark": "mark", "strong": "strong", "sub": "subscript",
          "sup": "superscript", "time": "time"}


def target(tag: str, attrs: str, empty: bool = False) -> str:
    """One `tag` element with `attrs` (a `<caption>` inside its own table)."""
    body = "" if empty else "x"
    el = f"<{tag}{attrs}>{body}</{tag}>"
    if tag == "caption":
        return f"<table>{el}<tr><td>c</td></tr></table>"
    return el


def _one(rng: random.Random) -> str:
    pick = rng.random()
    group = NAMES if pick < 0.3 else UNDO if pick < 0.55 else FOCUS if pick < 0.75 else NOT_UNDO
    return rng.choice(group)


HAND = [
    # each tag with nothing on it
    *(target(t, ' id="t1"') for t in PROBED),
    # empty still gets the role
    '<strong id="t1"></strong>',
    '<time id="t1"></time>',
    # a word Chromium passes over leaves the tag to decide
    '<code role="foo" id="t1">x</code>',
    '<blockquote role="region" id="t1">x</blockquote>',
    '<em role="form" id="t1">x</em>',
    '<mark role="listitem" id="t1">x</mark>',
    # role="none" hides them, unless something undoes it
    '<strong role="none" id="t1">x</strong>',
    '<del role="presentation" id="t1">x</del>',
    '<strong role="none" tabindex="-1" id="t1">x</strong>',
    '<sup role="none" aria-live="polite" id="t1">x</sup>',
    '<em role="none" aria-label="Lbl" id="t1">x</em>',
    '<address role="none" aria-describedby="" id="t1">x</address>',
    # a none reached over an unnamed region sticks
    '<code role="region none" tabindex="0" id="t1">x</code>',
    # generic is generic; a real role wins
    '<strong role="generic" id="t1">x</strong>',
    '<blockquote role="note" id="t1">x</blockquote>',
    '<time role="paragraph" id="t1">x</time>',
    # inside a list, a button and a table Chromium hides
    '<ul><li><code id="t1">x</code></li></ul>',
    '<button><strong id="t1">x</strong></button>',
    '<table role="none"><caption id="t1">x</caption><tr><td>c</td></tr></table>',
]


def generated() -> list[str]:
    rng = random.Random(SEED)
    tags = list(PROBED)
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
            el = target(rng.choice(tags), attrs, empty=rng.random() < 0.1)
            parts.append(rng.choice(WRAPS).replace("{t}", el).replace("{k}", nid("k")))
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
    data = {"generator": "tests/make_more_tag_roles_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["chromium"] is not None]
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['chromium']['roles']) for c in done)} elements, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
