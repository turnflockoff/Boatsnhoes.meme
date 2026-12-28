"""Tests for `aria-v14`: a `<label>` inside a list, tab list, menu, list box or tree is looked
through when its items are counted, whatever global ARIA attributes or focus it has.

Chromium's tree calls a `<label>` `LabelText` (`kLabelText`), and its count of a set's items
(`ui/accessibility/ax_tree.cc`, `RecursivelyPopulateOrderedSetItemsMap`) walks down through
every node `AXNode::IsIgnoredContainerForOrderedSet()` (`ax_node.cc`) holds: ignored nodes,
`kGenericContainer`, `kLabelText`, `kListItem`, `kCell`, `kRow`, `kDetails` and a few more. The
`aria-v13` record stopped at a `<label>` as if it were an item of its own, and the checker
followed axe-core's rule there: a `<label tabindex="0">` or `<label title="...">` around the tabs
of a tab list was a child "with no role" and the tab list got a false "screen readers lose count
of the items". `tests/wrapper_attrs_chromium.json` (re-recorded in 0.5.312 by
`tests/make_wrapper_attrs_chromium.py`, which now walks through `LabelText` too; Chromium's
answers for the 421 earlier pages didn't change) holds six new hand-written label pages. See the
0.5.312 BUILD-LOG entry."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar, aria_tables as T

TESTS = Path(__file__).parent
RECORD = TESTS / "wrapper_attrs_chromium.json"
OLD = TESTS.parent / "tests" / "test_aria_wrapper_attrs.py"
PROTO = TESTS.parent
SITE = PROTO.parent
THROUGH = ("generic", "none", "LabelText", "Details")   # "Details" since 0.5.313 (aria-v15)
LOSE = "screen readers lose count of the items"
GLOBALS = ['aria-hidden="false"', 'aria-describedby="lbl"', 'aria-live="off"', 'aria-current="false"',
           'aria-roledescription="x"', 'aria-grabbed="false"', 'aria-label="n"', 'title="t"',
           'tabindex="0"', 'tabindex="-1"']
ITEMS = {"tablist": "tab", "menu": "menuitem", "menubar": "menuitem", "tree": "treeitem", "list": "listitem"}


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root.walk())[1:]


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


def _set(role: str, wrapper_attrs: str, tag: str = "label") -> str:
    item = ITEMS[role]
    return (f'<span id="lbl">L</span><div role="{role}" id="c"><div role="{item}">a</div>'
            f'<{tag} id="w" {wrapper_attrs}><div role="{item}">b</div></{tag}></div>')


@pytest.fixture
def rule_0_5_311(monkeypatch):
    """The 0.5.311 rule (`aria-v13`): only what Chromium calls `generic` is looked through."""
    monkeypatch.setattr(ar, "_counted_through", ar._chromium_generic)
    monkeypatch.setattr(ar, "_chromium_details", lambda v, role: False)


@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD.read_text("utf-8"))


def _page(html: str):
    nodes = _nodes(html)
    ids, _owners = ar.index(nodes)
    taken, _p = ar.owns_graph(nodes, ids)
    return nodes, ids, taken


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


# ------------------------------------------------------------------ the recorded Chromium answers

def test_every_label_the_checker_gives_no_role_is_labeltext_or_left_out(record):
    """What Chromium's tree calls each `<label>` this checker gives no role: `LabelText`, or
    `none` when a `role="none"`/`"presentation"` sticks; never an item or a landmark."""
    seen = set()
    n = 0
    for case in record["cases"]:
        nodes, ids, taken = _page(case["html"])
        for v in nodes:
            if v.tag == "label" and ar._ax_role(v, ids, taken) is None:
                n += 1
                seen.add(case["chromium"]["elements"][v.attrs["id"]][0])
                assert ar._counted_through(v)
    assert seen == {"LabelText", "none"}
    assert n == 68   # 67 until 0.5.313 added a <label> holding a <details>


def test_the_record_s_label_pages_are_the_ones_added(record):
    hand = [c["html"] for c in record["cases"][:record["hand"]]]
    assert record["hand"] == 41   # 27 until 0.5.313 added 14 <details> pages after them
    assert sum("<label" in h for h in hand) == 7   # one of the <details> pages holds a <label>
    assert all("<label" in h for h in hand[21:27])


def test_every_recorded_context_is_the_nearest_element_the_count_stops_at(record):
    """Going up Chromium's DOM from each element in Chromium's tree, past every element whose
    role the count walks through (`generic`, `none`, `LabelText`, since 0.5.313 `Details`), reaches its recorded context
    (elements left out of the tree entirely are recorded with none)."""
    n = 0
    for case in record["cases"]:
        el, parents = case["chromium"]["elements"], case["chromium"]["parents"]
        for eid, (role, ctx) in el.items():
            if role == "none" and ctx is None:
                continue
            up = parents[eid]
            while up is not None and el[up][0] in THROUGH:
                up = parents[up]
            assert up == ctx, (case["html"], eid)
            n += 1
    assert n > 4500


def test_the_0_5_311_rule_gets_54_more_containers_wrong(record, rule_0_5_311):
    wrong = [(h, cid) for h, cid, mine, theirs in _containers(record) if mine != theirs]
    assert len(wrong) == 81   # 27 with this rule (the <em>, <code>, <strong>, <p> ones); 73 until 0.5.313's <details> pages
    assert sum("<label" in h for h, _cid in wrong) >= 46


def test_the_new_rule_gets_every_label_container_right(record):
    for html, cid, mine, theirs in _containers(record):
        if "<label" in html and mine != theirs:
            nodes, ids, taken = _page(html)
            c = ids[cid]
            # what's left is the axe-core rule kept on purpose for the tags whose role Chromium stops at
            assert any(v.tag in ("em", "code", "strong", "p") for v in c.walk() if v is not c), html


# ------------------------------------------------------------------ what a page now gets

@pytest.mark.parametrize("attr", GLOBALS)
@pytest.mark.parametrize("role", ["tablist", "menu", "menubar", "tree"])
def test_a_flagged_label_around_an_item_no_longer_breaks_the_count(role, attr):
    assert not [m for m in _all(_set(role, attr)) if LOSE in m]


@pytest.mark.parametrize("attr", ['tabindex="0"', 'aria-busy="false"', 'aria-describedby="lbl"'])
def test_the_same_label_was_a_stray_child_under_0_5_311(attr, rule_0_5_311):
    got = _all(_set("tablist", attr))
    assert any(LOSE in m and "<label id='w'> (no role)" in m for m in got)


def test_a_tab_list_whose_only_tabs_sit_in_a_focusable_label_passes():
    html = ('<div role="tablist" id="c"><label id="w" tabindex="0"><span role="tab" id="i1">a</span>'
            '<span role="tab" id="i2">b</span></label></div>')
    assert not [m for m in _all(html) if 'role="tablist"' in m or "<label" in m]


def test_a_list_item_in_a_label_is_still_plain_text():
    """Chromium's item check (`aria-v9`) stops at a `<label>`, so the item inside is read as
    plain text whether or not the count walks through the label: that message stays."""
    got = _all(_set("list", 'aria-hidden="false"'))
    assert any("plain text" in m for m in got)
    assert not [m for m in got if LOSE in m and "<label" in m]


def test_a_label_holding_a_button_names_the_button():
    html = ('<div role="tablist" id="c"><div role="tab" id="i1">a</div><label id="w" aria-live="off">'
            '<button id="b1">b</button></label></div>')
    got = _all(html)
    assert any(LOSE in m and "<button id='b1'>" in m and "<label" not in m for m in got)


def test_a_label_with_a_role_of_its_own_still_stops_the_walk():
    got = _all('<div role="list" id="c"><label id="w" role="region" aria-label="n"><span role="listitem">b</span></label></div>')
    assert any(LOSE in m for m in got)


# Chromium 159's roles for these with `tabindex="0"` inside a tab list (probed for 0.5.312): legend
# Legend, mark, time, abbr Abbr, ins insertion, del and s deletion, em emphasis, code, strong,
# p paragraph, dfn term, sub subscript, sup superscript, blockquote, address group; only <label>
# was LabelText. None of these is on `IsIgnoredContainerForOrderedSet()`'s list.
@pytest.mark.parametrize("tag", ["em", "code", "strong", "p", "legend", "mark", "time", "abbr", "ins", "del",
                                 "s", "dfn", "sub", "sup", "blockquote"])
def test_tags_whose_role_the_count_stops_at_keep_axe_core_s_rule(tag):
    got = _all(_set("tablist", 'tabindex="0"', tag=tag))
    assert any(LOSE in m and f"<{tag} id='w'> (" in m for m in got)   # (no role), or <dfn>'s "term"


def test_axe_core_s_walk_is_unchanged_without_chromium_s_tree():
    nodes, ids, _taken = _page(_set("tablist", 'tabindex="0"'))
    got = [v.attrs.get("id") for v, _r in ar._owned_roles(ids["c"], ids, T.REQUIRED_OWNED["tablist"])]
    assert "w" in got


def test_help_names_the_rule():
    r = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                       capture_output=True, text=True, timeout=60)
    assert "aria-v14" in r.stdout


# ------------------------------------------------------------------ the real site

def test_the_real_site_reads_the_same_under_both_rules(monkeypatch):
    """No page on the site puts a `<label>` inside a role that needs items, so the checker gives
    the same answer as 0.5.311."""
    pages = sorted(SITE.glob("*.html")) + sorted(SITE.glob("*/index.html"))
    assert len(pages) > 10
    new = {str(p): ar.check_nodes(list(ac.parse_html(p.read_text("utf-8")).root.walk())[1:]) for p in pages}
    monkeypatch.setattr(ar, "_counted_through", ar._chromium_generic)
    old = {str(p): ar.check_nodes(list(ac.parse_html(p.read_text("utf-8")).root.walk())[1:]) for p in pages}
    assert new == old
