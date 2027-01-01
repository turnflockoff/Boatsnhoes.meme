"""Tests for `sheet-display-v1`: `display` from stylesheets in the Tab order, read the way Chromium
159 reads it, at a laptop width and a phone width.

Until 0.5.329 `a11y_check`'s Tab order read `display` only from the `style` attribute and SVG's
own `display` attribute (the limit the 0.5.328 BUILD-LOG entry wrote down: "a `.hidden { display:
none }` class still leaves a link a Tab stop here"). So on this site the Menu button, which
`site.css` hides on a wide screen, and the menu links, which it hides on a phone, counted as Tab
stops at every width. The record is `tests/sheet_display_chromium.json`, written by
`tests/make_sheet_display_chromium.py`: 371 pages each opened at 1280 x 720 and 390 x 844 (2,454
element answers, 856 Tab stops), plus the Tab order of every site page at both sizes with scripts
off. The answer key comes from those recorded answers only, not from the checker. See the 0.5.329
BUILD-LOG entry."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar
from make_sheet_display_chromium import site_sha256

TESTS = Path(__file__).parent
SITE = TESTS.parent.parent
RECORD = TESTS / "sheet_display_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
CASES = DATA["cases"]
HAND = CASES[:DATA["hand"]]
SIZES = [tuple(s) for s in DATA["sizes"]]


def _doc(html: str) -> ac._TreeBuilder:
    return ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>")


def _order_at(html: str, w: int, h: int) -> list[str]:
    doc = _doc(html)
    ac.apply_sheets(doc.root, ac.page_sheet_rules(SITE, "x.html", doc)[0], w, h)
    return [n.get("id") or f"<{n.tag}>" for n in ac.tab_order(doc.root)]


def _score(sheets: bool = True) -> tuple[int, int, int]:
    """(element answers read wrong, element answers, page-and-size runs with one)."""
    wrong = total = runs = 0
    for c in CASES:
        doc = _doc(c["html"])
        rules = ac.page_sheet_rules(SITE, "x.html", doc)[0]
        for w, h in SIZES:
            rec = c["chromium"][str(w)]
            if sheets:
                ac.apply_sheets(doc.root, rules, w, h)
            order = {n.get("id") for n in ac.tab_order(doc.root)}
            bad = [i for i in rec["focus"] if (i in order) != (i in rec["tabs"])]
            wrong, total, runs = wrong + len(bad), total + len(rec["focus"]), runs + bool(bad)
    return wrong, total, runs


def _site_keys(page: str, w: int | None, h: int | None) -> list[str]:
    doc = ac.parse_html((SITE / page).read_text(encoding="utf-8"))
    if w is not None:
        ac.apply_sheets(doc.root, ac.page_sheet_rules(SITE, page, doc)[0], w, h)
    seen: dict[str, int] = {}
    place: dict[int, str] = {}
    for n in doc.root.walk():
        if n.tag != "#document":
            place[id(n)] = f"{n.tag}:{seen.get(n.tag, 0)}"
            seen[n.tag] = seen.get(n.tag, 0) + 1
    return [place[id(n)] for n in ac.tab_order(doc.root)]


# ---------------------------------------------------------------- the record itself

def test_record_is_complete():
    assert DATA["chromium"].startswith("159.")
    assert SIZES == [(1280, 720), (390, 844)] == [tuple(s) for s in ac.SHEET_WIDTHS]
    assert len(CASES) == DATA["hand"] + DATA["generated"] == 371
    assert all(c["chromium"][str(w)] is not None for c in CASES for w, _ in SIZES)
    assert sum(len(c["chromium"][str(w)]["focus"]) for c in CASES for w, _ in SIZES) == 2454
    assert sum(len(c["chromium"][str(w)]["tabs"]) for c in CASES for w, _ in SIZES) == 856
    assert len(DATA["site"]) >= 11 and all(set(v) == {"1280", "390", "sha256"} for v in DATA["site"].values())


def test_record_uses_only_what_the_checker_reads():
    """No recorded page leans on a rule the checker skips on purpose: every rule is read."""
    for c in CASES:
        doc = _doc(c["html"])
        for w, h in SIZES:
            assert ac.apply_sheets(doc.root, ac.page_sheet_rules(SITE, "x.html", doc)[0], w, h)["skipped"] == 0


def test_the_two_widths_differ_somewhere():
    """The media pages are there to tell the widths apart, and they do."""
    differ = [c["id"] for c in CASES if c["chromium"]["1280"]["tabs"] != c["chromium"]["390"]["tabs"]]
    assert len(differ) >= 20


# ---------------------------------------------------------------- replaying it

@pytest.mark.parametrize("case", HAND, ids=[c["id"] for c in HAND])
def test_hand_page_tab_order_matches_chromium(case):
    for w, h in SIZES:
        assert _order_at(case["html"], w, h) == case["chromium"][str(w)]["tabs"], (w, case["html"])


def test_generated_pages_tab_order_matches_chromium():
    bad = [(c["id"], w) for c in CASES[DATA["hand"]:] for w, h in SIZES
           if _order_at(c["html"], w, h) != c["chromium"][str(w)]["tabs"]]
    assert bad == []


def test_every_element_answer_matches_chromium():
    assert _score() == (0, 2454, 0)


def test_without_sheets_the_record_is_read_wrong():
    """What 0.5.328 did (no `apply_sheets`): 246 element answers wrong on 190 page-and-size runs."""
    assert _score(sheets=False) == (246, 2454, 190)


UNCHANGED = [p for p in sorted(DATA["site"]) if (SITE / p).is_file() and site_sha256(p) == DATA["site"][p]["sha256"]]


@pytest.mark.parametrize("page", sorted(DATA["site"]))
def test_site_page_tab_order_matches_chromium(page):
    if page not in UNCHANGED:
        pytest.skip(f"{page} or its stylesheet changed since the record; rerun tests/make_sheet_display_chromium.py")
    for w, h in SIZES:
        assert _site_keys(page, w, h) == DATA["site"][page][str(w)], (page, w)


def test_site_pages_read_wrong_without_sheets():
    """Before 0.5.329, 18 of the 24 site page-and-width Tab orders didn't match Chromium."""
    if len(UNCHANGED) != len(DATA["site"]):
        pytest.skip("a site page changed since the record")
    wrong = sum(_site_keys(p, None, None) != by[str(w)] for p, by in DATA["site"].items() for w, _ in SIZES)
    assert wrong == 18


def test_site_menu_button_only_on_a_phone():
    """`site.css`: `.menu{display:none}`, and `display:block` at 760 px and below."""
    doc = ac.parse_html((SITE / "mine.html").read_text(encoding="utf-8"))
    rules = ac.page_sheet_rules(SITE, "mine.html", doc)[0]
    got = {}
    for w, h in SIZES:
        ac.apply_sheets(doc.root, rules, w, h)
        got[w] = [n for n in ac.tab_order(doc.root) if "menu" in (n.get("class") or "").split()]
    assert got[1280] == [] and len(got[390]) == 1


# ---------------------------------------------------------------- the cascade

def _one(html: str, w: int = 1280, h: int = 720) -> list[str]:
    return [i for i in _order_at(html, w, h) if i.startswith("t")]


LINK = '<div class="h" id="w1"{a}><a href="#" id="t1">x</a></div>'


@pytest.mark.parametrize("css,attrs,shown", [
    (".h{display:none}", ' class="h"', False),
    (".h{display:none}", ' class="h" style="display:block"', True),           # style beats a sheet
    (".h{display:none !important}", ' class="h" style="display:block"', False),  # a sheet's !important beats style
    (".h{display:block !important}", ' class="h" style="display:none !important"', False),  # style's !important first
    ("#w1{display:block}.h{display:none}", ' class="h"', True),               # specificity before order
    (".h{display:block}.h{display:none}", ' class="h"', False),               # then the later rule
    (".h{display:none}.h{display:block}", ' class="h"', True),
    (".s{display:block}", ' hidden class="s"', True),                         # a sheet shows `hidden`
    ("dialog{display:block}", "", True),
    (".h{display:none}", ' class="h" style="display:revert"', True),          # `revert` in style skips the sheet
    (".h{display:none}", ' class="h" style="display:revert-layer"', False),   # `revert-layer` goes back to it
    (".h{display:revert}", ' class="h" hidden style="display:revert-layer"', True),
])
def test_cascade_order(css, attrs, shown):
    tag = "dialog" if css.startswith("dialog") else "div"
    html = f'<style>{css}</style><{tag} id="w1"{attrs}><a href="#" id="t1">x</a></{tag}>'
    assert (_one(html) == ["t1"]) == shown


def test_declared_display_without_sheets_is_inline_display():
    """With no `apply_sheets` call, `declared_display` is `aria_check.inline_display` for every
    element of this record and the 0.5.328 one, so `display-v1` is unchanged."""
    for path in ("sheet_display_chromium.json", "display_tab_stops_chromium.json"):
        for c in json.loads((TESTS / path).read_text(encoding="utf-8"))["cases"]:
            for n in _doc(c["html"]).root.walk():
                if n.tag != "#document":
                    assert ac.declared_display(n) == ar.inline_display(n)
                    assert ac._box_display(n) == ar.box_display(n)


def test_display_decl_is_inline_displays_reading():
    assert ar.display_decl("display:none !important;display:block") == ("none", True)
    assert ar.display_decl("display:none;display:bogus") == ("none", False)
    assert ar.display_decl("color:red") == (None, False)
    assert ar.display_decl("") == (None, False)


def test_apply_sheets_replaces_the_last_call():
    doc = _doc("<style>@media(max-width:760px){.h{display:none}}</style>" + LINK.format(a=""))
    rules = ac.page_sheet_rules(SITE, "x.html", doc)[0]
    div = next(n for n in doc.root.walk() if n.get("id") == "w1")
    ac.apply_sheets(doc.root, rules, 390, 844)
    assert div.sheet == ("none", False)
    ac.apply_sheets(doc.root, rules, 1280, 720)
    assert div.sheet is None
    ac.apply_sheets(doc.root, rules, 390, 844)
    ac.apply_sheets(doc.root, [])
    assert div.sheet is None


# ---------------------------------------------------------------- media

@pytest.mark.parametrize("media,w,want", [
    ("", 1280, True), ("@media(max-width:760px)", 390, True), ("@media(max-width:760px)", 1280, False),
    ("@media (min-width: 800px)", 1280, True), ("@media screen and (max-width:620px)", 390, True),
    ("@media print", 390, False), ("@media not print", 390, True), ("@media only screen", 390, True),
    ("@media print,(max-width:600px)", 390, True), ("@media(max-width:48em)", 768, True),
    ("@media(max-width:48em)", 769, False), ("@media(max-width:390px)", 390, True),
    ("@media(max-width:389px)", 390, False), ("@media(orientation:portrait)", 390, True),
    ("@media(orientation:portrait)", 1280, False), ("@media(prefers-reduced-motion:reduce)", 390, False),
    ("@media(prefers-reduced-motion:no-preference)", 390, True), ("@media(forced-colors:active)", 390, False),
    ("@media(prefers-color-scheme:light)", 390, True), ("@media(max-width:900px) @media(min-width:500px)", 390, False),
    ("@media(max-width:900px) @media(min-width:300px)", 390, True), ("(max-width:600px)", 390, True),
    ("@media (width: 390px)", 390, True),
])
def test_media_applies(media, w, want):
    assert ac.media_applies(media, w, 844 if w < 1000 else 720) is want


@pytest.mark.parametrize("media", ["@supports (display:grid)", "@layer base", "@media(hover:hover)",
                                   "@media(width <= 600px)", "@media(max-width:60vw)", "@media tv and (color)",
                                   "@media(max-width:760px) @supports (gap:1px)"])
def test_media_not_read(media):
    assert ac.media_applies(media, 390, 844) is None


def test_media_attribute_and_template_and_page_order(tmp_path):
    (tmp_path / "a.css").write_text(".h{display:block}", "utf-8")
    html = ('<!DOCTYPE html><html><head><style>.h{display:none}</style><link rel="stylesheet" href="a.css">'
            '<style media="print">.g{display:none}</style></head><body><template><style>.k{display:none}'
            '</style></template></body></html>')
    doc = ac.parse_html(html)
    rules, missing = ac.page_sheet_rules(tmp_path, "p.html", doc)
    assert [(r.selector, r.media) for r in rules] == [(".h", ""), (".h", ""), (".g", "@media print")]
    assert missing == []
    doc = ac.parse_html('<link rel="stylesheet" href="https://cdn.example/x.css"><link rel="stylesheet" href="nope.css">')
    assert ac.page_sheet_rules(tmp_path, "p.html", doc)[1] == ["https://cdn.example/x.css", "nope.css"]


# ---------------------------------------------------------------- selectors

@pytest.mark.parametrize("sel", [".a + .b", ".a ~ .b", ":not(.a)", ":is(.a)", "li:nth-child(2)", ":has(a)",
                                 "[a~=b]", "[a^=b]", "[a|=b]", "[a=b i]", "input:checked", "button:disabled",
                                 ".a\\:b", "> .a", ".a >", ""])
def test_selectors_not_read(sel):
    assert ac._display_selector(sel) is None


@pytest.mark.parametrize("sel", ["a:hover", ".x:focus .y", ".m:focus-within", "a:visited", "a:active",
                                 ".x:focus-visible", "a::before", ".a .b::after"])
def test_selectors_never_at_rest(sel):
    assert ac._display_selector(sel) == "never"


@pytest.mark.parametrize("sel,spec", [("a", (0, 0, 1)), (".a", (0, 1, 0)), ("#a", (1, 0, 0)),
                                      ("div.a.b", (0, 2, 1)), (":root .a", (0, 2, 0)),
                                      ('[data-z="c d"]', (0, 1, 0)), (".p > a:first-child", (0, 2, 1))])
def test_selector_specificity(sel, spec):
    assert ac._display_selector(sel)[1] == spec


def test_skipped_rules_are_counted():
    doc = _doc("<style>.a+.b{display:none}@supports (x:y){.c{display:none}}a:hover{display:none}"
               ".d{color:red}.e{display:none}</style>")
    got = ac.apply_sheets(doc.root, ac.page_sheet_rules(SITE, "x.html", doc)[0])
    assert got == {"read": 1, "skipped": 2, "visibility_read": 0, "visibility_skipped": 0}  # 0.5.331


def test_comment_is_a_gap_in_display_but_not_in_the_old_decls():
    """`dis/**/play` is no `display` to Chromium (record page p12); `parse_css`'s `decls`, which the
    colour and focus checks read, are exactly what they were (comments dropped)."""
    r = ac.parse_css(".k{dis/**/play:none;col/**/or:red}")[0]
    assert ar.display_decl(r.raw) == (None, False)
    assert r.decls == {"display": "none", "color": "red"}


# ---------------------------------------------------------------- the real site

def test_the_real_site_report_is_unchanged_in_shape():
    report = ac.check_site()
    assert report["ok"], [c for c in report["checks"] if c["status"] == "fail"]
    assert not any("px wide)" in c["detail"] for c in report["checks"])


def test_a_finding_at_one_width_says_which(tmp_path):
    (tmp_path / "s.css").write_text("@media(max-width:600px){.skip{display:none}}", "utf-8")
    page = ('<!DOCTYPE html><html lang="en"><head><title>t</title><link rel="stylesheet" href="s.css"></head>'
            '<body><a class="skip" href="#m">Skip</a><header><nav><a href="/">Home</a></nav></header>'
            '<main id="m"><h1>x</h1></main></body></html>')
    (tmp_path / "index.html").write_text(page, "utf-8")
    (tmp_path / "other.html").write_text(page, "utf-8")
    report = ac.check_site(tmp_path, owner_pages=())
    skip = [c["detail"] for c in report["checks"] if c["name"] == "skip-link" and c["page"] == "other.html"]
    assert len(skip) == 1 and skip[0].endswith("(at 390 px wide)")


# ---------------------------------------------------------------- deliberate breaks get caught

def _break_importance(monkeypatch):
    real = ar.display_decl
    monkeypatch.setattr(ar, "display_decl", lambda t: (real(t)[0], False))


def _break_specificity(monkeypatch):
    real = ac._display_selector
    monkeypatch.setattr(ac, "_display_selector", lambda s: r if (r := real(s)) in (None, "never") else (r[0], (0, 0, 0)))


def _break_media(monkeypatch):
    monkeypatch.setattr(ac, "media_applies", lambda m, w, h: True)


def _break_revert_layer(monkeypatch):
    real = ac.declared_display
    monkeypatch.setattr(ac, "declared_display", lambda n: "revert-layer" if ar.inline_display(n) == "revert-layer" else real(n))


def _break_child(monkeypatch):
    real = ac._display_selector
    monkeypatch.setattr(ac, "_display_selector", lambda s: real(s.replace(">", " ")))


def _break_pseudo(monkeypatch):
    real = ac._matches_need
    monkeypatch.setattr(ac, "_matches_need", lambda n, need: real(n, {**need, "pseudo": []}))


def _break_hidden(monkeypatch):
    real = ac.declared_display
    monkeypatch.setattr(ac, "declared_display", lambda n: real(n) if n.get("hidden") is None else ar.inline_display(n))


def _break_never(monkeypatch):
    real = ac._display_selector
    monkeypatch.setattr(ac, "_display_selector", lambda s: real(s.split(":")[0] or "*") if real(s) == "never" else real(s))


def _break_comment(monkeypatch):
    real = ac.parse_css
    monkeypatch.setattr(ac, "parse_css", lambda css, media="": real(css.replace("/**/", ""), media))


@pytest.mark.parametrize("breaker", [_break_importance, _break_specificity, _break_media, _break_revert_layer,
                                     _break_child, _break_pseudo, _break_hidden, _break_never, _break_comment])
def test_the_record_catches_a_break(monkeypatch, breaker):
    breaker(monkeypatch)
    assert _score()[0] > 0
