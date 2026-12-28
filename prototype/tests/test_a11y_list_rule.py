"""Tests for `list-v2`: `a11y_check`'s own list rule (part of `name-role-v1`) reads every role
the way Chromium 159's tree reads it.

Until 0.5.314 the rule lowercased a role attribute and compared it with `list` as one word, the
way axe-core reads it. So `<div role=" list"><li>`, `<div role="directory"><li>` and
`<ul><li role="foo">` failed, though Chromium reads each `<li>` as a list item in a list, and a
`<ul role="directory">` holding a `<div>` passed, though Chromium reads it as a list.
`tests/list_rule_chromium.json` (written by `tests/make_list_rule_chromium.py`: 27 hand-written
pages and 300 from a fixed seed, 2,351 elements, twice byte for byte) is the record; the rule is
also replayed against `tests/list_item_roles_chromium.json` (0.5.314's record). The expected
findings are worked out from Chromium's recorded roles alone (`_expected`), not from this
checker. See the 0.5.315 BUILD-LOG entry."""
from __future__ import annotations

import collections
import importlib.util
import json
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
RECORD = TESTS / "list_rule_chromium.json"
OLD_RECORD = TESTS / "list_item_roles_chromium.json"
MAKER = TESTS / "make_list_rule_chromium.py"
REPO = TESTS.parent.parent
LISTS = ("ul", "ol", "menu")
KEEPS = (None, "", "list", "directory")   # a list role attribute that keeps its <li> (aria-v16)


def _doc(html: str):
    return ac.parse_html(f"<!DOCTYPE html><html lang='en'><head><title>t</title></head><body>{html}</body></html>")


def _nodes(html: str) -> list:
    return list(_doc(html).root.walk())[1:]


def _ids(problems) -> set:
    """("holds", list id) / ("lost", li id) / ("outside", li id), as `_expected` writes them."""
    out = set()
    for kind, n, c in problems:
        out.add((kind, (c if kind == "lost" else n).attrs.get("id")))
    return out


def _found(html: str) -> set:
    return _ids(ac.list_problems(_nodes(html)))


def _expected(case) -> set:
    """What the rule should say, from Chromium's recorded roles and the page's tags alone: a
    `<ul>`/`<ol>`/`<menu>` Chromium calls a list holds an element other than `<li>`, `<script>`
    or `<template>`; an `<li>` right inside such a list isn't a list item to Chromium (unless the
    list's role attribute drops it, `aria-v16`'s own message); an `<li>` Chromium calls a list
    item has a parent that's neither a list tag nor something Chromium calls a list."""
    roles = case["chromium"]["roles"]
    out = set()
    for n in _nodes(case["html"]):
        me = n.attrs.get("id")
        if n.tag in LISTS and roles.get(me) == "list":
            for c in n.children:
                if isinstance(c, str):
                    continue
                if c.tag not in ("li", "script", "template"):
                    out.add(("holds", me))
                elif c.tag == "li" and n.attrs.get("role") in KEEPS and roles[c.attrs["id"]] != "listitem":
                    out.add(("lost", c.attrs["id"]))
        if n.tag == "li" and roles[me] == "listitem":
            p = n.parent
            if not (p.tag in LISTS or roles.get(p.attrs.get("id")) == "list"):
                out.add(("outside", me))
    return out


def rule_0_5_314(nodes) -> list:
    """The 0.5.314 rule (`name-role-v1`), kept to show what it got wrong."""
    out = []
    for n in nodes:
        role = (n.get("role") or "").lower()
        if n.tag in LISTS and role in ("", "list"):
            for c in n.children:
                if not isinstance(c, ac.Node):
                    continue
                c_role = (c.get("role") or "").lower()
                if c.tag not in ("li", "script", "template"):
                    out.append(("holds", n, c))
                elif c.tag == "li" and c_role not in ("", "listitem"):
                    out.append(("lost", n, c))
        if n.tag == "li" and role in ("", "listitem"):
            p = n.parent
            if p is None or not (p.tag in LISTS or (p.get("role") or "").lower() == "list"):
                out.append(("outside", n, None))
    return out


@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD.read_text("utf-8"))


@pytest.fixture(scope="module")
def old_record():
    return json.loads(OLD_RECORD.read_text("utf-8"))


@pytest.fixture(scope="module")
def maker():
    spec = importlib.util.spec_from_file_location("make_list_rule_chromium", MAKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------ the recorded Chromium answers

def test_the_record_is_exactly_what_the_generator_writes(record, maker):
    assert [c["html"] for c in record["cases"]] == maker.cases()
    assert record["generator"] == "tests/make_list_rule_chromium.py"
    assert record["seed"] == maker.SEED and record["generated"] == maker.GENERATED == 300
    assert record["hand"] == len(maker.HAND) == 27
    assert record["chromium"].startswith("159.")


def test_the_generator_is_deterministic(maker):
    assert maker.generated() == maker.generated()


def test_chromium_answered_every_page(record):
    assert all(c["chromium"] is not None for c in record["cases"])
    assert sum(len(c["chromium"]["roles"]) for c in record["cases"]) == 2351


def test_this_checker_s_parser_builds_the_same_pages(record):
    for case in record["cases"]:
        mine = {}
        for n in _nodes(case["html"]):
            if "id" in n.attrs:
                up = n.parent
                while up.tag not in ("body",) and "id" not in up.attrs:
                    up = up.parent
                mine[n.attrs["id"]] = up.attrs.get("id")
        assert mine == case["chromium"]["parents"], case["html"]


def test_the_record_holds_every_kind_of_finding(record):
    seen = collections.Counter(k for c in record["cases"] for k, _e in _expected(c))
    assert seen == {"outside": 286, "holds": 101, "lost": 44}


def test_every_recorded_list_and_list_item_role_is_chromium_s(record):
    """`chromium_role` gives every list, list item and wrapper Chromium's role (`<p>` and the
    other `o..` elements aren't read by the rule)."""
    wrong = []
    for case in record["cases"]:
        nodes = _nodes(case["html"])
        ids, _o = ar.index(nodes)
        taken, _p = ar.owns_graph(nodes, ids)
        for n in nodes:
            me = n.attrs.get("id")
            if me and me[0] in "clw":
                theirs = case["chromium"]["roles"][me]
                mine = ar.chromium_role(n, ids, taken)
                if (theirs not in ("none", "generic")) if mine is None else mine != theirs:
                    wrong.append((case["html"], me, mine, theirs))
    assert wrong == []


# ------------------------------------------------------------------ the rule against the record

def test_the_rule_says_what_chromium_s_tree_says_on_every_recorded_page(record):
    assert [c["html"] for c in record["cases"] if _found(c["html"]) != _expected(c)] == []


def test_and_on_every_page_of_0_5_314_s_record(old_record):
    assert [c["html"] for c in old_record["cases"] if _found(c["html"]) != _expected(c)] == []


def test_the_0_5_314_rule_gets_these_wrong(record, old_record):
    def wrong(rec):
        extra, missing, pages = collections.Counter(), collections.Counter(), 0
        for c in rec["cases"]:
            got, want = _ids(rule_0_5_314(_nodes(c["html"]))), _expected(c)
            extra.update(k for k, _e in got - want)
            missing.update(k for k, _e in want - got)
            pages += got != want
        return extra, missing, pages
    extra, missing, pages = wrong(record)
    assert extra == {"outside": 59, "lost": 50}             # false failures
    assert missing == {"outside": 102, "holds": 62, "lost": 6}   # false passes
    assert pages == 196
    extra, missing, pages = wrong(old_record)
    assert extra == {"lost": 112} and missing == {"lost": 16} and pages == 89


# ------------------------------------------------------------------ the pages that started it

@pytest.mark.parametrize("html", [
    '<div role=" list" id="c1"><li id="l1">a</li></div>',
    '<div role="list " id="c1"><li id="l1">a</li></div>',
    '<div role="list foo" id="c1"><li id="l1">a</li></div>',
    '<div role="foo list" id="c1"><li id="l1">a</li></div>',
    '<div role="directory" id="c1"><li id="l1">a</li></div>',
    '<div role="DIRECTORY" id="c1"><li id="l1">a</li></div>',
    '<ul id="c1"><li role="foo" id="l1">a</li></ul>',
    '<ul id="c1"><li role="listitem foo" id="l1">a</li></ul>',
    '<ul id="c1"><li role="foo listitem" id="l1">a</li></ul>',
    '<ul id="c1"><li role="none" tabindex="0" id="l1">a</li></ul>',
    '<ul id="c1"><li role="presentation" aria-label="n" id="l1">a</li></ul>',
])
def test_a_list_item_chromium_keeps_in_a_list_passes_now(html):
    assert _found(html) == set()
    assert _ids(rule_0_5_314(_nodes(html))) != set()   # 0.5.314 failed it


@pytest.mark.parametrize("html", [
    '<ul role="directory" id="c1"><li id="l1">a</li><div id="o1">x</div></ul>',
    '<ol role="none" tabindex="0" id="c1"><p id="o1">x</p></ol>',
    '<menu role="none" aria-label="n" id="c1"><span id="o1">x</span></menu>',
])
def test_a_list_chromium_keeps_holding_something_else_fails_now(html):
    assert _found(html) == {("holds", "c1")}
    assert _ids(rule_0_5_314(_nodes(html))) == set()   # 0.5.314 passed it


def test_the_homepage_carousel_slides_still_fail():
    html = ('<ul id="c1"><li role="group" aria-label="1 of 2" id="l1">a</li>'
            '<li role="group" aria-label="2 of 2" id="l2">b</li></ul>')
    assert _found(html) == {("lost", "l1"), ("lost", "l2")}
    got = [f for f in ac.check_names_roles(_doc(html)) if f.name == "list"]
    assert len(got) == 2 and "'group'" in got[0].detail and "#c1" in got[0].detail


@pytest.mark.parametrize("html, want", [
    ('<div id="c1"><li id="l1">a</li></div>', {("outside", "l1")}),
    ('<li id="l1">a</li>', {("outside", "l1")}),
    ('<ul id="c1"><div id="w1"><li id="l1">a</li></div></ul>', {("holds", "c1"), ("outside", "l1")}),
    ('<ul id="c1"><li role="none" id="l1">a</li></ul>', {("lost", "l1")}),
    ('<ul id="c1"><li id="l1">a</li><li role="LISTITEM" id="l2">b</li><script id="o1"></script></ul>', set()),
    ('<div role="LIST" id="c1"><li id="l1">a</li></div>', set()),
    ('<span role="list" id="c1"><li id="l1">a</li></span>', set()),
    ('<ul role="tablist" id="c1"><li role="tab" id="l1">A</li></ul>', set()),
])
def test_what_was_right_before_stays_right(html, want):
    assert _found(html) == want


def test_a_list_whose_role_drops_its_items_is_named_once_by_aria_v16():
    """`<ul role="LIST"><li>`: Chromium drops the `<li>`; `aria-v16` says why, once for the list,
    so this rule doesn't add a message per `<li>`. The `<div>` it holds is still this rule's."""
    html = '<ul role="LIST" id="c1"><li id="l1">a</li><li id="l2">b</li><div id="o1">x</div></ul>'
    assert _found(html) == {("holds", "c1")}
    assert sum("isn't written exactly" in m for m in ar.check_nodes(_nodes(html))) == 1


def test_a_role_none_list_is_left_alone():
    assert _found('<ul role="none" id="c1"><li id="l1">a</li><div id="o1">x</div></ul>') == set()


def test_messages_keep_their_words():
    got = ac.check_names_roles(_doc('<ul id="u"><li role="none" id="a">x</li><p>y</p></ul><div><li id="b">z</li></div>'))
    words = sorted(f.detail for f in got if f.name == "list")
    assert words == [
        "<li #a role='none'> in <ul #u> is no longer a list item, so screen readers announce a "
        "list with nothing in it (drop the role, or use <div>s instead of a list)",
        "<li #b> isn't inside a <ul>, <ol> or <menu>, so it isn't read as part of a list",
        "<ul #u> holds a <p>; a list may hold only <li> items (wrap the content in <li>)",
    ]


def test_the_rule_is_named():
    assert ac.LIST_RULE == "list-v2"
    assert "list-v2" in ac.__doc__ and "list-v2" in ac.list_problems.__doc__


def test_the_real_site_gives_the_same_answer_as_before():
    result = ac.check_site(REPO)
    found = [c for c in result["checks"] if c["name"] == "list"]
    assert found and all(c["status"] == "note" and c["page"] == "index.html" for c in found)
    assert not [c for c in result["checks"] if c["status"] == "fail"]
