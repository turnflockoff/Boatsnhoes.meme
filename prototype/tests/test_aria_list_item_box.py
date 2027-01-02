"""Tests for `aria-v28`: a box `display` makes a list item is read as a `listitem`, the way Chromium
reads it.

0.5.335 wrote down that "a `display` that makes a box other than an `<li>` a list item
(`display: list-item`, or `inherit` from an `<li>`) gets Chromium's `listitem` role; the checker
still reads the tag". The record is `tests/list_item_box_chromium.json`, written by
`tests/make_list_item_box_chromium.py` in Chromium 159: 1,639 pages (1,339 by hand, 300 from a fixed
seed), each opened at 1280 x 720 and at 390 x 844, 6,234 elements with an id per width, each with
Chromium's role, name and parent, and the items each list, menu or list box holds. The answer key
comes from those recorded answers only, not from the checker. See the 0.5.336 BUILD-LOG entry."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
ROOT = TESTS.parent.parent
RECORD = TESTS / "list_item_box_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
PLAIN = ("none", "generic", "SvgRoot", "LabelText")   # what the checker reads as no role
SAME = {"image": "img"}                               # Chromium's name for the ARIA role img
WIDTHS = [w for w, _h in ac.SHEET_WIDTHS]
HAND = DATA["hand"]

sys.path.insert(0, str(TESTS))
try:
    import make_list_item_box_chromium as gen
finally:
    sys.path.remove(str(TESTS))


def _want(role: str) -> str | None:
    return None if role in PLAIN else SAME.get(role, role)


def _not_modelled(n) -> bool:
    """Written down, not modelled: a `<template>` or `<datalist>` a `display` draws. The checker
    never shows a `<template>` (`_NEVER_SHOWN`) and reads a `<datalist>` as a `listbox` (axe-core's
    table); Chromium shows both, a drawn `<datalist>` as `generic` (or `listitem` when a list item)."""
    return n.tag in ("template", "datalist")


def _pages(cases=None, box: bool = True):
    """(case id, width, nodes, ids, taken) for every recorded page at both widths, sheets applied.
    With `box=False`, `box_item` answers False (0.5.335's reading)."""
    real = ar.box_item
    if not box:
        ar.box_item = lambda *_a: False
    try:
        for case in cases if cases is not None else DATA["cases"]:
            doc = ac.parse_html(gen.page(case["css"], case["html"]))
            rules, missing = ac.page_sheet_rules(TESTS, "x.html", doc)
            assert missing == []
            for w, h in ac.SHEET_WIDTHS:
                ac.apply_sheets(doc.root, rules, w, h)
                nodes = list(doc.root.walk())[1:]
                ids = ar.index(nodes)[0]
                taken = ar.owns_graph(nodes, ids)[0]
                yield case, w, nodes, ids, taken
    finally:
        ar.box_item = real


def _elements(cases=None, box: bool = True):
    """(case id, width, element id, element, the checker's role, Chromium's role) for every element
    with an id (but `L`) that Chromium's page has."""
    for case, w, nodes, ids, taken in _pages(cases, box):
        roles = case["chromium"][str(w)]["roles"]
        for n in nodes:
            eid = n.attrs.get("id")
            if eid and eid != "L" and eid in roles:
                seen = None if ar.screen_hidden(n) else ar.chromium_role(n, ids, taken)
                yield case["id"], w, eid, n, seen, roles[eid]


def _item_off(cases=None, box: bool = True) -> list:
    """Elements where the checker and Chromium disagree on whether it is a `listitem`."""
    return [(c, w, e, n.tag, role) for c, w, e, n, seen, role in _elements(cases, box)
            if not _not_modelled(n) and (seen == "listitem") != (role == "listitem")]


def _hand(html: str, eid: str = "t", css: str = "", width: int = 1280) -> str:
    case = next(c for c in DATA["cases"][:HAND] if (c["css"], c["html"]) == (css, html))
    return case["chromium"][str(width)]["roles"][eid]


# ------------------------------------------------------------------ the record itself

def test_record_is_whole_and_from_chromium():
    assert DATA["generator"] == "tests/make_list_item_box_chromium.py"
    assert DATA["chromium"].startswith("159.")
    assert DATA["seed"] == gen.SEED
    assert DATA["widths"] == WIDTHS == [1280, 390]
    assert [w for w, _h in gen.WIDTHS] == WIDTHS
    assert len(DATA["cases"]) == HAND + DATA["generated"] == 1639
    assert HAND == len(gen.HAND) == 1339
    assert all(c["chromium"] is not None for c in DATA["cases"])
    for w in WIDTHS:
        assert sum(len(c["chromium"][str(w)]["roles"]) for c in DATA["cases"]) == 6234


def test_record_pages_are_the_generators_pages():
    assert [(c["css"], c["html"]) for c in DATA["cases"]] == gen.cases()


def test_generator_is_repeatable_and_seeded():
    assert gen.generated() == gen.generated()
    assert gen.generated(28001, 20) == gen.generated(28001, 20)
    assert gen.generated(28001, 20) != gen.generated(28002, 20)
    assert gen.cases(28001, 5, hand=False) == gen.generated(28001, 5)


def test_record_sweeps_every_tag_in_every_place():
    for tag in gen.TAGS:
        for place in gen.PLACES:
            assert ("", place.replace("{x}", gen._el(tag, ""))) in gen.HAND, (tag, place)


def test_generated_pages_use_what_they_are_about():
    gen_cases = DATA["cases"][HAND:]
    css = " ".join(c["css"] for c in gen_cases)
    html = " ".join(c["html"] for c in gen_cases)
    for bit in ("display:list-item", "display:inline list-item", "display:inherit", "!important",
                "@media (max-width: 760px)", "@media print"):
        assert bit in css or bit in html, bit
    for bit in ('role="list"', 'role="menu"', 'role="none"', 'role="generic"', "<my-el", "<ul", " hidden"):
        assert bit in html, bit
    made = sum(1 for c, w, e, n, seen, role in _elements(gen_cases) if role == "listitem" and n.tag != "li")
    assert made >= 200   # plenty of boxes made list items, not only <li>s


# ------------------------------------------------------------------ Chromium's own answers

def test_record_holds_the_cases_that_matter():
    """Chromium's answers (not the checker's), for pages written by hand."""
    box = '<{t} style="display:list-item" id="t">x</{t}>'
    # a <div>, <span>, <pre>, <b> or unknown tag becomes a list item anywhere, no list needed
    for tag in ("div", "span", "pre", "b", "i", "small", "u", "cite", "foo", "my-el"):
        assert _hand(box.format(t=tag)) == "listitem", tag
        assert _hand(f'<article id="h">{box.format(t=tag)}</article>') == "listitem", tag
    # a tag with a role, a word of Chromium's own, or a generic on purpose keeps it
    for tag, role in (("p", "paragraph"), ("nav", "navigation"), ("h2", "heading"), ("button", "button"),
                      ("label", "LabelText"), ("abbr", "Abbr"), ("a", "generic"), ("section", "generic"),
                      ("summary", "generic"), ("dl", "DescriptionList"), ("ul", "list")):
        assert _hand(box.format(t=tag)) == role, tag
    assert _hand('<nav id="h"><aside style="display:list-item" id="t">x</aside></nav>') == "generic"
    assert _hand('<aside style="display:list-item" id="t">x</aside>') == "complementary"
    # role words: one Chromium uses wins; one it passes over leaves the box to decide
    assert _hand('<div role="generic" style="display:list-item" id="t">x</div>') == "generic"
    assert _hand('<div role="none" style="display:list-item" id="t">x</div>') == "none"
    assert _hand('<div role="none" tabindex="0" style="display:list-item" id="t">x</div>') == "listitem"
    assert _hand('<div role="region" style="display:list-item" id="t">x</div>') == "listitem"
    assert _hand('<div role="bogus" style="display:list-item" id="t">x</div>') == "listitem"
    # an orphaned role="listitem none" falls back to none, which sticks
    assert _hand('<span role="listitem none" style="display:list-item" id="t">x</span>') == "none"
    # every list-item display, and inherit from an <li>
    for d in ("list-item", "inline list-item", "list-item block", "flow-root list-item"):
        assert _hand(f'<span style="display:{d}" id="t">x</span>') == "listitem", d
    for d in ("block", "inline", "flex", "inline-block", "revert"):
        assert _hand(f'<span style="display:{d}" id="t">x</span>') == "generic", d
    assert _hand('<ul id="h"><li id="h2"><span style="display:inherit" id="t">x</span></li></ul>') == "listitem"
    assert _hand('<ul id="h"><div id="h2"><span style="display:inherit" id="t">x</span></div></ul>') == "generic"
    # a stylesheet, per width
    media = '<div class="x" id="t">a</div><span class="x" id="t2">b</span>'
    css = "@media (max-width: 760px){.x{display:list-item}}"
    assert [_hand(media, "t", css, w) for w in WIDTHS] == ["generic", "listitem"]


def test_record_holds_what_a_list_counts():
    """Chromium's lists, menus and list boxes hold such boxes as `listitem` items."""
    def items(html, eid="h"):
        case = next(c for c in DATA["cases"][:HAND] if (c["css"], c["html"]) == ("", html))
        return case["chromium"]["1280"]["items"].get(eid)
    assert items('<div role="list" id="h"><div style="display:list-item" id="t">a</div>'
                 '<div style="display:list-item" id="t2">b</div></div>') == ["listitem", "listitem"]
    assert items('<div role="list" id="h"><div id="w"><span style="display:list-item" id="t">a</span></div></div>') == ["listitem"]
    assert items('<div role="menu" id="h"><div style="display:list-item" id="t">a</div></div>') == ["listitem"]
    assert items('<div role="list" id="h"><div style="display:block" id="t">a</div></div>') == []
    assert items('<div role="list" id="h"><div style="display:list-item" role="generic" id="t">a</div></div>') == []


# ------------------------------------------------------------------ the checker against the record

def test_checker_matches_chromium_on_list_items_everywhere():
    """Every element on every page at both widths: a `listitem` to Chromium exactly when it is one
    to the checker."""
    assert _item_off() == []


def test_checker_matches_chromium_in_full_on_the_generated_pages():
    """The generated pages use tags the checker names in full: every role matches, not only
    `listitem`."""
    off = [(c, w, e, n.tag, seen, role) for c, w, e, n, seen, role in _elements(DATA["cases"][HAND:])
           if seen != _want(role)]
    assert off == []


def test_checker_covers_the_whole_record():
    counted = sum(1 for _c, _w, _e, n, *_r in _elements() if not _not_modelled(n))
    left = sum(1 for _c, _w, _e, n, *_r in _elements() if _not_modelled(n))
    assert counted + left == sum(len(c["chromium"][str(w)]["roles"]) - 1 for c in DATA["cases"] for w in WIDTHS)
    assert left == 24   # 5 <template>s and 7 <datalist>s, at two widths


def test_not_modelled_is_what_was_written_down():
    assert _hand('<template style="display:list-item" id="t">x</template>') == "listitem"
    assert _hand('<datalist style="display:list-item" id="t"><option id="t2">a</option></datalist>') == "listitem"
    assert _hand('<datalist style="display:block" id="t"><option>a</option></datalist>') == "generic"


def test_0_5_335_reading_gets_many_wrong():
    """With `box_item` answering False (0.5.335's `aria_check`), the same record has 1,263 elements
    wrong on 563 pages (903 on hand pages, 360 on generated ones)."""
    off = _item_off(box=False)
    assert len(off) == 1263
    assert len({c for c, *_ in off}) == 563
    assert all(role == "listitem" for *_r, role in off)


# written down, not modelled: a `<p>` (or another tag `_CHROMIUM_TAG_ROLES` names) between a list and
# a box item. Chromium's list holds the `paragraph`; a list's items are still read the axe-core way
# there (`_owned_roles` looks through a `<p>`), so the checker finds the box item inside and says
# nothing (until 0.5.335 it said "holds no "listitem"", also not what Chromium shows).
P_BETWEEN = '<div role="list" id="h"><p id="w"><span style="display:list-item" id="t">a</span></p></div>'


def test_containers_agree_with_chromium():
    """For every list, menu or list box Chromium shows on the pages about them: the checker says it holds no
    item exactly when Chromium's holds nothing, says it holds the wrong kind when Chromium's holds
    items but none of the kind it needs, and names a box that is a `listitem` where the set wants
    another kind."""
    checked = 0
    pages = [c for c in DATA["cases"][:HAND] if c["html"] in gen.SET_PAGES or "role=\"list\"" in c["html"] and c["css"]]
    assert len(pages) == len(gen.SET_PAGES) + 2
    for case, w, nodes, ids, taken in _pages(pages):
        items = case["chromium"][str(w)]["items"]
        for n in nodes:
            eid = n.attrs.get("id")
            role = ar.explicit_role(n, dpub=True)
            if eid not in items or role not in ("list", "menu", "listbox", "tree", "tablist"):
                continue
            checked += 1
            said = ar.children_problem(n, ids, taken) or ""
            need = set(ar.T.REQUIRED_OWNED[role])
            got = [r for r in items[eid] if r in ar.T.ROLES]   # Chromium's own words (`Abbr`) are no role
            if case["html"] == P_BETWEEN:   # written down (below): the checker looks through the <p>
                assert got == ["paragraph"] and said == ""
                continue
            if set(got) & need:
                assert "holds no" not in said, (case["id"], w, said, got)
            elif got:
                assert "may only hold" in said, (case["id"], w, said, got)
            else:
                assert "holds no" in said, (case["id"], w, said, got)
            if "listitem" in got and "listitem" not in need:
                assert '(role "listitem")' in said, (case["id"], said)
    assert checked >= 20


@pytest.mark.parametrize("html,before,after", [
    ('<div role="list" id="h"><div style="display:list-item">a</div></div>', "holds no", None),
    ('<div role="list" id="h"><div><span style="display:list-item">a</span></div></div>', "holds no", None),
    ('<div role="menu" id="h"><div style="display:list-item">a</div></div>', "holds no", '(role "listitem")'),
    ('<div role="list" id="h"><div style="display:list-item" role="generic">a</div></div>', "holds no", "holds no"),
    ('<div role="list" id="h"><a style="display:list-item">a</a></div>', "holds no", "holds no"),
])
def test_what_changes_for_a_list(html, before, after):
    doc = ac.parse_html(f'<!DOCTYPE html><html lang="en"><head><title>t</title></head><body>{html}</body></html>')
    nodes = list(doc.root.walk())[1:]
    ids = ar.index(nodes)[0]
    taken = ar.owns_graph(nodes, ids)[0]
    real = ar.box_item
    ar.box_item = lambda *_a: False
    try:
        assert before in (ar.children_problem(ids["h"], ids, taken) or "")
    finally:
        ar.box_item = real
    said = ar.children_problem(ids["h"], ids, taken)
    assert said is None if after is None else after in said
    # called without the owner map, it gives the old axe-core answer, as every aria-v8+ rule does
    assert before in (ar.children_problem(ids["h"], ids) or "")


# ------------------------------------------------------------------ the pieces

@pytest.mark.parametrize("html,want", [
    ('<div style="display:list-item" id="t">x</div>', True),
    ('<div style="display:inline list-item" id="t">x</div>', True),
    ('<div style="display:block" id="t">x</div>', False),
    ('<li style="display:list-item" id="t">x</li>', False),          # aria-v16 reads <li>
    ('<p style="display:list-item" id="t">x</p>', False),
    ('<a style="display:list-item" id="t">x</a>', False),
    ('<foo style="display:list-item" id="t">x</foo>', True),
    ('<my-el style="display:list-item" id="t">x</my-el>', True),
    ('<div role="button" style="display:list-item" id="t">x</div>', False),
    ('<div role="none" style="display:list-item" id="t">x</div>', False),
    ('<div role="none" aria-label="x" style="display:list-item" id="t">x</div>', True),
    ('<svg><g style="display:list-item" id="t"></g></svg>', False),
    ('<ul><li><span style="display:inherit" id="t">x</span></li></ul>', True),
])
def test_box_item(html, want):
    doc = ac.parse_html(f'<!DOCTYPE html><html lang="en"><head><title>t</title></head><body>{html}</body></html>')
    nodes = list(doc.root.walk())[1:]
    ids = ar.index(nodes)[0]
    taken = ar.owns_graph(nodes, ids)[0]
    assert ar.box_item(ids["t"], ids, taken) is want


def test_box_tags_are_known_tags():
    assert ar._BOX_ITEM_TAGS <= ar._KNOWN_TAGS
    assert not ar._BOX_ITEM_TAGS & {"li", "p", "a", "section", "summary", "aside", "label", "datalist"}
    assert set(gen.TAGS) - {"foo", "my-el"} <= ar._KNOWN_TAGS


def test_sheet_record_gap_is_closed():
    """The five answers 0.5.335 pinned as not modelled (`tests/sheet_ax_chromium.json`) now match."""
    sheet = json.loads((TESTS / "sheet_ax_chromium.json").read_text(encoding="utf-8"))
    found = 0
    for c in sheet["cases"]:
        for case, w, nodes, ids, taken in _pages([{**c, "chromium": c["chromium"]}]):
            for n in nodes:
                eid = n.attrs.get("id")
                if eid and n.tag != "li" and "list-item" in ar.box_display(n).split() and not ar.screen_hidden(n):
                    found += 1
                    assert ar.chromium_role(n, ids, taken) == case["chromium"][str(w)]["roles"][eid] == "listitem"
    assert found == 5


def test_cli_help_names_this_pass(capsys):
    with pytest.raises(SystemExit):
        ar.main(["--help"])
    assert "aria-v28" in capsys.readouterr().out


# ------------------------------------------------------------------ the real site

SITE_PAGES = sorted(p.name for p in ROOT.glob("*.html"))


@pytest.mark.parametrize("name", SITE_PAGES)
def test_real_site_gets_the_same_answer(name):
    """No page on the site gives a box a list-item `display`, so its findings are the same with and
    without `box_item`."""
    doc = ac.parse_html((ROOT / name).read_text(encoding="utf-8"))
    rules, _missing = ac.page_sheet_rules(ROOT, name, doc)
    now = ar.check_page_sheets(doc, rules)
    real = ar.box_item
    ar.box_item = lambda *_a: False
    try:
        assert ar.check_page_sheets(doc, rules) == now
    finally:
        ar.box_item = real
