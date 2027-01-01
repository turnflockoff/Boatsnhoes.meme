"""Tests for `display-v2`: the second, wider `display` record, read the way Chromium 159 reads it
for the Tab key.

`display-v1` (0.5.328) read `display: none`, the browser's own sheet, `display: contents`,
`hidden="until-found"` and flex and grid items. A session that ran at the same time recorded a
wider set of pages for the same limit (columns, boxes that always keep their inside, `<col>`, a
`<dialog>`, HTML in maths, what a `<details>` holds, SVG's `display` attribute read as CSS, and the
parser's `<button>` in `<button>` and `<li>` in `<li>`), and `display-v2` (0.5.330) reads those
too. The record is `tests/display_more_tab_stops_chromium.json`, written by
`tests/make_display_more_tab_stops_chromium.py`: 589 pages, 2,085 elements with an id, the ids `Tab`
landed on in order (659 stops), which ids `element.focus()` took and the nearest element with an id
above each. The answer key comes from those recorded answers only, not from the checker. See the
0.5.330 BUILD-LOG entry."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import a11y_check as ac

TESTS = Path(__file__).parent
RECORD = TESTS / "display_more_tab_stops_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
CASES = DATA["cases"]
HAND = CASES[:DATA["hand"]]


def _root(html: str) -> ac.Node:
    return ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root


def _by_id(html: str) -> dict[str, ac.Node]:
    return {n.get("id"): n for n in _root(html).walk() if n.get("id")}


def _order(html: str) -> list[str]:
    return [n.get("id") or f"<{n.tag}>" for n in ac.tab_order(_root(html))]


def _parents(html: str) -> dict[str, str | None]:
    return {i: next((a.get("id") for a in n.ancestors() if a.get("id")), None)
            for i, n in _by_id(html).items()}


def _score() -> tuple[int, int, int]:
    """(elements whose Tab answer is wrong, elements, pages with one), over the elements Chromium
    has; an element is right when it is in this checker's Tab order exactly when it was in
    Chromium's (radios included: only one of a group is a stop)."""
    wrong = total = pages = 0
    for c in CASES:
        mine = set(_order(c["html"]))
        stops = set(c["chromium"]["tabs"])
        bad = [k for k in c["chromium"]["focus"] if (k in mine) != (k in stops)]
        wrong, total, pages = wrong + len(bad), total + len(c["chromium"]["focus"]), pages + bool(bad)
    return wrong, total, pages


def _v1_blockified(n: ac.Node) -> bool:
    """0.5.328's `_blockified`: only a flex or grid parent box (through `display: contents`)."""
    p = n.parent
    while p is not None and p.tag != "#document" and ac.computed_display(p) == "contents":
        p = p.parent
    return p is not None and p.tag != "#document" and ac._flex_or_grid(ac.computed_display(p))


@pytest.fixture
def v2_off(monkeypatch):
    """The Tab order with `display-v2` switched off: no columns, no `<dialog>`, maths or
    `<details>`-slot rules, `display: inherit` and `<col>` read the 0.5.329 way, and the parser
    nesting a `<button>` in a `<button>` and an `<li>` in an `<li>` (close to 0.5.329; the real
    0.5.328 and 0.5.329 files, which also read SVG's attribute without comments or escapes and
    took no notice of `revert-layer` there, differ by a few elements, see the log)."""
    monkeypatch.setattr(ac, "_open_in_scope", lambda cur, tag: None)
    monkeypatch.setattr(ac, "_open_li", lambda cur: None)
    monkeypatch.setattr(ac, "_columns_hide", lambda a, below: False)
    monkeypatch.setattr(ac, "_COLUMNS", frozenset())
    monkeypatch.setattr(ac, "_blockified", _v1_blockified)
    monkeypatch.setattr(ac, "_html_display", ac._box_display)


# ---------------------------------------------------------------- the record itself

def test_the_record_is_chromiums_and_complete():
    assert DATA["chromium"].startswith("159.")
    assert DATA["generator"] == "tests/make_display_more_tab_stops_chromium.py"
    assert len(CASES) == DATA["hand"] + DATA["generated"] == 589
    assert DATA["generated"] == 300
    assert all(c["chromium"] is not None for c in CASES)
    assert sum(len(c["chromium"]["focus"]) for c in CASES) == 2085
    assert sum(len(c["chromium"]["tabs"]) for c in CASES) == 659


def test_the_recorder_makes_the_pages_the_record_holds():
    import make_display_more_tab_stops_chromium as gen   # tests/ is on sys.path under pytest
    assert gen.cases() == [c["html"] for c in CASES]
    assert gen.SEED == DATA["seed"] and len(gen.HAND) == DATA["hand"]


def test_the_recorder_reuses_the_tab_stop_recorder():
    import make_display_more_tab_stops_chromium as gen
    import make_tab_stops_chromium as base
    assert gen.base is base and gen.OUT.name == RECORD.name


# ---------------------------------------------------------------- matching Chromium

def test_this_parser_builds_the_pages_chromium_built():
    wrong = []
    for c in CASES:
        mine = _parents(c["html"])
        wrong += [(c["id"], k, mine.get(k), v) for k, v in c["chromium"]["parents"].items()
                  if k in mine and mine[k] != v]
    assert not wrong, wrong[:5]


def test_every_element_chromium_has_is_found_here():
    missing = [(c["id"], k) for c in CASES for k in c["chromium"]["parents"] if k not in _by_id(c["html"])]
    assert not missing, missing[:5]


def test_every_tab_stop_chromium_recorded_is_one_here_in_the_same_order():
    wrong = [(c["id"], _order(c["html"]), c["chromium"]["tabs"]) for c in CASES
             if _order(c["html"]) != c["chromium"]["tabs"]]
    assert not wrong, wrong[:5]


def test_every_element_gets_chromiums_answer():
    assert _score() == (0, 2085, 0)


@pytest.mark.parametrize("case", HAND, ids=[c["id"] for c in HAND])
def test_each_hand_written_page(case):
    assert _order(case["html"]) == case["chromium"]["tabs"]
    mine = _parents(case["html"])
    assert {k: mine.get(k) for k in case["chromium"]["parents"]} == case["chromium"]["parents"]


def test_with_display_v2_switched_off_many_elements_are_wrong(v2_off):
    assert _score() == V2_OFF


V2_OFF = (55, 2085, 50)   # the real 0.5.328 and 0.5.329 files: 58 on 52 pages (and 10 parents)


def test_switched_off_a_column_shows_what_it_holds_again(v2_off):
    """`display: table-column` hid nothing until 0.5.330."""
    assert _order('<span style="display:table-column" id="w1"><a href="#" id="t1">x</a></span>') == ["t1"]


def test_the_first_display_record_still_matches():
    import test_a11y_display_tab_stops as first   # tests/ is on sys.path under pytest
    assert first._score()[0] == 0


# ---------------------------------------------------------------- the rules, one at a time
# Each page below is one of the record's hand pages; the answer is Chromium's, from the record.

def _recorded(html: str) -> list[str]:
    hit = [c for c in HAND if c["html"] == html]
    assert hit, f"not a recorded hand page: {html}"
    return hit[0]["chromium"]["tabs"]


@pytest.mark.parametrize("html", [
    # display:none, the last valid one winning, !important, comments and escapes
    '<div style="display:none" id="w1"><button id="t1">x</button></div>',
    '<div style="display:none;display:block" id="w1"><button id="t1">x</button></div>',
    '<div style="display:none!important;display:block" id="w1"><button id="t1">x</button></div>',
    '<button id="t1" style="DISPLAY: NONE">x</button>',
    '<button id="t1" style="display:/**/none">x</button>',
    '<button id="t1" style="display:no\\ne">x</button>',
    "<button id=\"t1\" style=\"display:'none'\">x</button>",
    # the browser's own sheet, and a style that shows it again
    '<div hidden style="display:block" id="w1"><button id="t1">x</button></div>',
    '<div hidden style="display:revert" id="w1"><button id="t1">x</button></div>',
    '<div hidden style="display:revert-layer" id="w1"><button id="t1">x</button></div>',
    '<dialog id="w1"><button id="t1">x</button></dialog>',
    '<dialog style="display:block" id="w1"><button id="t1">x</button></dialog>',
    '<dialog style="display:revert" id="w1"><button id="t1">x</button></dialog>',
    '<dialog open style="display:none" id="w1"><button id="t1">x</button></dialog>',
    '<datalist style="display:block" id="w1"><button id="t1">x</button></datalist>',
    # display: contents
    '<a href="#" style="display:contents" id="t1">x</a>',
    '<div style="display:contents" id="w1"><button id="t1">x</button></div>',
    '<div contenteditable style="display:contents" id="t1">x</div>',
    '<input style="display:contents" id="t1">',
    '<button style="display:contents" id="w1"><span tabindex="0" id="t1">x</span></button>',
    '<canvas style="display:contents" id="w1"><button id="t1">x</button></canvas>',
    '<details style="display:contents" id="t1"><span id="t2">y</span></details>',
    # hidden="until-found"
    '<div hidden="until-found" id="w1"><button id="t1">x</button></div>',
    '<div hidden="until-found" tabindex="0" id="t1">x</div>',
    '<span hidden="until-found" id="w1"><button id="t1">x</button></span>',
    '<button hidden="until-found" id="w1"><span tabindex="0" id="t1">x</span></button>',
    # columns
    '<div style="display:table-column" tabindex="0" id="t1">x</div>',
    '<span style="display:table-column" id="w1"><a href="#" id="t1">x</a></span>',
    '<div style="display:table-column-group" id="w1"><span style="display:table-column" tabindex="0" id="t1">x</span><span tabindex="0" id="t2">y</span></div>',
    '<div style="display:table-column-group" id="w1"><div style="display:contents" id="w2"><div style="display:table-column" tabindex="0" id="t1">x</div></div></div>',
    '<button style="display:table-column" id="w1"><span tabindex="0" id="t1">x</span></button>',
    '<div style="display:table-column-group" id="w1"><button style="display:table-column" id="t1">x</button></div>',
    '<div style="display:table-column-group" id="w1"><input style="display:table-column" id="t1"></div>',
    '<fieldset style="display:table-column" id="w1"><span tabindex="0" id="t1">x</span></fieldset>',
    '<table><col style="display:block" tabindex="0" id="t1"></table>',
    '<table><colgroup style="display:table-column" id="w1"><col tabindex="0" id="t1"></colgroup></table>',
    # flex and grid items are blocks
    '<div style="display:flex" id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<div style="display:-webkit-box" id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></div>',
    '<div style="display:flex" id="w1"><span hidden="until-found" id="w2"><a href="#" id="t1">x</a></span></div>',
    '<div style="display:flex" id="w1"><details id="t1" style="display:table-column"><span>y</span></details></div>',
    # a <dialog> is always a block; so is HTML right inside maths; a <details>' inside sits in a block
    '<dialog open style="display:table-column" id="w1"><button id="t1">x</button></dialog>',
    '<dialog open style="display:inline" hidden="until-found" id="w1"><button id="t1">x</button></dialog>',
    '<math id="w0"><mtext id="w1"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></mtext></math>',
    '<math id="w0"><mtext id="w1" style="display:block"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></mtext></math>',
    '<math id="w0"><mtext id="w1" style="display:flex"><div style="display:table-column" id="w2"><a href="#" id="t1">x</a></div></mtext></math>',
    '<details open style="display:flex" id="w1"><summary id="w2">s</summary><div style="display:table-column" id="w3"><a href="#" id="t1">x</a></div></details>',
    '<details open style="display:flex" id="w1"><summary id="w2" style="display:inline" hidden="until-found"><span tabindex="0" id="t1">x</span></summary></details>',
    '<details open style="display:contents" id="w1"><summary id="w2">s</summary><span tabindex="0" id="t1" style="display:inherit">x</span></details>',
    '<details open id="w1"><summary id="w2">s</summary><div style="display:table-column-group" id="w3"><div style="display:inherit" tabindex="0" id="t1">x</div></div></details>',
    '<details open style="display:table-column-group" id="w1"><summary id="w2">s</summary><div style="display:table-column" tabindex="0" id="t1">x</div></details>',
    '<details open style="display:table-column-group" id="w1"><summary id="w2" style="display:table-column">s</summary><div style="display:table-column" tabindex="0" id="t1">x</div></details>',
    # SVG and MathML
    '<svg id="w1"><g display="none" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg id="w1"><g display="none" style="display:inline" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg id="w1"><rect display="none !important" tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg id="w1"><rect display="none;" tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg id="w1"><g style="display:contents" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<svg id="w1"><a href="#" style="display:contents" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></a></svg>',
    '<svg id="w1"><text id="w2"><tspan style="display:contents" id="w3"><a href="#" id="t1">x</a></tspan></text></svg>',
    '<svg style="display:contents" id="w1"><rect tabindex="0" id="t1" width="5" height="5"/></svg>',
    '<svg id="w1"><g style="display:table-column" id="w2"><rect tabindex="0" id="t1" width="5" height="5"/></g></svg>',
    '<div display="none" id="w1"><button id="t1">x</button></div>',
    '<math id="w1"><mi display="none" tabindex="0" id="t1">x</mi></math>',
    '<math id="w1"><mrow style="display:contents" id="w2"><mi tabindex="0" id="t1">x</mi></mrow></math>',
    '<math id="w1"><mrow style="display:table-column" id="w2"><mi tabindex="0" id="t1">x</mi></mrow></math>',
    '<math style="display:table-column" id="w1"><mi tabindex="0" id="t1">x</mi></math>',
    '<math id="w0"><mtext id="w1"><math id="w2" style="display:table-column-group"><mi tabindex="0" id="t1">x</mi></math></mtext></math>',
    '<math id="w1"><g style="display:contents" id="w2"><mi tabindex="0" id="t1">x</mi></g></math>',
    # image maps: only the image counts
    '<img src="data:," alt="" usemap="#m" id="t1" style="display:none"><map name="m"><area href="#" alt="a" shape="rect" coords="0,0,5,5" id="t2"></map>',
    '<img src="data:," alt="" usemap="#m" id="t1"><map name="m"><area href="#" alt="a" shape="rect" coords="0,0,5,5" id="t2" style="display:none"></map>',
    # a radio group whose checked radio isn't drawn
    '<input type="radio" name="g" id="t1" checked style="display:none"><input type="radio" name="g" id="t2"><input type="radio" name="g" id="t3">',
])
def test_one_rule(html):
    assert _order(html) == _recorded(html)


# ---------------------------------------------------------------- the helpers

@pytest.mark.parametrize("attr, want", [
    ("none", "none"), ("NONE", "none"), (" none ", "none"), ("/**/none", "none"), ("no\\ne", "none"),
    ("none;", "inline"), ("none !important", "inline"), ("", "inline"), ("bogus", "inline"),
    ("contents", "none"), ("block", "block"),
])
def test_svg_display_attribute_is_read_as_css(attr, want):
    """(`contents` on a `<rect>` works like `none`.)"""
    n = _by_id(f'<svg><rect id="r" display="{attr}"/></svg>')["r"]
    assert ac.computed_display(n) == want


@pytest.mark.parametrize("attr, want", [("contents", "contents"), ("/**/contents", "contents"), ("co\\ntents", "contents")])
def test_svg_display_attribute_contents_on_a_group(attr, want):
    assert ac.computed_display(_by_id(f'<svg><g id="g" display="{attr}"></g></svg>')["g"]) == want


@pytest.mark.parametrize("style, want", [
    ("", "none"), ("display:inline", "inline"), ("display:revert-layer", "none"),
    ("display:revert", "inline"), ("display:bogus", "none"),
])
def test_style_beats_the_svg_attribute_but_revert_layer_goes_back_to_it(style, want):
    n = _by_id(f'<svg><rect id="r" display="none" style="{style}"/></svg>')["r"]
    assert ac.computed_display(n) == want


def test_mathml_reads_no_display_attribute():
    assert ac.computed_display(_by_id('<math><mi id="m" display="none">x</mi></math>')["m"]) == "inline"


def test_inherit_in_svg_is_the_parents():
    n = _by_id('<svg><g style="display:contents"><g id="r" style="display:inherit"/></g></svg>')["r"]
    assert ac.computed_display(n) == "contents"


@pytest.mark.parametrize("parent, child, want", [
    ("display:flex", "display:table-column", "block"),
    ("display:grid", "display:inline", "block"),
    ("display:inline-flex", "display:inline-table", "table"),
    ("display:flex", "display:inline flow-root", "block flow-root"),
    ("display:flex", "display:contents", "contents"),
    ("display:-webkit-box", "display:table-column", "table-column"),
    ("display:block", "display:table-column", "table-column"),
])
def test_flex_and_grid_items_are_made_block_level(parent, child, want):
    n = _by_id(f'<div style="{parent}"><div id="c" style="{child}"></div></div>')["c"]
    assert ac.drawn_box(n) == want


def test_a_flex_item_is_found_through_display_contents():
    n = _by_id('<div style="display:flex"><div style="display:contents"><div id="c" '
               'style="display:table-column"></div></div></div>')["c"]
    assert ac.drawn_box(n) == "block"


def test_inherit_inside_a_details_is_its_content_slots_block():
    ids = _by_id('<details open style="display:flex"><summary id="s" style="display:inherit">s</summary>'
                 '<div id="c" style="display:inherit"></div></details>')
    assert ac.drawn_box(ids["c"]) == "block" and ac.drawn_box(ids["s"]) == "flex"


def test_col_and_colgroup_are_columns_by_default():
    ids = _by_id('<table><colgroup id="g"><col id="c"></colgroup></table>')
    assert ac.drawn_box(ids["g"]) == "table-column-group" and ac.drawn_box(ids["c"]) == "table-column"


@pytest.mark.parametrize("html, outer", [
    ('<svg id="s"></svg>', True),
    ('<svg><svg id="s"></svg></svg>', False),
    ('<svg><foreignObject><svg id="s"></svg></foreignObject></svg>', True),
    ('<svg><g><svg id="s"></svg></g></svg>', False),
])
def test_an_svg_right_inside_foreign_object_is_an_outer_one(html, outer):
    assert ac._outer_svg(_by_id(html)["s"]) is outer


# ---------------------------------------------------------------- the parser: <button> in <button>

@pytest.mark.parametrize("html, parent", [
    ('<button id="a"><button id="b">x</button></button>', None),
    ('<button id="a"><span id="s"><button id="b">x</button></span></button>', None),
    ('<button id="a"><table><tr><td id="c"><button id="b">x</button></td></tr></table></button>', "c"),
    ('<button id="a"><svg><foreignObject id="f"><button id="b">x</button></foreignObject></svg></button>', "f"),
    ('<button id="a"><math><mtext id="m"><button id="b">x</button></mtext></math></button>', "m"),
    ('<button id="a"><object id="o"><button id="b">x</button></object></button>', "o"),
    ('<button id="a"><marquee id="q"><button id="b">x</button></marquee></button>', "q"),
])
def test_a_button_closes_an_open_button_in_scope(html, parent):
    assert _parents(html)["b"] == parent == _recorded_parents(html)["b"]


def test_aria_checks_until_found_reading_is_unchanged_without_a_box():
    from app import aria_check as ar
    n = _by_id('<span hidden="until-found" id="s">x</span>')["s"]
    assert ar._hides_contents(n) is False and ar.display_hides_contents(n, "block") is True


# ---------------------------------------------------------------- the parser: <li> in <li>
# Chromium's answers: the record's hand pages for this rule.

@pytest.mark.parametrize("html, parent", [
    ('<li id="a"><li id="b"><a href="#" id="t1">x</a></li></li>', None),
    ('<li id="a"><div id="d"><li id="b"><a href="#" id="t1">x</a></li></div></li>', None),
    ('<li id="a"><span id="s"><li id="b"><a href="#" id="t1">x</a></li></span></li>', None),
    ('<li id="a"><p id="p"><li id="b"><a href="#" id="t1">x</a></li></p></li>', None),
    ('<li id="a"><address id="d"><li id="b"><a href="#" id="t1">x</a></li></address></li>', None),
    ('<li id="a"><ul id="u"><li id="b"><a href="#" id="t1">x</a></li></ul></li>', "u"),
    ('<li id="a"><button id="c"><li id="b">x</li></button></li>', "c"),
    ('<li id="a"><section id="d"><li id="b"><a href="#" id="t1">x</a></li></section></li>', "d"),
    ('<li id="a"><svg id="v"><foreignObject id="f"><li id="b"><a href="#" id="t1">x</a></li></foreignObject></svg></li>', "f"),
    ('<li id="a"><table><tr><td id="c"><li id="b"><a href="#" id="t1">x</a></li></td></tr></table></li>', "c"),
])
def test_an_li_closes_an_open_li_unless_a_special_element_is_between(html, parent):
    assert _parents(html)["b"] == parent == _recorded_parents(html)["b"]


def _recorded_parents(html: str) -> dict:
    hit = [c for c in HAND if c["html"] == html]
    assert hit, f"not a recorded hand page: {html}"
    return hit[0]["chromium"]["parents"]
