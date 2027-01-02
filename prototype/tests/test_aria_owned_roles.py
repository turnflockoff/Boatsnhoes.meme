"""Tests for `aria-v8`: the role checks (`aria-v2`: a list item outside a list, a list with no
items, a tab list holding a button) follow `aria-owns` the way Chromium does, the same way the
table checks have since `aria-v7`.

Until 0.5.305 these checks followed `aria-owns` the way axe-core does: whatever an `aria-owns`
lists is added to the owner, but never taken away from where the page writes it, and a hidden
owner, a second owner or an owner listing itself still counted. `tests/owned_roles_chromium.json`
(written by `tests/make_owned_roles_chromium.py`) records, for 410 small pages, the role and the
container of every element in Chromium 159's accessibility tree; these tests prove the checker
finds the same container for every element on every page that keeps ARIA's rules. See the
0.5.306 BUILD-LOG entry for the before/after and the deliberate breaks."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

RECORD = Path(__file__).with_name("owned_roles_chromium.json")
MAKER = Path(__file__).with_name("make_owned_roles_chromium.py")
ITEMS = ("listitem", "option", "treeitem", "tab", "menuitem")
# Items in their container (in Chromium's tree too) that Chromium still hands on as "generic".
# 0.5.306 listed 5 here as not understood; 0.5.307 (`aria-v9`) found why (Chromium looks for an
# item's list in the page as written, or in the item's own aria-owns owner, never through a
# moved wrapper), and the checker names all of them now.
KNOWN_DEMOTED: set = set()


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root.walk())[1:]


def _page(html: str):
    nodes = _nodes(html)
    ids, owners = ar.index(nodes)
    taken, problems = ar.owns_graph(nodes, ids)
    return nodes, ids, owners, taken, problems


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


def _context(n, ids, taken, chrome: dict):
    """The nearest element above `n` with a role, going up the way a screen reader does."""
    v = ar._ax_parent(n, taken)
    while v is not None:
        i = v.attrs.get("id")
        if ar.resolved_role(v, ids) is not None and not (i in chrome and chrome[i][0] in ("generic", "none")):
            return i
        v = ar._ax_parent(v, taken)
    return None


LI = '<div role="listitem" id="{}">x</div>'.format


# ------------------------------------------------------------------ the recorded Chromium answers

@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD.read_text("utf-8"))


def _tidy(record):
    """(case, nodes, ids, owners, taken) for each recorded page that keeps ARIA's rules."""
    for case in record["cases"]:
        if case["elements"] is None:
            continue
        nodes, ids, owners, taken, _p = _page(case["html"])
        if not taken.unsure:
            yield case, nodes, ids, owners, taken


def test_the_record_says_what_made_it(record):
    assert record["generator"] == "tests/make_owned_roles_chromium.py"
    assert record["chromium"].startswith("159.")
    assert record["hand"] == 10 and record["generated"] == 400
    assert len(record["cases"]) == 410
    assert all(c["elements"] is not None for c in record["cases"])   # Chromium answered every page


def test_the_record_is_what_the_maker_writes_today(record):
    """Same seed, same pages: the stored pages are the ones the maker builds (no browser needed)."""
    spec = importlib.util.spec_from_file_location("make_owned_roles_chromium", MAKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert [c["html"] for c in record["cases"]] == mod.cases()


def test_every_element_on_a_page_that_keeps_the_rules_sits_where_chromium_puts_it(record):
    pages = elements = moved = 0
    differ = []
    for case, _n, ids, _o, taken in _tidy(record):
        pages += 1
        chrome = case["elements"]
        for eid, (_role, up) in chrome.items():
            n = ids[eid]
            elements += 1
            moved += id(n) in taken
            assert not ar.screen_hidden(n), (case["id"], eid)   # Chromium shows it, so must we
            if _context(n, ids, taken, chrome) != up:
                differ.append((case["id"], eid))
    assert differ == []
    assert pages >= 340 and elements >= 2800 and moved >= 750


def test_nothing_chromium_leaves_out_is_counted(record):
    for case, nodes, ids, _o, _t in _tidy(record):
        for n in nodes:
            i = n.attrs.get("id")
            if i and ar.resolved_role(n, ids) and not ar.screen_hidden(n):
                assert i in case["elements"], (case["id"], i)


def test_every_item_chromium_drops_to_generic_is_named_unless_known(record):
    """Chromium hands a list item, option or tree item with no container on as "generic"; the
    checker says it must sit inside one (KNOWN_DEMOTED: the 5 that do sit in one)."""
    dropped = named = 0
    quiet = set()
    for case, _n, ids, owners, taken in _tidy(record):
        for eid, (crole, _up) in case["elements"].items():
            n = ids[eid]
            if ar.explicit_role(n) in ITEMS and crole == "generic":
                dropped += 1
                if ar.parent_problem(n, ids, owners, taken):
                    named += 1
                else:
                    quiet.add((case["id"], eid))
    assert quiet == KNOWN_DEMOTED
    assert dropped >= 250 and named == dropped - len(KNOWN_DEMOTED)


def test_the_checker_gives_every_item_the_role_chromium_gives_it(record):
    """`aria-v9`: an item Chromium reads as plain text is plain text to the checker too (the 5
    that 0.5.306 couldn't explain included), and every item Chromium keeps, it keeps."""
    items = demoted = 0
    differ = []
    for case, _n, ids, _o, taken in _tidy(record):
        for eid, (crole, _up) in case["elements"].items():
            n = ids[eid]
            if ar.explicit_role(n) not in ("listitem", "option", "treeitem"):
                continue
            items += 1
            mine = ar._ax_role(n, ids, taken) or "generic"
            demoted += mine == "generic"
            if mine != crole:
                differ.append((case["id"], eid, mine, crole))
    assert differ == []
    assert items >= 700 and demoted >= 250


def test_the_five_0_5_306_could_not_explain_are_named_for_why(record):
    by = {c["id"]: c for c in record["cases"]}
    nodes, ids, owners, taken, _p = _page(by["p4"]["html"])
    why = ar.parent_problem(ids["x"], ids, owners, taken)
    assert "reaches <div id='a'> only through <div id='w'>, which an aria-owns moved there" in why
    assert "plain text, not a listitem" in why
    for pid, eid in (("p21", "i8"), ("p256", "i2"), ("p260", "i5"), ("p345", "i5")):
        nodes, ids, owners, taken, _p = _page(by[pid]["html"])
        assert ar.orphaned_item(ids[eid], ids, taken), (pid, eid)
        assert "Chromium reads it as plain text" in ar.parent_problem(ids[eid], ids, owners, taken)


def test_pages_that_break_the_rules_are_left_out_on_purpose(record):
    broken = [c for c in record["cases"] if _page(c["html"])[3].unsure]
    assert 40 <= len(broken) <= 100


@pytest.mark.parametrize("i", range(10))
def test_each_hand_case_matches_chromium(record, i):
    case = record["cases"][i]
    _nodes_, ids, _o, taken, _p = _page(case["html"])
    assert not taken.unsure
    for eid, (_role, up) in case["elements"].items():
        assert _context(ids[eid], ids, taken, case["elements"]) == up, (i, eid)


# ------------------------------------------------------------------ what 0.5.305 got wrong

def test_a_list_whose_only_item_was_taken_away_is_empty():
    html = f'<div role="list" id="a">{LI("x")}</div><div role="list" id="b" aria-owns="x"></div>'
    found = _all(html)
    assert any(f.startswith("<div id='a'>: role=\"list\" holds no \"listitem\"") for f in found)
    assert not any(f.startswith("<div id='b'>") for f in found)


def test_a_tablist_whose_tab_was_taken_away_is_empty_and_the_tab_is_alone():
    found = _all('<div role="tablist" id="a"><div role="tab" id="t1">t</div></div><div id="w" aria-owns="t1"></div>')
    assert any("<div id='a'>: role=\"tablist\" holds no \"tab\"" in f for f in found)
    assert any("<div id='t1'>: role=\"tab\" must sit inside \"tablist\"" in f for f in found)


def test_a_hidden_owner_gives_an_item_no_list():
    found = _all(f'<div role="list" id="a" hidden aria-owns="x"></div>{LI("x")}')
    assert any("<div id='x'>: role=\"listitem\" must sit inside \"list\"" in f for f in found)


def test_a_button_taken_out_of_a_list_no_longer_counts_against_it():
    found = _all(f'<div role="list" id="a">{LI("y")}<button id="btn">b</button></div><div id="w" aria-owns="btn"></div>')
    assert found == []


def test_an_owner_listing_itself_is_named_once_and_holds_nothing_new():
    found = _all(f'<div role="list" id="a" aria-owns="a">{LI("y")}</div>')
    assert found == ["<div id='a'>: aria-owns lists this element itself; a browser ignores that "
                     "(take its id out of the list)"]


def test_two_owners_give_one_message_not_four():
    found = _all(f'<div role="list" id="a" aria-owns="x"></div><div role="list" id="b" aria-owns="x"></div>{LI("x")}')
    assert len(found) == 1 and "is in the aria-owns of 2 elements" in found[0]


def test_an_item_taken_out_of_a_plain_wrapper_leaves_the_list_empty():
    """The list looks through its role-less <div>, and finds what Chromium finds there: nothing."""
    found = _all(f'<div role="list" id="a"><div>{LI("x")}</div></div><div role="list" id="b" aria-owns="x"></div>')
    assert any("<div id='a'>: role=\"list\" holds no \"listitem\"" in f for f in found)


def test_two_owners_leave_the_list_they_take_from_unjudged():
    """The button may or may not leave list c (Chromium's pick can't be read off the page), so c
    isn't told it holds a button; the two-owner message is the one message."""
    found = _all(f'<div role="list" id="c">{LI("y")}<button id="btn">b</button></div>'
                 '<div id="a" aria-owns="btn"></div><div id="b" aria-owns="btn"></div>')
    assert len(found) == 1 and "is in the aria-owns of 2 elements" in found[0]


def test_an_item_inside_a_contested_wrapper_isnt_judged_either():
    found = _all(f'<div id="w">{LI("y")}</div>'
                 '<div role="list" id="a" aria-owns="w"></div><div role="list" id="b" aria-owns="w"></div>')
    assert len(found) == 1 and "<div id='w'> is in the aria-owns of 2 elements" in found[0]


def test_a_loop_gives_only_the_loop_messages():
    found = _all('<div role="list" id="a" aria-owns="x"></div><div role="listitem" id="x" aria-owns="a">x</div>')
    assert found and all("make a loop" in f for f in found)


def test_a_wrapper_with_aria_owns_inside_a_list_hands_the_list_what_it_owns():
    """Chromium keeps such a <div> as a "generic" child of the list and counts the list's items
    through it (`aria-v13`), so the stray child is the button it takes in. Until 0.5.310 the
    message named the <div> (axe-core's rule: an `aria-owns` stops the walk)."""
    found = _all(f'<div role="list" id="a">{LI("y")}<div aria-owns="btn"></div></div><button id="btn">b</button>')
    assert found == ["<div id='a'>: role=\"list\" may only hold \"listitem\" items, but holds <button id='btn'> "
                     "(role \"button\"); screen readers lose count of the items (wrap other content in an item, "
                     "or move it out)"]


# ------------------------------------------------------------------ owning what holds you

def test_owning_an_element_around_you_is_ignored_even_once_you_are_moved():
    """w3 sits in the listbox c2 and lists it; c1 takes w3 away. Chromium still ignores w3's claim
    (record page p379): c2 stays where it is and keeps its options."""
    html = ('<div role="listbox" id="c2"><div id="w3" aria-owns="c2"></div><div role="option" id="i4">a</div></div>'
            '<div role="list" id="c1" aria-owns="w3"></div>')
    _n, ids, _o, taken, problems = _page(html)
    assert id(ids["c2"]) not in taken and taken[id(ids["w3"])] is ids["c1"]
    assert problems == ["<div id='w3'>: aria-owns lists <div id='c2'>, which holds this element in the page; "
                        "a browser ignores that (take its id out of the list)"]
    assert taken.unsure == set()


def test_a_loop_made_only_by_moves_is_still_a_loop():
    html = ('<table id="t15"><tr id="r16" aria-owns="r2"><td>x</td></tr></table>'
            '<div role="grid" id="t0"><div role="row" id="r2" aria-owns="t15"><div role="gridcell">c</div></div></div>')
    _n, _ids, _o, taken, problems = _page(html)
    assert taken == {} and len(problems) == 2 and all("make a loop" in p for p in problems)
    assert taken.unsure


# ------------------------------------------------------------------ the old way is still there

def test_without_the_owner_map_the_checks_read_aria_owns_the_way_axe_core_does():
    """Callers that pass no `taken` get the 0.5.305 answer (axe-core's getOwnedVirtual)."""
    nodes, ids, owners, taken, _p = _page(f'<div role="list" id="a">{LI("x")}</div><div role="list" id="b" aria-owns="x"></div>')
    assert ar.children_problem(ids["a"], ids) is None
    assert "holds no" in ar.children_problem(ids["a"], ids, taken)
    nodes, ids, owners, taken, _p = _page(f'<div role="list" id="a" hidden aria-owns="x"></div>{LI("x")}')
    assert ar.parent_problem(ids["x"], ids, owners) is None
    assert ar.parent_problem(ids["x"], ids, owners, taken)


def test_an_empty_owner_map_changes_nothing():
    nodes, ids, owners, _t, _p = _page(f'<div role="list" id="a">{LI("x")}</div><div role="listitem" id="y">y</div>')
    empty = ar.Owned()
    assert ar.children_problem(ids["a"], ids, empty) is None
    assert ar.parent_problem(ids["y"], ids, owners, empty) == ar.parent_problem(ids["y"], ids, owners)


def test_the_site_writes_no_aria_owns_so_its_answer_is_unchanged():
    root = Path(__file__).resolve().parents[2]
    for page in sorted(root.glob("*.html")) + sorted((root / "reports").glob("*.html")):
        nodes = list(ac.parse_html(page.read_text("utf-8")).root.walk())[1:]
        ids, owners = ar.index(nodes)
        taken, _p = ar.owns_graph(nodes, ids)
        assert taken == {} and owners == {}, page.name
        for n in nodes:
            assert ar.check_structure(n, ids, owners, taken) == ar.check_structure(n, ids, owners), page.name
