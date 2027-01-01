"""Tests for `visibility-v1`: what `visibility` takes out of the Tab order, read the way Chromium
159 reads it.

Until 0.5.331 `a11y_check`'s Tab order read no `visibility` at all (the limit the 0.5.328 and
0.5.329 BUILD-LOG entries wrote down): a link with `visibility: hidden`, or inside a box with it,
counted as a Tab stop. The record is `tests/visibility_chromium.json`, written by
`tests/make_visibility_chromium.py`: 348 pages, 1,438 elements with an id, the ids Tab landed on in
order (327 stops), which ids `element.focus()` took and the nearest element with an id above each.
The answer key comes from those recorded answers only, not from the checker. See the 0.5.331
BUILD-LOG entry."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
SITE = TESTS.parent.parent
RECORD = TESTS / "visibility_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
CASES = DATA["cases"]
HAND = CASES[:DATA["hand"]]
GENERATED = CASES[DATA["hand"]:]


def _doc(html: str) -> ac._TreeBuilder:
    doc = ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>")
    ac.apply_sheets(doc.root, ac.page_sheet_rules(SITE, "x.html", doc)[0], 1280, 720)
    return doc


def _order(html: str) -> list[str]:
    return [n.get("id") or f"<{n.tag}>" for n in ac.tab_order(_doc(html).root)]


def _by_id(html: str) -> dict[str, ac.Node]:
    return {n.get("id"): n for n in _doc(html).root.walk() if n.get("id")}


def _score() -> tuple[int, int, int]:
    """(elements read wrong, elements, pages with one) against the record: an element is read
    right when it is in `tab_order` exactly when Chromium's Tab landed on it."""
    wrong = total = pages = 0
    for c in CASES:
        order = set(_order(c["html"]))
        stops, ids = set(c["chromium"]["tabs"]), list(c["chromium"]["focus"])
        bad = [i for i in ids if (i in order) != (i in stops)]
        wrong, total, pages = wrong + len(bad), total + len(ids), pages + bool(bad)
    return wrong, total, pages


@pytest.fixture
def visibility_off(monkeypatch):
    """The Tab order with `visibility-v1` switched off: nothing is hidden by `visibility` (what
    0.5.330 did)."""
    monkeypatch.setattr(ac, "invisible", lambda n: False)


# ---------------------------------------------------------------- the record itself

def test_the_record_is_chromiums_and_complete():
    assert DATA["chromium"].startswith("159.")
    assert DATA["generator"] == "tests/make_visibility_chromium.py"
    assert len(CASES) == DATA["hand"] + DATA["generated"] == 348
    assert DATA["generated"] == 300 and DATA["hand"] == 48
    assert all(c["chromium"] is not None for c in CASES)
    assert sum(len(c["chromium"]["focus"]) for c in CASES) == 1438
    assert sum(len(c["chromium"]["tabs"]) for c in CASES) == 327


def test_the_recorder_makes_the_pages_the_record_holds():
    import make_visibility_chromium as gen   # tests/ is on sys.path under pytest
    assert gen.cases() == [c["html"] for c in CASES]
    assert gen.SEED == DATA["seed"] and len(gen.HAND) == DATA["hand"]


def test_no_two_id_less_stops_can_be_counted_as_one():
    assert all(not t.startswith("<") for c in CASES for t in c["chromium"]["tabs"])


def test_no_page_uses_what_is_written_down_as_not_modelled():
    """No `@media` (one window size), no `<use>` pointing at anything, and no element inside an
    editing box that `visibility` hides (Tab leaves the page's stops there; see the recorder)."""
    for c in CASES:
        assert "@media" not in c["html"], c["id"]
        assert not re.search(r"<use\b", c["html"]), c["id"]
        for n in _doc(c["html"]).root.walk():
            if ac._editing_host(n) and ac.invisible(n):
                assert not any(isinstance(k, ac.Node) for k in n.children), c["id"]


def test_every_stylesheet_rule_in_the_record_is_read():
    for c in CASES:
        doc = ac.parse_html(f"<!DOCTYPE html><html><body>{c['html']}</body></html>")
        got = ac.apply_sheets(doc.root, ac.page_sheet_rules(SITE, "x.html", doc)[0])
        assert got["visibility_skipped"] == 0 and got["skipped"] == 0, c["id"]


def test_the_record_holds_pages_where_visibility_matters():
    """Both ways: something hidden that would be a stop, and `visible` bringing one back."""
    hidden_back = [c["id"] for c in HAND if "visibility:visible" in c["html"] and c["chromium"]["tabs"]]
    assert len(hidden_back) >= 10


def test_this_parser_builds_the_pages_chromium_built():
    wrong = []
    for c in CASES:
        mine = {i: next((a.get("id") for a in n.ancestors() if a.get("id")), None)
                for i, n in _by_id(c["html"]).items()}
        wrong += [(c["id"], k, mine.get(k), v) for k, v in c["chromium"]["parents"].items()
                  if k in mine and mine[k] != v]
    assert not wrong, wrong[:5]


# ---------------------------------------------------------------- matching Chromium

@pytest.mark.parametrize("case", HAND, ids=[c["id"] for c in HAND])
def test_hand_page_tab_order_matches_chromium(case):
    assert _order(case["html"]) == case["chromium"]["tabs"], case["html"]


def test_every_generated_page_tab_order_matches_chromium():
    wrong = [(c["id"], _order(c["html"]), c["chromium"]["tabs"]) for c in GENERATED
             if _order(c["html"]) != c["chromium"]["tabs"]]
    assert not wrong, wrong[:5]


def test_every_element_is_read_right():
    assert _score() == (0, 1438, 0)


def test_switched_off_it_gets_exactly_what_0_5_330_got(visibility_off):
    """The count 0.5.330 gets against this record: 522 of 1,438 elements on 259 of 348 pages."""
    assert _score() == (522, 1438, 259)


def test_shift_tab_is_the_same_stops_backwards_where_no_radio_is_involved():
    for c in CASES:
        if "radio" in c["html"]:
            continue
        root = _doc(c["html"]).root
        assert [n.get("id") for n in ac.tab_order(root, back=True)] == c["chromium"]["tabs"][::-1], c["id"]


# ---------------------------------------------------------------- the rules, one at a time

def _vis(html: str, i: str) -> str:
    return ac.computed_visibility(_by_id(html)[i])


@pytest.mark.parametrize("value,want", [
    ("hidden", "hidden"), ("collapse", "collapse"), ("visible", "visible"), ("initial", "visible"),
    ("inherit", "hidden"), ("unset", "hidden"), ("revert", "hidden"), ("revert-layer", "hidden"),
    ("bogus", "hidden"), ("Hidden", "hidden"), ("VISIBLE", "visible"), ("", "hidden"),
])
def test_a_value_under_a_hidden_parent(value, want):
    html = f'<div style="visibility:hidden" id="w"><a href="#" style="visibility:{value}" id="t">x</a></div>'
    assert _vis(html, "t") == want


def test_nothing_set_is_visible():
    assert _vis('<a href="#" id="t">x</a>', "t") == "visible"
    assert not ac.invisible(_by_id('<a href="#" id="t">x</a>')["t"])


def test_important_wins_and_the_last_valid_one_otherwise():
    assert _vis('<a href="#" style="visibility:hidden !important;visibility:visible" id="t">x</a>', "t") == "hidden"
    assert _vis('<a href="#" style="visibility:visible;visibility:hidden" id="t">x</a>', "t") == "hidden"
    assert _vis('<a href="#" style="visibility:hidden;visibility:bogus" id="t">x</a>', "t") == "hidden"


def test_a_comment_inside_the_word_breaks_it_and_one_after_the_colon_does_not():
    assert _vis('<a href="#" style="vis/**/ibility:hidden" id="t">x</a>', "t") == "visible"
    assert _vis('<a href="#" style="visibility:/**/hidden" id="t">x</a>', "t") == "hidden"


def test_a_css_escape_in_the_name_is_read():
    assert _vis('<a href="#" style="visibilit\\79:hidden" id="t">x</a>', "t") == "hidden"


def test_svg_reads_its_own_attribute_and_style_beats_it():
    html = ('<svg id="s"><rect tabindex="0" visibility="hidden" id="a"/><rect tabindex="0" '
            'visibility=" HIDDEN " id="b"/><rect tabindex="0" visibility="hidden" style="visibility:visible" '
            'id="c"/><rect tabindex="0" visibility="bogus" id="d"/></svg>')
    assert [_vis(html, i) for i in "abcd"] == ["hidden", "hidden", "visible", "visible"]


def test_html_and_mathml_ignore_the_attribute():
    assert _vis('<a href="#" visibility="hidden" id="t">x</a>', "t") == "visible"
    assert _vis('<math><mi tabindex="0" visibility="hidden" id="t">x</mi></math>', "t") == "visible"


def test_a_sheet_rule_beats_the_svg_attribute():
    html = '<style>rect{visibility:visible}</style><svg><rect tabindex="0" visibility="hidden" id="t"/></svg>'
    assert _vis(html, "t") == "visible"


def test_the_cascade_between_style_and_the_sheets():
    assert _vis('<style>a{visibility:hidden}</style><a href="#" style="visibility:visible" id="t">x</a>', "t") == "visible"
    assert _vis('<style>a{visibility:hidden !important}</style><a href="#" style="visibility:visible" id="t">x</a>', "t") == "hidden"
    assert _vis('<style>a{visibility:hidden !important}</style><a href="#" style="visibility:visible !important" id="t">x</a>', "t") == "visible"
    assert _vis('<style>#t{visibility:visible} a{visibility:hidden}</style><a href="#" id="t">x</a>', "t") == "visible"


def test_revert_layer_in_style_goes_back_to_the_sheet():
    html = ('<style>#t{visibility:visible}</style><div style="visibility:hidden"><a href="#" '
            'style="visibility:revert-layer" id="t">x</a><a href="#" style="visibility:revert-layer" id="u">x</a></div>')
    assert (_vis(html, "t"), _vis(html, "u")) == ("visible", "hidden")


def test_an_area_follows_its_image_not_itself():
    img = 'src="data:," width="9" height="9"'
    assert _order(f'<map name="m"><area href="#" style="visibility:hidden" id="t"></map><img usemap="#m" {img}>') == ["t"]
    assert _order(f'<map name="m"><area href="#" id="t"></map><img usemap="#m" {img} style="visibility:hidden">') == []


def test_a_hidden_checked_radio_leaves_its_group():
    html = ('<input type="radio" name="r" id="a"><input type="radio" name="r" style="visibility:hidden" '
            'id="b" checked><input type="radio" name="r" id="c">')
    assert _order(html) == ["a"]


def test_visible_inside_a_hidden_details_brings_the_summary_back():
    html = ('<details style="visibility:hidden" id="d"><summary style="visibility:visible" id="s">s</summary>'
            '</details><details style="visibility:hidden" id="e">y</details>')
    assert _order(html) == ["s"]


def test_display_none_still_wins_over_visible():
    html = '<div style="display:none"><a href="#" style="visibility:visible" id="t">x</a></div>'
    assert _order(html) == []


def test_a_deep_page_does_not_overflow():
    depth = 3000
    root = ac.Node("#document", {})
    n = root
    for _ in range(depth):
        k = ac.Node("div", {}, parent=n)
        n.children.append(k)
        n = k
    root.children[0].attrs["style"] = "visibility:hidden"
    assert ac.computed_visibility(n) == "hidden"


# ---------------------------------------------------------------- what stays as it was

def test_apply_sheets_reports_both_properties_and_clears_them():
    doc = ac.parse_html('<!DOCTYPE html><html><body><style>a{visibility:hidden;display:block}'
                        'b:nth-child(2){visibility:hidden}</style><a href="#" id="t">x</a></body></html>')
    got = ac.apply_sheets(doc.root, ac.page_sheet_rules(SITE, "x.html", doc)[0])
    assert got == {"read": 1, "skipped": 0, "visibility_read": 1, "visibility_skipped": 1}
    t = next(n for n in doc.root.walk() if n.get("id") == "t")
    assert t.sheet_vis == ("hidden", False) and ac.invisible(t)
    ac.apply_sheets(doc.root, [])
    assert t.sheet_vis is None and not ac.invisible(t)


def test_display_decl_reads_as_it_did():
    for style, want in [("display:none", ("none", False)), ("display:none !important;display:block", ("none", True)),
                        ("dis/**/play:none", (None, False)), ("display:bogus", (None, False)),
                        ("DISPLAY : Inline  Flex", ("inline flex", False)), ("", (None, False))]:
        assert ar.display_decl(style) == want


def test_visibility_decl_matches_css_decl():
    assert ar.visibility_decl("visibility:hidden !important") == ("hidden", True)
    assert ar.visibility_decl("visibility: collapse") == ar.css_decl("visibility:collapse", "visibility",
                                                                      lambda v: v in ar.VISIBILITY_VALUES)
    assert ar.visibility_decl("visibility:hidden visible") == (None, False)


def test_the_real_site_tab_order_is_the_same_with_the_pass_on_and_off(monkeypatch):
    """The site uses no `visibility`, so its Tab order at both widths doesn't change."""
    pages = sorted(p.name for p in SITE.glob("*.html"))
    assert len(pages) >= 11

    def keys() -> list:
        out = []
        for page in pages:
            doc = ac.parse_html((SITE / page).read_text(encoding="utf-8"))
            for w, h in ac.SHEET_WIDTHS:
                ac.apply_sheets(doc.root, ac.page_sheet_rules(SITE, page, doc)[0], w, h)
                out.append((page, w, [(n.tag, n.get("id"), n.get("href")) for n in ac.tab_order(doc.root)]))
        return out
    on = keys()
    monkeypatch.setattr(ac, "invisible", lambda n: False)
    assert keys() == on


def test_the_video_focus_difference_is_in_the_record_and_written_down():
    """`element.focus()` takes a hidden `<video controls>`, Tab doesn't: only Tab is modelled."""
    page = next(c for c in HAND if "<video controls" in c["html"])
    assert page["chromium"]["focus"]["t2"] is True and "t2" not in page["chromium"]["tabs"]
    assert "t2" not in _order(page["html"])
    assert "Only the Tab order is modelled" in (TESTS / "make_visibility_chromium.py").read_text(encoding="utf-8")
