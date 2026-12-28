"""Tests for `aria-v18`: `contenteditable` read the way Chromium reads it.

Until 0.5.317 `aria_check._focusable` turned a bare or empty `contenteditable` (which HTML reads
as "true") into `"x"` before comparing it, so `<nav role="none" contenteditable>` and
`<ul role="none" contenteditable="">` were taken to be hidden and `<div role="separator"
contenteditable>` to be a plain divider; and it read only the element's own attribute, so an
element inside an editable parent counted as focusable, which Chromium doesn't do (the 0.5.316
BUILD-LOG entry named the first half as found, not fixed). The record is
`tests/contenteditable_chromium.json`, written by `tests/make_contenteditable_chromium.py` in
Chromium 159: 316 pages, 1,269 elements with an id, each with Chromium's role, whether
`element.focus()` took, and its parent. The answer key comes from those recorded answers only,
not from the checker. See the 0.5.317 BUILD-LOG entry."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
PROTO = TESTS.parent
RECORD = TESTS / "contenteditable_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
SAME = {"image": "img"}   # Chromium's name for the ARIA role img


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root.walk())[1:]


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


def _page(html: str):
    nodes = _nodes(html)
    ids, _owners = ar.index(nodes)
    taken, _p = ar.owns_graph(nodes, ids)
    return nodes, ids, taken


def _by_id(html: str, eid: str):
    return next(n for n in _nodes(html) if n.attrs.get("id") == eid)


def _want_role(role: str) -> str | None:
    return None if role in ("none", "generic") else SAME.get(role, role)


def _wrong() -> tuple[list, list]:
    """(elements whose focus the checker gets wrong, targets whose role it gets wrong), against
    Chromium's recorded answers."""
    focus, roles = [], []
    for case in DATA["cases"]:
        ch = case["chromium"]
        nodes, ids, taken = _page(case["html"])
        for n in nodes:
            eid = n.attrs.get("id")
            if eid is None:
                continue
            if ar._focusable(n) != ch["focus"][eid]:
                focus.append((case["id"], eid))
            if eid.startswith("t") and ar.chromium_role(n, ids, taken) != _want_role(ch["roles"][eid]):
                roles.append((case["id"], eid))
    return focus, roles


@pytest.fixture
def rule_0_5_316(monkeypatch):
    """The 0.5.316 reading: a bare or empty attribute is off, the parent never matters, and an
    `<img alt="">` stays an image only when focusable."""
    monkeypatch.setattr(ar, "_editing_host",
                        lambda n: (ar._attr(n, "contenteditable") or "x").lower() in ("", "true", "plaintext-only"))
    monkeypatch.setattr(ar, "_editable_own", lambda n: None)


# ------------------------------------------------------------------ the record itself

def test_record_is_whole_and_from_chromium():
    assert DATA["generator"] == "tests/make_contenteditable_chromium.py"
    assert DATA["chromium"].startswith("159.")
    assert len(DATA["cases"]) == DATA["hand"] + DATA["generated"] == 316
    assert all(c["chromium"] is not None for c in DATA["cases"])
    assert sum(len(c["chromium"]["roles"]) for c in DATA["cases"]) == 1269


def test_record_pages_are_the_generators_pages():
    sys.path.insert(0, str(TESTS))
    try:
        import make_contenteditable_chromium as gen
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


def test_record_holds_both_kinds_of_answer():
    focus = [v for c in DATA["cases"] for v in c["chromium"]["focus"].values()]
    assert focus.count(True) > 200 and focus.count(False) > 600
    roles = [v for c in DATA["cases"] for k, v in c["chromium"]["roles"].items() if k.startswith("t")]
    assert {"navigation", "list", "heading", "image", "separator", "none"} <= set(roles)


# ------------------------------------------------------------------ against the record

def test_focus_matches_chromium_on_every_recorded_element():
    focus, _roles = _wrong()
    assert focus == []


def test_roles_match_chromium_on_every_recorded_target():
    _focus, roles = _wrong()
    assert roles == []


def test_the_0_5_316_reading_got_many_wrong(rule_0_5_316):
    focus, roles = _wrong()
    assert len(focus) == 203 and len(roles) == 85


# ------------------------------------------------------------------ the values

@pytest.mark.parametrize("attr", [" contenteditable", ' contenteditable=""', ' contenteditable="true"',
                                  ' contenteditable="TRUE"', ' contenteditable="True"',
                                  ' contenteditable="plaintext-only"', ' contenteditable="PlainText-Only"'])
def test_values_that_turn_editing_on(attr):
    assert ar._focusable(_by_id(f'<nav role="none" id="a"{attr}>x</nav>', "a"))


@pytest.mark.parametrize("attr", ["", ' contenteditable="false"', ' contenteditable="FALSE"',
                                  ' contenteditable="inherit"', ' contenteditable="foo"',
                                  ' contenteditable="yes"', ' contenteditable=" true"',
                                  ' contenteditable="true "', ' contenteditable="1"'])
def test_values_that_dont(attr):
    assert not ar._focusable(_by_id(f'<nav role="none" id="a"{attr}>x</nav>', "a"))


def test_editable_own():
    assert ar._editable_own(_by_id('<p id="a" contenteditable>x</p>', "a")) is True
    assert ar._editable_own(_by_id('<p id="a" contenteditable="false">x</p>', "a")) is False
    assert ar._editable_own(_by_id('<p id="a" contenteditable="inherit">x</p>', "a")) is None
    assert ar._editable_own(_by_id('<p id="a">x</p>', "a")) is None


# ------------------------------------------------------------------ the parent

@pytest.mark.parametrize("wrap", ['<div contenteditable>', '<div contenteditable="true">',
                                  '<div contenteditable="plaintext-only">',
                                  '<div contenteditable><span contenteditable="foo">',
                                  '<div contenteditable><span contenteditable="inherit">',
                                  '<div contenteditable><span>',
                                  '<div contenteditable="false"><span contenteditable="true">'])
def test_inside_an_editable_parent_it_isnt_focusable(wrap):
    closes = "".join(f"</{t.split()[0][1:].rstrip('>')}>" for t in reversed(wrap.replace("><", ">|<").split("|")))
    html = f'{wrap}<nav role="none" id="a" contenteditable="true">x</nav>{closes}'
    assert not ar._focusable(_by_id(html, "a"))


@pytest.mark.parametrize("wrap", ['<div contenteditable="false">', '<div contenteditable="foo">', '<div>',
                                  '<div contenteditable><span contenteditable="false">'])
def test_a_parent_that_isnt_editable_leaves_it_focusable(wrap):
    closes = "".join(f"</{t.split()[0][1:].rstrip('>')}>" for t in reversed(wrap.replace("><", ">|<").split("|")))
    html = f'{wrap}<nav role="none" id="a" contenteditable>x</nav>{closes}'
    assert ar._focusable(_by_id(html, "a"))


def test_tabindex_still_counts_inside_an_editable_parent():
    assert ar._focusable(_by_id('<div contenteditable><nav role="none" id="a" tabindex="0">x</nav></div>', "a"))


def test_body_counts_as_a_parent():
    nodes = list(ac.parse_html('<!DOCTYPE html><html><body contenteditable><nav role="none" id="a" '
                               'contenteditable>x</nav></body></html>').root.walk())
    assert not ar._focusable(next(n for n in nodes if n.attrs.get("id") == "a"))


# ------------------------------------------------------------------ what it changes

def test_role_none_undone_by_a_bare_contenteditable():
    _nodes_, ids, taken = _page('<nav role="none" id="a" contenteditable>x</nav>')
    assert ar.chromium_role(ids["a"], ids, taken) == "navigation"


def test_role_none_inside_an_editable_parent_holds():
    _nodes_, ids, taken = _page('<div contenteditable><nav role="none" id="a" contenteditable>x</nav></div>')
    assert ar.chromium_role(ids["a"], ids, taken) is None


def test_undoers_name_a_bare_contenteditable():
    assert ar._undoers(_by_id('<ul role="none" id="a" contenteditable><li>a</li></ul>', "a")) == ["contenteditable"]
    assert ar._undoers(_by_id('<div contenteditable><ul role="none" id="a" contenteditable><li>a</li></ul></div>',
                              "a")) == []


def test_empty_list_message_for_a_bare_contenteditable():
    got = _all('<ul role="none" contenteditable><li>a</li></ul>')
    assert len(got) == 1 and "is undone by contenteditable" in got[0]
    assert _all('<div contenteditable><ul role="none" contenteditable><li>a</li></ul></div>') == []


def test_the_0_5_316_reading_missed_the_empty_list(rule_0_5_316):
    assert _all('<ul role="none" contenteditable><li>a</li></ul>') == []


def test_a_focusable_separator_needs_its_value():
    got = _all('<div role="separator" contenteditable></div>')
    assert len(got) == 1 and "needs aria-valuenow" in got[0]
    assert _all('<div contenteditable><div role="separator" contenteditable></div></div>') == []


def test_img_with_its_own_contenteditable_stays_an_image():
    for html in ('<img alt="" src="x.png" id="a" contenteditable>',
                 '<div contenteditable><img alt="" src="x.png" id="a" contenteditable="true"></div>'):
        nodes, ids, taken = _page(html)
        img = next(n for n in nodes if n.tag == "img")
        assert ar.chromium_role(img, ids, taken) == "img", html
    for html in ('<img alt="" src="x.png" id="a">', '<div contenteditable><img alt="" src="x.png" id="a"></div>',
                 '<img alt="" src="x.png" id="a" contenteditable="false">'):
        nodes, ids, taken = _page(html)
        img = next(n for n in nodes if n.tag == "img")
        assert ar.chromium_role(img, ids, taken) is None, html


def test_help_names_aria_v18():
    r = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0 and "aria-v18" in r.stdout
