"""Tests for `display-v1`: what `display` takes out of the Tab order, read the way Chromium 159
reads it.

Until 0.5.328 `a11y_check`'s Tab order read no `display` at all (the limit the 0.5.327 BUILD-LOG
entry wrote down): `style="display:none"` took nothing out, in HTML, SVG or MathML; a closed
`<dialog>` and a `<datalist>` held Tab stops; any `hidden` took everything out, even
`hidden style="display:block"` and `hidden="until-found"` on an inline box, which Chromium shows;
and `display: contents` left the element itself a stop. The record is
`tests/display_tab_stops_chromium.json`, written by `tests/make_display_tab_stops_chromium.py`: 384
pages, 1,635 elements with an id, the ids `Tab` landed on in order (395 stops), which ids
`element.focus()` took and the nearest element with an id above each. The answer key comes from
those recorded answers only, not from the checker. See the 0.5.328 BUILD-LOG entry."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
RECORD = TESTS / "display_tab_stops_chromium.json"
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
    """(elements read wrong, elements, pages with one) against the record. An element is read
    right when it is in `tab_order` exactly when Chromium's Tab landed on it (`tab_stop` alone
    says "may be the stop" for every radio of a group; `tab_order` picks the one)."""
    wrong = total = pages = 0
    for c in CASES:
        order = set(_order(c["html"]))
        stops, ids = set(c["chromium"]["tabs"]), list(c["chromium"]["focus"])
        bad = [i for i in ids if (i in order) != (i in stops)]
        wrong, total, pages = wrong + len(bad), total + len(ids), pages + bool(bad)
    return wrong, total, pages


def _switch_off(monkeypatch) -> None:
    monkeypatch.setattr(ac, "display_none", lambda n: any(
        ac._html(a) and a.get("hidden") is not None for a in (n, *n.ancestors())))
    monkeypatch.setattr(ac, "_no_box", lambda n: False)
    monkeypatch.setattr(ac, "hides_contents", lambda n: False)
    monkeypatch.setattr(ac, "_tabindex", lambda n: ac.html_int(n.get("tabindex")))


@pytest.fixture
def display_off(monkeypatch):
    """The Tab order with `display-v1` switched off: only the `hidden` attribute (any value, HTML
    elements only) takes anything out, `display: contents` changes nothing and every `tabindex`
    counts (what 0.5.327 did; the real 0.5.327 file gives the same count, see the log)."""
    _switch_off(monkeypatch)


def _stops(html: str) -> list[str]:
    return [n.get("id") for n in ac.tab_order(_root(html))]


# ---------------------------------------------------------------- the record itself

def test_the_record_is_chromiums_and_complete():
    assert DATA["chromium"].startswith("159.")
    assert DATA["generator"] == "tests/make_display_tab_stops_chromium.py"
    assert len(CASES) == DATA["hand"] + DATA["generated"] == 384
    assert DATA["generated"] == 300
    assert all(c["chromium"] is not None for c in CASES)
    assert sum(len(c["chromium"]["focus"]) for c in CASES) == 1635
    assert sum(len(c["chromium"]["tabs"]) for c in CASES) == 395


def test_the_recorder_makes_the_pages_the_record_holds():
    import make_display_tab_stops_chromium as gen   # tests/ is on sys.path under pytest
    assert gen.cases() == [c["html"] for c in CASES]
    assert gen.SEED == DATA["seed"] and len(gen.HAND) == DATA["hand"]


def test_no_recorded_page_uses_what_is_written_down_as_not_modelled():
    """`visibility` and a `<use>` pointing at something weren't modelled when this was recorded
    (see the recorder's docstring; `visibility` is since 0.5.331, with a record of its own in
    `tests/visibility_chromium.json`), so no page here may depend on them."""
    for c in CASES:
        assert "visibility" not in c["html"]
        assert set(re.findall(r'<use[^>]*href="([^"]*)"', c["html"])) <= {"#x", "#none"}, c["id"]


def test_no_two_id_less_stops_can_be_counted_as_one():
    """The shared recorder writes a stop with no id as its tag and folds two such in a row into
    one; every Chromium Tab answer here names an id."""
    assert all(not t.startswith("<") for c in CASES for t in c["chromium"]["tabs"])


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


def test_every_element_is_answered_the_way_chromium_did():
    assert _score() == (0, 1635, 0)


def test_shift_tab_visits_the_same_stops_backwards():
    for c in CASES:
        back = [n.get("id") for n in ac.tab_order(_root(c["html"]), back=True)]
        if not any(ac._is_radio(n) for n in _root(c["html"]).walk()):
            assert back == c["chromium"]["tabs"][::-1], c["id"]


@pytest.mark.parametrize("case", HAND, ids=[c["id"] for c in HAND])
def test_each_hand_page_in_chromiums_order(case):
    assert _order(case["html"]) == case["chromium"]["tabs"]


def test_without_display_v1_the_checker_reads_510_elements_wrong(display_off):
    """0.5.327's reading, against the same record: 510 of 1,635 elements on 261 pages."""
    assert _score() == (510, 1635, 261)


# ---------------------------------------------------------------- the rules, one by one

def test_display_none_in_style_takes_an_element_and_its_inside_out():
    assert _stops('<div style="display:none"><a href="#" id="a">x</a></div><a href="#" id="b">x</a>') == ["b"]
    assert _stops('<div style="display:none"><div style="display:block"><a href="#" id="a">x</a></div></div>') == []
    assert _stops('<button style="DISPLAY : NONE" id="a">x</button><button style="display:bogus" id="b">x</button>') == ["b"]


def test_the_last_display_wins_and_important_beats_the_rest():
    assert _stops('<a href="#" style="display:none;display:block" id="a">x</a>') == ["a"]
    assert _stops('<a href="#" style="display:none !important;display:block" id="a">x</a>') == []


def test_hidden_is_a_display_that_style_can_undo():
    assert _stops('<div hidden><a href="#" id="a">x</a></div>') == []
    assert _stops('<div hidden style="display:block"><a href="#" id="a">x</a></div>') == ["a"]
    assert _stops('<div hidden style="display:revert"><a href="#" id="a">x</a></div>') == ["a"]
    assert _stops('<div hidden style="display:revert-layer"><a href="#" id="a">x</a></div>') == []


def test_a_closed_dialog_and_a_datalist_hold_no_stops():
    assert _stops('<dialog tabindex="0" id="d"><button id="a">x</button></dialog>') == []
    assert _stops('<dialog open id="d"><button id="a">x</button></dialog>') == ["a"]
    assert _stops('<dialog style="display:block"><button id="a">x</button></dialog>') == ["a"]
    assert _stops('<datalist><a href="#" id="a">x</a></datalist>') == []
    assert _stops('<datalist style="display:block"><a href="#" id="a">x</a></datalist>') == ["a"]


def test_until_found_keeps_the_element_and_hides_its_inside_only_on_a_box_that_can():
    assert _stops('<div hidden="until-found" tabindex="0" id="d"><a href="#" id="a">x</a></div>') == ["d"]
    assert _stops('<span hidden="until-found"><a href="#" id="a">x</a></span>') == ["a"]
    assert _stops('<div hidden="until-found" style="display:inline"><a href="#" id="a">x</a></div>') == ["a"]
    assert _stops('<button hidden="until-found" id="b">x<a href="#" id="a">y</a></button>') == ["b"]


def test_a_flex_or_grid_parent_makes_an_inline_until_found_box_hide_its_inside():
    for parent in ("display:flex", "display:grid", "display:inline-flex", "display:inline grid",
                   "display:-webkit-inline-flex"):
        assert _stops(f'<div style="{parent}"><span hidden="until-found"><a href="#" id="a">x</a></span></div>') == [], parent
    assert _stops('<div style="display:flex"><div style="display:contents"><span hidden="until-found">'
                  '<a href="#" id="a">x</a></span></div></div>') == []
    assert _stops('<div style="display:-webkit-box"><span hidden="until-found"><a href="#" id="a">x</a></span></div>') == ["a"]
    assert _stops('<div style="display:flex"><span hidden="until-found" style="display:inline-table">'
                  '<a href="#" id="a">x</a></span></div>') == ["a"]


def test_a_details_with_no_summary_keeps_its_stop_unless_until_found_hides_it():
    assert _stops('<details id="d">y</details>') == ["d"]
    assert _stops('<details hidden="until-found" id="d">y</details>') == []
    assert _stops('<details hidden="until-found" style="display:inline" id="d">y</details>') == ["d"]
    assert _stops('<details hidden="until-found" tabindex="0" id="d">y</details>') == ["d"]


def test_display_contents_takes_the_element_out_but_not_its_inside():
    assert _stops('<div style="display:contents"><a href="#" id="a">x</a></div>') == ["a"]
    assert _stops('<button style="display:contents" id="b">x</button><div tabindex="0" style="display:contents">x</div>') == []
    assert _stops('<div hidden style="display:contents" tabindex="0" id="d"><a href="#" id="a">x</a></div>') == ["a"]


def test_display_contents_is_none_on_replaced_elements():
    for tag in ("select", "input", "textarea", "iframe"):
        html = f'<{tag} style="display:contents" id="a"></{tag}>' if tag != "input" else '<input style="display:contents" id="a">'
        assert _stops(html) == [], tag
    assert ac.computed_display(_by_id('<video controls style="display:contents" id="a"></video>')["a"]) == "none"


def test_a_details_with_display_contents_has_no_tabindex():
    assert _stops('<a href="#" id="a">x</a><details style="display:contents" tabindex="1" id="d">y</details>'
                  '<a href="#" tabindex="2" id="b">x</a>') == ["b", "a", "d"]
    assert _stops('<details open style="display:contents" tabindex="-1"><summary id="s">s</summary>'
                  '<a href="#" id="a">x</a></details>') == ["s", "a"]
    assert _stops('<a href="#" id="a">x</a><details open tabindex="1" id="d"><summary id="s">s</summary></details>') == ["d", "s", "a"]


def test_svg_reads_style_and_its_own_display_attribute():
    assert _stops('<svg><rect tabindex="0" display="none" id="a"/><rect tabindex="0" display=" NONE " id="b"/>'
                  '<rect tabindex="0" display="bogus" id="c"/></svg>') == ["c"]
    assert _stops('<svg><rect tabindex="0" display="none" style="display:inline" id="a"/>'
                  '<rect tabindex="0" display="inline" style="display:none" id="b"/></svg>') == ["a"]
    assert _stops('<svg display="none"><rect tabindex="0" id="a"/></svg>') == []
    assert _stops('<svg><foreignObject width="9" height="9" display="none"><button id="a">x</button></foreignObject></svg>') == []


def test_html_and_mathml_ignore_a_display_attribute():
    assert _stops('<div display="none"><a href="#" id="a">x</a></div>') == ["a"]
    assert _stops('<math display="none"><mi tabindex="0" id="a">x</mi></math>') == ["a"]
    assert _stops('<math><mi style="display:none" tabindex="0" id="a">x</mi></math>') == []


def test_display_contents_in_svg_and_mathml():
    assert _stops('<svg><g tabindex="0" style="display:contents" id="g"><rect tabindex="0" id="a"/></g></svg>') == ["a"]
    assert _stops('<svg><rect tabindex="0" style="display:contents" id="a"/></svg>') == []
    assert _stops('<svg style="display:contents" tabindex="0" id="s"><rect tabindex="0" id="a"/></svg>') == []
    assert _stops('<svg><svg style="display:contents" tabindex="0" id="s"><rect tabindex="0" id="a"/></svg></svg>') == ["a"]
    assert _stops('<math><mrow style="display:contents"><mi tabindex="0" id="a">x</mi></mrow></math>') == []


def test_an_area_follows_its_image_not_its_own_display():
    img = 'src="data:," width="9" height="9"'
    assert _stops(f'<map name="m"><area href="#" id="a" style="display:none"></map><img usemap="#m" {img}>') == ["a"]
    assert _stops(f'<div style="display:none"><map name="m"><area href="#" id="a"></map></div><img usemap="#m" {img}>') == ["a"]
    assert _stops(f'<map name="m"><area href="#" id="a"></map><img usemap="#m" {img} style="display:none">') == []
    assert _stops(f'<map name="m"><area href="#" id="a"></map><img usemap="#m" {img} style="display:contents">') == []


def test_a_checked_radio_that_is_not_drawn_leaves_its_group_unchecked():
    html = ('<input type="radio" name="r" id="a"><input type="radio" name="r" style="display:none" id="b" checked>'
            '<input type="radio" name="r" id="c">')
    assert _stops(html) == ["a"]
    assert not ac.keyboard_stop(_by_id(html)["b"])


def test_computed_display_reads_inherit_and_initial():
    ids = _by_id('<div style="display:contents" id="w"><a href="#" style="display:inherit" id="a">x</a>'
                 '<span style="display:initial" id="s">x</span></div><a href="#" style="display:inherit" id="b">x</a>')
    assert ac.computed_display(ids["a"]) == "contents"
    assert ac.computed_display(ids["s"]) == "inline"
    assert ac.computed_display(ids["b"]) == "block"


def test_svg_inherit_takes_the_parents_display():
    """`display: inherit` on an SVG element takes its parent's `display`; inherited `contents`
    is `none` on a `<rect>` or an outermost `<svg>` (recorded: p78, p79)."""
    assert _stops('<svg><g style="display:contents"><rect tabindex="0" style="display:inherit" id="a"/>'
                  '<rect tabindex="0" id="b"/></g></svg>') == ["b"]
    assert _stops('<div style="display:contents"><svg style="display:inherit" tabindex="0" id="s">'
                  '<rect tabindex="0" id="a"/></svg></div><a href="#" id="b">x</a>') == ["b"]


def test_aria_checks_split_out_box_rule_is_the_one_it_used():
    """`aria_check.display_hides_contents` is the body `_hides_contents` had: same answer for every
    element of the record, so `aria-v24` is unchanged."""
    for c in CASES:
        for n in _root(c["html"]).walk():
            if n.tag != "#document" and n.get("hidden") is not None:
                want = (not ar.in_svg(n) and (n.get("hidden") or "").lower() == "until-found"
                        and ar.display_hides_contents(n, ar.box_display(n)))
                assert ar._hides_contents(n) == want


def test_the_real_site_keeps_the_same_answer(monkeypatch):
    """Every site page's Tab order is the same with `display-v1` on as with it off: no page uses
    `display` in a way this pass changes (checked by hand in Chromium for the 0.5.328 log too)."""
    site = TESTS.parent.parent
    roots = {p.name: ac.parse_html(p.read_text(encoding="utf-8")).root
             for p in sorted(site.glob("*.html")) + sorted(site.glob("*/index.html"))
             if "prototype" not in p.parts}
    assert len(roots) >= 11
    on = {k: [id(n) for n in ac.tab_order(r)] for k, r in roots.items()}
    _switch_off(monkeypatch)
    off = {k: [id(n) for n in ac.tab_order(r)] for k, r in roots.items()}
    assert on == off
    assert all(on.values())
