"""Tests for `aria-v24`: what the browser's own stylesheet hides, and options Chromium never focuses.

0.5.324 wrote down that "a closed `<dialog>` is left out of Chromium's tree while the checker says
`dialog`; an `<option>`/`<optgroup>` with `role="none" tabindex="-1"` is hidden by Chromium but
kept here". The record is `tests/ua_hidden_chromium.json`, written by
`tests/make_ua_hidden_chromium.py` in Chromium 159: 357 pages, 1,761 elements with an id, each
with Chromium's role, name and parent. The answer key comes from those recorded answers only, not
from the checker. See the 0.5.325 BUILD-LOG entry."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
RECORD = TESTS / "ua_hidden_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
PLAIN = ("none", "generic")   # what the checker reads as None
# written down, not modelled: an <optgroup> in a drop-down <select role="listbox"> or "menu" is
# left out by Chromium (the two pages recorded by hand for it)
NOT_MODELLED = {("p55", "t1"), ("p56", "t1")}

sys.path.insert(0, str(TESTS))
try:
    import make_ua_hidden_chromium as gen
finally:
    sys.path.remove(str(TESTS))


def _nodes(html: str, first: str = '<p id="L">From L</p>') -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{first}{html}</body></html>").root.walk())[1:]


def _want(role: str) -> str | None:
    return None if role in PLAIN else role


def _seen(n, ids, taken) -> str | None:
    """What the checker says Chromium shows: nothing when it's hidden, else `chromium_role`."""
    return None if ar.screen_hidden(n) else ar.chromium_role(n, ids, taken)


def _targets():
    """(case id, element id, element, ids, taken, Chromium's role) for every target (`id="t.."`)
    and every hider whose own role can be seen (a `<dialog>` or named `<section>`, `id="h.."`)."""
    for case in DATA["cases"]:
        roles = case["chromium"]["roles"]
        nodes = _nodes(case["html"])
        ids = ar.index(nodes)[0]
        taken = ar.owns_graph(nodes, ids)[0]
        for n in nodes:
            eid = n.attrs.get("id") or ""
            if eid.startswith("t") or (eid.startswith("h") and n.tag in ("dialog", "section")):
                yield case["id"], eid, n, ids, taken, roles[eid]


def _off() -> list:
    return [(c, e, n.tag, role) for c, e, n, ids, taken, role in _targets() if _seen(n, ids, taken) != _want(role)]


@pytest.fixture
def rule_0_5_324(monkeypatch):
    """The 0.5.324 reading: any `hidden` and any `display:none` in `style` hid, a closed dialog and
    a datalist didn't, `until-found` hid the element itself, every option took focus, and only a
    plain-digit `size` made a list box."""
    def old_not_drawn(n):
        return ar._has(n, "hidden") or "display:none" in re.sub(r"\s+", "", (ar._attr(n, "style") or "").lower())

    def old_listbox(n):
        size = (ar._attr(n, "size") or "").strip()
        return ar._has(n, "multiple") or (size.isdigit() and int(size) > 1)
    monkeypatch.setattr(ar, "not_drawn", old_not_drawn)
    monkeypatch.setattr(ar, "_hides_contents", lambda n: False)
    monkeypatch.setattr(ar, "_option_unfocusable", lambda n: False)
    monkeypatch.setattr(ar, "select_listbox", old_listbox)


# ------------------------------------------------------------------ the record itself

def test_record_is_whole_and_from_chromium():
    assert DATA["generator"] == "tests/make_ua_hidden_chromium.py"
    assert DATA["chromium"].startswith("159.")
    assert len(DATA["cases"]) == DATA["hand"] + DATA["generated"] == 357
    assert all(c["chromium"] is not None for c in DATA["cases"])
    assert sum(len(c["chromium"]["roles"]) for c in DATA["cases"]) == 1761


def test_record_pages_are_the_generators_pages():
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


def _hand(i: int, eid: str = "t1") -> str:
    return DATA["cases"][i]["chromium"]["roles"][eid]


def test_record_holds_the_cases_that_matter():
    """Chromium's own answers (not the checker's), for the pages written by hand."""
    html = [c["html"] for c in DATA["cases"][:DATA["hand"]]]
    at = {h: i for i, h in enumerate(html)}
    # a closed dialog and a datalist hide what they hold; an open dialog doesn't
    assert _hand(at['<dialog id="h1"><p id="t1">x</p></dialog>'], "h1") == "none"
    assert _hand(at['<dialog id="h1"><p id="t1">x</p></dialog>']) == "none"
    assert _hand(at['<dialog open id="h1"><p id="t1">x</p></dialog>'], "h1") == "dialog"
    assert _hand(at['<dialog role="none" tabindex="-1" id="h1"><p id="t1">x</p></dialog>'], "h1") == "none"
    assert _hand(at['<datalist id="h1"><p id="t1">x</p></datalist>']) == "none"
    # a display in style shows them again, but not none, revert (for these) or revert-layer
    assert _hand(at['<dialog style="display:block" id="h1"><p id="t1">x</p></dialog>'], "h1") == "dialog"
    assert _hand(at['<dialog style="display:revert" id="h1"><p id="t1">x</p></dialog>'], "h1") == "none"
    assert _hand(at['<div hidden style="display:block" id="h1"><p id="t1">x</p></div>']) == "paragraph"
    assert _hand(at['<div hidden style="display:revert" id="h1"><p id="t1">x</p></div>']) == "paragraph"
    assert _hand(at['<div hidden style="display:revert-layer" id="h1"><p id="t1">x</p></div>']) == "none"
    assert _hand(at['<div style="display:none;display:block" id="h1"><p id="t1">x</p></div>']) == "paragraph"
    assert _hand(at['<div style="display:none !important;display:block" id="h1"><p id="t1">x</p></div>']) == "none"
    assert _hand(at['<div hidden style="display:bl/**/ock" id="h1"><p id="t1">x</p></div>']) == "none"
    assert _hand(at['<div hidden style="dis\\play:bl\\ock" id="h1"><p id="t1">x</p></div>']) == "paragraph"
    # until-found keeps the element and hides what a block-like box holds
    assert _hand(at['<section aria-label="S" hidden="until-found" id="h1"><button id="t1">b</button></section>'], "h1") == "region"
    assert _hand(at['<section aria-label="S" hidden="until-found" id="h1"><button id="t1">b</button></section>']) == "none"
    assert _hand(at['<span hidden="until-found" id="h1"><button id="t1">b</button></span>']) == "button"
    assert _hand(at['<div hidden="until-found " id="h1"><p id="t1">x</p></div>']) == "none"
    # options in a drop-down select: focus doesn't undo role="none", a global attribute does
    assert _hand(at['<select><option role="none" tabindex="-1" id="t1">o</option></select>']) == "none"
    assert _hand(at['<select><option role="none" aria-live="polite" id="t1">o</option></select>']) == "option"
    assert _hand(at['<select multiple><option role="none" tabindex="-1" id="t1">o</option></select>']) == "option"
    assert _hand(at['<select multiple><option disabled role="none" tabindex="-1" id="t1">o</option></select>']) == "none"
    assert _hand(at['<select multiple disabled><option role="none" tabindex="-1" id="t1">o</option></select>']) == "option"
    assert _hand(at['<option role="none" tabindex="-1" id="t1">o</option>']) == "option"
    assert _hand(at['<select size=" 2" id="t1"><option>o</option></select>']) == "listbox"
    # the quirk written down, not modelled
    assert _hand(at['<select role="listbox"><optgroup label="g" id="t1"><option id="t2">o</option></optgroup></select>']) == "none"


def test_record_holds_enough():
    targets = list(_targets())
    assert len(targets) == 1225
    tags = {n.tag for _c, _e, n, *_r in targets}
    assert {"dialog", "section", "p", "button", "option", "optgroup", "select", "li"} <= tags
    hidden = sum(1 for *_x, role in targets if role == "none")
    assert 300 < hidden < 900   # plenty of both answers


# ------------------------------------------------------------------ the checker against it

def test_checker_matches_chromium():
    assert sorted((c, e) for c, e, _t, _r in _off()) == sorted(NOT_MODELLED)


def test_the_0_5_324_reading_was_wrong(rule_0_5_324):
    off = _off()
    assert len(off) == 252
    tags = {t for _c, _e, t, _r in off}
    assert {"dialog", "option", "optgroup", "p", "button", "section", "select"} <= tags


# ------------------------------------------------------------------ reading `style`

@pytest.mark.parametrize("style, want", [
    ("display:block", "block"),
    ("DISPLAY : Block", "block"),
    ("color:red;display :flex", "flex"),
    ("display:none;display:block", "block"),
    ("display:block;display:none", "none"),
    ("display:none;display:bogus", "none"),
    ("display:block !important;display:none", "block"),
    ("display:none !important;display:block", "none"),
    ("display:none ! IMPORTANT;display:block", "none"),
    ("display:block /*c*/", "block"),
    ("display:bl/**/ock", None),
    ("display:bl\\ock", "block"),
    ("dis\\play:block", "block"),
    ("\\64isplay:block", "block"),
    ("display:'block'", None),
    ("display:block}", None),
    ("display:display:block", None),
    ("display:", None),
    ("display:block flow", "block flow"),
    ("display:flex   inline", "flex inline"),
    ("display:inline list-item", "inline list-item"),
    ("display:block block", None),
    ("display:none block", None),
    ("display:run-in", None),
    ("display:grid-lanes", None),
    ("display:revert-layer", "revert-layer"),
    ("content:'a;display:none'", None),
    ("", None),
])
def test_inline_display(style, want):
    n = _nodes(f'<div style="{style}" id="t">x</div>', "")[-1]
    assert ar.inline_display(n) == want


@pytest.mark.parametrize("html, hidden", [
    ('<dialog id="t">x</dialog>', True),
    ('<dialog open id="t">x</dialog>', False),
    ('<dialog OPEN id="t">x</dialog>', False),
    ('<dialog open hidden id="t">x</dialog>', True),
    ('<dialog style="display:inline" id="t">x</dialog>', False),
    ('<dialog style="display:revert" id="t">x</dialog>', True),
    ('<dialog hidden style="display:revert" id="t">x</dialog>', True),
    ('<dialog style="display:initial" id="t">x</dialog>', False),
    ('<datalist id="t"></datalist>', True),
    ('<datalist style="display:contents" id="t"></datalist>', False),
    ('<div hidden id="t">x</div>', True),
    ('<div hidden style="display:block" id="t">x</div>', False),
    ('<div hidden style="display:revert" id="t">x</div>', False),
    ('<div hidden style="display:revert-layer" id="t">x</div>', True),
    ('<div hidden="until-found" id="t">x</div>', False),
    ('<div hidden="UNTIL-FOUND" id="t">x</div>', False),
    ('<div hidden="until-found " id="t">x</div>', True),
    ('<div hidden="until-found" style="display:none" id="t">x</div>', True),
    ('<div style="display:none;display:block" id="t">x</div>', False),
])
def test_screen_hidden_itself(html, hidden):
    n = next(x for x in _nodes(html, "") if x.attrs.get("id") == "t")
    assert ar.screen_hidden(n) is hidden


@pytest.mark.parametrize("html, hidden", [
    ('<div hidden="until-found"><p id="t">x</p></div>', True),
    ('<span hidden="until-found"><b id="t">x</b></span>', False),
    ('<span hidden="until-found" style="display:inline-block"><b id="t">x</b></span>', True),
    ('<span hidden="until-found" style="display:inherit"><b id="t">x</b></span>', True),
    ('<span hidden="until-found" style="display:inline list-item"><b id="t">x</b></span>', False),
    ('<span hidden="until-found" style="display:inline flow-root list-item"><b id="t">x</b></span>', True),
    ('<span hidden="until-found" style="display:block math"><b id="t">x</b></span>', True),
    ('<div hidden="until-found" style="display:contents"><p id="t">x</p></div>', False),
    ('<div hidden="until-found" style="display:table"><p id="t">x</p></div>', False),
    ('<div hidden="until-found" style="display:table-row"><p id="t">x</p></div>', False),
    ('<div hidden="until-found" style="display:inline"><p id="t">x</p></div>', False),
    ('<div hidden="until-found" style="display:initial"><p id="t">x</p></div>', False),
    ('<div hidden="until-found" style="display:revert"><p id="t">x</p></div>', True),
    ('<b hidden="until-found" style="display:revert"><i id="t">x</i></b>', False),
    ('<dialog open hidden="until-found" style="display:inline"><p id="t">x</p></dialog>', True),
    ('<dialog open hidden="until-found" style="display:table-row"><p id="t">x</p></dialog>', True),
    ('<dialog open hidden="until-found" style="display:table"><p id="t">x</p></dialog>', False),
    ('<ul><li hidden="until-found"><b id="t">x</b></li></ul>', True),
])
def test_until_found_contents(html, hidden):
    n = next(x for x in _nodes(html, "") if x.attrs.get("id") == "t")
    assert ar.screen_hidden(n) is hidden


# ------------------------------------------------------------------ options and selects

@pytest.mark.parametrize("html, listbox", [
    ("<select id=t></select>", False),
    ("<select multiple id=t></select>", True),
    ('<select size="2" id=t></select>', True),
    ('<select size=" 2" id=t></select>', True),
    ('<select size="+2" id=t></select>', True),
    ('<select size="2x" id=t></select>', True),
    ('<select size="1" id=t></select>', False),
    ('<select size="0" id=t></select>', False),
    ('<select size="-3" id=t></select>', False),
    ('<select size="x2" id=t></select>', False),
])
def test_select_listbox(html, listbox):
    n = next(x for x in _nodes(html, "") if x.attrs.get("id") == "t")
    assert ar.select_listbox(n) is listbox
    assert ar.implicit_role(n) == ("listbox" if listbox else "combobox")


@pytest.mark.parametrize("html, unfocusable", [
    ('<select><option id="t">o</option></select>', True),
    ('<select role="listbox"><option id="t">o</option></select>', True),
    ('<select><optgroup label="g" id="t"></optgroup></select>', True),
    ('<select multiple><option id="t">o</option></select>', False),
    ('<select multiple><option disabled id="t">o</option></select>', True),
    ('<select multiple><optgroup disabled label="g"><option id="t">o</option></optgroup></select>', True),
    ('<select multiple><optgroup disabled label="g" id="t"></optgroup></select>', True),
    ('<select multiple disabled><option id="t">o</option></select>', False),
    ('<fieldset disabled><select multiple><option id="t">o</option></select></fieldset>', False),
    ('<option id="t">o</option>', False),
    ('<div role="listbox"><option id="t">o</option></div>', False),
    ('<select><div id="t">d</div></select>', False),
])
def test_option_unfocusable(html, unfocusable):
    n = next(x for x in _nodes(html, "") if x.attrs.get("id") == "t")
    assert ar._option_unfocusable(n) is unfocusable
    if n.tag in ("option", "optgroup"):
        n.attrs["tabindex"] = "-1"
        assert ar._focusable(n) is not unfocusable


def _said(html: str, key: str) -> list[str]:
    nodes = _nodes(html, "")
    n = next(x for x in nodes if x.attrs.get("id") == "t")
    return [m for m in ar.check_element(n, ar.index(nodes)[0]) if key in m]


def test_no_message_where_focus_doesnt_undo_none():
    """`<select><option role="none" tabindex="-1">` stays hidden in Chromium: nothing to say. Until
    0.5.324 the checker said tabindex undid it."""
    assert _said('<select><option role="none" tabindex="-1" id="t">o</option></select>', "doesn't hide") == []
    assert _said('<select><optgroup label="g" role="none" contenteditable id="t"></optgroup></select>',
                 "doesn't hide") == []


def test_message_where_chromium_still_undoes_none():
    said = _said('<select><option role="none" aria-live="polite" id="t">o</option></select>', "doesn't hide")
    assert len(said) == 1 and "aria-live" in said[0] and '"option"' in said[0]
    said = _said('<select multiple><option role="none" tabindex="-1" id="t">o</option></select>', "doesn't hide")
    assert len(said) == 1 and "tabindex" in said[0]
    said = _said('<option role="none" tabindex="-1" id="t">o</option>', "doesn't hide")
    assert len(said) == 1


def test_a_shown_hidden_wrapper_counts_its_items():
    """A list whose items sit in a `hidden` wrapper that `style` shows again isn't empty (it was
    said to be until 0.5.324); one whose wrapper is a closed dialog is."""
    shown = _nodes('<div role="list" id="t"><div hidden style="display:block"><span role="listitem">a</span></div></div>', "")
    gone = _nodes('<div role="list" id="t"><dialog><span role="listitem">a</span></dialog></div>', "")
    assert [m for m in ar.check_nodes(shown) if "holds no" in m] == []
    assert [m for m in ar.check_nodes(gone) if "holds no" in m] != []


def test_table_layout_reads_the_same_way():
    """`_laid_out` (row widths) uses the same reading: a `hidden` row that `style` shows is laid
    out, a `display:none` overridden later in `style` isn't `none`."""
    nodes = _nodes('<table id="tb"><tr hidden style="display:table-row" id="t"><td>a</td></tr></table>', "")
    row = next(x for x in nodes if x.attrs.get("id") == "t")
    table = next(x for x in nodes if x.attrs.get("id") == "tb")
    assert ar._laid_out(row, table)
    nodes = _nodes('<table id="tb"><tr style="display:none;display:table-row" id="t"><td>a</td></tr></table>', "")
    row = next(x for x in nodes if x.attrs.get("id") == "t")
    assert ar._laid_out(row, next(x for x in nodes if x.attrs.get("id") == "tb"))


def test_the_real_site_is_unchanged():
    """The site has no `<dialog>`, no `<datalist>`, no `until-found` and no `hidden` that `style`
    shows again, and its three drop-down `<select>`s hold plain options with no role, so the
    checker says what 0.5.324 said on every page (here: nothing about a list or table being empty,
    and no `role="none"` message)."""
    import subprocess
    root = TESTS.parent.parent
    for page in sorted(root.glob("*.html")):
        nodes = list(ac.parse_html(page.read_text("utf-8")).root.walk())
        said = ar.check_nodes(nodes)
        assert not any("holds no" in m or "doesn't hide" in m for m in said), page.name
    out = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=TESTS.parent,
                         capture_output=True, text=True, check=True).stdout
    assert "aria-v24" in out
