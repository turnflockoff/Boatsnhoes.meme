"""Tests for `tab-stops-v1`: the Tab key's stops read the way Chromium reads them.

Until 0.5.318 `a11y_check._focusable` (used by the skip-link, `aria-hidden` and scroll-box checks)
knew only `<a href>`, `<button>`, `<select>`, `<textarea>`, `<input>` and a `tabindex` of plain
digits, so it missed `contenteditable` (the limit the 0.5.317 BUILD-LOG entry wrote down),
`<summary>`, `<iframe>`, media controls and `tabindex="0abc"`, and counted disabled buttons and
anything inside `hidden`, `inert`, `<template>` or a closed `<details>`; and `aria_check._focusable`
read `tabindex` with its own pattern instead of HTML's rules for integers. The record is
`tests/tab_stops_chromium.json`, written by `tests/make_tab_stops_chromium.py` in Chromium 159:
318 pages, 1,284 elements with an id, the ids `Tab` landed on in order (370 stops), which ids
`element.focus()` took, and the nearest element with an id above each. The answer key comes from those recorded
answers only, not from the checker. See the 0.5.318 BUILD-LOG entry."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar
from tests.test_a11y_check import BODY, GOOD_CSS, make_site, page

TESTS = Path(__file__).parent
RECORD = TESTS / "tab_stops_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
CASES = DATA["cases"]
HAND = CASES[:DATA["hand"]]


def _root(html: str) -> ac.Node:
    return ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root


def _ids(html: str) -> list[ac.Node]:
    return [n for n in _root(html).walk() if n.get("id")]


def _order(html: str) -> list[str]:
    return [n.get("id") for n in ac.tab_order(_root(html))]


def _old_focusable(n: ac.Node) -> bool:
    """0.5.317's `a11y_check._focusable`, kept to show what it got wrong."""
    if n.tag == "a" and n.get("href") is not None:
        return True
    if n.tag in ("button", "select", "textarea") or (n.tag == "input" and n.get("type", "").lower() != "hidden"):
        return True
    ti = n.get("tabindex")
    return ti is not None and ti.strip().lstrip("+").isdigit()


def _old_stop(n: ac.Node) -> bool:
    """How 0.5.317's callers used it: focusable, and no tabindex starting with `-`."""
    return _old_focusable(n) and not (n.get("tabindex") or "").startswith("-")


def _plain(n: ac.Node) -> bool:
    """Elements whose focus only `tabindex` decides: no default focus, nothing hiding them, not
    in editable content."""
    return (n.tag in ("div", "span", "label", "img") and n.get("contenteditable") is None
            and not ac._out_of_page(n) and not ar._editable(n))


# ---------------------------------------------------------------- the record itself

def test_the_record_is_chromiums_and_complete():
    assert DATA["chromium"].startswith("159.")
    assert DATA["generator"] == "tests/make_tab_stops_chromium.py"
    assert len(CASES) == DATA["hand"] + DATA["generated"] == 318
    assert all(c["chromium"] is not None for c in CASES)
    assert sum(len(c["chromium"]["focus"]) for c in CASES) == 1284
    assert sum(len(c["chromium"]["tabs"]) for c in CASES) == 370


def test_this_parser_builds_the_pages_chromium_built():
    """Every element Chromium has (template and noscript insides it doesn't) sits under the same
    parent here, so the checker reads the same page."""
    wrong = []
    for c in CASES:
        mine = {n.get("id"): next((a.get("id") for a in n.ancestors() if a.get("id")), None)
                for n in _ids(c["html"])}
        for eid, parent in c["chromium"]["parents"].items():
            if eid in mine and mine[eid] != parent:
                wrong.append((c["id"], eid, mine[eid], parent))
    assert not wrong


def test_every_tab_stop_chromium_recorded_is_one_here_in_the_same_order():
    wrong = [(c["id"], _order(c["html"]), c["chromium"]["tabs"]) for c in CASES
             if _order(c["html"]) != c["chromium"]["tabs"]]
    assert not wrong, wrong[:5]


def test_tab_stop_answers_every_element_the_way_chromium_did():
    wrong = []
    for c in CASES:
        stops = set(c["chromium"]["tabs"])
        root = _root(c["html"])
        maps = ac.used_maps(root)
        wrong += [(c["id"], n.get("id")) for n in root.walk()
                  if n.get("id") and ac.tab_stop(n, maps) != (n.get("id") in stops)]
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("case", HAND, ids=[c["id"] for c in HAND])
def test_each_hand_written_page(case):
    assert _order(case["html"]) == case["chromium"]["tabs"]


def test_0_5_317s_reading_got_402_of_1372_elements_wrong_on_231_pages():
    pages = elements = total = 0
    for c in CASES:
        stops = set(c["chromium"]["tabs"])
        bad = [n for n in _ids(c["html"]) if _old_stop(n) != (n.get("id") in stops)]
        total += len(_ids(c["html"]))
        pages += bool(bad)
        elements += len(bad)
    assert (elements, total, pages) == (402, 1372, 231)


def test_aria_checks_focus_reads_tabindex_the_way_chromium_does():
    """`aria_check._focusable` decides what undoes `role="none"`; on plain elements only
    `tabindex` decides, and `element.focus()` is the answer."""
    seen = wrong = old_wrong = 0
    import re
    for c in CASES:
        focus = c["chromium"]["focus"]
        for n in _ids(c["html"]):
            if not _plain(n) or n.get("id") not in focus:
                continue
            seen += 1
            wrong += ar._focusable(n) != focus[n.get("id")]
            ti = n.get("tabindex")
            old_wrong += (ti is not None and bool(re.fullmatch(r"\s*-?\d+\s*", ti))) != focus[n.get("id")]
    assert (seen, wrong, old_wrong) == (155, 0, 11)


# ---------------------------------------------------------------- HTML's integers

@pytest.mark.parametrize("value, want", [
    ("0", 0), ("1", 1), ("-1", -1), (" 0", 0), ("0 ", 0), ("\t1", 1), ("\n\f\r 2", 2),
    ("+0", 0), ("-0", 0), ("0abc", 0), ("1.5", 1), ("00", 0), ("12px", 12), ("-5x", -5),
    ("", None), ("abc", None), ("- 1", None), ("+-1", None), ("\u00a00", None), ("\u0661", None),
    (None, None),
])
def test_html_int_follows_htmls_rules_for_integers(value, want):
    assert ac.html_int(value) == want == ar.html_int(value)


# ---------------------------------------------------------------- what the checks now say

def _html_checks(body: str) -> list[ac.Finding]:
    return ac.check_html(ac.parse_html(page(body)))


def _named(found, name):
    return [f for f in found if f.name == name and f.status == "fail"]


@pytest.mark.parametrize("inside", [
    '<div contenteditable>notes</div>',                       # the limit 0.5.317 wrote down
    '<div contenteditable="">notes</div>',
    '<span tabindex="0abc">x</span>',
    '<details><summary>More</summary></details>',
    '<details><p>no summary: its built-in one is a stop</p></details>',
    '<iframe title="f" src="/x"></iframe>',
    '<audio controls src="/a.mp3"></audio>',
    '<video controls src="/v.mp4"></video>',
])
def test_aria_hidden_holding_a_stop_0_5_317_missed_now_fails(inside):
    found = _named(_html_checks(BODY.replace("<h1>Title</h1>", f'<h1>Title</h1><div aria-hidden="true">{inside}</div>')),
                   "aria-hidden")
    assert len(found) == 1, found
    assert "keyboard users can still reach" in found[0].detail


@pytest.mark.parametrize("inside", [
    '<button disabled>x</button>',
    '<input disabled="false">',
    '<fieldset disabled><button>x</button></fieldset>',
    '<div hidden><a href="/x">x</a></div>',
    '<div inert><a href="/x">x</a></div>',
    '<template><a href="/x">x</a></template>',
    '<input type="hidden" tabindex="0">',
    '<audio tabindex="0" src="/a.mp3"></audio>',   # no controls: not drawn at all
])
def test_aria_hidden_holding_only_what_tab_skips_no_longer_fails(inside):
    body = BODY.replace("<h1>Title</h1>", f'<h1>Title</h1><div aria-hidden="true">{inside}</div>')
    found = _named(_html_checks(body), "aria-hidden")
    assert found == []


def test_tabindex_minus_zero_is_zero_so_still_a_stop():
    """0.5.317's callers skipped any tabindex starting with `-`; HTML reads `-0` as 0."""
    body = BODY.replace("<h1>Title</h1>", '<h1>Title</h1><div aria-hidden="true"><a href="/x" tabindex="-0">x</a></div>')
    assert len(_named(_html_checks(body), "aria-hidden")) == 1
    assert len(_named(_html_checks('<span tabindex="-0">x</span>' + BODY), "skip-link")) == 1


def test_aria_hidden_inside_a_closed_details_is_out_of_tabs_reach():
    body = BODY.replace("<h1>Title</h1>", '<h1>Title</h1><details><summary>More</summary>'
                        '<div aria-hidden="true"><a href="/x">x</a></div></details>')
    assert not _named(_html_checks(body), "aria-hidden")
    opened = body.replace("<details>", "<details open>")
    assert len(_named(_html_checks(opened), "aria-hidden")) == 1


def test_aria_hidden_around_a_link_being_edited_is_out_of_tabs_reach():
    """Inside editable content a link isn't a stop (the editable box is)."""
    body = BODY.replace("<h1>Title</h1>", '<h1>Title</h1><div contenteditable><span aria-hidden="true">'
                        '<a href="/x">a link being edited</a></span></div>')
    assert not _named(_html_checks(body), "aria-hidden")


def test_a_skip_link_after_an_editable_box_is_no_longer_the_first_stop():
    body = '<div contenteditable>scratch</div>' + BODY
    found = _named(_html_checks(body), "skip-link")
    assert len(found) == 1 and "doesn't start with a skip link" in found[0].detail


def test_a_disabled_button_or_a_hidden_link_before_the_skip_link_isnt_a_stop():
    for before in ('<button disabled>x</button>', '<a href="/x" hidden>x</a>',
                   '<template><a href="/x">x</a></template>', '<a href="/x" tabindex="-1">x</a>'):
        assert not _named(_html_checks(before + BODY), "skip-link"), before


def test_a_positive_tabindex_goes_first_so_the_skip_link_isnt_first():
    found = _html_checks(BODY.replace("<h3>Bit</h3>", '<h3>Bit</h3><span tabindex="1.5">x</span>'))
    assert len(_named(found, "skip-link")) == 1
    assert [f.detail for f in _named(found, "tabindex")] == [
        '<span> has tabindex=1.5, which changes the keyboard order']


def test_the_real_site_still_passes():
    report = ac.check_site()
    assert report["ok"], [c for c in report["checks"] if c["status"] == "fail"]


# ---------------------------------------------------------------- scroll boxes

WIDE = ".tablewrap{overflow-x:auto}\n"
TABLE = "<table><tr><th>A</th><th>B</th></tr></table>"


def _scroll_fails(tmp_path: Path, box: str) -> list:
    body = BODY.replace("</section></main>", box + "</section></main>")
    root = make_site(tmp_path, {"p.html": page(body)}, css=GOOD_CSS + WIDE)
    return [c for c in ac.check_site(root)["checks"] if c["name"] == "scroll-keys" and c["status"] == "fail"]


@pytest.mark.parametrize("inner", [
    '<details><summary>Notes</summary></details>',
    '<div contenteditable>edit me</div>',
    '<span tabindex="0abc">x</span>',
])
def test_a_scroll_box_holding_a_stop_0_5_317_missed_passes(tmp_path, inner):
    assert not _scroll_fails(tmp_path, f'<div class="tablewrap">{inner}{TABLE}</div>')


@pytest.mark.parametrize("inner", [
    '<button disabled>x</button>',
    '<div hidden><a href="/x">x</a></div>',
    '<details><summary>Notes</summary><a href="/x">inside, closed</a></details>'.replace(
        "<summary>Notes</summary>", "<summary tabindex=\"-1\">Notes</summary>"),
])
def test_a_scroll_box_holding_only_what_tab_skips_fails(tmp_path, inner):
    assert len(_scroll_fails(tmp_path, f'<div class="tablewrap">{inner}{TABLE}</div>')) == 1
