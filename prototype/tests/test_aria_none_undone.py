"""Tests for `aria-v21`: `role="none"` that Chromium undoes is reported, not passed in silence.

0.5.321 wrote down that "a blank label (`aria-label=""`) also undoes `role="none"` in Chromium,
silently, and the checker still says nothing about it". The same holds for every other attribute
Chromium counts (`aria-describedby`, `aria-live`, ... even empty) and for focus: the page's author
takes the element to be hidden while a screen reader announces its role. A disabled control is
the exception: Chromium 159 doesn't focus it, so `role="none"` holds there, though until 0.5.321
the checker read it as focusable. The record is `tests/none_undone_chromium.json`, written by
`tests/make_none_undone_chromium.py` in Chromium 159: 320 pages, 1,000 elements with an id, each
with Chromium's role, name and parent. The answer key comes from those recorded answers only, not
from the checker. See the 0.5.322 BUILD-LOG entry."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
PROTO = TESTS.parent
RECORD = TESTS / "none_undone_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
SAME = {"image": "img", "DisclosureTriangle": "button"}   # Chromium's own words for ARIA roles
PLAIN = ("none", "generic")   # nothing announced
PARAGRAPHS = 15   # `<p>` Chromium shows as paragraph; `chromium_role` read them as no role until 0.5.322
NEW = "doesn't hide this"


def _nodes(html: str) -> list:
    """The page as the recorder wrote it: `<p id="L">` first, then the case."""
    return list(ac.parse_html(f'<!DOCTYPE html><html><body><p id="L">From L</p>{html}</body></html>')
                .root.walk())[1:]


def _ids(nodes: list) -> dict:
    return ar.index(nodes)[0]


def _new(html: str, eid: str = "t1") -> list[str]:
    nodes = _nodes(html)
    n = next(x for x in nodes if x.attrs.get("id") == eid)
    return [m for m in ar.check_element(n, _ids(nodes)) if NEW in m]


def _want(role: str) -> str | None:
    return None if role in PLAIN else SAME.get(role, role)


def _targets():
    """(case id, element, ids, Chromium's role) for every recorded element whose role attribute
    Chromium reads as `none` or `presentation` first."""
    for case in DATA["cases"]:
        roles = case["chromium"]["roles"]
        nodes = _nodes(case["html"])
        ids = _ids(nodes)
        for n in nodes:
            eid = n.attrs.get("id")
            if eid and eid.startswith("t") and ar.explicit_role(n) in ar._PRESENTATIONAL:
                yield case["id"], n, ids, roles[eid]


def _should(n, ids, role: str) -> bool:
    """From Chromium's answer: the `none` was undone into a role that is announced, and no other
    message (a label with text, `aria-v20`; a list's items, `aria-v17`) already says so."""
    if _want(role) is None:
        return False
    if any("may not have aria-label" in m for m in ar.check_element(n, ids)):
        return False
    return ar.dropped_items_problem(n, ids) is None


def _tally():
    right = wrong = 0
    misses = []
    for cid, n, ids, role in _targets():
        said = [m for m in ar.check_element(n, ids) if NEW in m]
        if _should(n, ids, role) == bool(said):
            right += bool(said)
        else:
            wrong += 1
            misses.append((cid, n.tag, role))
    return right, wrong, misses


@pytest.fixture
def rule_0_5_321(monkeypatch):
    """The 0.5.321 reading: no message, and a disabled control counted as focusable."""
    monkeypatch.setattr(ar, "none_undone_problem", lambda n, role, ids=None: None)
    monkeypatch.setattr(ar, "_control_disabled", lambda n: False)
    monkeypatch.setattr(ar, "_CHROMIUM_TAG_ROLES", {})   # aria-v22: no paragraph, no unnamed form


# ------------------------------------------------------------------ the record itself

def test_record_is_whole_and_from_chromium():
    assert DATA["generator"] == "tests/make_none_undone_chromium.py"
    assert DATA["chromium"].startswith("159.")
    assert len(DATA["cases"]) == DATA["hand"] + DATA["generated"] == 320
    assert all(c["chromium"] is not None for c in DATA["cases"])
    assert sum(len(c["chromium"]["roles"]) for c in DATA["cases"]) == 1000


def test_record_pages_are_the_generators_pages():
    sys.path.insert(0, str(TESTS))
    try:
        import make_none_undone_chromium as gen
    finally:
        sys.path.remove(str(TESTS))
    assert [c["html"] for c in DATA["cases"]] == gen.cases()


def test_parser_builds_chromiums_page():
    for case in DATA["cases"]:
        parents = case["chromium"]["parents"]
        for n in _nodes(case["html"]):
            eid = n.attrs.get("id")
            if eid is None:
                continue
            up = next((a.attrs.get("id") for a in ar._ancestors(n) if a.tag not in ("body", "html")), None)
            assert up == parents[eid], (case["id"], eid)


def test_record_holds_the_cases_that_matter():
    """Chromium's own answers (not the checker's), for the hand-written pages."""
    def got(page: int) -> str:
        return DATA["cases"][page]["chromium"]["roles"]["t1"]
    # a blank label, other attributes even empty, and focus undo none
    assert [got(i) for i in range(0, 11)] == ["navigation", "heading", "list", "navigation", "table",
                                              "heading", "navigation", "heading", "navigation", "button", "link"]
    # a disabled control keeps none, even with a tabindex; a legend's control isn't disabled
    assert [got(i) for i in range(11, 15)] == ["none", "none", "none", "button"]
    # attributes Chromium doesn't count, and a none that sticks
    assert got(15) == got(16) == got(17) == "none"
    assert got(18) == "navigation" and got(19) == "generic"


def test_record_holds_enough():
    targets = list(_targets())
    assert len(targets) == 626
    assert sum(1 for *_x, r in targets if _want(r) is not None) > 300
    assert sum(1 for _c, n, _i, _r in targets if ar._control_disabled(n)) >= 50


# ------------------------------------------------------------------ roles

def test_roles_match_chromium():
    """`aria-v22`: until 0.5.322 the 15 `<p>` here were read as no role (Chromium: paragraph)."""
    off = [(cid, n.tag, role) for cid, n, ids, role in _targets() if ar.chromium_role(n, ids, None) != _want(role)]
    assert off == []
    assert sum(1 for _c, n, _i, role in _targets() if n.tag == "p" and role == "paragraph") == PARAGRAPHS


def test_a_disabled_control_keeps_none_as_in_chromium():
    """Whatever `tabindex` or `contenteditable` it has; an attribute Chromium counts
    (`aria-describedby`, ...) still undoes it, as on any element."""
    seen = kept = 0
    for _cid, n, ids, role in _targets():
        if not ar._control_disabled(n):
            continue
        assert not ar._focusable(n)
        if any(a in ar._UNDOES_NONE for a in n.attrs):
            kept += 1
            assert role != "none" and ar.chromium_role(n, ids, None) == _want(role)
        else:
            seen += 1
            assert role == "none" and ar.chromium_role(n, ids, None) is None
    assert seen >= 40 and kept >= 10


def test_disabled_reads_the_same_as_the_tab_order_check():
    """`aria_check._control_disabled` and `a11y_check._disabled` answer alike on every recorded
    element (one tells Tab's stops, the other roles)."""
    for case in DATA["cases"]:
        for n in _nodes(case["html"]):
            assert ar._control_disabled(n) == ac._disabled(n), (case["id"], n.tag)


def test_the_0_5_321_reading_gets_disabled_controls_wrong(rule_0_5_321):
    off = sum(1 for _c, n, ids, role in _targets() if ar.chromium_role(n, ids, None) != _want(role))
    assert off == PARAGRAPHS + 54


# ------------------------------------------------------------------ the message

def test_message_appears_exactly_where_chromium_undoes_none():
    right, wrong, misses = _tally()
    assert right == 297 + PARAGRAPHS and wrong == 0 and misses == []   # aria-v22: the <p> too


def test_the_0_5_321_reading_said_nothing(rule_0_5_321):
    right, wrong, _m = _tally()
    assert right == 0 and wrong == 297 + PARAGRAPHS


def test_message_names_chromiums_role():
    seen = 0
    for _cid, n, ids, role in _targets():
        for m in ar.check_element(n, ids):
            if NEW in m:
                seen += 1
                said = re.search(r'reads it as "([A-Za-z]+)"', m)
                assert said and said.group(1) == _want(role), m
    assert seen == 297 + PARAGRAPHS   # aria-v22: the <p> say "paragraph"


def test_message_names_only_what_undoes_it():
    """Each attribute the message tells you to remove is on the element and is one Chromium
    counts; a tag that takes focus itself is told to drop the role instead."""
    for _cid, n, ids, _role in _targets():
        for m in ar.check_element(n, ids):
            if NEW not in m:
                continue
            fix = re.search(r"; remove (.+?) so role=", m)
            if ar._tag_focus(n):
                assert fix is None and "never hides an element that takes focus" in m
                continue
            assert fix, m
            for a in fix.group(1).split(" and "):
                assert a in n.attrs and (a in ar._UNDOES_NONE or a in ("tabindex", "contenteditable")), m


def test_messages_are_one_per_element():
    for _cid, n, ids, _role in _targets():
        assert sum(NEW in m for m in ar.check_element(n, ids)) <= 1


# ------------------------------------------------------------------ cases, by hand

@pytest.mark.parametrize("html,role,what", [
    ('<nav role="none" aria-label="" id="t1">n</nav>', "navigation", "aria-label (even empty) undoes"),
    ('<h2 role="presentation" aria-labelledby=" " id="t1">h</h2>', "heading", "aria-labelledby (even empty) undoes"),
    ('<nav role="none" aria-describedby="L" id="t1">n</nav>', "navigation", "aria-describedby undoes"),
    ('<table role="none" aria-live="" id="t1"><tr><td>c</td></tr></table>', "table", "aria-live (even empty) undoes"),
    ('<h2 role="none" tabindex="-1" id="t1">h</h2>', "heading", "tabindex (it makes the element focusable) undoes"),
    ('<nav role="none" contenteditable id="t1">n</nav>', "navigation",
     "contenteditable (it makes the element focusable) undoes"),
    ('<nav role="none" aria-busy="false" aria-current="page" id="t1">n</nav>', "navigation",
     "aria-busy and aria-current undo"),
])
def test_what_undoes_it_is_named(html, role, what):
    (m,) = _new(html)
    assert what in m and f'reads it as "{role}"' in m
    assert m.endswith(f'to keep its role "{role}"')


@pytest.mark.parametrize("html,role", [
    ('<button role="none" id="t1">b</button>', "button"),
    ('<a href="#x" role="presentation" id="t1">l</a>', "link"),
    ('<input type="radio" role="none" id="t1">', "radio"),
])
def test_a_tag_that_takes_focus_is_told_to_drop_the_role(html, role):
    (m,) = _new(html)
    assert "Chromium never hides an element that takes focus" in m and f'reads it as "{role}"' in m
    assert "remove" not in m
    art = "an" if role[0] in "aeiou" else "a"
    assert m.endswith(f'isn\'t meant to be {art} "{role}"')


@pytest.mark.parametrize("html", [
    '<button disabled role="none" id="t1">b</button>',
    '<button disabled role="none" tabindex="0" id="t1">b</button>',
    '<fieldset disabled><input role="none" id="t1"></fieldset>',
    '<nav role="none" id="t1">n</nav>',
    '<nav role="none" aria-hidden="false" id="t1">n</nav>',
    '<h2 role="none" aria-disabled="true" aria-invalid="true" aria-haspopup="true" id="t1">h</h2>',
    '<h2 role="none" tabindex="" title="" id="t1">h</h2>',
    '<nav role="region none" aria-describedby="L" id="t1">n</nav>',   # the none sticks
    '<div role="none" aria-label="" id="t1">d</div>',   # generic: nothing announced
    '<span role="none" tabindex="0" id="t1">s</span>',
])
def test_no_message_where_none_holds_or_nothing_is_announced(html):
    assert _new(html) == []


def test_a_legends_control_is_not_disabled():
    (m,) = _new('<fieldset disabled><legend><button role="none" id="t1">b</button></legend></fieldset>')
    assert 'reads it as "button"' in m


def test_a_label_with_text_keeps_the_aria_v20_message_alone():
    nodes = _nodes('<nav role="none" aria-label="Lbl" aria-describedby="L" id="t1">n</nav>')
    got = ar.check_element(nodes[-1], _ids(nodes))
    assert not any(NEW in m for m in got)
    assert any("may not have aria-label" in m for m in got)


def test_a_list_keeps_the_aria_v17_message_alone():
    nodes = _nodes('<ul role="none" aria-label=" " id="t1"><li>x</li></ul>')
    got = ar.check_nodes(nodes)
    assert not any(NEW in m for m in got)
    assert any('is undone by aria-label, so Chromium reads this <ul> as a list again' in m for m in got)


def test_the_real_site_is_unchanged():
    """No page on the site has `role="none"` or `"presentation"`, so nothing new is said there."""
    root = PROTO.parent
    for page in sorted(root.glob("*.html")):
        nodes = list(ac.parse_html(page.read_text("utf-8")).root.walk())
        assert not any(NEW in m for m in ar.check_nodes(nodes)), page.name


def test_help_names_aria_v21():
    out = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                         capture_output=True, text=True, check=True).stdout
    assert "aria-v21" in out
