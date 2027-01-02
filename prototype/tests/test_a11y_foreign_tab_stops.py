"""Tests for `foreign-v1`: SVG and MathML in a page, read the way Chromium 159 reads them for the
Tab key (the parser's namespaces, and what SVG and MathML draw).

Until 0.5.327 `a11y_check` read every element as HTML: `hidden` and `inert` on an `<svg>` took out
what it held (the limit the 0.5.326 BUILD-LOG entry wrote down; they're HTML's attributes and do
nothing there), `<svg><button>` counted as a Tab stop (inside SVG it's an unknown SVG tag, never
drawn), `<a xlink:href>` didn't, what sat in a `<defs>` or `<clipPath>` counted, and the parser
treated `<svg><input>` as empty and `<svg><div>` as inside the `<svg>`. The record is
`tests/foreign_tab_stops_chromium.json`, written by `tests/make_foreign_tab_stops_chromium.py`: 491
pages, 2,138 elements with an id, the ids `Tab` landed on in order (371 stops), which ids
`element.focus()` took and the nearest element with an id above each. The answer key comes from
those recorded answers only, not from the checker. See the 0.5.327 BUILD-LOG entry."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar
from tests.test_a11y_check import BODY, page

TESTS = Path(__file__).parent
RECORD = TESTS / "foreign_tab_stops_chromium.json"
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
    """(elements read wrong, elements, pages with one) against the record."""
    wrong = total = pages = 0
    for c in CASES:
        root = _root(c["html"])
        stops, maps = set(c["chromium"]["tabs"]), ac.used_maps(root)
        ids = [n for n in root.walk() if n.get("id")]
        bad = [n for n in ids if ac.tab_stop(n, maps) != (n.get("id") in stops)]
        wrong, total, pages = wrong + len(bad), total + len(ids), pages + bool(bad)
    return wrong, total, pages


@pytest.fixture
def foreign_off(monkeypatch):
    """The Tab order with `foreign-v1` switched off: every element HTML, `contenteditable` read
    on SVG and MathML too (what 0.5.326 did; its parser also kept HTML's `/>` and end-tag habits,
    so the real 0.5.326 file differs by a few elements, see the log)."""
    monkeypatch.setattr(ac, "_child_ns", lambda parent, tag: "html")
    monkeypatch.setattr(ac, "_editable", ar._editable)
    monkeypatch.setattr(ac, "_editing_host", ar._editing_host)


# ---------------------------------------------------------------- the record itself

def test_the_record_is_chromiums_and_complete():
    assert DATA["chromium"].startswith("159.")
    assert DATA["generator"] == "tests/make_foreign_tab_stops_chromium.py"
    assert len(CASES) == DATA["hand"] + DATA["generated"] == 491
    assert DATA["generated"] == 300
    assert all(c["chromium"] is not None for c in CASES)
    assert sum(len(c["chromium"]["focus"]) for c in CASES) == 2138
    assert sum(len(c["chromium"]["tabs"]) for c in CASES) == 371


def test_the_recorder_makes_the_pages_the_record_holds():
    import make_foreign_tab_stops_chromium as gen   # tests/ is on sys.path under pytest
    assert gen.cases() == [c["html"] for c in CASES]
    assert gen.SEED == DATA["seed"] and len(gen.HAND) == DATA["hand"]


def test_the_record_holds_every_svg_and_mathml_tag_probed_on_its_own():
    import make_foreign_tab_stops_chromium as gen
    htmls = {c["html"] for c in HAND}
    for t in gen._SVG_TAGS:
        assert f'<svg id="w1"><{t} tabindex="0" id="t1">' in "".join(htmls), t
    for t in gen._MATH_TAGS:
        assert f'<math id="w1"><{t} tabindex="0" id="t1">' in "".join(htmls), t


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


def test_tab_stop_answers_every_element_the_way_chromium_did():
    assert _score() == (0, 2138, 0)


@pytest.mark.parametrize("case", HAND, ids=[c["id"] for c in HAND])
def test_each_hand_written_page(case):
    assert _order(case["html"]) == case["chromium"]["tabs"]
    mine = _parents(case["html"])
    assert {k: mine.get(k) for k in case["chromium"]["parents"]} == case["chromium"]["parents"]


def test_with_foreign_v1_switched_off_408_elements_on_248_pages_are_wrong(foreign_off):
    """409 on 249 pages until 0.5.328; since `display-v1` reads `hidden="until-found"` as hiding
    nothing on an inline box, `<svg hidden="until-found">` read as HTML (what the fixture does)
    keeps its link too, so p7's `t1` is right without `foreign-v1`."""
    assert _score() == (408, 2108, 248)


def test_switched_off_the_limit_0_5_326_wrote_down_comes_back(foreign_off):
    """`hidden` on an `<svg>` took out what it held."""
    assert _order('<svg hidden id="w1"><a href="#" id="t1"><text>x</text></a></svg>') == []


# ---------------------------------------------------------------- the parser's namespaces

@pytest.mark.parametrize("html, tag, ns", [
    ('<svg id="x"></svg>', "svg", "svg"),
    ('<math id="x"></math>', "math", "math"),
    ('<svg><rect id="x"/></svg>', "rect", "svg"),
    ('<svg><button id="x">b</button></svg>', "button", "svg"),
    ('<svg><foreignObject><button id="x">b</button></foreignObject></svg>', "button", "html"),
    ('<svg><title><b id="x">b</b></title></svg>', "b", "html"),
    ('<svg><desc><i id="x">b</i></desc></svg>', "i", "html"),
    ('<svg><foreignObject id="x"></foreignObject></svg>', "foreignobject", "svg"),
    ('<math><mi><button id="x">b</button></mi></math>', "button", "html"),
    ('<math><mi><mglyph id="x"></mglyph></mi></math>', "mglyph", "math"),
    ('<math><mrow><button id="x">b</button></mrow></math>', "button", "math"),
    ('<math><annotation-xml encoding="text/html"><button id="x">b</button></annotation-xml></math>', "button", "html"),
    ('<math><annotation-xml encoding="TEXT/HTML"><button id="x">b</button></annotation-xml></math>', "button", "html"),
    ('<math><annotation-xml encoding="application/xhtml+xml"><u id="x">b</u></annotation-xml></math>', "u", "html"),
    ('<math><annotation-xml encoding=" text/html"><button id="x">b</button></annotation-xml></math>', "button", "math"),
    ('<math><annotation-xml><button id="x">b</button></annotation-xml></math>', "button", "math"),
    ('<math><annotation-xml><svg id="x"></svg></annotation-xml></math>', "svg", "svg"),
    ('<math><mrow><svg id="x"></svg></mrow></math>', "svg", "math"),
    ('<svg><math id="x"></math></svg>', "math", "svg"),
    ('<math><mi><svg id="x"></svg></mi></math>', "svg", "svg"),
])
def test_each_element_gets_the_namespace_the_html_parser_gives_it(html, tag, ns):
    n = _by_id(html)["x"]
    assert (n.tag, n.ns) == (tag, ns)


def test_htmls_empty_elements_hold_what_follows_them_inside_svg():
    got = _parents('<svg id="s"><input id="i"><rect id="r"/></input></svg><b id="b">x</b>')
    assert got == {"s": None, "i": "s", "r": "i", "b": None}


def test_a_slash_closes_an_svg_element_but_not_an_html_one():
    assert _parents('<svg id="s"><rect id="r"/><g id="g"></g></svg>')["g"] == "s"
    assert _parents('<section id="a"/><b id="b">x</b>')["b"] == "a"
    assert _parents('<input id="a"/><b id="b">x</b>')["b"] is None   # empty anyway


@pytest.mark.parametrize("tag", ["div", "p", "span", "img", "br", "b", "ul", "table", "h1", "pre"])
def test_tags_html_keeps_out_of_svg_close_it(tag):
    got = _parents(f'<svg id="s"><g id="g"><{tag} id="x">')
    assert got["x"] is None
    assert _by_id(f'<svg id="s"><g id="g"><{tag} id="x">')["x"].ns == "html"


def test_a_font_tag_closes_svg_only_with_color_face_or_size():
    assert _parents('<svg id="s"><font color="red" id="x">a</font></svg>')["x"] is None
    assert _parents('<svg id="s"><font id="x">a</font></svg>')["x"] == "s"


def test_a_tag_html_keeps_out_is_fine_where_html_comes_back():
    assert _parents('<svg id="s"><foreignObject id="f"><div id="x">a</div></foreignObject></svg>')["x"] == "f"
    assert _parents('<math id="m"><mi id="i"><span id="x">a</span></mi></math>')["x"] == "i"


def test_an_end_tag_from_html_never_closes_past_an_integration_point():
    got = _parents('<svg id="s"><title id="t"><b id="b"></svg><i id="i">x</i>')
    assert got["i"] == "b"   # the </svg> was ignored, as in Chromium


def test_an_end_tag_from_html_never_closes_an_html_element_past_an_integration_point():
    """`<div><svg><title><b></div>`: Chromium ignores the `</div>` (recorded in the hand pages)."""
    got = _parents('<div id="d"><svg id="s"><title id="t"><b id="b"></div><i id="i">x</i></b></title></svg></div>')
    assert got["i"] == "b"
    got = _parents('<div id="d"><math id="m"><mi id="t"><b id="b"></div><i id="i">x</i></b></mi></math></div>')
    assert got["i"] == "b"


def test_an_end_tag_in_svg_closes_the_nearest_element_of_that_name():
    assert _parents('<svg id="s"><g id="g"><rect id="r"></g><circle id="c"/></svg><b id="b">x</b>') == \
        {"s": None, "g": "s", "r": "g", "c": "s", "b": None}


def test_title_and_textarea_inside_svg_or_mathml_hold_elements_on_every_python():
    """Python 3.13's parser reads `<title>` and `<textarea>` as plain text everywhere; inside SVG
    or MathML they hold elements, as in a browser (CI runs Python 3.11, which doesn't)."""
    assert _parents('<svg id="s"><title id="t"><rect id="r"/></title></svg>')["r"] == "t"
    assert _parents('<svg id="s"><textarea id="t"><rect id="r"/></textarea></svg>')["r"] == "t"
    assert _parents('<svg id="s"><style id="t"><rect id="r"/></style></svg>')["r"] == "t"
    root = _root('<math><mi><textarea id="t"><b>x</b></textarea></mi></math>')
    assert not any(n.tag == "b" for n in root.walk())   # an HTML textarea: its <b> is text


# ---------------------------------------------------------------- the Tab order

@pytest.mark.parametrize("html", [
    '<svg hidden><a href="#" id="t">x</a></svg>',
    '<svg inert><a href="#" id="t">x</a></svg>',
    '<svg><g hidden><rect tabindex="0" id="t"/></g></svg>',
    '<svg hidden><foreignObject><button id="t">x</button></foreignObject></svg>',
    '<math hidden><mi tabindex="0" id="t">x</mi></math>',
    '<math inert><mi tabindex="0" id="t">x</mi></math>',
    '<svg><a xlink:href="" id="t">x</a></svg>',
    '<svg><a href id="t">x</a></svg>',
    '<svg><text><tspan tabindex="0" id="t">x</tspan></text></svg>',
    '<svg><text><a id="a"><textPath><a href="#" id="t">y</a></textPath></a></text></svg>',
    '<svg><switch><rect tabindex="0" id="t"/><rect tabindex="0"/></switch></svg>',
    '<svg><foreignObject><rect tabindex="0" id="t"/></foreignObject></svg>',
    '<math><semantics><mi tabindex="0" id="t">x</mi><mi tabindex="0">y</mi></semantics></math>',
    '<math><mi><button id="t">x</button></mi></math>',
    '<math><foo tabindex="0" id="t"></foo></math>',
    '<math><details><mi tabindex="0" id="t">x</mi></details></math>',
    '<math><template><mi tabindex="0" id="t">x</mi></template></math>',
    '<math contenteditable><mi tabindex="1" id="t">x</mi></math>',
    '<a contenteditable id="t">x</a>',
])
def test_a_stop_0_5_326_missed_is_one_now(html):
    assert _order(html) == ["t"]


@pytest.mark.parametrize("html", [
    '<svg><button id="t">x</button></svg>',
    '<svg><input id="t"></svg>',
    '<svg><iframe id="t"></iframe></svg>',
    '<svg><a id="t">x</a></svg>',
    '<svg><defs><a href="#" id="t">x</a></defs></svg>',
    '<svg><symbol><rect tabindex="0" id="t"/></symbol></svg>',
    '<svg><clipPath><rect tabindex="0" id="t"/></clipPath></svg>',
    '<svg><title tabindex="0" id="t">x</title></svg>',
    '<svg><title><button id="t">x</button></title></svg>',
    '<svg><defs><foreignObject><button id="t">x</button></foreignObject></defs></svg>',
    '<svg><template><rect tabindex="0" id="t"/></template></svg>',
    '<svg><rect><rect tabindex="0" id="t"/></rect></svg>',
    '<svg><tspan tabindex="0" id="t">x</tspan></svg>',
    '<svg><text><rect tabindex="0" id="t"/></text></svg>',
    '<svg><text><text tabindex="0" id="t">x</text></text></svg>',
    '<svg><text><tspan><textPath><a href="#" id="t">y</a></textPath></tspan></text></svg>',
    '<svg><a><a href="#" id="t"><rect/></a></a></svg>',
    '<svg><switch><rect/><rect tabindex="0" id="t"/></switch></svg>',
    '<svg><animate tabindex="0" id="t"></animate></svg>',
    '<svg><text contenteditable id="t">x</text></svg>',
    '<math><a href="#" id="t">x</a></math>',
    '<math><mi href="#" id="t">x</mi></math>',
    '<math><mi contenteditable id="t">x</mi></math>',
    '<math><mphantom><mi tabindex="0" id="t">x</mi></mphantom></math>',
    '<math><mspace><mi tabindex="0" id="t">x</mi></mspace></math>',
    '<math><semantics><mi>x</mi><mi tabindex="0" id="t">y</mi></semantics></math>',
    '<math><annotation-xml encoding="text/html"><button id="t">x</button></annotation-xml></math>',
    '<svg><foreignObject><div hidden><button id="t">x</button></div></foreignObject></svg>',
    '<div hidden><svg><a href="#" id="t">x</a></svg></div>',
    '<div inert><svg><a href="#" id="t">x</a></svg></div>',
    '<details><summary>s</summary><svg><a href="#" id="t">x</a></svg></details>',
    '<div contenteditable><svg><a href="#" id="t"><text>x</text></a></svg></div>',
])
def test_what_chromium_never_stops_on_isnt_a_stop_here(html):
    assert "t" not in _order(html)


def test_a_disabled_fieldset_in_mathml_disables_nothing_but_an_html_one_does():
    assert _order('<math><fieldset disabled><mi><button id="t">x</button></mi></fieldset></math>') == ["t"]
    assert _order('<fieldset disabled><math><mi><button id="t">x</button></mi></math></fieldset>') == []


def test_a_radio_inside_svg_is_no_radio():
    root = _root('<svg><input type="radio" name="a" id="r"></svg>')
    assert not ac._is_radio(next(n for n in root.walk() if n.get("id") == "r"))


def test_foreign_not_drawn_answers_for_each_kind():
    ids = _by_id('<svg id="s"><defs id="d"><rect id="r"/></defs><g id="g"><circle id="c"/></g>'
                 '<text id="x"><tspan id="ts">a</tspan></text></svg>'
                 '<math id="m"><mphantom id="p"><mi id="i">x</mi></mphantom><mn id="n">1</mn></math>')
    assert {k: ac.foreign_not_drawn(v) for k, v in ids.items()} == {
        "s": False, "d": True, "r": True, "g": False, "c": False, "x": False, "ts": False,
        "m": False, "p": True, "i": True, "n": False}


# ---------------------------------------------------------------- what the checks now say

def _named(body: str, name: str) -> list[ac.Finding]:
    return [f for f in ac.check_html(ac.parse_html(page(body))) if f.name == name and f.status == "fail"]


def test_aria_hidden_around_an_svg_link_that_hidden_doesnt_hide_now_fails():
    body = BODY.replace("<h1>Title</h1>", '<h1>Title</h1><div aria-hidden="true"><svg hidden>'
                        '<a href="/x"><text>x</text></a></svg></div>')
    found = _named(body, "aria-hidden")
    assert len(found) == 1 and "keyboard users can still reach" in found[0].detail


@pytest.mark.parametrize("inside", [
    '<svg><button>x</button></svg>',
    '<svg><defs><a href="/x"><text>x</text></a></defs></svg>',
    '<svg><a><text>x</text></a></svg>',
    '<math><a href="/x">x</a></math>',
])
def test_aria_hidden_around_what_chromium_never_stops_on_no_longer_fails(inside):
    body = BODY.replace("<h1>Title</h1>", f'<h1>Title</h1><div aria-hidden="true">{inside}</div>')
    assert _named(body, "aria-hidden") == []


def test_an_svg_link_before_the_skip_link_is_the_first_stop_even_with_hidden():
    found = _named('<svg hidden role="img" aria-label="x"><a href="/x"><text>x</text></a></svg>' + BODY, "skip-link")
    assert len(found) == 1


def test_the_real_site_still_passes():
    report = ac.check_site()
    assert report["ok"], [c for c in report["checks"] if c["status"] == "fail"]
