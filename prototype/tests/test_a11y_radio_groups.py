"""Tests for `radio-groups-v1`: radio buttons read the way Chromium reads them.

Until 0.5.319 `a11y_check.tab_order` counted every radio as a Tab stop (the limit the 0.5.318
BUILD-LOG entry wrote down), though Chromium stops on one radio per group, and the `aria-hidden`
and scroll-box checks didn't know the arrow keys reach radios Tab skips, `tabindex="-1"` ones
included. The record is `tests/radio_groups_chromium.json`, written by
`tests/make_radio_groups_chromium.py` in Chromium 159: 320 pages, 3,654 elements with an id, the
ids Tab landed on in order (1,266 stops), the ids Shift+Tab landed on, where `ArrowDown` went
from each radio Tab landed on (699 walks), which radios were checked when the page loaded, and
the nearest element with an id above each. The answer key comes from those recorded answers
only, not from the checker. See the 0.5.319 BUILD-LOG entry."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import a11y_check as ac
from tests.test_a11y_check import BODY, GOOD_CSS, make_site, page

TESTS = Path(__file__).parent
RECORD = TESTS / "radio_groups_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
CASES = DATA["cases"]
HAND = CASES[:DATA["hand"]]


def _root(html: str) -> ac.Node:
    return ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root


def _name(n: ac.Node) -> str:
    return n.get("id") or f"<{n.tag}>"


def _order(html: str, back: bool = False) -> list[str]:
    return [_name(n) for n in ac.tab_order(_root(html), back=back)]


def _old_order(html: str) -> list[str]:
    """0.5.318's `tab_order`: every radio Tab could land on counted."""
    root = _root(html)
    return [_name(n) for n in ac._scope(root.children, ac.used_maps(root))]


def _radios(root: ac.Node) -> list[ac.Node]:
    return [n for n in root.walk() if ac._is_radio(n) and ac._in_document(n)]


def _reached(case: dict) -> set[str]:
    """Every id a keyboard landed on: Tab's stops and wherever the arrow keys went from them."""
    ch = case["chromium"]
    return set(ch["tabs"]) | {x for walk in ch["arrows"].values() for x in walk}


def _checked_here(root: ac.Node) -> list[str]:
    named = [ac.checked_radio(m) for m in ac.radio_groups(root).values()]
    alone = [n for n in _radios(root) if not n.get("name") and n.get("checked") is not None]
    return sorted(n.get("id") for n in named + alone if n is not None)


def _quirk(html: str) -> bool:
    """A checked radio whose `form` attribute is written inside a `<form>`: the browser groups it
    with that form while it is written, before the attribute moves it (not read here)."""
    return any(n.get("checked") is not None and n.get("form") is not None
               and any(a.tag == "form" for a in n.ancestors()) for n in _radios(_root(html)))


# ---------------------------------------------------------------- the record itself

def test_the_record_is_chromiums_and_complete():
    assert DATA["chromium"].startswith("159.")
    assert DATA["generator"] == "tests/make_radio_groups_chromium.py"
    assert len(CASES) == DATA["hand"] + DATA["generated"] == 320
    assert all(c["chromium"] is not None for c in CASES)
    assert sum(len(c["chromium"]["focus"]) for c in CASES) == 3654
    assert sum(len(c["chromium"]["tabs"]) for c in CASES) == 1266
    assert sum(len(c["chromium"]["arrows"]) for c in CASES) == 699


def test_this_parser_builds_the_pages_chromium_built():
    wrong = []
    for c in CASES:
        root = _root(c["html"])
        mine = {n.get("id"): next((a.get("id") for a in n.ancestors() if a.get("id")), None)
                for n in root.walk() if n.get("id") and ac._in_document(n)}
        if mine != c["chromium"]["parents"]:
            wrong.append(c["id"])
    assert not wrong


# ---------------------------------------------------------------- Tab and Shift+Tab

def test_every_tab_stop_chromium_recorded_is_one_here_in_the_same_order():
    wrong = [(c["id"], _order(c["html"]), c["chromium"]["tabs"]) for c in CASES
             if _order(c["html"]) != c["chromium"]["tabs"]]
    assert not wrong, wrong[:5]


def test_shift_tab_visits_them_the_other_way_with_each_groups_last_radio():
    wrong = [(c["id"], _order(c["html"], back=True), c["chromium"]["back"]) for c in CASES
             if _order(c["html"], back=True) != c["chromium"]["back"]]
    assert not wrong, wrong[:5]


@pytest.mark.parametrize("case", HAND, ids=[c["id"] for c in HAND])
def test_each_hand_written_page(case):
    assert _order(case["html"]) == case["chromium"]["tabs"]
    assert _order(case["html"], back=True) == case["chromium"]["back"]


def test_0_5_318s_reading_got_111_of_320_pages_wrong_with_144_extra_stops():
    wrong = [c for c in CASES if _old_order(c["html"]) != c["chromium"]["tabs"]]
    extra = sum(len(_old_order(c["html"])) - len(c["chromium"]["tabs"]) for c in wrong)
    assert (len(wrong), extra) == (111, 144)


def test_the_old_reading_only_ever_added_radios():
    """Everything 0.5.318 got wrong here was a radio Tab skips: the rest of its order stands."""
    for c in CASES:
        old, real = _old_order(c["html"]), c["chromium"]["tabs"]
        kept = [x for x in old if x in real]
        assert kept == real, c["id"]
        root = _root(c["html"])
        ids = {n.get("id"): n for n in root.walk() if n.get("id")}
        assert all(ac._is_radio(ids[x]) for x in old if x not in real), c["id"]


# ---------------------------------------------------------------- checked, arrows, reach

def test_the_checked_radios_are_the_ones_chromium_checked():
    wrong = [c["id"] for c in CASES if _checked_here(_root(c["html"])) != sorted(c["chromium"]["checked"])]
    quirky = [c["id"] for c in CASES if _quirk(c["html"])]
    assert set(wrong) <= set(quirky)
    assert wrong == ["p316"]


def test_keyboard_stop_names_every_radio_a_keyboard_reached_and_no_other():
    wrong = []
    for c in CASES:
        root = _root(c["html"])
        reached = _reached(c)
        maps = ac.used_maps(root)
        wrong += [(c["id"], n.get("id")) for n in root.walk()
                  if n.get("id") and ac._in_document(n)
                  and ac.keyboard_stop(n, maps) != (n.get("id") in reached)]
    assert not wrong, wrong[:5]


def test_the_arrow_keys_reach_radios_tab_skips_on_many_pages():
    """The record holds the cases this rule exists for: radios only the arrow keys reach, with
    `tabindex="-1"` and inside `aria-hidden`."""
    only_arrows = minus_one = hidden_aria = 0
    for c in CASES:
        root = _root(c["html"])
        ids = {n.get("id"): n for n in root.walk() if n.get("id")}
        for x in _reached(c) - set(c["chromium"]["tabs"]):
            only_arrows += 1
            minus_one += (ac.html_int(ids[x].get("tabindex")) or 0) < 0
            hidden_aria += any(a.get("aria-hidden") == "true" for a in ids[x].ancestors())
    assert (only_arrows, minus_one, hidden_aria) == (168, 24, 26)


def test_unnamed_radios_are_separate_tab_stops_but_one_ring_for_the_arrows():
    html = '<input type="radio" id="a" tabindex="-1"><button id="b">b</button><input type="radio" name="" id="c" checked>'
    root = _root(html)
    assert _order(html) == ["b", "c"]
    ids = {n.get("id"): n for n in root.walk() if n.get("id")}
    assert ac.keyboard_stop(ids["a"]) and ac.radio_group(ids["a"]) is None


# ---------------------------------------------------------------- the rules, one by one

@pytest.mark.parametrize("html, want", [
    ('<input type="radio" name="g" id="a"><input type="radio" name="g" id="b">', ["a"]),
    ('<input type="radio" name="g" id="a"><input type="radio" name="g" id="b" checked>', ["b"]),
    ('<input type="radio" name="g" id="a" checked><input type="radio" name="g" id="b" checked>', ["b"]),
    ('<input type="radio" name="g" id="a"><input type="radio" name="g" id="b" checked disabled>', ["a"]),
    ('<input type="radio" name="g" id="a"><input type="radio" name="G" id="b">', ["a", "b"]),
    ('<input type="radio" id="a"><input type="radio" id="b">', ["a", "b"]),
    ('<input type="radio" name="g" id="a"><input type="checkbox" name="g" id="b">', ["a", "b"]),
    ('<input type=" radio" name="g" id="a"><input type="RADIO" name="g" id="b">', ["a", "b"]),
    ('<form id="f"><input type="radio" name="g" id="a"></form><input type="radio" name="g" id="b">', ["a", "b"]),
    ('<form id="f"><input type="radio" name="g" id="a"></form><input type="radio" name="g" id="b" form="f">', ["a"]),
    ('<form id="f"><input type="radio" name="g" id="a" form="x"></form><input type="radio" name="g" id="b">', ["a"]),
    ('<form id="f"><input type="radio" name="g" id="a" form=""></form><input type="radio" name="g" id="b">', ["a"]),
])
def test_one_stop_per_group(html, want):
    assert _order(html) == want


def test_form_owner():
    root = _root('<form id="f"><input id="a"><input id="b" form="g"><input id="c" form="d"></form>'
                 '<form id="g"></form><div id="d"></div><input id="e" form="f">')
    ids = {n.get("id"): n for n in root.walk() if n.get("id")}
    assert ac.form_owner(ids["a"]) is ids["f"]
    assert ac.form_owner(ids["b"]) is ids["g"]
    assert ac.form_owner(ids["c"]) is None     # names something that isn't a <form>
    assert ac.form_owner(ids["e"]) is ids["f"]


# ---------------------------------------------------------------- what the checks now say

def _html_checks(body: str) -> list[ac.Finding]:
    return ac.check_html(ac.parse_html(page(body)))


def _named(found, name):
    return [f for f in found if f.name == name and f.status == "fail"]


def _with(inside: str) -> str:
    return BODY.replace("<h1>Title</h1>", f"<h1>Title</h1>{inside}")


@pytest.mark.parametrize("inside", [
    '<input type="radio" name="g" aria-label="a"><div aria-hidden="true">'
    '<input type="radio" name="g" tabindex="-1" aria-label="b"></div>',
    '<input type="radio" name="g" checked aria-label="a"><div aria-hidden="true">'
    '<input type="radio" name="g" aria-label="b"></div>',
    '<input type="radio" aria-label="a"><div aria-hidden="true">'
    '<input type="radio" tabindex="-1" aria-label="b"></div>',
])
def test_aria_hidden_holding_a_radio_the_arrow_keys_reach_fails(inside):
    found = _named(_html_checks(_with(inside)), "aria-hidden")
    assert len(found) == 1, found
    assert "keyboard users can still reach" in found[0].detail


@pytest.mark.parametrize("inside", [
    '<input type="radio" name="g" tabindex="-1" aria-label="a"><div aria-hidden="true">'
    '<input type="radio" name="g" tabindex="-1" aria-label="b"></div>',            # no stop to start from
    '<input type="radio" name="g" aria-label="a"><div aria-hidden="true">'
    '<input type="radio" name="g" disabled aria-label="b"></div>',
    '<input type="radio" name="g" aria-label="a"><div aria-hidden="true">'
    '<input type="radio" name="h" tabindex="-1" aria-label="b"></div>',            # another group
    '<form><input type="radio" name="g" aria-label="a"></form><div aria-hidden="true">'
    '<input type="radio" name="g" tabindex="-1" aria-label="b"></div>',            # another form
])
def test_aria_hidden_holding_a_radio_no_key_reaches_passes(inside):
    assert _named(_html_checks(_with(inside)), "aria-hidden") == []


def test_the_skip_link_may_follow_a_radio_group_tab_skips():
    """A checked radio Tab can't land on and its group's first: the first stop is still the radio."""
    found = _named(_html_checks('<input type="radio" name="g" tabindex="-1" aria-label="a">' + BODY), "skip-link")
    assert found == []
    found = _named(_html_checks('<input type="radio" name="g" aria-label="a">' + BODY), "skip-link")
    assert len(found) == 1


WIDE = ".tablewrap{overflow-x:auto}\n"
TABLE = "<table><tr><th>A</th><th>B</th></tr></table>"


def _scroll_fails(tmp_path: Path, box: str, before: str = "") -> list:
    body = BODY.replace("</section></main>", before + box + "</section></main>")
    root = make_site(tmp_path, {"p.html": page(body)}, css=GOOD_CSS + WIDE)
    return [c for c in ac.check_site(root)["checks"] if c["name"] == "scroll-keys" and c["status"] == "fail"]


def test_a_scroll_box_the_arrow_keys_reach_passes(tmp_path):
    before = '<input type="radio" name="g" aria-label="a">'
    box = f'<div class="tablewrap"><input type="radio" name="g" tabindex="-1" aria-label="b">{TABLE}</div>'
    assert not _scroll_fails(tmp_path, box, before)


def test_a_scroll_box_holding_only_an_unreachable_radio_fails(tmp_path):
    box = f'<div class="tablewrap"><input type="radio" name="g" tabindex="-1" aria-label="b">{TABLE}</div>'
    assert len(_scroll_fails(tmp_path, box)) == 1


def test_the_real_site_still_passes():
    report = ac.check_site()
    assert report["ok"], [c for c in report["checks"] if c["status"] == "fail"]
