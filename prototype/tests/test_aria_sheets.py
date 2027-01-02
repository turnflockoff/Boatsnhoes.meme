"""Tests for `aria-v27`: stylesheets read in the accessibility tree, the way Chromium reads them.

0.5.329 to 0.5.334 wrote down that "`aria_check` still reads no stylesheets (only `a11y_check`
does, for the Tab order)". The record is `tests/sheet_ax_chromium.json`, written by
`tests/make_sheet_ax_chromium.py` in Chromium 159: 339 pages (39 by hand, 300 from a fixed seed),
each opened at 1280 x 720 and at 390 x 844, 2,287 elements with an id per width, each with
Chromium's role, name and parent. The answer key comes from those recorded answers only, not from
the checker. See the 0.5.335 BUILD-LOG entry."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

TESTS = Path(__file__).parent
ROOT = TESTS.parent.parent
RECORD = TESTS / "sheet_ax_chromium.json"
DATA = json.loads(RECORD.read_text(encoding="utf-8"))
PLAIN = ("none", "generic", "SvgRoot")   # what the checker reads as None
SAME = {"image": "img"}                  # Chromium's name for the ARIA role img
WIDTHS = [w for w, _h in ac.SHEET_WIDTHS]

sys.path.insert(0, str(TESTS))
try:
    import make_sheet_ax_chromium as gen
finally:
    sys.path.remove(str(TESTS))


def _doc(case):
    return ac.parse_html(gen.page(case["css"], case["html"]))


def _rules(doc):
    rules, missing = ac.page_sheet_rules(TESTS, "x.html", doc)
    assert missing == []
    return rules


def _want(role: str) -> str | None:
    return None if role in PLAIN else SAME.get(role, role)


def _box_item(n) -> bool:
    """A `display` that makes a box other than an `<li>` a list item (`list-item`, or `inherit`
    from an `<li>`): written down, not modelled, in 0.5.335; read since 0.5.336 (`aria-v28`,
    `tests/test_aria_list_item_box.py`)."""
    return n.tag != "li" and "list-item" in ar.box_display(n).split()


def _not_modelled(n) -> bool:
    """Nothing in this record is left written down, not modelled, since 0.5.336."""
    return False


def _elements(cases=None, sheets: bool = True):
    """(case id, width, element id, element, what the checker says Chromium shows, Chromium's role)
    for every element with an id (but `L`) on every page at both widths, sheets applied or not."""
    for case in cases if cases is not None else DATA["cases"]:
        doc = _doc(case)
        rules = _rules(doc) if sheets else []
        for w, h in ac.SHEET_WIDTHS:
            ac.apply_sheets(doc.root, rules, w, h)
            nodes = list(doc.root.walk())[1:]
            ids = ar.index(nodes)[0]
            taken = ar.owns_graph(nodes, ids)[0]
            roles = case["chromium"][str(w)]["roles"]
            for n in nodes:
                eid = n.attrs.get("id")
                if eid and eid != "L":
                    seen = None if ar.screen_hidden(n) else ar.chromium_role(n, ids, taken)
                    yield case["id"], w, eid, n, seen, roles[eid]


def _off(cases=None, sheets: bool = True) -> list:
    return [(c, w, e, n.tag, role) for c, w, e, n, seen, role in _elements(cases, sheets)
            if not _not_modelled(n) and seen != _want(role)]


def _hand(css: str, html: str, eid: str = "t1", width: int = 1280) -> str:
    case = next(c for c in DATA["cases"][:DATA["hand"]] if (c["css"], c["html"]) == (css, html))
    return case["chromium"][str(width)]["roles"][eid]


# ------------------------------------------------------------------ the record itself

def test_record_is_whole_and_from_chromium():
    assert DATA["generator"] == "tests/make_sheet_ax_chromium.py"
    assert DATA["chromium"].startswith("159.")
    assert DATA["seed"] == gen.SEED
    assert DATA["widths"] == WIDTHS == [1280, 390]
    assert [w for w, _h in gen.WIDTHS] == WIDTHS
    assert len(DATA["cases"]) == DATA["hand"] + DATA["generated"] == 339
    assert DATA["hand"] == len(gen.HAND) == 39
    assert all(c["chromium"] is not None for c in DATA["cases"])
    for w in WIDTHS:
        assert sum(len(c["chromium"][str(w)]["roles"]) for c in DATA["cases"]) == 2287


def test_record_pages_are_the_generators_pages():
    assert [(c["css"], c["html"]) for c in DATA["cases"]] == gen.cases()


def test_generator_is_repeatable_and_seeded():
    assert gen.generated() == gen.generated()
    assert gen.generated(27001, 20) == gen.generated(27001, 20)
    assert gen.generated(27001, 20) != gen.generated(27002, 20)
    assert gen.cases(27001, 5, hand=False) == gen.generated(27001, 5)


def test_record_uses_what_it_is_about():
    """The generated pages lean on what this pass reads: both properties, `!important`, `@media`
    at each width and for print, every kind of selector, `hidden` and `style` against a sheet."""
    gen_cases = DATA["cases"][DATA["hand"]:]
    css = " ".join(c["css"] for c in gen_cases)
    html = " ".join(c["html"] for c in gen_cases)
    for bit in ("display:none", "display:block", "display:revert-layer", "visibility:hidden",
                "visibility:visible", "!important", "@media (max-width: 760px)",
                "@media (min-width: 761px)", "@media print", "[hidden]", " > ", "#t", "div."):
        assert bit in css, bit
    for bit in (" hidden ", 'style="display:block"', 'style="visibility:hidden"', "<nav", "<ul"):
        assert bit in html, bit


def test_widths_differ_somewhere():
    """`@media` really decides per window in the record, not only in the hand pages."""
    differ = [c["id"] for c in DATA["cases"][DATA["hand"]:]
              if c["chromium"]["1280"]["roles"] != c["chromium"]["390"]["roles"]]
    assert len(differ) >= 20


def test_parser_builds_chromiums_page():
    for case in DATA["cases"]:
        for w in WIDTHS:
            parents = case["chromium"][str(w)]["parents"]
            for n in list(_doc(case).root.walk())[1:]:
                eid = n.attrs.get("id")
                if eid is None:
                    continue
                up = next((a.attrs.get("id") for a in ar._ancestors(n) if a.tag not in ("body", "html", "head")), None)
                assert up == parents[eid], (case["id"], w, eid)


def test_record_holds_the_cases_that_matter():
    """Chromium's own answers (not the checker's), for pages written by hand."""
    # a sheet hides like `style`, with what the element holds
    assert _hand('.x{display:none}', '<div class="x" id="h1"><p id="t1">x</p></div>') == "none"
    assert _hand('.x{visibility:hidden}', '<div class="x" id="h1"><p id="t1">x</p></div>') == "none"
    assert _hand('.x{visibility:hidden} .y{visibility:visible}', '<div class="x" id="h1"><p class="y" id="t1">x</p></div>') == "paragraph"
    assert _hand('.x{display:none} .y{display:block}', '<div class="x" id="h1"><p class="y" id="t1">x</p></div>') == "none"
    # this site's phone menu
    menu = ('.menu{display:none} @media(max-width:760px){.menu{display:block}.links{display:none}.links.open{display:flex}}',
            '<nav id="h1"><button class="menu" id="t1">Menu</button><ul class="links" id="t2"><li id="t3"><a href="#" id="t4">a</a></li></ul></nav>')
    assert [_hand(*menu, e, 1280) for e in ("t1", "t2", "t4")] == ["none", "list", "link"]
    assert [_hand(*menu, e, 390) for e in ("t1", "t2", "t4")] == ["button", "none", "none"]
    assert _hand('@media print{.x{display:none}}', '<p class="x" id="t1">x</p>') == "paragraph"
    # the order between `style` and a sheet
    assert _hand('.x{display:none}', '<p class="x" style="display:block" id="t1">x</p>') == "paragraph"
    assert _hand('.x{display:none !important}', '<p class="x" style="display:block" id="t1">x</p>') == "none"
    assert _hand('.x{display:block !important}', '<p class="x" style="display:none" id="t1">x</p>') == "paragraph"
    assert _hand('.x{display:none !important}', '<p class="x" style="display:block !important" id="t1">x</p>') == "paragraph"
    assert _hand('.x{display:none}', '<p class="x" style="display:revert-layer" id="t1">x</p>') == "none"
    assert _hand('.x{display:none}', '<p class="x" style="display:revert" id="t1">x</p>') == "paragraph"
    assert _hand('.x{visibility:hidden}', '<p class="x" style="visibility:revert-layer" id="t1">x</p>') == "none"
    # between sheet rules: specificity, then order
    assert _hand('#t1{display:none} .x{display:block}', '<p class="x" id="t1">x</p>') == "none"
    assert _hand('.x{display:block} p{display:none}', '<p class="x" id="t1">x</p>') == "paragraph"
    assert _hand('.x{display:block} .x{display:none}', '<p class="x" id="t1">x</p>') == "none"
    assert _hand('.x{display:none !important} #t1{display:block}', '<p class="x" id="t1">x</p>') == "none"
    # `hidden`, a closed dialog against a sheet
    assert _hand('.x{display:block}', '<p class="x" hidden id="t1">x</p>') == "paragraph"
    assert _hand('[hidden]{display:none !important} .x{display:block}', '<p class="x" hidden id="t1">x</p>') == "none"
    assert _hand('.x{display:revert}', '<p class="x" hidden id="t1">x</p>') == "paragraph"
    assert _hand('.x{display:revert-layer}', '<p class="x" hidden id="t1">x</p>') == "none"
    assert _hand('dialog{display:block}', '<dialog id="t1"><p id="t2">x</p></dialog>') == "dialog"
    assert _hand('dialog{display:revert}', '<dialog id="t1"><p id="t2">x</p></dialog>') == "none"


def test_box_items_written_down_in_0_5_335_now_match():
    """A box made a list item by `display`: Chromium's answer is pinned (in `style` as in a sheet),
    so a new recording that changes it shows up here. 0.5.335 left these five as the record's only
    gap (the checker read no role); `aria-v28` reads them as Chromium does."""
    assert _hand('', '<ul id="h1"><li id="t1"><div style="display:inherit" id="t2">x</div></li></ul>', "t2") == "listitem"
    assert _hand('.x{display:list-item}', '<ul id="h1"><div class="x" id="t1">x</div></ul>') == "listitem"
    boxes = [(c, w, e, role, seen) for c, w, e, n, seen, role in _elements() if _box_item(n)]
    assert len(boxes) == 5   # p327 only at 1280 px, where its `@media` applies
    assert {(role, seen) for *_r, role, seen in boxes} == {("listitem", "listitem")}


# ------------------------------------------------------------------ the checker against the record

def test_checker_matches_chromium_on_every_element_at_both_widths():
    assert _off() == []


def test_checker_covers_the_whole_record():
    count = sum(1 for _c, _w, _e, n, *_r in _elements() if not _not_modelled(n))
    assert count == 2 * (2287 - 339)   # every page's `L` (the five gaps 0.5.335 left are read since 0.5.336)


def test_0_5_334_reading_gets_many_wrong():
    """With no sheets read (0.5.334's `aria_check`), the same record has 367 elements wrong."""
    off = _off(sheets=False)
    assert len(off) == 367
    assert len({c for c, *_ in off}) == 114
    assert ("p0", 1280, "t1", "p", "none") in off   # `.x{display:none}` kept what the box held
    assert ("p7", 390, "t4", "a", "none") in off     # the closed phone menu's link kept


def test_one_width_alone_is_not_enough():
    """Reading the sheets at the laptop width only (and using that answer for the phone) is wrong
    on the phone for the pages whose `@media` changes what is shown."""
    wrong = []
    for case in DATA["cases"]:
        doc = _doc(case)
        ac.apply_sheets(doc.root, _rules(doc), 1280, 720)
        nodes = list(doc.root.walk())[1:]
        ids = ar.index(nodes)[0]
        taken = ar.owns_graph(nodes, ids)[0]
        for n in nodes:
            eid = n.attrs.get("id")
            if eid and eid != "L" and not _not_modelled(n):
                seen = None if ar.screen_hidden(n) else ar.chromium_role(n, ids, taken)
                if seen != _want(case["chromium"]["390"]["roles"][eid]):
                    wrong.append((case["id"], eid))
    assert len(wrong) >= 20


# ------------------------------------------------------------------ the pieces

@pytest.mark.parametrize("style,sheet,want", [
    ((None, False), None, None),
    (("none", False), None, "none"),
    ((None, False), ("none", False), "none"),
    (("block", False), ("none", False), "block"),
    (("block", False), ("none", True), "none"),
    (("block", True), ("none", True), "block"),
    (("none", True), ("block", False), "none"),
    (("revert-layer", False), ("none", False), "none"),
    (("revert-layer", True), ("none", False), "none"),
    (("revert", False), ("none", False), "revert"),
    (("revert-layer", False), None, "revert-layer"),
])
def test_cascade(style, sheet, want):
    assert ar.cascade(style, sheet) == want


def test_a11y_check_uses_the_same_cascade():
    assert ac._declared is ar.cascade


def test_no_sheets_means_exactly_the_style_attribute():
    """With no sheet values on the elements (a page parsed and never given `apply_sheets`, or
    one given it with no rules), `author_display` is `inline_display` and `declared_visibility`
    reads `style` alone: every earlier record keeps its answers."""
    for case in DATA["cases"]:
        doc = _doc(case)
        for applied in (False, True):
            if applied:
                ac.apply_sheets(doc.root, [], 390, 844)
            for n in list(doc.root.walk())[1:]:
                assert ar.author_display(n) == ar.inline_display(n)
                assert ar.cascade(ar.visibility_decl(n.attrs.get("style") or ""), None) == \
                    ar.visibility_decl(n.attrs.get("style") or "")[0]


def _page(css: str, body: str):
    doc = ac.parse_html(f'<!DOCTYPE html><html lang="en"><head><title>t</title><style>{css}</style></head><body>{body}</body></html>')
    return doc, _rules(doc)


def test_check_page_sheets_marks_a_finding_only_one_width_has():
    doc, rules = _page("@media(max-width:760px){.x{display:none}}",
                       '<div role="list"><span role="listitem" class="x">a</span></div>')
    found = ar.check_page_sheets(doc, rules)
    assert len(found) == 1 and found[0].endswith("(at 390 px wide)")
    assert 'role="list" holds no "listitem"' in found[0]
    doc, rules = _page(".x{display:none}", '<div role="list"><span role="listitem" class="x">a</span></div>')
    found = ar.check_page_sheets(doc, rules)
    assert len(found) == 1 and "px wide" not in found[0]   # both widths: once, unmarked
    doc, rules = _page(".y{display:none}", '<div role="list"><span role="listitem" class="x">a</span></div>')
    assert ar.check_page_sheets(doc, rules) == []


def test_check_page_sheets_leaves_no_sheet_values_behind():
    doc, rules = _page(".x{display:none;visibility:hidden}", '<p class="x">a</p>')
    ar.check_page_sheets(doc, rules)
    for n in doc.root.walk():
        assert n.sheet is None and n.sheet_vis is None


def test_a11y_site_check_reads_sheets_for_aria(tmp_path):
    """`a11y_check`'s page check already applies the sheets at both widths around `check_html`, so
    its `aria` findings follow them too."""
    (tmp_path / "index.html").write_text(
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>t</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<style>@media(max-width:760px){.x{display:none}}</style></head><body><main>'
        '<div role="list"><span role="listitem" class="x">a</span></div></main></body></html>', "utf-8")
    data = ac.check_site(tmp_path, owner_pages=())
    aria = [c["detail"] for c in data["checks"] if c["name"] == "aria"]
    assert len(aria) == 1 and aria[0].endswith("(at 390 px wide)")


# ------------------------------------------------------------------ the command line

def test_cli_reads_a_local_stylesheet_and_notes_a_remote_one(tmp_path, capsys):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "s.css").write_text("@media(max-width:760px){.x{display:none}}", "utf-8")
    page = tmp_path / "p.html"
    page.write_text('<!DOCTYPE html><html lang="en"><head><title>t</title>'
                    '<link rel="stylesheet" href="/assets/s.css">'
                    '<link rel="stylesheet" href="https://cdn.example/x.css"></head><body>'
                    '<div role="list"><span role="listitem" class="x">a</span></div></body></html>', "utf-8")
    assert ar.main([str(page)]) == 1
    out, err = capsys.readouterr()
    assert out.count("\n") == 1 and out.rstrip().endswith("(at 390 px wide)")
    assert "stylesheet 'https://cdn.example/x.css' isn't a local file, not read" in err
    (tmp_path / "assets" / "s.css").write_text(".y{display:none}", "utf-8")
    assert ar.main([str(page)]) == 0
    assert capsys.readouterr().out.strip() == f"{page}: ok"


def test_cli_unreadable_page_is_a_usage_error(tmp_path, capsys):
    assert ar.main([str(tmp_path / "missing.html")]) == 2
    assert "can't read it" in capsys.readouterr().err


def test_cli_help_names_this_pass(capsys):
    with pytest.raises(SystemExit):
        ar.main(["--help"])
    assert "aria-v27" in capsys.readouterr().out


# ------------------------------------------------------------------ the real site

SITE_PAGES = sorted(p.name for p in ROOT.glob("*.html"))


@pytest.mark.parametrize("name", SITE_PAGES)
def test_real_site_gets_the_same_answer(name):
    """The site's sheets hide the phone menu at one width and the Menu button at the other, but no
    `aria_check` finding depends on either, so every page's findings are what 0.5.334 printed."""
    doc = ac.parse_html((ROOT / name).read_text(encoding="utf-8"))
    rules = ac.page_sheet_rules(ROOT, name, doc)[0]
    assert ar.check_page_sheets(doc, rules) == ar.check_nodes(list(doc.root.walk())[1:])


def test_real_site_menu_is_read_per_width():
    """On a subpage the Menu button is out of the tree on a laptop and the menu links are out of it
    on a phone, as Chromium shows them."""
    name = "mine.html"
    doc = ac.parse_html((ROOT / name).read_text(encoding="utf-8"))
    rules = ac.page_sheet_rules(ROOT, name, doc)[0]
    nodes = list(doc.root.walk())[1:]
    menu = next(n for n in nodes if "menu" in (n.attrs.get("class") or "").split())
    links = next(n for n in nodes if "links" in (n.attrs.get("class") or "").split())
    ac.apply_sheets(doc.root, rules, 1280, 720)
    assert ar.screen_hidden(menu) and not ar.screen_hidden(links)
    ac.apply_sheets(doc.root, rules, 390, 844)
    assert not ar.screen_hidden(menu) and ar.screen_hidden(links)
    ac.apply_sheets(doc.root, [], 1280, 720)
    assert not ar.screen_hidden(menu) and not ar.screen_hidden(links)
