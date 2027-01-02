"""Tests for `aria-v16`: an `<li>` is read the way Chromium 159's tree reads it.

axe-core gives every `<li>` the role `listitem` unless its list is `role="none"`/`"presentation"`,
so `<ul role="menu"><li><a role="menuitem">` fails its required-children rule. Chromium marks
such an `<li>` ignored instead: it keeps an `<li>` a list item only when its parent `<ul>`, `<ol>`
or `<menu>` has no role attribute, an empty one, or one written exactly `list` or `directory`.
`LIST`, `" list"`, `"list foo"`, `" "` and `"foo"` all drop it, though Chromium reads each of those
lists as a list; so does `role="none"` undone by focus or a name. The `<li>`'s own focus or ARIA
attributes don't bring it back; a role word of its own Chromium takes does. Until 0.5.313 this
checker followed axe-core, and a menu or tab list built from a list got two false messages.
`tests/list_item_roles_chromium.json` (written by `tests/make_list_item_roles_chromium.py`: 25
hand-written pages and 300 from a fixed seed, 2,658 elements, twice byte for byte) is the record.
See the 0.5.314 BUILD-LOG entry."""
from __future__ import annotations

import collections
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
RECORD = TESTS / "list_item_roles_chromium.json"
MAKER = TESTS / "make_list_item_roles_chromium.py"
PROTO = TESTS.parent
DROPPED = "isn't written exactly \"list\""
LOSE = "screen readers lose count of the items"
INSIDE = "must sit inside"
EMPTY = "announces it empty"
PLAIN = "plain text"


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root.walk())[1:]


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


def _page(html: str):
    nodes = _nodes(html)
    ids, _owners = ar.index(nodes)
    taken, _p = ar.owns_graph(nodes, ids)
    return nodes, ids, taken


def _by_id(nodes, eid):
    return next(n for n in nodes if n.attrs.get("id") == eid)


@pytest.fixture
def rule_0_5_313(monkeypatch):
    """The 0.5.313 rule (`aria-v15`): axe-core's, an `<li>` is a list item unless its list is
    `role="none"`/`"presentation"`."""
    monkeypatch.setattr(ar, "li_dropped", lambda n: False)


@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD.read_text("utf-8"))


@pytest.fixture(scope="module")
def maker():
    spec = importlib.util.spec_from_file_location("make_list_item_roles_chromium", MAKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _agrees(mine: str | None, theirs: str) -> bool:
    """This checker's role (None: no role) against Chromium's (`none`: ignored or left out)."""
    if mine is None:
        return theirs in ("none", "generic")
    return ar._CHROMIUM_SAME.get(mine, mine) == theirs


def _wrong(record) -> collections.Counter:
    """Elements whose role this checker reads differently from Chromium, by the first letter of
    their id (`c` list, `l` list item, `i` item inside one, `w` wrapper)."""
    out: collections.Counter = collections.Counter()
    for case in record["cases"]:
        nodes, ids, taken = _page(case["html"])
        for v in nodes:
            eid = v.attrs.get("id")
            if not eid or eid == "lbl":
                continue
            if not _agrees(ar._ax_role(v, ids, taken), case["chromium"]["roles"][eid]):
                out[eid[0]] += 1
    return out


# ------------------------------------------------------------------ the recorded Chromium answers

def test_the_record_is_exactly_what_the_generator_writes(record, maker):
    assert [c["html"] for c in record["cases"]] == maker.cases()
    assert record["generator"] == "tests/make_list_item_roles_chromium.py"
    assert record["seed"] == maker.SEED and record["generated"] == maker.GENERATED == 300
    assert record["hand"] == len(maker.HAND) == 25
    assert record["chromium"].startswith("159.")


def test_the_generator_is_deterministic(maker):
    assert maker.generated() == maker.generated()


def test_chromium_answered_every_page(record):
    assert all(c["chromium"] is not None for c in record["cases"])
    assert sum(len(c["chromium"]["roles"]) for c in record["cases"]) == 2658


def test_this_checker_s_parser_builds_the_same_pages(record):
    for case in record["cases"]:
        nodes = _nodes(case["html"])
        mine = {}
        for n in nodes:
            if "id" in n.attrs:
                up = n.parent
                while up is not None and up.parent is not None and "id" not in up.attrs:
                    up = up.parent
                mine[n.attrs["id"]] = up.attrs.get("id") if up is not None and up.parent is not None else None
        assert mine == case["chromium"]["parents"], case["html"]


def test_the_record_holds_both_answers_for_an_li(record):
    seen = collections.Counter(r for c in record["cases"] for e, r in c["chromium"]["roles"].items() if e[0] == "l")
    assert seen["listitem"] > 200 and seen["none"] > 400
    assert seen["tab"] and seen["menuitem"] and seen["group"] and seen["generic"]


def test_every_recorded_element_s_role_is_chromium_s(record):
    assert _wrong(record) == collections.Counter()


def test_the_0_5_313_rule_gets_553_list_items_wrong(record, rule_0_5_313):
    assert _wrong(record) == collections.Counter({"l": 553})


def test_an_li_is_dropped_exactly_when_li_dropped_says_so(record):
    """Each recorded `<li>` with no role attribute: Chromium marks it ignored exactly when
    `li_dropped` is true (and keeps it a list item otherwise)."""
    seen = collections.Counter()
    for case in record["cases"]:
        nodes, _ids, _taken = _page(case["html"])
        for v in nodes:
            if v.tag != "li" or "role" in v.attrs:
                continue
            theirs = case["chromium"]["roles"][v.attrs["id"]]
            assert theirs == ("none" if ar.li_dropped(v) else "listitem"), case["html"]
            seen[theirs] += 1
    assert seen == {"none": 351, "listitem": 88}


def test_the_li_s_own_focus_or_attributes_don_t_bring_it_back(record):
    n = 0
    for case in record["cases"]:
        nodes, _ids, _taken = _page(case["html"])
        for v in nodes:
            if v.tag == "li" and "role" not in v.attrs and ar.li_dropped(v) and len(v.attrs) > 1:
                assert case["chromium"]["roles"][v.attrs["id"]] == "none"
                n += 1
    assert n > 100


# ------------------------------------------------------------------ li_dropped

@pytest.mark.parametrize("html,dropped", [
    ('<ul><li id="x">a</li></ul>', False),
    ('<ul role=""><li id="x">a</li></ul>', False),
    ('<ul role="list"><li id="x">a</li></ul>', False),
    ('<ol role="directory"><li id="x">a</li></ol>', False),
    ('<menu><li id="x">a</li></menu>', False),
    ('<ul role="menu"><li id="x">a</li></ul>', True),
    ('<menu role="tablist"><li id="x">a</li></menu>', True),
    ('<ul role=" "><li id="x">a</li></ul>', True),
    ('<ul role="LIST"><li id="x">a</li></ul>', True),
    ('<ul role="List"><li id="x">a</li></ul>', True),
    ('<ul role="list "><li id="x">a</li></ul>', True),
    ('<ul role=" list"><li id="x">a</li></ul>', True),
    ('<ul role="list list"><li id="x">a</li></ul>', True),
    ('<ul role="list foo"><li id="x">a</li></ul>', True),
    ('<ul role="DIRECTORY"><li id="x">a</li></ul>', True),
    ('<ul role="foo"><li id="x">a</li></ul>', True),
    ('<ul role="none" tabindex="0"><li id="x">a</li></ul>', True),
    ('<div role="tablist"><li id="x">a</li></div>', False),   # only a <ul>, <ol> or <menu>
    ('<ul role="tablist"><div><li id="x">a</li></div></ul>', False),   # only right inside it
    ('<li id="x">a</li>', False),
    ('<ul role="menu"><div id="x">a</div></ul>', False),   # only an <li>
])
def test_li_dropped(html, dropped):
    assert ar.li_dropped(_by_id(_nodes(html), "x")) is dropped


@pytest.mark.parametrize("html,role", [
    ('<ul role="menu"><li id="x" tabindex="0">a</li></ul>', None),
    ('<ul role="menu"><li id="x" aria-label="n">a</li></ul>', None),
    ('<ul role="menu"><li id="x" role="listitem">a</li></ul>', "listitem"),
    ('<ul role="menu"><li id="x" role="foo listitem">a</li></ul>', "listitem"),
    ('<ul role="menu"><li id="x" role="none listitem">a</li></ul>', None),
    ('<ul role="menu"><li id="x" role="region">a</li></ul>', None),   # a region with no name is passed over
    ('<ul role="menu"><li id="x" role="group">a</li></ul>', "group"),
    ('<ul role="menu"><li id="x" role="menuitem">a</li></ul>', "menuitem"),
    ('<ul role="none"><li id="x">a</li></ul>', None),
    ('<ul role="list"><li id="x">a</li></ul>', "listitem"),
])
def test_the_li_s_own_role_word_decides_first(html, role):
    nodes, ids, taken = _page(html)
    assert ar._ax_role(_by_id(nodes, "x"), ids, taken) == role


# ------------------------------------------------------------------ the messages

MENU = '<ul role="menu" aria-label="m"><li><a href="#a" role="menuitem">A</a></li><li><a href="#b" role="menuitem">B</a></li></ul>'
TABS = '<ul role="tablist"><li><button role="tab">A</button></li><li><button role="tab">B</button></li></ul>'
BAR = '<ul role="menubar"><li><a href="#a" role="menuitem">A</a></li></ul>'
TOOLS = '<menu role="toolbar"><li><button>A</button></li></menu>'


@pytest.mark.parametrize("html", [MENU, TABS, BAR, TOOLS])
def test_a_menu_or_tab_list_built_from_a_list_passes(html):
    assert _all(html) == []


@pytest.mark.parametrize("html", [MENU, TABS, BAR])
def test_the_0_5_313_rule_gave_two_false_messages(html, rule_0_5_313):
    got = _all(html)
    assert any(LOSE in m and '(role "listitem")' in m for m in got)
    assert any(INSIDE in m for m in got)


def test_a_tree_item_in_such_an_li_is_plain_text_as_chromium_reads_it():
    got = _all('<ol role="tree" aria-label="t"><li><span role="treeitem">A</span></li></ol>')
    assert len(got) == 1 and PLAIN in got[0] and "sits inside <li>" in got[0]


def test_an_option_in_such_an_li_is_plain_text_too():
    got = _all('<ul role="listbox" aria-label="l"><li><div role="option">A</div></li></ul>')
    assert len(got) == 1 and PLAIN in got[0]


def test_the_classic_fix_still_passes():
    assert _all('<ul role="tablist"><li role="none"><button role="tab">A</button></li></ul>') == []
    assert _all('<ol role="tree" aria-label="t"><li role="none"><span role="treeitem">A</span></li></ol>') == []


def test_a_menu_of_plain_li_is_empty():
    got = _all('<ul role="menu" aria-label="m"><li>a</li><li>b</li></ul>')
    assert len(got) == 1 and EMPTY in got[0] and DROPPED not in got[0]


@pytest.mark.parametrize("role", ["LIST", "List", "list ", " list", "list foo", "list list"])
def test_a_list_role_not_written_exactly_gets_its_own_message(role):
    got = _all(f'<ul role="{role}"><li>a</li><li>b</li></ul>')
    mine = [m for m in got if DROPPED in m]
    assert len(mine) == 1 and f'role="{role}"' in mine[0] and "the 2 <li>" in mine[0]
    assert not any(EMPTY in m for m in got)   # it says why the list is empty, once


@pytest.mark.parametrize("role", [" ", "foo", "DIRECTORY"])
def test_a_role_chromium_reads_as_the_tag_s_list_gets_it_too(role):
    got = _all(f'<ul role="{role}"><li>a</li></ul>')
    assert sum(DROPPED in m for m in got) == 1 and any("its <li>" in m for m in got)


@pytest.mark.parametrize("html", [
    '<ul role="list"><li>a</li></ul>', '<ul role=""><li>a</li></ul>', '<ul><li>a</li></ul>',
    '<ol role="directory"><li>a</li></ol>',
    '<ul role="none" tabindex="0"><li>a</li></ul>',   # aria-v17's "is undone by" message instead
    '<ul role="presentation"><li>a</li></ul>',
    '<ul role="menu"><li>a</li></ul>',   # a menu: the empty message, not this one
    '<ul role="LIST"><li role="listitem">a</li></ul>',   # its own role keeps it
    '<ul role="LIST"><li hidden>a</li></ul>',   # nobody hears it
    '<ul role="LIST"></ul>',
])
def test_no_dropped_message(html):
    assert not any(DROPPED in m for m in _all(html))


def test_the_message_counts_only_the_li_that_lose_their_role():
    got = _all('<ul role="LIST"><li>a</li><li role="listitem">b</li><li hidden>c</li></ul>')
    assert any(DROPPED in m and "its <li>" in m for m in got)


def test_dropped_items_problem_on_its_own():
    nodes, ids, taken = _page('<menu id="x" role="list foo"><li>a</li></menu>')
    why = ar.dropped_items_problem(_by_id(nodes, "x"), ids, taken)
    assert why.startswith('role="list foo" isn\'t written exactly "list"') and "<menu>" in why
    nodes, ids, taken = _page('<div id="x" role="LIST"><li>a</li></div>')
    assert ar.dropped_items_problem(_by_id(nodes, "x"), ids, taken) is None


def test_the_0_5_313_rule_had_no_such_message(rule_0_5_313):
    assert not any(DROPPED in m for m in _all('<ul role="LIST"><li>a</li></ul>'))


def test_an_li_outside_a_list_or_owned_keeps_its_old_answers():
    nodes, ids, taken = _page('<div role="tablist"><li id="x">a</li></div>')
    assert ar._ax_role(_by_id(nodes, "x"), ids, taken) == "listitem"
    nodes, ids, taken = _page('<ul role="tablist" aria-owns="x"></ul><li id="x">a</li>')
    assert ar._ax_role(_by_id(nodes, "x"), ids, taken) == "listitem"


def test_help_names_aria_v16():
    r = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "aria-v16" in r.stdout
