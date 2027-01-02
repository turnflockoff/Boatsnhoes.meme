"""Write `tests/aria_axe.json`: what axe-core says about each ARIA snippet, for `aria-v1`'s tests.

    npm install axe-core@4.14.1                            # once, anywhere
    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_aria_axe.py path/to/node_modules/axe-core/axe.min.js

Not a test (pytest skips this file); `tests/test_aria_check.py` replays the answers with no
browser needed. Each case is one element (a tag, maybe a role, a few `aria-*` attributes) put
into a page beside two paragraphs with ids `ref1` and `ref2`, inside a plain `<div>`. Pages of
200 cases at a time are loaded into Chromium and axe-core's seven ARIA attribute and role rules
are run; each case records which rules axe-core called a violation and which it left
"incomplete" (asks a person to look). The cases are the hand-written ones below plus a seeded
generated set (same seed, same cases), so the file can be rebuilt and compared.
"""
from __future__ import annotations

import asyncio
import html
import json
import random
import sys
from pathlib import Path

if "app" not in sys.modules:  # run as a script; under pytest `app` is already importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import aria_tables as T  # noqa: E402

OUT = Path(__file__).with_name("aria_axe.json")
RULES = ["aria-valid-attr", "aria-valid-attr-value", "aria-roles", "aria-allowed-attr",
         "aria-prohibited-attr", "aria-required-attr", "aria-deprecated-role"]
VOID = {"input", "img", "hr"}
SEED = 20261227
GENERATED = 3000

# (tag, fixed attributes) the generated cases are built on
TAGS = [
    ("div", ""), ("span", ""), ("p", ""), ("a", ' href="/x"'), ("a", ""), ("button", ""),
    ("input", ' type="checkbox"'), ("input", ' type="radio"'), ("input", ' type="range"'),
    ("input", ' type="text"'), ("input", ' type="number"'), ("input", ' type="search"'),
    ("input", ' type="submit"'), ("h2", ""), ("section", ""), ("section", ' aria-label="Part"'),
    ("nav", ""), ("ul", ""), ("li", ""), ("img", ' alt=""'), ("img", ' alt="A boat"'), ("hr", ""),
    ("select", ""), ("textarea", ""), ("label", ""), ("strong", ""), ("footer", ""),
    ("header", ""), ("form", ""), ("aside", ""), ("details", ""), ("summary", ""),
    ("x-widget", ""), ("progress", ""), ("meter", ""), ("output", ""), ("article", ""),
    ("table", ""), ("main", ""), ("figure", ""), ("code", ""), ("em", ""),
]
ATTR_TYPOS = ["aria-labeledby", "aria-lable", "aria-role", "aria-expand", "aria-hiden",
              "aria-describeby", "aria-checkd", "aria-labelled-by", "aria-selectd", "aria-",
              "aria-valuenow-x", "aria-live-region", "aria-labelby", "aria-pressd"]
ROLE_TYPOS = ["buton", "nav", "textfield", "dropdown", "Button", "LINK", "button link",
              "none presentation", "img image", "landmark", "  button  ", "menu-item", "tab-panel",
              "heading1", "group region"]


def values_for(name: str) -> list[str]:
    typ, values, _empty, _g, _d, minimum = T.ATTRS[name]
    if typ == "boolean":
        return ["true", "false", "True", "FALSE", "", "yes", "1", "true ", " false", "on"]
    if typ == "nmtoken":
        vs = list(values)
        return vs + [vs[0].upper(), vs[-1].title(), "", "yes", vs[0] + " ", "maybe"]
    if typ == "nmtokens":
        vs = list(values)
        return vs + [" ".join(vs[:2]), vs[0].upper(), "", "bogus", vs[0] + " bogus"]
    if typ == "int":
        return ["1", "0", "-1", "2", "two", "1.5", "+2", "", " 3", "-5", "10"]
    if typ == "decimal":
        return ["1", "1.5", ".5", "-2", "abc", "", "1e3", "+.5", "5.", "."]
    if typ in ("idref", "idrefs"):
        return ["ref1", "ref1 ref2", "ref1 nope", "nope", "", " ref1 "]
    return ["Hello", "", "  ", "Two words"]


HAND = [
    '<nav aria-labelledby="ref1">x</nav>', '<nav aria-labeledby="ref1">x</nav>',
    '<button aria-lable="Close">x</button>', '<button aria-expanded="yes">x</button>',
    '<button aria-pressed="on">x</button>', '<div aria-live="loud">x</div>',
    '<a href="/" aria-current="yes">x</a>', '<a href="/" aria-current="Page">x</a>',
    '<div role="buton">x</div>', '<div role="widget">x</div>', '<div role="section">x</div>',
    '<span role="checkbox">x</span>', '<span role="checkbox" aria-checked="false">x</span>',
    '<div role="heading">x</div>', '<div role="heading" aria-level="2">x</div>',
    '<div role="heading" aria-level="two">x</div>', '<h2 role="heading">x</h2>',
    '<span aria-label="Note"></span>', '<span aria-label="Note">x</span>',
    '<div aria-labelledby="ref1"></div>', '<a href="/" aria-pressed="true">x</a>',
    '<div aria-pressed="true">x</div>', '<div aria-hidden="True">x</div>',
    '<div aria-hidden="yes">x</div>', '<div aria-grabbed="true">x</div>',
    '<ul role="directory"><li>x</li></ul>', '<div role="presentation" aria-label="x">x</div>',
    '<div role="none" aria-labelledby="ref1">x</div>', '<div role="slider">x</div>',
    '<div role="slider" aria-valuetext="half">x</div>', '<div role="separator"></div>',
    '<div role="separator" tabindex="0"></div>', '<div role="combobox" aria-expanded="false">x</div>',
    '<div role="combobox" aria-expanded="true">x</div>', '<div role="">x</div>',
    '<div role="region" aria-roledescription="slide" aria-label="1 of 6">x</div>',
    '<li role="group" aria-roledescription="slide" aria-label="1 of 6">x</li>',
    '<button aria-controls="ref1 nope">x</button>', '<div aria-owns="nope">x</div>',
    '<div aria-activedescendant="ref1 ref2">x</div>', '<input type="checkbox" role="switch">',
    '<input type="checkbox" aria-checked="mixed">', '<input type="range" aria-valuenow="5">',
    '<div role="checkbox" aria-checked="true" aria-required="false">x</div>',
    '<div contenteditable="true" aria-multiline="false">x</div>', '<p aria-label="x">x</p>',
    '<a aria-label="x">x</a>', '<x-widget aria-label="x">x</x-widget>',
    '<section aria-describedby="ref1">x</section>', '<div aria-relevant="additions text">x</div>',
    '<div aria-relevant="Additions">x</div>', '<div aria-colcount="-1">x</div>',
    '<div role="grid" aria-colcount="-2">x</div>', '<div aria-busy="">x</div>',
    '<div aria-valuetext="">x</div>', '<div role="doc-endnote">x</div>',
    '<div role="doc-noteref">x</div>', '<div role="status" aria-live="polite">x</div>',
    '<div role="Status">x</div>', '<div role="button link">x</div>',
]


def _attrs_html(attrs: list[tuple[str, str]]) -> str:
    return "".join(f' {k}="{html.escape(v, quote=True)}"' for k, v in attrs)


def generated(seed: int, n: int) -> list[str]:
    r = random.Random(seed)
    names = sorted(T.ATTRS)
    roles = sorted(T.ROLES)
    out: dict[str, None] = {}
    while len(out) < n:
        tag, fixed = r.choice(TAGS)
        attrs: list[tuple[str, str]] = []
        x = r.random()
        if x < 0.45:
            attrs.append(("role", r.choice(roles)))
        elif x < 0.55:
            attrs.append(("role", r.choice(ROLE_TYPOS)))
        for _ in range(r.choice((0, 1, 1, 1, 2, 2, 3))):
            if r.random() < 0.08:
                name = r.choice(ATTR_TYPOS)
                attrs.append((name, "true"))
                continue
            name = r.choice(names)
            if any(k == name for k, _ in attrs) or f" {name}=" in fixed:
                continue
            attrs.append((name, r.choice(values_for(name))))
        if r.random() < 0.1:
            attrs.append(("tabindex", "0"))
        body = "" if tag in VOID else ("" if r.random() < 0.2 else "x")
        snippet = f"<{tag}{fixed}{_attrs_html(attrs)}>" + ("" if tag in VOID else f"{body}</{tag}>")
        out[snippet] = None
    return list(out)


def all_cases() -> list[str]:
    cases: dict[str, None] = dict.fromkeys(HAND)
    for c in generated(SEED, GENERATED):
        cases.setdefault(c, None)
    return list(cases)


def with_id(snippet: str, i: int) -> str:
    """`<tag ...>` -> `<tag id="tI" ...>` (the first tag only)."""
    end = 1
    while end < len(snippet) and snippet[end] not in " >":
        end += 1
    return f'{snippet[:end]} id="t{i}"{snippet[end:]}'


def page(snippets: list[tuple[int, str]]) -> str:
    parts = "".join(f"<div>{with_id(s, i)}</div>" for i, s in snippets)
    return ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>t</title></head>'
            f'<body><p id="ref1">one</p><p id="ref2">two</p>{parts}</body></html>')


async def record(axe_path: Path) -> dict:
    from playwright.async_api import async_playwright
    axe = axe_path.read_text("utf-8")
    cases = all_cases()
    results: list[dict] = [{"html": c, "violations": [], "incomplete": []} for c in cases]
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        pg = await browser.new_page()
        for start in range(0, len(cases), 200):
            batch = list(enumerate(cases))[start:start + 200]
            await pg.set_content(page(batch))
            await pg.add_script_tag(content=axe)
            res = await pg.evaluate(
                "rules => axe.run(document, {runOnly: {type: 'rule', values: rules}})"
                ".then(r => ({v: r.violations.map(x => [x.id, x.nodes.map(n => n.target[0])]),"
                " i: r.incomplete.map(x => [x.id, x.nodes.map(n => n.target[0])]), ver: axe.version}))",
                RULES)
            for key, field in (("v", "violations"), ("i", "incomplete")):
                for rule, targets in res[key]:
                    for t in targets:
                        if isinstance(t, str) and t.startswith("#t") and t[2:].isdigit():
                            results[int(t[2:])][field].append(rule)
            version = res["ver"]
        chromium = browser.version
        await browser.close()
    for r in results:
        r["violations"].sort()
        r["incomplete"].sort()
    return {"axe_core": version, "chromium": chromium, "rules": RULES, "seed": SEED,
            "generated": GENERATED, "cases": results}


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    data = asyncio.run(record(Path(argv[0])))
    OUT.write_text(json.dumps(data, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
    bad = sum(1 for c in data["cases"] if c["violations"])
    print(f"wrote {OUT}: {len(data['cases'])} cases, {bad} with an axe-core violation")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
