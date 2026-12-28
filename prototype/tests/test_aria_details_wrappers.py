"""Tests for `aria-v15`: a `<details>` inside a tab list, menu bar, list, menu, list box or tree is
looked through when its items are counted, and passed when an item looks for its set.

This checker reads a `<details>` as `group`, and so does the DevTools protocol, but Chromium's
own raw role for it (the protocol's `chromeRole`) is `kDetails`: 34 in Chromium 159, just before
`<dialog>`'s 35, while a real `role="group"` or a `<fieldset>` is `kGroup`, 93. Chromium's count
of a set's items (`ui/accessibility/ax_tree.cc`, `RecursivelyPopulateOrderedSetItemsMap`) and its
search for an item's set (`AXNode::GetOrderedSet()`, `ax_node.cc`) both walk past every node
`AXNode::IsIgnoredContainerForOrderedSet()` holds, and that list names `kDetails` (read verbatim
from `ax_node.cc` on the main branch for 0.5.313). Until 0.5.312 a tab list holding its tabs in a
`<details open>` got two false messages: "holds <details> (role "group"); screen readers lose
count of the items" and "role="tab" must sit inside "tablist"". `tests/wrapper_attrs_chromium.json`
(re-recorded in 0.5.313 by `tests/make_wrapper_attrs_chromium.py`, which now records a raw
`kDetails` as "Details"; Chromium's answers for every earlier page didn't change) holds 14 new
hand-written `<details>` pages. See the 0.5.313 BUILD-LOG entry."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar, aria_tables as T

TESTS = Path(__file__).parent
RECORD = TESTS / "wrapper_attrs_chromium.json"
MAKER = TESTS / "make_wrapper_attrs_chromium.py"
PROTO = TESTS.parent
SITE = PROTO.parent
THROUGH = ("generic", "none", "LabelText", "Details")
LOSE = "screen readers lose count of the items"
INSIDE = "must sit inside"
GLOBALS = ['aria-hidden="false"', 'aria-describedby="lbl"', 'aria-live="off"', 'aria-current="false"',
           'aria-roledescription="x"', 'aria-label="n"', 'title="t"', 'tabindex="0"', 'tabindex="-1"']
# roles whose items don't take a `group` (so axe-core's rule stopped at the <details>), and roles that do
NO_GROUP = {"tablist": "tab"}
WITH_GROUP = {"menu": "menuitem", "menubar": "menuitem"}


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root.walk())[1:]


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


def _page(html: str):
    nodes = _nodes(html)
    ids, _owners = ar.index(nodes)
    taken, _p = ar.owns_graph(nodes, ids)
    return nodes, ids, taken


def _set(role: str, item: str, details_attrs: str = "open") -> str:
    return (f'<span id="lbl">L</span><div role="{role}" id="c"><div role="{item}">a</div>'
            f'<details id="w" {details_attrs}><div role="{item}">b</div><div role="{item}">c</div></details></div>')


@pytest.fixture
def rule_0_5_312(monkeypatch):
    """The 0.5.312 rule (`aria-v14`): a `<details>` is a `group` like any other."""
    monkeypatch.setattr(ar, "_chromium_details", lambda v, role: False)


@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD.read_text("utf-8"))


@pytest.fixture(scope="module")
def maker():
    spec = importlib.util.spec_from_file_location("make_wrapper_attrs_chromium", MAKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _containers(record):
    """(html, container id, the checker's children, Chromium's children) for every recorded container."""
    for case in record["cases"]:
        nodes, ids, taken = _page(case["html"])
        for c in nodes:
            role = ar.explicit_role(c, dpub=True)
            required = T.REQUIRED_OWNED.get(role or "")
            cid = c.attrs.get("id", "")
            if not required or not cid.startswith("c"):
                continue
            mine = {v.attrs["id"] for v, _r in ar._owned_roles(c, ids, required, taken)}
            theirs = {e for e, (r, ctx) in case["chromium"]["elements"].items() if ctx == cid and r not in THROUGH}
            yield case["html"], cid, mine, theirs


def _details_pages(record) -> list[dict]:
    return [c for c in record["cases"] if "<details" in c["html"]]


# ------------------------------------------------------------------ the recorded Chromium answers

def test_the_record_names_chromium_s_raw_role_for_details(record):
    assert record["details_role"] == 34   # kDetails in Chromium 159 (kDialog is 35, kGroup 93)


def test_the_record_s_details_pages_are_the_fourteen_added_after_the_labels(record):
    hand = [c["html"] for c in record["cases"][:record["hand"]]]
    assert record["hand"] == 41
    assert [("<details" in h) for h in hand] == [False] * 27 + [True] * 14
    assert len(_details_pages(record)) == 14   # no generated page draws a <details>


def test_every_details_is_kdetails_exactly_when_the_checker_says_so(record):
    """Each recorded `<details>`: Chromium's tree says "Details" (`kDetails`) exactly when
    `_chromium_details` does, and "group" (`kGroup`) for the two whose role attribute says group."""
    seen = {True: 0, False: 0}
    for case in _details_pages(record):
        nodes, ids, taken = _page(case["html"])
        for v in nodes:
            if v.tag != "details":
                continue
            mine = ar._chromium_details(v, ar._ax_role(v, ids, taken))
            theirs = case["chromium"]["elements"][v.attrs["id"]][0]
            assert theirs == ("Details" if mine else "group"), case["html"]
            seen[mine] += 1
    assert seen == {True: 12, False: 2}


def test_a_summary_is_a_disclosure_triangle_the_count_stops_at(record):
    n = 0
    for case in _details_pages(record):
        for eid, (role, ctx) in case["chromium"]["elements"].items():
            if eid.startswith("s"):
                assert role == "DisclosureTriangle" and ctx == "c"
                n += 1
    assert n == 2


def test_the_new_rule_gets_every_details_container_right(record):
    got = [(h, cid) for h, cid, mine, theirs in _containers(record) if "<details" in h and mine != theirs]
    assert got == []
    assert sum(1 for h, *_r in _containers(record) if "<details" in h) == 14


def test_the_0_5_312_rule_gets_8_details_containers_wrong(record, rule_0_5_312):
    """The record tells the rules apart: with a `<details>` read as any group, 8 of the 14
    `<details>` containers hold it (or its `<summary>`'s neighbour) instead of what Chromium
    counts. The menus, the list box and the tree take a group as an item, so axe-core's rule
    already looked through it there."""
    wrong = [(h, cid) for h, cid, mine, theirs in _containers(record) if mine != theirs]
    assert len(wrong) == 35   # 27 with this rule: the <em>, <code>, <strong>, <p> ones kept on purpose
    assert sum("<details" in h for h, _cid in wrong) == 8


def test_the_maker_records_kdetails_as_details_and_anything_else_as_the_protocol_says(maker):
    assert maker._role({"role": {"value": "group"}, "chromeRole": {"value": 34}}, 34) == "Details"
    assert maker._role({"role": {"value": "group"}, "chromeRole": {"value": 93}}, 34) == "group"
    assert maker._role({"role": {"value": "LabelText"}, "chromeRole": {"value": 104}}, 34) == "LabelText"
    assert maker._role({"role": {"value": "generic"}}, 34) == "generic"
    assert maker._role({"role": {"value": "group"}, "chromeRole": {"value": 34}}, None) == "group"


def test_the_maker_walks_through_details(maker):
    assert "Details" in maker.THROUGH and "group" not in maker.THROUGH
    nodes = [{"nodeId": "1", "role": {"value": "tablist"}, "backendDOMNodeId": 1},
             {"nodeId": "2", "parentId": "1", "role": {"value": "group"}, "chromeRole": {"value": 34}, "backendDOMNodeId": 2},
             {"nodeId": "3", "parentId": "2", "role": {"value": "tab"}, "backendDOMNodeId": 3}]
    got = maker._elements(nodes, {1: "c", 2: "w", 3: "i1"}, 34)
    assert got == {"c": ["tablist", None], "w": ["Details", "c"], "i1": ["tab", "c"]}
    nodes[1]["chromeRole"] = {"value": 93}   # a real group stops the walk
    assert maker._elements(nodes, {1: "c", 2: "w", 3: "i1"}, 34)["i1"] == ["tab", "w"]


# ------------------------------------------------------------------ what a page now gets

@pytest.mark.parametrize("attr", GLOBALS)
def test_a_tab_list_holding_tabs_in_a_details_passes(attr):
    got = _all(_set("tablist", "tab", f"open {attr}"))
    assert not [m for m in got if LOSE in m or INSIDE in m], got


@pytest.mark.parametrize("attr", ['tabindex="0"', 'aria-busy="false"', ''])
def test_the_same_tab_list_got_two_false_messages_under_0_5_312(attr, rule_0_5_312):
    got = _all(_set("tablist", "tab", f"open {attr}"))
    assert any(LOSE in m and "<details id='w'> (role \"group\")" in m for m in got)
    assert any('role="tab" must sit inside "tablist"' in m for m in got)


@pytest.mark.parametrize("role,item", sorted(WITH_GROUP.items()))
@pytest.mark.parametrize("attr", ['tabindex="0"', 'aria-label="n"', ''])
def test_menus_pass_either_way(role, item, attr):
    assert not [m for m in _all(_set(role, item, f"open {attr}")) if LOSE in m or INSIDE in m]


@pytest.mark.parametrize("passed_over", ['role="foo"', 'role="region"', 'role="none" tabindex="0"', 'role="presentation"'])
def test_a_role_chromium_passes_over_keeps_it_a_details(passed_over):
    """`role="foo"`, an unnamed `role="region"` and a `role="none"` undone by focus fall back to
    the tag (recorded: Chromium says `kDetails`); a kept `role="presentation"` leaves it out."""
    got = _all(_set("tablist", "tab", f"open {passed_over}"))
    assert not [m for m in got if LOSE in m or INSIDE in m], got


@pytest.mark.parametrize("group", ['role="group"', 'role="foo group"', 'role="group foo"'])
def test_a_details_whose_role_says_group_still_stops_the_walk(group):
    got = _all(_set("tablist", "tab", f"open {group}"))
    assert any(LOSE in m and "<details id='w'>" in m for m in got)
    assert any(INSIDE in m for m in got)


def test_a_named_region_still_stops_the_walk():
    got = _all(_set("tablist", "tab", 'open role="region" aria-label="n"'))
    assert any(LOSE in m and "<details id='w'> (role \"region\")" in m for m in got)


def test_the_summary_still_counts_as_a_child():
    html = ('<div role="tablist" id="c"><details id="w" open><summary id="s1">s</summary>'
            '<span role="tab" id="i1">a</span></details></div>')
    got = _all(html)
    assert any(LOSE in m and "<summary id='s1'> (role \"button\")" in m and "<details" not in m.split("holds")[1] for m in got)
    assert not [m for m in got if INSIDE in m]


def test_a_closed_details_hides_its_tabs_and_leaves_the_summary():
    html = ('<div role="tablist" id="c"><details id="w"><summary id="s1">s</summary>'
            '<span role="tab" id="i1">a</span></details></div>')
    got = _all(html)
    assert any(LOSE in m and "<summary id='s1'>" in m for m in got)


def test_a_details_holding_a_button_names_the_button():
    got = _all('<div role="tablist" id="c"><div role="tab">a</div><details id="w" open aria-hidden="false">'
               '<button id="b1">b</button></details></div>')
    assert any(LOSE in m and "<button id='b1'>" in m and "<details" not in m for m in got)


@pytest.mark.parametrize("role,item", [("list", "listitem"), ("listbox", "option"), ("tree", "treeitem")])
def test_an_item_chromium_checks_is_still_plain_text_in_a_details(role, item):
    """Chromium's item check (`aria-v9`) stops at a `<details>` (recorded: the item is `generic`),
    so those items get the "plain text" message, now for a list too instead of "must sit inside"."""
    got = _all(_set(role, item))
    assert any(f'role="{item}" sits inside <details' in m and "plain text" in m for m in got)
    assert not [m for m in got if LOSE in m or INSIDE in m]


def test_a_list_item_in_a_details_said_must_sit_inside_under_0_5_312(rule_0_5_312):
    got = _all(_set("list", "listitem"))
    assert any('role="listitem" must sit inside "list"' in m for m in got)


def test_details_inside_a_label_inside_a_wrapper_are_all_walked_through():
    html = ('<div role="tablist" id="c"><label id="w0" tabindex="0"><details id="w" open>'
            '<div id="w2" aria-live="off"><span role="tab" id="i1">a</span></div></details></label></div>')
    assert not [m for m in _all(html) if LOSE in m or INSIDE in m]


def test_a_tab_in_a_details_with_no_tab_list_still_has_no_set():
    got = _all('<details open><div role="tab">b</div></details>')
    assert any('role="tab" must sit inside "tablist"' in m for m in got)


def test_the_count_without_chromium_s_tree_is_unchanged():
    nodes, ids, _taken = _page(_set("tablist", "tab"))
    got = [v.attrs.get("id") for v, _r in ar._owned_roles(ids["c"], ids, T.REQUIRED_OWNED["tablist"])]
    assert "w" in got


def test_the_parent_walk_without_chromium_s_tree_is_unchanged():
    nodes, ids, _taken = _page(_set("tablist", "tab"))
    tab = [v for v in nodes if v.attrs.get("role") == "tab"][-1]
    assert ar._missing_context(tab, "tab", ["tablist"], False, ids) == ["tablist"]
    assert ar._missing_context(tab, "tab", ["tablist"], False, ids, _taken) is None


@pytest.mark.parametrize("tag", ["fieldset", "optgroup"])
def test_other_tags_read_as_group_are_not_details(tag):
    nodes, ids, taken = _page(f'<{tag} id="w">x</{tag}>')
    v = ids["w"]
    assert not ar._chromium_details(v, ar._ax_role(v, ids, taken))


def test_help_names_the_rule():
    r = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                       capture_output=True, text=True, timeout=60)
    assert "aria-v15" in r.stdout


# ------------------------------------------------------------------ the real site

def test_the_real_site_reads_the_same_under_both_rules(monkeypatch):
    """The site has 30 `<details>`, none inside a role that needs items, so the checker gives the
    same answer as 0.5.312."""
    pages = sorted(SITE.glob("*.html")) + sorted(SITE.glob("*/index.html"))
    assert len(pages) > 10
    trees = {str(p): list(ac.parse_html(p.read_text("utf-8")).root.walk())[1:] for p in pages}
    assert sum(1 for t in trees.values() for v in t if getattr(v, "tag", None) == "details") >= 20
    new = {k: ar.check_nodes(t) for k, t in trees.items()}
    monkeypatch.setattr(ar, "_chromium_details", lambda v, role: False)
    old = {k: ar.check_nodes(t) for k, t in trees.items()}
    assert new == old
