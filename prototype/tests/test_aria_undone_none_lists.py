"""Tests for `aria-v17`: a `role="none"` list that focus or a name undoes is a list with nothing in it.

`<ul role="none" tabindex="0"><li>a</li></ul>`: the author meant the list to disappear, but its
`tabindex` (or an `aria-label`, `aria-describedby`, ...) undoes `role="none"`, so Chromium 159
reads the `<ul>` as a list again. It still drops every `<li>` (`aria-v16`: an `<li>` stays a
list item only when its list's role attribute is empty or written exactly `list`/`directory`),
so a screen reader announces a list with nothing in it. Until 0.5.315 nothing said so (the
0.5.315 BUILD-LOG entry named it as a limit). The record is the two files earlier sessions wrote
in Chromium 159 (`tests/list_item_roles_chromium.json`, 0.5.314, and
`tests/list_rule_chromium.json`, 0.5.315): 86 `<ul>`, `<ol>` and `<menu>` with `role="none"` or
`"presentation"`, 18 of them read by Chromium as a list whose `<li>` it ignores. The answer key
below comes from those recorded roles only, not from the checker. See the 0.5.316 BUILD-LOG
entry."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
PROTO = TESTS.parent
RECORDS = (TESTS / "list_item_roles_chromium.json", TESTS / "list_rule_chromium.json")
UNDONE = "is undone by"
DROPPED = "isn't written exactly \"list\""
EMPTY = "announces it empty"
NOTHING = "a screen reader announces a list with nothing in it"


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root.walk())[1:]


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


def _page(html: str):
    nodes = _nodes(html)
    ids, _owners = ar.index(nodes)
    taken, _p = ar.owns_graph(nodes, ids)
    return nodes, ids, taken


def _first_list(nodes):
    return next(n for n in nodes if n.tag in ("ul", "ol", "menu"))


@pytest.fixture
def rule_0_5_315(monkeypatch):
    """The 0.5.315 rule (`aria-v16`): a list with `role="none"`/`"presentation"` never gets the
    message, whatever undoes the role."""
    now = ar.dropped_items_problem

    def old(n, ids=None, taken=None):
        if ar.explicit_role(n) in ar._PRESENTATIONAL:
            return None
        return now(n, ids, taken)

    monkeypatch.setattr(ar, "dropped_items_problem", old)
    # 0.5.315 had no `aria-v21` message (0.5.322) either, which would otherwise step in for a list
    monkeypatch.setattr(ar, "none_undone_problem", lambda n, role, ids=None: None)


def _cases():
    """Every recorded `<ul>`, `<ol>` or `<menu>` whose role Chromium reads as `none` or
    `presentation` first, with what Chromium's recorded roles say about it: is it a list with an
    `<li>` Chromium ignores?"""
    out = []
    for path in RECORDS:
        for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
            roles = case["chromium"]["roles"]
            nodes, ids, taken = _page(case["html"])
            for n in nodes:
                lid = n.attrs.get("id")
                if n.tag not in ("ul", "ol", "menu") or lid not in roles:
                    continue
                if ar.explicit_role(n) not in ar._PRESENTATIONAL:
                    continue
                lis = [c for c in ar._elements(n) if c.tag == "li"]
                empty = (roles[lid] == "list"
                         and any(roles.get(c.attrs.get("id")) == "none" for c in lis))
                out.append((path.name, case["id"], lid, empty, n, ids, taken))
    return out


@pytest.fixture(scope="module")
def cases():
    return _cases()


def _wrong(cases) -> list:
    return [(f, p, i) for f, p, i, empty, n, ids, taken in cases
            if (ar.dropped_items_problem(n, ids, taken) is not None) != empty]


def test_the_records_hold_86_such_lists_and_18_chromium_reads_as_empty_lists(cases):
    assert len(cases) == 86
    assert sum(c[3] for c in cases) == 18
    assert {c[0] for c in cases if c[3]} == {r.name for r in RECORDS}   # both records have some


def test_every_recorded_list_gets_the_message_exactly_when_chromium_reads_it_as_empty(cases):
    assert _wrong(cases) == []


def test_the_0_5_315_rule_missed_all_18(cases, rule_0_5_315):
    wrong = _wrong(cases)
    assert len(wrong) == 18
    assert all(empty for f, p, i, empty, *_ in cases if (f, p, i) in wrong)   # no false alarms


def test_chromium_reads_every_one_of_the_18_as_a_list(cases):
    for _f, _p, _i, empty, n, ids, taken in cases:
        if empty:
            assert ar._conflict(n) and ar.chromium_role(n, ids, taken) == "list"


@pytest.mark.parametrize("html, by", [
    ('<ul role="none" tabindex="0"><li>a</li></ul>', "tabindex"),   # recorded p15
    ('<ul role="none" tabindex="-1"><li>a</li></ul>', "tabindex"),
    ('<ul role="none" aria-label="n"><li>a</li></ul>', "aria-label"),   # recorded p16
    ('<ol role="presentation" tabindex="0"><li>a</li></ol>', "tabindex"),
    ('<menu role="none" tabindex="0"><li>a</li></menu>', "tabindex"),   # recorded p274
    ('<span id="q">q</span><ul role="presentation" aria-describedby="q"><li>a</li></ul>',
     "aria-describedby"),
    ('<ul role="none" aria-labelledby="q"><li>a</li></ul><span id="q">q</span>', "aria-labelledby"),
])
def test_an_undone_none_list_gets_the_message(html, by):
    got = [m for m in _all(html) if UNDONE in m]
    assert len(got) == 1 and f"is undone by {by}," in got[0] and NOTHING in got[0]
    assert f"remove {by} so role=" in got[0]


def test_the_message_names_every_undoer_focus_first():
    got = [m for m in _all('<ul role="none" aria-label="n" tabindex="0"><li>a</li></ul>') if UNDONE in m]
    assert "is undone by tabindex and aria-label," in got[0]


def test_the_message_counts_the_li_chromium_drops():
    got = [m for m in _all('<ul role="none" tabindex="0"><li>a</li><li>b</li><li hidden>c</li>'
                           '<li role="listitem">d</li></ul>') if UNDONE in m]
    assert "the 2 <li>" in got[0]
    got = [m for m in _all('<ul role="none" tabindex="0"><li>a</li></ul>') if UNDONE in m]
    assert "role of its <li>," in got[0]


def test_it_says_which_tag_and_which_role():
    nodes, ids, taken = _page('<ol role="presentation" tabindex="0"><li>a</li></ol>')
    why = ar.dropped_items_problem(_first_list(nodes), ids, taken)
    assert why.startswith('role="presentation" is undone by tabindex, so Chromium reads this <ol> as a list')
    assert why.endswith('or drop role="presentation" to keep a real list')


@pytest.mark.parametrize("html", [
    '<ul role="none"><li>a</li></ul>',   # role="none" holds: the items are meant to go
    '<ol role="presentation"><li>a</li><li>b</li></ol>',
    '<ul role="none" tabindex="x"><li>a</li></ul>',   # not a number: no focus
    '<ul role="none" tabindex="0"><li role="listitem">a</li></ul>',   # its own role keeps it
    '<ul role="none" tabindex="0"><li hidden>a</li></ul>',   # nobody hears it
    '<ul role="none" tabindex="0"><li aria-hidden="true">a</li></ul>',
    '<ul role="none" tabindex="0"></ul>',
    '<ul role="none" tabindex="0"><p>a</p></ul>',
    '<div role="none" tabindex="0"><li>a</li></div>',   # not a list tag
    '<ul role="region none" tabindex="0"><li>a</li></ul>',   # aria-v10: focus can't undo this none
])
def test_no_undone_message(html):
    assert not any(UNDONE in m for m in _all(html))


def test_it_is_said_once_and_not_as_the_written_exactly_message():
    got = _all('<ul role="none" tabindex="0"><li>a</li><li>b</li></ul>')
    assert sum(UNDONE in m for m in got) == 1
    assert not any(DROPPED in m or EMPTY in m for m in got)


def test_the_aria_v16_message_is_unchanged():
    got = [m for m in _all('<ul role="LIST"><li>a</li><li>b</li></ul>') if DROPPED in m]
    assert len(got) == 1 and "the 2 <li>" in got[0] and UNDONE not in got[0]


def test_the_0_5_315_rule_said_nothing(rule_0_5_315):
    assert _all('<ul role="none" tabindex="0"><li>a</li></ul>') == []


def test_undoers():
    nodes, _ids, _t = _page('<ul role="none" aria-describedby="q" tabindex="0" aria-label="n"><li>a</li></ul>')
    assert ar._undoers(_first_list(nodes)) == ["tabindex", "aria-describedby", "aria-label"]
    nodes, _ids, _t = _page('<ul role="none" title="t"><li>a</li></ul>')   # a title doesn't undo it
    assert ar._undoers(_first_list(nodes)) == []


def test_help_names_aria_v17():
    r = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0 and "aria-v17" in r.stdout
