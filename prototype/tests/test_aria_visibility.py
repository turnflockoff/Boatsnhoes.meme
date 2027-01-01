"""Tests for `aria-v26`: `visibility` read the way Chromium's accessibility tree reads it.

0.5.331 and 0.5.332 wrote down that "`aria_check`'s own `visibility` reading (for the accessibility
tree: the `style` attribute, the element itself, no inheritance) is unchanged". The record is
`tests/visibility_ax_chromium.json`, written by `tests/make_visibility_ax_chromium.py` in Chromium
159: 351 pages (51 by hand, 300 from a fixed seed), 2,025 elements with an id, each with Chromium's
role, name and parent. The answer key comes from those recorded answers only, not from the checker.
See the 0.5.334 BUILD-LOG entry."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
ROOT = TESTS.parent.parent
RECORD = TESTS / "visibility_ax_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
PLAIN = ("none", "generic", "SvgRoot")   # what the checker reads as None (`aria-v25`: SvgRoot)
SAME = {"image": "img"}                  # Chromium's name for the ARIA role img
# written down, not modelled: a `visibility: visible` cell in a hidden table row turns Chromium's
# table into a layout table (`LayoutTable`, `LayoutTableCell`); the checker still says table/cell
NOT_MODELLED_PAGE = '<table id="h1"><tbody><tr style="visibility:hidden" id="h2"><td style="visibility:visible" id="t1">c</td></tr></tbody></table>'

sys.path.insert(0, str(TESTS))
try:
    import make_visibility_ax_chromium as gen
finally:
    sys.path.remove(str(TESTS))


def _nodes(html: str) -> list:
    return list(ac.parse_html(f'<!DOCTYPE html><html><body><p id="L">From L</p>{html}</body></html>').root.walk())[1:]


def _want(role: str) -> str | None:
    return None if role in PLAIN else SAME.get(role, role)


def _seen(n, ids, taken) -> str | None:
    """What the checker says Chromium shows: nothing when it's hidden, else `chromium_role`."""
    return None if ar.screen_hidden(n) else ar.chromium_role(n, ids, taken)


def _elements(cases=None):
    """(case id, element id, element, ids, taken, Chromium's role) for every element with an id
    (but `L`, the label every page starts with) on every modelled page."""
    for case in cases if cases is not None else DATA["cases"]:
        if case["html"] == NOT_MODELLED_PAGE:
            continue
        roles = case["chromium"]["roles"]
        nodes = _nodes(case["html"])
        ids = ar.index(nodes)[0]
        taken = ar.owns_graph(nodes, ids)[0]
        for n in nodes:
            eid = n.attrs.get("id")
            if eid and eid != "L":
                yield case["id"], eid, n, ids, taken, roles[eid]


def _off(cases=None) -> list:
    return [(c, e, n.tag, role) for c, e, n, ids, taken, role in _elements(cases) if _seen(n, ids, taken) != _want(role)]


def _old_invisible(n) -> bool:
    """The 0.5.333 reading: `visibility:hidden` or `collapse` anywhere in the element's own `style`."""
    style = re.sub(r"\s+", "", (ar._attr(n, "style") or "").lower())
    return "visibility:hidden" in style or "visibility:collapse" in style


# ------------------------------------------------------------------ the record itself

def test_record_is_whole_and_from_chromium():
    assert DATA["generator"] == "tests/make_visibility_ax_chromium.py"
    assert DATA["chromium"].startswith("159.")
    assert DATA["seed"] == gen.SEED
    assert len(DATA["cases"]) == DATA["hand"] + DATA["generated"] == 351
    assert DATA["hand"] == len(gen.HAND) == 51
    assert all(c["chromium"] is not None for c in DATA["cases"])
    assert sum(len(c["chromium"]["roles"]) for c in DATA["cases"]) == 2025


def test_record_pages_are_the_generators_pages():
    assert [c["html"] for c in DATA["cases"]] == gen.cases()


def test_generator_is_repeatable_and_seeded():
    assert gen.generated() == gen.generated()
    assert gen.generated(26001, 20) == gen.generated(26001, 20)
    assert gen.generated(26001, 20) != gen.generated(26002, 20)
    assert gen.cases(26001, 5, hand=False) == gen.generated(26001, 5)


def test_record_uses_what_it_is_about():
    """The generated pages lean on the things this pass reads: nesting, the CSS-wide words,
    `!important`, escapes, comments and SVG's attribute."""
    html = " ".join(c["html"] for c in DATA["cases"][DATA["hand"]:])
    for bit in ("visibility:hidden", "inherit", "initial", "unset", "revert-layer", "!important",
                "vis\\ibility", "/*c*/", ' visibility="hidden"', "<svg", "<g", "<ul"):
        assert bit in html.replace(": ", ":").replace(" :", ":"), bit


def test_parser_builds_chromiums_page():
    for case in DATA["cases"]:
        parents = case["chromium"]["parents"]
        for n in _nodes(case["html"]):
            eid = n.attrs.get("id")
            if eid is None:
                continue
            up = next((a.attrs.get("id") for a in ar._ancestors(n) if a.tag not in ("body", "html")), None)
            assert up == parents[eid], (case["id"], eid)


def _hand(html: str, eid: str = "t1") -> str:
    case = next(c for c in DATA["cases"][:DATA["hand"]] if c["html"] == html)
    return case["chromium"]["roles"][eid]


def test_record_holds_the_cases_that_matter():
    """Chromium's own answers (not the checker's), for pages written by hand."""
    # inherited, and `visible` inside brings one element back
    assert _hand('<div style="visibility:hidden" id="h1"><p id="t1">x</p></div>') == "none"
    assert _hand('<div style="visibility:hidden" id="h1"><p style="visibility:visible" id="t1">x</p></div>') == "paragraph"
    assert _hand('<div style="visibility:collapse" id="h1"><p id="t1">x</p></div>') == "none"
    assert _hand('<section aria-label="S" style="visibility:hidden" id="h1"><button style="visibility:visible" id="t1">b</button></section>', "h1") == "none"
    assert _hand('<section aria-label="S" style="visibility:hidden" id="h1"><button style="visibility:visible" id="t1">b</button></section>') == "button"
    # the last valid one wins, !important first, invalid ones skipped, escapes read
    assert _hand('<button style="visibility:hidden;visibility:visible" id="t1">b</button>') == "button"
    assert _hand('<button style="visibility:hidden !important;visibility:visible" id="t1">b</button>') == "none"
    assert _hand('<button style="visibility:visible !important;visibility:hidden" id="t1">b</button>') == "button"
    assert _hand('<button style="visibility:hidden;visibility:bogus" id="t1">b</button>') == "none"
    assert _hand('<button style="visibility:hid/**/den" id="t1">b</button>') == "button"
    assert _hand('<button style="vis\\ibility:hid\\64 en" id="t1">b</button>') == "none"
    assert _hand('<button style="visibility:\'hidden\'" id="t1">b</button>') == "button"
    # aria-hidden="false" and focus don't bring it back
    assert _hand('<button style="visibility:hidden" aria-hidden="false" id="t1">b</button>') == "none"
    assert _hand('<button style="visibility:hidden" tabindex="0" aria-label="B" id="t1">b</button>') == "none"
    # the CSS-wide words
    assert _hand('<div style="visibility:hidden" id="h1"><p style="visibility:initial" id="t1">x</p></div>') == "paragraph"
    for word in ("inherit", "unset", "revert", "revert-layer", "bogus"):
        assert _hand(f'<div style="visibility:hidden" id="h1"><p style="visibility:{word}" id="t1">x</p></div>') == "none", word
    # HTML ignores the attribute, SVG reads it, style beats it, revert-layer goes back to it
    assert _hand('<div visibility="hidden" id="h1"><p id="t1">x</p></div>') == "paragraph"
    assert _hand('<button visibility="hidden" id="t1">b</button>') == "button"
    assert _hand('<svg><g visibility="hidden" aria-label="G" id="t1"><rect aria-label="R" width="5" height="5" id="t2"/></g></svg>', "t2") == "none"
    assert _hand('<svg><g visibility="hidden" aria-label="G" id="t1"><rect visibility="visible" aria-label="R" width="5" height="5" id="t2"/></g></svg>', "t2") == "graphics-symbol"
    assert _hand('<svg><g visibility="hidden" style="visibility:visible" aria-label="G" id="t1"><rect aria-label="R" width="5" height="5" id="t2"/></g></svg>') == "group"
    assert _hand('<svg><g visibility="hidden" style="visibility:revert-layer" aria-label="G" id="t1"></g></svg>') == "none"
    assert _hand('<svg><g visibility="hidden" style="visibility:revert" aria-label="G" id="t1"></g></svg>') == "group"
    assert _hand('<svg><g visibility="hidden !important" aria-label="G" id="t1"></g></svg>') == "group"
    assert _hand('<svg><g visibility="hid\\64 en" aria-label="G" id="t1"></g></svg>') == "none"
    assert _hand('<svg><g visibility="hidden /*x*/" aria-label="G" id="t1"></g></svg>') == "none"
    # looked through: a visible item in a hidden wrapper is still the list's item
    assert _hand('<div role="list" id="h1"><div style="visibility:hidden" id="h2"><span role="listitem" style="visibility:visible" id="t1">a</span></div></div>') == "listitem"
    assert _hand('<svg id="h1"><g style="visibility:hidden" id="h2"><g aria-label="G" style="visibility:visible" id="t1"></g></g></svg>', "h1") == "SvgRoot"
    assert _hand('<svg id="h1"><g style="visibility:hidden" id="h2"><rect aria-label="R" width="5" height="5" id="t1"/></g></svg>', "h1") == "image"


def test_not_modelled_page_is_what_was_written_down():
    """A visible cell in a hidden row: Chromium's answer is pinned, so a new recording that
    changes it shows up here."""
    assert _hand(NOT_MODELLED_PAGE, "h1") == "LayoutTable"
    assert _hand(NOT_MODELLED_PAGE, "t1") == "LayoutTableCell"
    assert _hand(NOT_MODELLED_PAGE, "h2") == "none"


# ------------------------------------------------------------------ the checker against the record

def test_checker_matches_chromium_on_every_element():
    assert _off() == []


def test_checker_covers_the_whole_record():
    assert sum(1 for _ in _elements()) == 2025 - 351 - 3   # every page's `L`, and the not-modelled page


def test_0_5_333_reading_gets_many_wrong(monkeypatch):
    monkeypatch.setattr(ar, "invisible", _old_invisible)
    off = _off()
    assert len(off) == 322
    assert len({c for c, *_ in off}) == 158
    # the commonest gap: a hidden box's contents were kept
    assert ("p0", "t1", "p", "none") in off


def test_looking_through_matters(monkeypatch):
    """Without looking through a hidden element, the SVG root and the list items go wrong."""
    real = ar.invisible
    calls = {"n": 0}

    def not_through(n):   # `invisible` answers as before, but only for `_hidden_here`
        import inspect
        caller = inspect.stack()[1].function
        if caller in ("_svg_something_kept", "_owned_roles"):
            calls["n"] += 1
            return False
        return real(n)
    monkeypatch.setattr(ar, "invisible", not_through)
    off = _off()
    assert calls["n"] > 0
    assert off and all(t in ("svg", "span", "li", "ul", "div") for _c, _e, t, _r in off)


# ------------------------------------------------------------------ the reading, one rule at a time

def _one(html: str, eid: str = "t1"):
    return next(n for n in _nodes(html) if n.attrs.get("id") == eid)


@pytest.mark.parametrize("style, want", [
    ("visibility:hidden", "hidden"), ("visibility:collapse", "collapse"), ("visibility:visible", "visible"),
    ("visibility:hidden;visibility:visible", "visible"), ("visibility:visible;visibility:hidden", "hidden"),
    ("visibility:hidden !important;visibility:visible", "hidden"),
    ("visibility:hidden;visibility:bogus", "hidden"), ("visibility:hid/**/den", "visible"),
    ("vis\\ibility:hid\\64 en", "hidden"), ("VISIBILITY : Hidden", "hidden"), ("visibility:'hidden'", "visible"),
    ("visibility:hidden /*c*/", "hidden"), ("visibility:initial", "visible"), ("visibility:inherit", "visible"),
    ("", "visible"), ("color:red", "visible"),
])
def test_own_style(style, want):
    assert ar.computed_visibility(_one(f'<button style="{style}" id="t1">b</button>')) == want


@pytest.mark.parametrize("word, want", [
    ("initial", "visible"), ("inherit", "hidden"), ("unset", "hidden"), ("revert", "hidden"),
    ("revert-layer", "hidden"), ("bogus", "hidden"), ("visible", "visible"), ("collapse", "collapse"),
])
def test_css_wide_words_under_a_hidden_parent(word, want):
    n = _one(f'<div style="visibility:hidden"><p style="visibility:{word}" id="t1">x</p></div>')
    assert ar.computed_visibility(n) == want


def test_inherited_through_many_levels_and_brought_back():
    html = '<div style="visibility:hidden"><div><div><p id="t1">x</p><p style="visibility:visible" id="t2"><b id="t3">b</b></p></div></div></div>'
    assert ar.invisible(_one(html, "t1"))
    assert not ar.invisible(_one(html, "t2"))
    assert not ar.invisible(_one(html, "t3"))


def test_html_ignores_the_attribute_svg_reads_it():
    assert not ar.invisible(_one('<div visibility="hidden"><p id="t1">x</p></div>'))
    assert ar.invisible(_one('<svg><g visibility="hidden"><rect id="t1"/></g></svg>'))
    assert ar.invisible(_one('<svg><g visibility=" HIDDEN "><rect id="t1"/></g></svg>'))
    assert not ar.invisible(_one('<svg><g visibility="hidden !important"><rect id="t1"/></g></svg>'))
    assert ar.invisible(_one('<svg><g visibility="hid/**/den"><rect id="t1"/></g></svg>')) is False
    assert ar.invisible(_one('<svg><g visibility="hid\\64 en"><rect id="t1"/></g></svg>'))
    assert ar.invisible(_one('<svg><g visibility="hidden /*x*/"><rect id="t1"/></g></svg>'))
    # HTML inside a <foreignObject> ignores it again; the <foreignObject> itself is SVG
    assert not ar.invisible(_one('<svg><foreignObject><div visibility="hidden"><p id="t1">x</p></div></foreignObject></svg>'))
    assert ar.invisible(_one('<svg><foreignObject visibility="hidden"><p id="t1">x</p></foreignObject></svg>'))


def test_style_beats_the_svg_attribute_and_revert_layer_goes_back_to_it():
    assert not ar.invisible(_one('<svg><g visibility="hidden" style="visibility:visible" id="t1"></g></svg>'))
    assert ar.invisible(_one('<svg><g visibility="hidden" style="visibility:revert-layer" id="t1"></g></svg>'))
    assert not ar.invisible(_one('<svg><g visibility="hidden" style="visibility:revert" id="t1"></g></svg>'))
    assert ar.declared_visibility(_one('<svg><g style="visibility:revert-layer" id="t1"></g></svg>')) == "revert-layer"


def test_screen_hidden_uses_it_for_the_element_and_its_contents():
    html = '<div style="visibility:hidden" id="h1"><p id="t1">x</p><p style="visibility:visible" id="t2">y</p></div>'
    assert ar.screen_hidden(_one(html, "h1"))
    assert ar.screen_hidden(_one(html, "t1"))
    assert not ar.screen_hidden(_one(html, "t2"))
    # the other reasons still hide what's inside, whatever it says
    assert ar.screen_hidden(_one('<div aria-hidden="true"><p style="visibility:visible" id="t1">x</p></div>'))
    assert ar.screen_hidden(_one('<div hidden><p style="visibility:visible" id="t1">x</p></div>'))


def test_a_very_deep_page_does_not_overflow():
    depth = 5000
    html = '<div style="visibility:hidden">' + "<span>" * depth + '<b id="t1">b</b>' + "</span>" * depth + "</div>"
    n = ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root
    while n.tag != "b":   # down by hand: `Node.walk` itself recurses
        n = next(c for c in n.children if not isinstance(c, str))
    assert ar.computed_visibility(n) == "hidden"
    assert ar.screen_hidden(n)


def test_agrees_with_a11y_check_when_no_stylesheet_is_read():
    """`a11y_check.computed_visibility` (the Tab order, `visibility-v1`/`v2`) reads the same rules
    and stylesheets on top; with none on the page both give the same answer for every element."""
    for case in DATA["cases"]:
        for n in _nodes(case["html"]):
            assert ar.computed_visibility(n) == ac.computed_visibility(n), (case["id"], n.attrs.get("id"))


def test_findings_on_the_looked_through_pages():
    """What the checker now says on three hand pages: no empty-list message when the item is only
    wrapped in a hidden box, and one when the only item is hidden itself."""
    def says(html):
        return ar.check_nodes(list(ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root.walk())[1:])
    assert says('<div role="list"><div style="visibility:hidden"><span role="listitem" style="visibility:visible">a</span></div></div>') == []
    assert says('<ul><div style="visibility:hidden"><li style="visibility:visible">a</li></div></ul>') == []
    got = says('<div role="list" id="h1"><span role="listitem" style="visibility:hidden">a</span></div>')
    assert len(got) == 1 and 'holds no "listitem"' in got[0]


# ------------------------------------------------------------------ the real site

def _site_pages() -> list[Path]:
    return sorted(ROOT.glob("*.html"))


def test_site_uses_no_visibility():
    pages = _site_pages()
    assert len(pages) >= 10
    for p in pages + sorted((ROOT / "assets").glob("*.css")):
        assert "visibility" not in p.read_text(encoding="utf-8").lower(), p.name


def test_site_findings_are_the_same_with_the_old_reading(monkeypatch):
    new = {p.name: ar.check_nodes(list(ac.parse_html(p.read_text(encoding="utf-8")).root.walk())[1:])
           for p in _site_pages()}
    monkeypatch.setattr(ar, "invisible", _old_invisible)
    old = {p.name: ar.check_nodes(list(ac.parse_html(p.read_text(encoding="utf-8")).root.walk())[1:])
           for p in _site_pages()}
    assert new == old
