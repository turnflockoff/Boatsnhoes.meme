"""Write `tests/aria_tree_axe.json`: what axe-core says about required parent and child roles.

    npm install axe-core@4.14.1                            # once, anywhere
    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_aria_tree_axe.py path/to/node_modules/axe-core/axe.min.js

Not a test (pytest skips this file); `tests/test_aria_tree.py` replays the answers with no
browser needed. Each case is a small tree of elements (lists, tabs, menus, trees, grids,
tables, groups, "none"/"presentation", hidden items, `aria-owns`, `aria-busy`), every element
with an id `tI-J`, put inside a plain `<div>` in the page body. Pages of 200 cases are loaded
into Chromium and axe-core's two rules for this, `aria-required-parent` and
`aria-required-children`, are run; each element records which of them axe-core called a
violation and which it left "incomplete" (asks a person to look). A case is kept only if
Chromium's DOM for it, written back out, is exactly the source (so the HTML parser moved
nothing). Hand-written cases below plus a seeded generated set (same seed, same cases).
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

if "app" not in sys.modules:  # run as a script; under pytest `app` is already importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import aria_tables as T  # noqa: E402

OUT = Path(__file__).with_name("aria_tree_axe.json")
RULES = ["aria-required-parent", "aria-required-children"]
SEED = 20261227
GENERATED = 2500

HAND = [
    '<div role="tab">x</div>',
    '<div role="tablist"><div role="tab">a</div></div>',
    '<div role="tablist"></div>',
    '<div role="tablist"><a href="/">x</a><div role="tab">t</div></div>',
    '<div role="list"><div><span role="listitem">x</span></div></div>',
    '<div role="tree"><div role="group"><div role="treeitem">x</div></div></div>',
    '<div role="group"><div role="treeitem">x</div></div>',
    '<div role="listbox" aria-owns="o1"></div><div id="o1" role="option">x</div>',
    '<table role="presentation"><tbody><tr><td role="cell">x</td></tr></tbody></table>',
    '<div role="tablist" aria-busy="true"></div>',
    '<div role="tablist" aria-busy="true"><a href="/">x</a></div>',
    '<div role="tablist"><div role="tab" aria-hidden="true">x</div></div>',
    '<div role="menu"><div role="menuitem">x</div></div>',
    '<div role="menu"><div role="group"><div role="menuitem">x</div></div></div>',
    '<ul role="list"><li>x</li></ul>', '<ul role="list"><li role="none">x</li></ul>',
    '<ul role="none"><li role="listitem">x</li></ul>', '<ol role="list"></ol>',
    '<div role="list">text only</div>', '<div role="list"><span aria-label="x">x</span></div>',
    '<div role="list"><span tabindex="0">x</span></div>',
    '<div role="list"><div role="none" tabindex="0">x</div></div>',
    '<div role="row"><div role="cell">x</div></div>',
    '<div role="table"><div role="row"><div role="cell">x</div></div></div>',
    '<div role="grid"><div role="rowgroup"><div role="row"><div role="gridcell">x</div></div></div></div>',
    '<div role="table"><div role="rowgroup"></div></div>',
    '<div role="feed"><article>x</article></div>', '<div role="feed"><div role="article">x</div></div>',
    '<div role="tablist"><div role="tab" hidden="">x</div></div>',
    '<div role="tablist"><div role="tab" style="display: none">x</div></div>',
    '<div role="tablist"><div style="display:none"><div role="tab">x</div></div></div>',
    '<div role="option">x</div>', '<div role="listbox"><div role="group"><div role="option">x</div></div></div>',
    '<div role="tablist" aria-owns="z1"><div role="tab">a</div></div><a id="z1" href="/">b</a>',
    '<div id="w1"><div role="tab">x</div></div><div role="tablist" aria-owns="w1"></div>',
    '<dl role="none"><dt role="listitem">x</dt></dl>',
    '<div role="suggestion"><div role="insertion">x</div></div>',
    '<div role="Tab">x</div>', '<div role="tab button">x</div>',
    '<div role="doc-bibliography"></div>', '<div role="caption">x</div>',
    '<div role="table"><div role="caption">x</div><div role="row"><div role="cell">c</div></div></div>',
    '<div role="tablist"><details><summary>s</summary><div role="tab">t</div></details></div>',
    '<div role="tablist"><details open=""><summary>s</summary><div role="tab">t</div></details></div>',
]

CONTAINERS = sorted(T.REQUIRED_OWNED) + ["group", "rowgroup", "region", "none", "presentation", None]
ITEMS = sorted(set(T.REQUIRED_CONTEXT) | {r for v in T.REQUIRED_OWNED.values() for r in v}) + [
    "none", "presentation", "group", "button", None, None]
EXTRAS = [("aria-hidden", "true"), ("hidden", ""), ("tabindex", "0"), ("aria-label", "x"),
          ("aria-busy", "true"), ("style", "display: none"), ("aria-hidden", "false"),
          ("inert", ""), ("tabindex", "-1")]


class _Case:
    def __init__(self, i: int):
        self.i = i
        self.n = 0
        self.ids: list[str] = []

    def new_id(self) -> str:
        self.n += 1
        eid = f"t{self.i}-{self.n}"
        self.ids.append(eid)
        return eid


def _open(tag: str, attrs: list[tuple[str, str]]) -> str:
    return f"<{tag}" + "".join(f' {k}="{v}"' for k, v in attrs) + ">"


def _element(r: random.Random, case: _Case, depth: int, parent_tag: str) -> str:
    """One element, maybe with children. Interactive and list tags are kept where the HTML
    parser leaves them alone (a check in the browser drops any case it rearranged anyway)."""
    container = depth > 0 and r.random() < 0.55
    role = r.choice(CONTAINERS if container else ITEMS)
    if parent_tag in ("ul", "ol"):
        tag = "li"
    elif parent_tag == "dl":
        tag = r.choice(("dt", "dd"))
    else:
        tag = r.choice(("div", "div", "div", "span", "ul", "ol", "dl", "a", "button", "article",
                        "fieldset", "section"))
    if tag in ("a", "button"):
        container = False
    attrs: list[tuple[str, str]] = [("id", case.new_id())]
    if tag == "a":
        attrs.append(("href", "/"))
    if role is not None:
        attrs.append(("role", role))
    if r.random() < 0.25:
        k, v = r.choice(EXTRAS)
        attrs.append((k, v))
    inner = ""
    if container or tag in ("ul", "ol", "dl"):
        kids = r.choice((0, 1, 1, 2, 2, 3))
        inner = "".join(_element(r, case, depth - 1, tag) for _ in range(kids)) if depth > 0 else ""
        if not inner and r.random() < 0.5:
            inner = "x"
    else:
        inner = "x" if r.random() < 0.85 else ""
    return _open(tag, attrs) + inner + f"</{tag}>"


def _with_owns(r: random.Random, html: str, case: _Case) -> str:
    """Now and then point an element's aria-owns at another element of the same case."""
    if len(case.ids) < 2 or r.random() > 0.15:
        return html
    a, b = r.sample(case.ids, 2)
    return html.replace(f'id="{a}"', f'id="{a}" aria-owns="{b}"', 1)


def generated(seed: int, n: int, start: int) -> list[str]:
    r = random.Random(seed)
    out: dict[str, None] = {}
    i = start
    while len(out) < n:
        case = _Case(i)
        html = "".join(_element(r, case, r.choice((1, 2, 2, 3)), "div") for _ in range(r.choice((1, 1, 2))))
        html = _with_owns(r, html, case)
        if html not in out:
            out[html] = None
            i += 1
    return list(out)


def _hand_ids(i: int, snippet: str) -> str:
    """Give every element of a hand-written case an id `tI-J` (or prefix the id it has)."""
    out, j, k = [], 0, 0
    while k < len(snippet):
        if snippet[k] == "<" and snippet[k + 1] not in "/!":
            end = k + 1
            while snippet[end] not in " >":
                end += 1
            j += 1
            tag = snippet[k:end]
            rest = snippet[end:]
            if rest.startswith(' id="'):
                q = rest.index('"', 5)
                old = rest[5:q]
                out.append(f'{tag} id="t{i}-{old}"')
                k = end + q + 1
                continue
            out.append(f'{tag} id="t{i}-{j}"')
            k = end
            continue
        out.append(snippet[k])
        k += 1
    html = "".join(out)
    for old in ("o1", "z1", "w1"):
        html = html.replace(f'aria-owns="{old}"', f'aria-owns="t{i}-{old}"')
    return html


def all_cases() -> list[str]:
    cases = [_hand_ids(i, h) for i, h in enumerate(HAND)]
    return cases + generated(SEED, GENERATED, len(cases))


def page(batch: list[tuple[int, str]]) -> str:
    parts = "".join(f'<div class="case" data-i="{i}">{h}</div>' for i, h in batch)
    return ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>t</title></head>'
            f"<body>{parts}</body></html>")


async def record(axe_path: Path) -> dict:
    from playwright.async_api import async_playwright
    axe = axe_path.read_text("utf-8")
    cases = all_cases()
    results = {i: {"html": h, "violations": {}, "incomplete": {}} for i, h in enumerate(cases)}
    kept: set[int] = set()
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        pg = await browser.new_page()
        for start in range(0, len(cases), 200):
            batch = list(enumerate(cases))[start:start + 200]
            await pg.set_content(page(batch))
            same = await pg.evaluate(
                "() => [...document.querySelectorAll('div.case')].map(d => [+d.dataset.i, d.innerHTML])")
            for i, inner in same:
                if inner == cases[i]:
                    kept.add(i)
            await pg.add_script_tag(content=axe)
            res = await pg.evaluate(
                "rules => axe.run(document, {runOnly: {type: 'rule', values: rules}})"
                ".then(r => ({v: r.violations.map(x => [x.id, x.nodes.map(n => n.target[0])]),"
                " i: r.incomplete.map(x => [x.id, x.nodes.map(n => n.target[0])]), ver: axe.version}))",
                RULES)
            for key, fld in (("v", "violations"), ("i", "incomplete")):
                for rule, targets in res[key]:
                    for t in targets:
                        if isinstance(t, str) and t.startswith("#t"):
                            eid = t[1:].replace("\\", "")
                            ci = int(eid[1:].split("-")[0])
                            results[ci][fld].setdefault(eid, []).append(rule)
            version = res["ver"]
        chromium = browser.version
        await browser.close()
    out = []
    for i in sorted(kept):
        c = results[i]
        for fld in ("violations", "incomplete"):
            c[fld] = {k: sorted(v) for k, v in sorted(c[fld].items())}
        out.append(c)
    return {"axe_core": version, "chromium": chromium, "rules": RULES, "seed": SEED,
            "generated": GENERATED, "dropped": len(cases) - len(kept), "cases": out}


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    data = asyncio.run(record(Path(argv[0])))
    OUT.write_text(json.dumps(data, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
    bad = sum(1 for c in data["cases"] if c["violations"])
    print(f"wrote {OUT}: {len(data['cases'])} cases ({data['dropped']} dropped: the parser moved them), "
          f"{bad} with an axe-core violation")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
