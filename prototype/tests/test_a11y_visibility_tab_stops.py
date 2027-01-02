"""Tests for `visibility-v2`: a second, independent record of what `visibility` takes out of the
Tab order in Chromium 159, and the three rules it showed that `visibility-v1` (0.5.331) doesn't read.

Two sessions took the same limit ("`visibility` still isn't read") at the same time. 0.5.331
(`visibility-v1`, `tests/test_a11y_visibility.py`) shipped first; this record was made beside it,
and 0.5.331 read 9 of its 1,638 elements wrong on 7 pages (and 55 of 6,142 on two fresh runs): SVG's
`visibility` attribute with a CSS escape or comment in it, and `revert-layer` in an SVG element's
`style`, which goes back to its own attribute (as `display-v2` found for `display`). The arrow keys
of a radio group also skip a hidden radio, which 0.5.331 wrote down as not recorded. The record is
`tests/visibility_tab_stops_chromium.json`, written by `tests/make_visibility_tab_stops_chromium.py`:
333 pages (33 by hand, 300 from a fixed seed), 1,638 elements with an id, the ids `Tab` landed on in
order (458 stops), which ids `element.focus()` took and the nearest element with an id above each.
The answer key comes from those recorded answers only, not from the checker. See the 0.5.331
BUILD-LOG entry; 0.5.331's code, record and tests are kept as they are."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
RECORD = TESTS / "visibility_tab_stops_chromium.json"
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
    """(elements read wrong, elements, pages with one): an element is read right when it is in
    `tab_order` exactly when Chromium's Tab landed on it."""
    wrong = total = pages = 0
    for c in CASES:
        order = set(_order(c["html"]))
        stops, ids = set(c["chromium"]["tabs"]), list(c["chromium"]["focus"])
        bad = [i for i in ids if (i in order) != (i in stops)]
        wrong, total, pages = wrong + len(bad), total + len(ids), pages + bool(bad)
    return wrong, total, pages


@pytest.fixture
def visibility_off(monkeypatch):
    """The Tab order with `visibility` switched off: nothing reads it (what 0.5.330 did; the real
    0.5.330 file gives the same count, see the log)."""
    monkeypatch.setattr(ac, "invisible", lambda n: False)


def _v1_attr(n):
    v = n.get("visibility")
    if v is None:
        return None
    v = " ".join(w for w in ac._CSS_SPACE.split(v.lower()) if w)
    return v if v in ar.VISIBILITY_VALUES else None


def _v1_declared(n):
    d = ac._declared(ar.visibility_decl(n.get("style") or ""), getattr(n, "sheet_vis", None))
    return _v1_attr(n) if d is None and n.ns == "svg" else d


@pytest.fixture
def v1_only(monkeypatch):
    """0.5.331's SVG reading: the attribute without CSS escapes or comments, and `revert-layer` in
    `style` read as the parent's value (the real 0.5.331 file gives the same count, see the log)."""
    monkeypatch.setattr(ac, "declared_visibility", _v1_declared)


# ---------------------------------------------------------------- the record itself

def test_the_record_is_chromiums_and_complete():
    assert DATA["chromium"].startswith("159.")
    assert DATA["generator"] == "tests/make_visibility_tab_stops_chromium.py"
    assert len(CASES) == DATA["hand"] + DATA["generated"] == 333
    assert DATA["hand"] == 33 and DATA["generated"] == 300
    assert all(c["chromium"] is not None for c in CASES)
    assert sum(len(c["chromium"]["focus"]) for c in CASES) == 1638
    assert sum(len(c["chromium"]["tabs"]) for c in CASES) == 458


def test_the_recorder_makes_the_pages_the_record_holds():
    import make_visibility_tab_stops_chromium as gen   # tests/ is on sys.path under pytest
    assert gen.cases() == [c["html"] for c in CASES]
    assert gen.SEED == DATA["seed"] and len(gen.HAND) == DATA["hand"]


def test_a_fresh_seed_makes_other_pages():
    import make_visibility_tab_stops_chromium as gen
    assert gen.generated(777001, 5) != gen.generated(gen.SEED, 5)
    assert len(gen.cases(777001, 7)) == len(gen.HAND) + 7


def test_no_recorded_page_uses_what_is_written_down_as_not_modelled():
    """Stylesheets aren't read for `visibility`, so no page may use one. A hidden `<video
    controls>` takes `element.focus()` but no Tab stop (written down, not modelled: only the Tab
    order is); the one hand page that shows it is pinned here, and no generated page has one."""
    for c in CASES:
        assert "<style" not in c["html"] and "<link" not in c["html"], c["id"]
    videos = [c for c in CASES if "<video" in c["html"]]
    assert [c["id"] for c in videos] == ["p15"]
    got = videos[0]["chromium"]
    assert got["focus"]["t2"] is True and "t2" not in got["tabs"]
    assert "t2" not in _order(videos[0]["html"])


def test_no_two_id_less_stops_can_be_counted_as_one():
    assert all(not t.startswith("<") for c in CASES for t in c["chromium"]["tabs"])


def test_the_record_really_exercises_visibility():
    """Most pages use `visibility`, and on many of them it changes what Tab reaches."""
    assert sum("visibility" in c["html"] for c in CASES) >= 250
    hidden_away = sum(1 for c in CASES for i, got in c["chromium"]["focus"].items()
                      if not got and i not in c["chromium"]["tabs"])
    assert hidden_away > 300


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
    assert _score() == (0, 1638, 0)


def test_shift_tab_visits_the_same_stops_backwards():
    for c in CASES:
        if 'type="radio"' in c["html"]:
            continue   # Shift+Tab may land on another radio of a group (`radio-groups-v1`)
        back = [n.get("id") for n in ac.tab_order(_root(c["html"]), back=True)]
        assert back == c["chromium"]["tabs"][::-1], c["id"]


def test_without_visibility_v1_the_record_is_read_wrong(visibility_off):
    """What 0.5.330 got wrong: 394 answers on 212 pages (the real 0.5.330 file gives the same)."""
    assert _score() == (394, 1638, 212)


def test_with_visibility_v1_alone_the_svg_pages_are_read_wrong(v1_only):
    """What 0.5.331 got wrong: 9 answers on 7 pages, all SVG (the real 0.5.331 file gives the same)."""
    assert _score() == (9, 1638, 7)
    wrong = [c for c in CASES if _order(c["html"]) != c["chromium"]["tabs"]]
    assert all("<svg" in c["html"] and ("revert-layer" in c["html"] or "\\" in c["html"]) for c in wrong)


def test_every_hand_page_is_read_right():
    wrong = [(c["id"], c["html"]) for c in HAND if _order(c["html"]) != c["chromium"]["tabs"]]
    assert not wrong, wrong


# ---------------------------------------------------------------- the rules, one by one

@pytest.mark.parametrize("style, want", [
    ("visibility:hidden", "hidden"),
    ("visibility:collapse", "collapse"),
    ("VISIBILITY : HIDDEN", "hidden"),
    ("visibility:hidden;visibility:visible", "visible"),
    ("visibility:hidden !important;visibility:visible", "hidden"),
    ("visibility:visible !important;visibility:hidden !important", "hidden"),
    ("visibility:hidden;visibility:bogus", "hidden"),
    ("visibility:hidden visible", None),
    ("vis\\69 bility:hid\\64 en", "hidden"),
    ("/*c*/visibility:/*d*/collapse", "collapse"),
    ("visibility:inherit", "inherit"),
    ("visibility:revert-layer", "revert-layer"),
    ("color:red", None),
    ("", None),
])
def test_the_style_attribute_is_read_like_css(style, want):
    assert ar.visibility_decl(style)[0] == want


@pytest.mark.parametrize("html, hidden", [
    ('<div style="visibility:hidden"><a href="#" id="x">x</a></div>', True),
    ('<div style="visibility:hidden"><a href="#" style="visibility:visible" id="x">x</a></div>', False),
    ('<div style="visibility:hidden"><a href="#" style="visibility:initial" id="x">x</a></div>', False),
    ('<div style="visibility:hidden"><a href="#" style="visibility:unset" id="x">x</a></div>', True),
    ('<div style="visibility:hidden"><a href="#" style="visibility:revert" id="x">x</a></div>', True),
    ('<div style="visibility:hidden"><a href="#" style="visibility:revert-layer" id="x">x</a></div>', True),
    ('<div visibility="hidden"><a href="#" id="x">x</a></div>', False),   # HTML ignores the attribute
    ('<svg><rect visibility="hidden" id="x"/></svg>', True),
    ('<svg><rect visibility=" HIDDEN " id="x"/></svg>', True),
    ('<svg><rect visibility="hidden !important" id="x"/></svg>', False),
    ('<svg><rect visibility="hid\\64 en" id="x"/></svg>', True),
    ('<svg><rect visibility="hidden" style="visibility:visible" id="x"/></svg>', False),
    ('<svg><rect visibility="hidden" style="visibility:revert-layer" id="x"/></svg>', True),
    ('<svg><rect visibility="hidden" style="visibility:revert" id="x"/></svg>', False),
    ('<svg><g visibility="hidden"><rect visibility="initial" id="x"/></g></svg>', False),
    ('<svg><g visibility="hidden"><rect visibility="inherit" id="x"/></g></svg>', True),
    ('<math><mi visibility="hidden" id="x">x</mi></math>', False),   # MathML too
    ('<svg visibility="hidden"><foreignObject><button id="x">x</button></foreignObject></svg>', True),
])
def test_what_computes_hidden(html, hidden):
    assert ac.invisible(_by_id(html)["x"]) is hidden


def test_an_area_follows_its_image_not_itself_or_its_map():
    img = ' src="data:," width="9" height="9"'
    assert _order(f'<map name="m"><area href="#" id="a" style="visibility:hidden"></map><img usemap="#m"{img}>') == ["a"]
    assert _order(f'<map name="m" style="visibility:hidden"><area href="#" id="a"></map><img usemap="#m"{img}>') == ["a"]
    assert _order(f'<map name="m"><area href="#" id="a"></map><img usemap="#m"{img} style="visibility:hidden">') == []


def test_a_hidden_details_keeps_what_is_made_visible_inside():
    html = ('<details style="visibility:hidden" open id="d"><summary style="visibility:visible" id="s">s</summary>'
            '<a href="#" id="a">x</a><a href="#" style="visibility:visible" id="b">x</a></details>')
    assert _order(html) == ["s", "b"]
    assert _order('<details style="visibility:hidden" tabindex="0" id="d">y</details>') == []


def test_a_hidden_checked_radio_leaves_its_group_as_if_nothing_were_checked():
    html = ('<input type="radio" name="r" id="a"><input type="radio" name="r" style="visibility:hidden" id="b" checked>'
            '<input type="radio" name="r" id="c">')
    assert _order(html) == ["a"]


@pytest.mark.parametrize("wrap", ['<input type="radio" name="r" id="b" style="visibility:hidden">',
                                  '<div style="visibility:hidden"><input type="radio" name="r" id="b"></div>'])
def test_the_arrow_keys_skip_a_hidden_radio(wrap):
    """`visibility-v2`, recorded by hand in Chromium 159 (0.5.332): focus on `a`, ArrowDown lands on `c`, skipping
    `b`, for both pages."""
    html = f'<input type="radio" name="r" id="a" checked>{wrap}<input type="radio" name="r" id="c">'
    ids = _by_id(html)
    assert ac.keyboard_stop(ids["a"]) and ac.keyboard_stop(ids["c"])
    assert not ac.keyboard_stop(ids["b"])


def test_hidden_inert_and_disabled_still_win_over_visible_inside():
    assert _order('<div hidden><a href="#" style="visibility:visible" id="a">x</a></div>') == []
    assert _order('<div inert><a href="#" style="visibility:visible" id="a">x</a></div>') == []
    assert _order('<button disabled style="visibility:visible" id="a">x</button>') == []


def test_the_real_site_is_read_the_same():
    """No site page uses `visibility`, so the site's Tab orders don't change."""
    root = Path(__file__).resolve().parents[2]
    pages = [p for p in root.glob("*.html")] + [p for p in root.glob("*/index.html") if "prototype" not in p.parts]
    assert pages
    for p in pages:
        assert not re.search(r"visibility", p.read_text(encoding="utf-8"), re.I), p
