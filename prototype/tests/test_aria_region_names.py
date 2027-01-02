"""Tests for `aria-v11`: what Chromium counts as a name when it decides whether to keep
`role="region"` or `role="form"`, and which attributes make `role="none"` give way to the
element's own role.

Chromium keeps `region` or `form` when the page wrote a name for the element itself: an
`aria-label` holding anything but ASCII whitespace, a `title` attribute at all (even
`title=""`), an `aria-labelledby` or the misspelled `aria-labeledby` naming an id on the page;
or when it has an `aria-roledescription` attribute at all (`ax_object.cc`: `DetermineAriaRole`,
`IsNameFromAuthorAttribute`). Until 0.5.309 this checker skipped a region named only by a blank
`title`, by `aria-labeledby`, by a label of Unicode spaces (`&#160;`), or kept only by
`aria-roledescription`, and went on to the next word: 245 of the 922 elements on the generated
pages got a role Chromium doesn't give them. `role="none"` gives way only for focus or
Chromium's own list of global attributes (`DoesUndoRolePresentation`), which leaves out eight
that axe-core counts and holds `aria-labeledby`. `tests/region_names_chromium.json` (written by
`tests/make_region_names_chromium.py`) records Chromium 159's role for every element on 340
small pages. See the 0.5.309 BUILD-LOG entry."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

RECORD = Path(__file__).with_name("region_names_chromium.json")
MAKER = Path(__file__).with_name("make_region_names_chromium.py")
PROTO = Path(__file__).resolve().parents[1]
SITE = PROTO.parent
CHROMIUM_NAME = {"img": "image", "directory": "list"}
# `DoesUndoRolePresentation` in Chromium's `ax_object.cc`, copied by hand
CHROMIUM_UNDOES_NONE = {
    "aria-atomic", "aria-braillelabel", "aria-brailleroledescription", "aria-busy", "aria-controls",
    "aria-current", "aria-describedby", "aria-description", "aria-details", "aria-flowto",
    "aria-keyshortcuts", "aria-label", "aria-labeledby", "aria-labelledby", "aria-live", "aria-owns",
    "aria-relevant", "aria-roledescription"}
AXE_ONLY = {"aria-actions", "aria-disabled", "aria-dropeffect", "aria-errormessage", "aria-grabbed",
            "aria-haspopup", "aria-hidden", "aria-invalid"}


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root.walk())[1:]


def _page(html: str):
    nodes = _nodes(html)
    ids, _owners = ar.index(nodes)
    taken, _p = ar.owns_graph(nodes, ids)
    return nodes, ids, taken


def _tag_role(n, ids) -> str:
    r = ar._implicit_resolved(n, ids)
    if r in ar._PRESENTATIONAL:
        return "none"
    return CHROMIUM_NAME.get(r, r) if r else "generic"


def _chromium_says(n, ids, taken) -> str:
    """The role this checker says Chromium gives `n`, in Chromium's words."""
    w = ar.role_pick(n, ids, taken)
    if w in ar._PRESENTATIONAL:
        return _tag_role(n, ids) if ar._conflict(n) and not ar.none_sticks(n) else "none"
    if w is None:
        return _tag_role(n, ids)
    return CHROMIUM_NAME.get(w, w)


# the 0.5.308 rules, kept here to show the record tells them apart
def _old_named(n) -> bool:
    if (ar._attr(n, "aria-label") or "").strip() or (ar._attr(n, "title") or "").strip():
        return True
    refs = ar._tokens(ar._attr(n, "aria-labelledby"))
    if not refs:
        return False
    ids = ar._page_ids(n)
    return ids is None or any(r in ids for r in refs)


def _old_conflict(n) -> bool:
    return any(a in ar._GLOBAL for a in n.attrs) or ar._focusable(n)


@pytest.fixture
def old_rules(monkeypatch):
    monkeypatch.setattr(ar, "_chromium_named", _old_named)
    monkeypatch.setattr(ar, "_keeps_unnamed", lambda n: False)
    monkeypatch.setattr(ar, "_conflict", _old_conflict)


# ------------------------------------------------------------------ the recorded Chromium answers

@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD.read_text("utf-8"))


@pytest.fixture(scope="module")
def pages(record):
    return [(case, *_page(case["html"])) for case in record["cases"]]


def test_the_record_says_what_made_it(record):
    assert record["generator"] == "tests/make_region_names_chromium.py"
    assert record["chromium"].startswith("159.")
    assert record["hand"] == 40 and record["generated"] == 300
    assert len(record["cases"]) == 340
    assert all(c["chromium"] is not None for c in record["cases"])   # Chromium answered every page


def test_the_record_is_what_the_maker_writes_today(record):
    spec = importlib.util.spec_from_file_location("make_region_names_chromium", MAKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert [c["html"] for c in record["cases"]] == mod.cases()


def test_the_checker_builds_every_recorded_page_the_way_chromium_does(pages):
    for case, nodes, ids, _t in pages:
        mine = {n.attrs["id"]: (n.parent.attrs.get("id") if n.parent is not None else None)
                for n in nodes if "id" in n.attrs}
        assert mine == case["chromium"]["parents"], case["html"]
        for eid, written in case["chromium"]["role_attrs"].items():
            assert ids[eid].attrs["role"] == written, (case["html"], eid)


def _wrong(pages) -> list:
    out, n = [], 0
    for case, nodes, ids, taken in pages:
        for eid, want in case["chromium"]["roles"].items():
            if "role" in ids[eid].attrs:
                n += 1
                got = _chromium_says(ids[eid], ids, taken)
                if got != want:
                    out.append((case["html"], eid, want, got))
    assert n == 936
    return out


def test_every_recorded_element_with_a_role_gets_the_role_chromium_gives_it(pages):
    assert _wrong(pages) == []


def test_the_0_5_308_rules_get_a_quarter_of_them_wrong(pages, old_rules):
    """The record isn't easy to pass: the old rules give 254 of the 936 elements a role Chromium
    doesn't (245 of the 922 region and form cases, and 9 of the 14 `role="none"` cases: the
    eight attributes only axe-core counts, and aria-labeledby)."""
    wrong = _wrong(pages)
    assert len(wrong) == 254
    attrs = " ".join(h for h, *_r in wrong)
    for kind in ('title=""', "aria-labeledby", "&#160;", "aria-roledescription", 'aria-hidden="false"'):
        assert kind in attrs


def test_the_record_holds_the_cases_that_matter(pages):
    seen = {"blank title": 0, "labeledby": 0, "unicode space": 0, "roledescription": 0,
            "ascii space": 0, "missing id": 0}
    for case, nodes, ids, _t in pages:
        for eid in case["chromium"]["role_attrs"]:
            v = ids[eid]
            if not any(w in ar._NEEDS_NAME for w in ar.role_words(v)):
                continue
            label = ar._attr(v, "aria-label")
            if ar._has(v, "title") and not (ar._attr(v, "title") or "").strip():
                seen["blank title"] += 1
            if ar._has(v, "aria-labeledby"):
                seen["labeledby"] += 1
            if label is not None and label.strip() == "" and label.strip(ar._ASCII_WS):
                seen["unicode space"] += 1
            if label is not None and label and not label.strip(ar._ASCII_WS):
                seen["ascii space"] += 1
            if ar._has(v, "aria-roledescription"):
                seen["roledescription"] += 1
            if "missing" in (ar._attr(v, "aria-labelledby") or "") + (ar._attr(v, "aria-labeledby") or ""):
                seen["missing id"] += 1
    assert all(k > 20 for k in seen.values()), seen


# ------------------------------------------------------------------ the name rule

@pytest.mark.parametrize("attrs,named", [
    ('aria-label="n"', True), ('aria-label=" n "', True), ('aria-label=""', False), ('aria-label=" "', False),
    ('aria-label="&#9;&#10;&#11;&#12;&#13; "', False), ('aria-label="&#160;"', True), ('aria-label="&#8195;"', True),
    ('aria-label="&#133;"', True), ('aria-label="&#28;"', True), ('aria-label="&#8203;"', True),
    ('title="t"', True), ('title=""', True), ("title", True), ('title=" "', True),
    ('aria-labelledby="lbl"', True), ('aria-labelledby="empty"', True), ('aria-labelledby="missing"', False),
    ('aria-labelledby="missing lbl"', True), ('aria-labelledby=""', False), ('aria-labelledby="LBL"', False),
    ('aria-labelledby="x"', True),
    ('aria-labeledby="lbl"', True), ('aria-labeledby="missing"', False),
    ('aria-labelledby="missing" aria-labeledby="lbl"', True),
    ('aria-describedby="lbl"', False), ('aria-description="d"', False), ('aria-details="lbl"', False),
    ("", False),
])
def test_chromium_named(attrs, named):
    _n, ids, _t = _page(f'<span id="lbl">L</span><span id="empty"></span><div id="x" role="region" {attrs}>x</div>')
    assert ar._chromium_named(ids["x"]) is named


@pytest.mark.parametrize("html,pick", [
    ('<div id="x" role="region list" title="">a</div>', "region"),
    ('<div id="x" role="form list" title>a</div>', "form"),
    ('<div id="x" role="region list" aria-label="&#160;">a</div>', "region"),
    ('<div id="x" role="region list" aria-label="&#11;">a</div>', "list"),
    ('<span id="l">n</span><div id="x" role="region list" aria-labeledby="l">a</div>', "region"),
    ('<div id="x" role="region list" aria-roledescription="">a</div>', "region"),
    ('<div id="x" role="form list" aria-roledescription="zone">a</div>', "form"),
    ('<div id="x" role="region list" aria-describedby="x">a</div>', "list"),
    ('<label for="x">L</label><div id="x" role="region list">a</div>', "list"),
    ('<div id="x" role="region list">own text</div>', "list"),
    ('<div id="x" role="region form list" title="">a</div>', "region"),
])
def test_role_pick(html, pick):
    _n, ids, taken = _page(html)
    assert ar.role_pick(ids["x"], ids, taken) == pick


def test_roledescription_keeps_form_over_none():
    _n, ids, taken = _page('<button id="x" role="form none" aria-roledescription="r">b</button>')
    assert ar.role_pick(ids["x"], ids, taken) == "form" and not ar.none_sticks(ids["x"])
    assert _chromium_says(ids["x"], ids, taken) == "form"


# ------------------------------------------------------------------ role="none" gives way

def test_the_list_is_chromium_s():
    assert ar._UNDOES_NONE == CHROMIUM_UNDOES_NONE
    assert ar._GLOBAL - ar._UNDOES_NONE == AXE_ONLY
    assert ar._UNDOES_NONE - ar._GLOBAL == {"aria-labeledby"}


@pytest.mark.parametrize("attr", sorted(AXE_ONLY))
def test_axe_core_s_extra_globals_leave_none_alone(attr):
    _n, ids, _t = _page(f'<span id="lbl">L</span><ul><li id="x" role="none" {attr}="lbl">a</li></ul>')
    assert not ar._conflict(ids["x"]) and ar.resolved_role(ids["x"], ids) is None


@pytest.mark.parametrize("attr", sorted(CHROMIUM_UNDOES_NONE))
def test_chromium_s_globals_bring_the_tag_s_role_back(attr):
    _n, ids, _t = _page(f'<span id="lbl">L</span><ul><li id="x" role="none" {attr}="lbl">a</li></ul>')
    assert ar._conflict(ids["x"]) and ar.resolved_role(ids["x"], ids) == "listitem"


def test_focus_still_brings_the_tag_s_role_back():
    _n, ids, _t = _page('<ul><li id="x" role="none" tabindex="-1" aria-hidden="false">a</li></ul>')
    assert ar._conflict(ids["x"]) and ar.resolved_role(ids["x"], ids) == "listitem"


# ------------------------------------------------------------------ what a person reads

def test_the_checks_follow_the_role_chromium_keeps():
    def msgs(h):
        return ar.check_nodes(_nodes(h))
    # a region named by an empty title is a region, so its list item has no list
    named = msgs('<div role="region list" title=""><div role="listitem">a</div></div>')
    assert any('Chromium reads it as "region"' in m for m in named)
    assert any('role="listitem"' in m for m in named)
    kept = msgs('<div role="region list" aria-roledescription="zone"><div role="listitem">a</div></div>')
    assert any('Chromium reads it as "region"' in m for m in kept)
    # with no name it's a list
    assert any("passing over 'region' (needs a name first)" in m
               for m in msgs('<div role="region list" aria-label="&#11;"><div role="listitem">a</div></div>'))


def test_aria_labeledby_still_fails_but_isn_t_called_ignored():
    got = ar.check_nodes(_nodes('<span id="l">L</span><nav aria-labeledby="l">x</nav>'))
    m = [x for x in got if "aria-labeledby" in x]
    assert len(m) == 1
    assert "did you mean 'aria-labelledby'" in m[0] and "Chromium reads it" in m[0]
    assert "screen readers ignore it" not in m[0]
    # other made-up attributes keep the old message
    assert any("screen readers ignore it" in x for x in ar.check_nodes(_nodes('<div aria-lable="x">x</div>')))


def test_help_names_the_rule():
    r = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                       capture_output=True, text=True, timeout=60)
    assert "aria-v11" in r.stdout


# ------------------------------------------------------------------ the real site

def test_the_real_site_reads_the_same_under_both_rules():
    """No site page depends on the difference, so `a11y_check` gives the same answer as 0.5.308."""
    pages = sorted(SITE.glob("*.html"))
    assert len(pages) > 10
    for page in pages:
        nodes = list(ac.parse_html(page.read_text("utf-8")).root.walk())[1:]
        for n in nodes:
            if not hasattr(n, "attrs"):
                continue
            assert ar._chromium_named(n) == _old_named(n), (page.name, n.tag)
            assert ar._conflict(n) == _old_conflict(n), (page.name, n.tag)
            assert "aria-labeledby" not in n.attrs
            # the home page's carousel has aria-roledescription, but no region or form role to keep
            assert not (set(ar.role_words(n)) & ar._NEEDS_NAME and ar._keeps_unnamed(n)), page.name
