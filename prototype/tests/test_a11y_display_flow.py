"""Tests for `display-v3` (0.5.333): floated and absolutely positioned boxes are block-level, and
HTML's parser drops table tags written outside a table, both read the way Chromium 159 reads them.

0.5.330 wrote down two limits: "`position: absolute` and `float` also make a box a block and aren't
read" and "a `<td>` outside a table is dropped by HTML's parser but kept here". With them unread a
link inside a floated `display: table-column` box was never a Tab stop (Chromium lands on it), a
floated `hidden="until-found"` span held Tab stops (Chromium's hide them), and
`<div><td tabindex="0">` was a Tab stop with an element Chromium never builds. The record is
`tests/display_flow_chromium.json`, written by `tests/make_display_flow_chromium.py`: 324 pages (24
by hand, 300 from a fixed seed), 1,495 elements with an id, the ids `Tab` landed on in order (504
stops), which ids `element.focus()` took and the nearest element with an id above each. Each page is
read with its own `<style>` applied at 1280 x 720 (`apply_sheets`). The answer key comes from those
recorded answers only, not from the checker."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import a11y_check as ac

TESTS = Path(__file__).parent
SITE = TESTS.parent.parent
RECORD = TESTS / "display_flow_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
CASES = DATA["cases"]
HAND = CASES[:DATA["hand"]]


def _doc(html: str) -> ac._TreeBuilder:
    doc = ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>")
    ac.apply_sheets(doc.root, ac.page_sheet_rules(SITE, "x.html", doc)[0], 1280, 720)
    return doc


def _order(html: str) -> list[str]:
    return [n.get("id") or f"<{n.tag}>" for n in ac.tab_order(_doc(html).root)]


def _by_id(html: str) -> dict[str, ac.Node]:
    return {n.get("id"): n for n in _doc(html).root.walk() if n.get("id")}


def _parents(html: str) -> dict[str, str | None]:
    return {i: next((a.get("id") for a in n.ancestors() if a.get("id")), None)
            for i, n in _by_id(html).items()}


def _score() -> tuple[int, int, int]:
    """(elements read wrong, elements, pages with one)."""
    wrong = total = pages = 0
    for c in CASES:
        order = set(_order(c["html"]))
        stops, ids = set(c["chromium"]["tabs"]), list(c["chromium"]["focus"])
        bad = [i for i in ids if (i in order) != (i in stops)]
        wrong, total, pages = wrong + len(bad), total + len(ids), pages + bool(bad)
    return wrong, total, pages


@pytest.fixture
def flow_off(monkeypatch):
    """`display-v3` switched off: no box is floated or positioned, and the parser keeps every
    table tag (what 0.5.332 did; the real 0.5.332 file gives the same count, see the log)."""
    monkeypatch.setattr(ac, "out_of_flow", lambda n: False)
    monkeypatch.setattr(ac, "_dropped_in_body", lambda cur, tag, seen: False)


# ------------------------------------------------------------------ the record

def test_the_record_is_whole_and_from_chromium():
    assert DATA["generator"] == "tests/make_display_flow_chromium.py"
    assert DATA["chromium"].startswith("159.")
    assert len(CASES) == DATA["hand"] + DATA["generated"] == 324
    assert all(c["chromium"] is not None for c in CASES)
    assert sum(len(c["chromium"]["focus"]) for c in CASES) == 1495
    assert sum(len(c["chromium"]["tabs"]) for c in CASES) == 504


def test_the_recorder_makes_the_same_pages():
    import make_display_flow_chromium as rec
    assert [c["html"] for c in CASES] == rec.cases()
    assert DATA["seed"] == rec.SEED and DATA["hand"] == len(rec.HAND)


def test_no_recorded_page_puts_a_table_tag_inside_a_table():
    """Table modes (cells and rows moved, closed or added) aren't modelled, so no page leans on them."""
    for c in CASES[DATA["hand"]:]:
        assert "<table" not in c["html"]


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_tab_order_matches_chromium(case):
    assert _order(case["html"]) == case["chromium"]["tabs"]


@pytest.mark.parametrize("case", HAND, ids=[c["id"] for c in HAND])
def test_elements_and_parents_match_chromium(case):
    """Every element Chromium builds is here under the same parent, and none it drops."""
    assert _parents(case["html"]) == case["chromium"]["parents"]


def test_every_page_matches_in_one_count():
    assert _score() == (0, 1495, 0)
    assert sum(_parents(c["html"]) != c["chromium"]["parents"] for c in CASES) == 0


def test_with_the_pass_off_the_old_answers_come_back(flow_off):
    """What 0.5.332 got wrong on this record (the real 0.5.332 file gives the same, see the log)."""
    assert _score() == (204, 1495, 132)


def test_each_half_of_the_pass_is_needed(monkeypatch):
    monkeypatch.setattr(ac, "out_of_flow", lambda n: False)
    no_flow = _score()
    monkeypatch.undo()
    monkeypatch.setattr(ac, "_dropped_in_body", lambda cur, tag, seen: False)
    no_drop = _score()
    assert no_flow[0] > 0 and no_drop[0] > 0 and no_flow[0] + no_drop[0] >= 204 - 10


# ------------------------------------------------------------------ float and position

def _one(style: str, tag: str = "span") -> ac.Node:
    return _by_id(f'<{tag} style="{style}" id="x">y</{tag}>')["x"]


@pytest.mark.parametrize("style,want", [
    ("float:left", "left"), ("float:right", "right"), ("float:inline-start", "inline-start"),
    ("float:inline-end", "inline-end"), ("float:none", "none"), ("FLOAT: LEFT", "left"),
    ("float:left;float:center", "left"), ("float:left !important;float:none", "left"),
    ("float:left;float:none", "none"), ("float:initial", "none"), ("float:unset", "none"),
    ("float:revert", "none"), ("fl\\6f at:right", "right"), ("/*c*/float:left", "left"), ("", "none"),
])
def test_computed_float(style, want):
    assert ac.computed_float(_one(style)) == want


@pytest.mark.parametrize("style,want", [
    ("position:absolute", "absolute"), ("position:fixed", "fixed"), ("position:relative", "relative"),
    ("position:sticky", "sticky"), ("position:static", "static"), ("position:unset", "static"),
    ("position:bogus", "static"), ("POSITION:FIXED", "fixed"), ("", "static"),
])
def test_computed_position(style, want):
    assert ac.computed_position(_one(style)) == want


def test_inherit_takes_the_parents_value_and_nothing_else_is_inherited():
    ids = _by_id('<div style="float:right;position:fixed" id="p"><span style="float:inherit" id="a">x</span>'
                 '<span style="position:inherit" id="b">x</span><span id="c">x</span></div>')
    assert ac.computed_float(ids["a"]) == "right" and ac.computed_position(ids["a"]) == "static"
    assert ac.computed_position(ids["b"]) == "fixed" and ac.computed_float(ids["b"]) == "none"
    assert ac.computed_float(ids["c"]) == "none" and ac.computed_position(ids["c"]) == "static"


def test_inherit_at_the_top_is_the_initial_value():
    assert ac.computed_float(_one("float:inherit", "div")) == "none"


def test_stylesheets_are_read_with_the_display_cascade():
    ids = _by_id('<style>.f{float:left}.n{float:none !important}.p{position:absolute}</style>'
                 '<span class="f" id="a">x</span><span class="f" style="float:none" id="b">x</span>'
                 '<span class="n" style="float:left" id="c">x</span><span class="f" style="float:revert-layer" id="d">x</span>'
                 '<span class="p" id="e">x</span>')
    assert ac.computed_float(ids["a"]) == "left" and ac.computed_float(ids["b"]) == "none"
    assert ac.computed_float(ids["c"]) == "none" and ac.computed_float(ids["d"]) == "left"
    assert ac.computed_position(ids["e"]) == "absolute"


def test_apply_sheets_answer_is_unchanged():
    doc = ac.parse_html('<!DOCTYPE html><html><body><style>.f{float:left}</style><b class="f">x</b></body></html>')
    got = ac.apply_sheets(doc.root, ac.page_sheet_rules(SITE, "x.html", doc)[0])
    assert set(got) == {"read", "skipped", "visibility_read", "visibility_skipped"}


def test_a_second_apply_sheets_replaces_the_first():
    doc = ac.parse_html('<!DOCTYPE html><html><body><style>@media (max-width:500px){.f{float:left}}</style>'
                        '<b class="f" id="x">x</b></body></html>')
    x = next(n for n in doc.root.walk() if n.get("id") == "x")
    ac.apply_sheets(doc.root, ac.page_sheet_rules(SITE, "x.html", doc)[0], 390, 844)
    assert ac.computed_float(x) == "left"
    ac.apply_sheets(doc.root, ac.page_sheet_rules(SITE, "x.html", doc)[0], 1280, 720)
    assert ac.computed_float(x) == "none"


@pytest.mark.parametrize("style,out", [
    ("float:left", True), ("float:inline-end", True), ("position:absolute", True), ("position:fixed", True),
    ("float:none", False), ("position:relative", False), ("position:sticky", False), ("", False),
])
def test_out_of_flow(style, out):
    assert ac.out_of_flow(_one(style)) is out


def test_math_reads_it_and_svg_does_not():
    ids = _by_id('<math style="float:left" id="m"><mi style="float:left" id="i">x</mi></math>'
                 '<svg style="float:left" id="s"><rect style="position:absolute" id="r"/></svg>')
    assert ac.out_of_flow(ids["m"]) and not ac.out_of_flow(ids["i"])
    assert not ac.out_of_flow(ids["s"]) and not ac.out_of_flow(ids["r"])


def test_a_floated_column_draws_what_it_holds():
    assert _order('<span style="display:table-column;float:left" id="w"><a href="#" id="t">x</a></span>') == ["t"]
    assert _order('<span style="display:table-column" id="w"><a href="#" id="t">x</a></span>') == []


def test_a_floated_until_found_span_hides_what_it_holds():
    assert _order('<span hidden="until-found" style="position:absolute"><a href="#" id="t">x</a></span>') == []
    assert _order('<span hidden="until-found"><a href="#" id="t">x</a></span>') == ["t"]


def test_display_contents_stays_contents_when_floated():
    n = _one("display:contents;float:left")
    assert ac.drawn_box(n) == "contents"


def test_a_floated_box_inside_details_is_still_block_level():
    assert _order('<details open><summary id="s">s</summary><span style="display:table-column;float:left">'
                  '<a href="#" id="t">x</a></span></details>') == ["s", "t"]


def test_display_inherit_takes_the_floated_parents_block():
    assert _order('<span style="display:table-column;float:left"><span style="display:inherit">'
                  '<a href="#" id="t">x</a></span></span>') == ["t"]


def test_a_deep_page_does_not_overflow():
    html = '<div style="float:inherit">' * 3000 + '<a href="#" id="t">x</a>' + "</div>" * 3000
    doc = ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>")
    t = doc.root
    while t.get("id") != "t":   # down the first child each time (`Node.walk` recurses)
        t = next(c for c in t.children if isinstance(c, ac.Node))
    assert ac.computed_float(t.parent) == "none" and not ac.out_of_flow(t)


# ------------------------------------------------------------------ the parser

@pytest.mark.parametrize("tag", ["td", "th", "tr", "caption", "thead", "tbody", "tfoot", "colgroup"])
def test_a_table_part_outside_a_table_is_dropped(tag):
    ids = _by_id(f'<div id="w"><{tag} tabindex="0" id="x"><a href="#" id="t">y</a></{tag}></div>')
    assert "x" not in ids and ids["t"].parent.get("id") == "w"
    assert _order(f'<div id="w"><{tag} tabindex="0" id="x">y</{tag}></div>') == []


def test_col_frame_and_a_late_head_are_dropped():
    ids = _by_id('<div id="w"><col id="c"><frame id="f"><head id="h">x</head></div>')
    assert set(ids) == {"w"}


def test_the_real_head_is_kept_and_a_second_one_dropped():
    doc = ac.parse_html('<!DOCTYPE html><html><head id="h1"><title>t</title></head><head id="h2"></head>'
                        '<body><p id="p">x</p></body></html>')
    ids = {n.get("id") for n in doc.root.walk() if n.get("id")}
    assert ids == {"h1", "p"}


def test_a_table_part_inside_a_table_or_template_is_kept():
    assert "x" in _by_id('<table><tr><td tabindex="0" id="x">y</td></tr></table>')
    assert "x" in _by_id('<template><td id="x">y</td></template>')
    assert _order('<table><tr><td tabindex="0" id="x">y</td></tr></table>') == ["x"]


def test_inside_select_and_mathml_text_it_is_dropped_but_svg_keeps_its_own():
    assert "x" not in _by_id('<select id="s"><td tabindex="0" id="x">y</td><option>o</option></select>')
    assert "x" not in _by_id('<math><mi><td tabindex="0" id="x">y</td></mi></math>')
    svg = _by_id('<svg><td id="x"></td></svg>')
    assert svg["x"].ns == "svg"


def test_a_dropped_caption_no_longer_shields_an_open_button():
    """`<caption>` stops the button-scope walk; once it is dropped, a new `<button>` closes the open one."""
    assert _parents('<button id="t1">a<caption id="w1"><button id="t2">b</button></caption></button>') == \
        {"t1": None, "t2": None}


def test_a_self_closed_stray_tag_is_dropped_too():
    assert "x" not in _by_id('<div id="w"><td id="x"/><a href="#" id="t">y</a></div>')


# ------------------------------------------------------------------ the real site

def test_the_real_site_tab_order_is_the_same_with_the_pass_on_and_off(monkeypatch):
    """The site floats and positions nothing that changes a Tab stop, and writes no stray table
    tags, so its Tab order at both widths doesn't change."""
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
    monkeypatch.setattr(ac, "out_of_flow", lambda n: False)
    monkeypatch.setattr(ac, "_dropped_in_body", lambda cur, tag, seen: False)
    assert keys() == on
