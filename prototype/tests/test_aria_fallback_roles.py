"""Tests for `aria-v10`: a `role` attribute with more than one word (`role="listitem button"`) is
read the way Chromium reads it, by every check; and `charref-v1`: the page reader keeps a
character reference to a control character or a noncharacter (`&#11;`), as browsers do.

Chromium splits `role` at ASCII whitespace (a vertical tab included; a comma or a no-break space
doesn't split) and takes the first word it knows, in any case, that fits: it passes over made-up
words, abstract roles, axe-core's `text`, a `region` or `form` with no name, and a list item,
option or tree item outside its container (then the next word, not plain text). Until 0.5.308
only the first check (`aria-v1`, "give exactly one") looked past the first word; every other
check read the whole attribute as one word, the way axe-core does, so `role="foo list"` holding
a list item got "must sit inside list", and an empty `role="tablist x"` wasn't told it's empty.
`tests/fallback_roles_chromium.json` (written by `tests/make_fallback_roles_chromium.py`) records
Chromium 159's role for every element on 426 small pages. See the 0.5.308 BUILD-LOG entry."""
from __future__ import annotations

import html as html_mod
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

RECORD = Path(__file__).with_name("fallback_roles_chromium.json")
MAKER = Path(__file__).with_name("make_fallback_roles_chromium.py")
PROTO = Path(__file__).resolve().parents[1]
SITE = PROTO.parent
# Chromium's name for a role where it differs from the word the page writes
CHROMIUM_NAME = {"img": "image", "directory": "list"}


def _nodes(html: str) -> list:
    return list(ac.parse_html(f"<!DOCTYPE html><html><body>{html}</body></html>").root.walk())[1:]


def _page(html: str):
    nodes = _nodes(html)
    ids, owners = ar.index(nodes)
    taken, _p = ar.owns_graph(nodes, ids)
    return nodes, ids, owners, taken


def _all(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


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


# ------------------------------------------------------------------ the recorded Chromium answers

@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD.read_text("utf-8"))


@pytest.fixture(scope="module")
def pages(record):
    return [(case, *_page(case["html"])) for case in record["cases"]]


def test_the_record_says_what_made_it(record):
    assert record["generator"] == "tests/make_fallback_roles_chromium.py"
    assert record["chromium"].startswith("159.")
    assert record["hand"] == 26 and record["generated"] == 400
    assert len(record["cases"]) == 426
    assert all(c["chromium"] is not None for c in record["cases"])   # Chromium answered every page


def test_the_record_is_what_the_maker_writes_today(record):
    spec = importlib.util.spec_from_file_location("make_fallback_roles_chromium", MAKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert [c["html"] for c in record["cases"]] == mod.cases()


def test_the_checker_builds_every_recorded_page_the_way_chromium_does(pages):
    for case, nodes, ids, _o, _t in pages:
        mine = {n.attrs["id"]: (n.parent.attrs.get("id") if n.parent is not None else None)
                for n in nodes if "id" in n.attrs}
        assert mine == case["chromium"]["parents"], case["html"]


def test_the_checker_reads_every_role_attribute_as_chromium_s_dom_holds_it(pages):
    """`charref-v1`: before 0.5.308, 232 of these 426 pages held a role written with `&#11;`
    that Python's `html.unescape` dropped, so `treeitem&#11;text` was one word here."""
    n = 0
    for case, nodes, ids, _o, _t in pages:
        for eid, written in case["chromium"]["role_attrs"].items():
            assert ids[eid].attrs["role"] == written, (case["html"], eid)
            n += 1
    assert n == 2691


def test_every_recorded_element_with_a_role_gets_the_role_chromium_gives_it(pages):
    n = 0
    for case, nodes, ids, _o, taken in pages:
        for eid, want in case["chromium"]["roles"].items():
            if "role" in ids[eid].attrs:
                assert _chromium_says(ids[eid], ids, taken) == want, (case["html"], eid, want)
                n += 1
    assert n == 2691


def test_the_checks_own_reading_agrees_with_chromium_except_on_dpub_roles(pages):
    """`_ax_role`, the role the structure checks use, against Chromium for every element (with
    a role or not). The structure checks read `doc-*` roles as no role (axe-core's choice since
    `aria-v2`, the same for one word as for several); those 37 are the only differences."""
    same = {"image": {"img", "image"}, "list": {"list", "directory"}}
    dpub, n = 0, 0
    for case, nodes, ids, _o, taken in pages:
        for eid, want in case["chromium"]["roles"].items():
            v = ids[eid]
            got = ar._ax_role(v, ids, taken)
            if want in ("none", "generic"):
                ok = got is None
            elif got is None and "role" not in v.attrs:
                continue   # a tag this checker gives no role (`<span id="lbl">`, `<section>`)
            else:
                ok = got in same.get(want, {want})
            n += 1
            if not ok:
                assert want.startswith("doc-"), (case["html"], eid, want, got)
                dpub += 1
    assert dpub == 37 and n > 3000


def test_the_record_holds_the_cases_that_matter(pages):
    later = orphan_next = unnamed = glued = vtab = 0
    for case, nodes, ids, _o, taken in pages:
        for eid in case["chromium"]["role_attrs"]:
            v = ids[eid]
            words = ar.role_words(v)
            pick = ar.role_pick(v, ids, taken)
            if len(words) > 1 and pick is not None and pick != words[0]:
                later += 1
            if ar.explicit_role(v) in ar._ITEM_HOME and ar.orphaned_item(v, ids, taken) \
                    and ar.fallback_after_orphan(v, ids, taken):
                orphan_next += 1
            if any(w in ("region", "form") and ar._skip_why(v, w) for w in words):
                unnamed += 1
            raw = v.attrs["role"]
            glued += "," in raw or "\xa0" in raw
            vtab += "\x0b" in raw
    # 490 took a later word, 194 dropped items took a later one, 239 passed an unnamed region or
    # form, 216 are glued by a comma or no-break space, 333 use a vertical tab
    assert later > 400 and orphan_next > 150 and unnamed > 200 and glued > 150 and vtab > 250


# ------------------------------------------------------------------ how Chromium splits and picks

@pytest.mark.parametrize("role,words", [
    ("foo list", ["foo", "list"]), ("Foo  LiSt", ["foo", "list"]), ("a\tb\nc\x0bd\x0ce\rf", list("abcdef")),
    ("toolbar,button", ["toolbar,button"]), ("\xa0button", ["\xa0button"]), ("", []), ("  ", []),
])
def test_role_words_split_where_chromium_splits(role, words):
    assert ar.role_words(_nodes(f'<div role="{role}">x</div>')[2]) == words


@pytest.mark.parametrize("word,known", [
    ("button", True), ("generic", True), ("directory", True), ("doc-chapter", True), ("img", True),
    ("text", False), ("widget", False), ("structure", False), ("doc-foo", False), ("foo", False),
])
def test_known_words(word, known):
    assert ar.known_word(word) is known


@pytest.mark.parametrize("html,pick", [
    ('<div id="x" role="foo list">a</div>', "list"), ('<div id="x" role="Foo LiSt">a</div>', "list"),
    ('<div id="x" role="widget button">a</div>', "button"), ('<div id="x" role="text button">a</div>', "button"),
    ('<div id="x" role="doc-foo button">a</div>', "button"), ('<div id="x" role="doc-chapter button">a</div>', "doc-chapter"),
    ('<div id="x" role="generic button">a</div>', "generic"), ('<div id="x" role="button generic">a</div>', "button"),
    ('<div id="x" role="directory button">a</div>', "directory"), ('<div id="x" role="foo bar">a</div>', None),
    ('<div id="x" role="toolbar,button">a</div>', None), ('<div id="x" role="foo&#11;button">a</div>', "button"),
    ('<div id="x" role="region button">a</div>', "button"), ('<div id="x" role="region button" aria-label="n">a</div>', "region"),
    ('<div id="x" role="form button" title="t">a</div>', "form"), ('<div id="x" role="form button" aria-label=" ">a</div>', "button"),
    ('<span id="l">n</span><div id="x" role="region button" aria-labelledby="l">a</div>', "region"),
    ('<div id="x" role="region button" aria-labelledby="missing">a</div>', "button"),
])
def test_role_pick(html, pick):
    _n, ids, _o, taken = _page(html)
    assert ar.role_pick(ids["x"], ids, taken) == pick


@pytest.mark.parametrize("html,role", [
    ('<main><div id="x" role="listitem button">a</div></main>', "button"),   # not in a list: next word
    ('<div role="list"><div id="x" role="listitem button">a</div></div>', "listitem"),
    ('<main><div id="x" role="listitem option">a</div></main>', None),       # both dropped: the tag's
    ('<div role="listbox"><div id="x" role="listitem option">a</div></div>', "option"),
    ('<main><section><div id="x" role="treeitem link">a</div></section></main>', "link"),
    ('<main><div id="x" role="listitem">a</div></main>', None),               # aria-v9, unchanged
    ('<div role="region list"><div id="x" role="listitem button">a</div></div>', "button"),   # region there
])
def test_an_item_chromium_drops_takes_the_next_word(html, role):
    _n, ids, _o, taken = _page(html)
    assert ar._ax_role(ids["x"], ids, taken) == role


@pytest.mark.parametrize("html,role", [
    ('<button id="x" role="foo none">a</button>', "button"),   # focus brings the tag's role back
    ('<button id="x" role="form none">a</button>', None),      # ... except after an unnamed form
    ('<button id="x" role="form none" aria-label="n">a</button>', "form"),
    ('<div id="x" role="region presentation" tabindex="0">a</div>', None),
    ('<h2 id="x" role="foo none" tabindex="0">a</h2>', "heading"),
    ('<li id="x" role="generic">a</li>', None), ('<button id="x" role="generic link">a</button>', None),
])
def test_none_and_generic(html, role):
    _n, ids, _o, taken = _page(html)
    assert ar.resolved_role(ids["x"], ids) == role


def test_a_table_read_through_its_fallback_holds_grid_cells():
    _n, ids, _o, _t = _page('<table role="foo grid"><tr><td id="x">a</td></tr></table>')
    assert ar.implicit_role(ids["x"], ids) == "gridcell"


# ------------------------------------------------------------------ what the checker says

def test_the_fallback_still_fails_and_names_chromium_s_word():
    said = _all('<div role="foo list" aria-label="s"><div role="listitem">a</div></div>')
    assert said == ["<div>: role='foo list' lists 2 roles; give exactly one (fallback roles confuse more screen "
                    "readers than they help); Chromium reads it as \"list\", passing over 'foo' (isn't a role "
                    "it knows)"]


@pytest.mark.parametrize("html,part", [
    ('<div role="widget tab">a</div>', "'widget' (is abstract)"),
    ('<div role="region list"></div>', "'region' (needs a name first)"),
    ('<div role="lsit list"></div>', "'lsit' (isn't a role it knows (did you mean 'list'?))"),
    ('<div role="LIST foo"></div>', 'Chromium reads it as "list"'),
])
def test_why_a_word_was_passed_over(html, part):
    assert any(part in s for s in _all(html)), _all(html)


@pytest.mark.parametrize("html,part", [
    ('<div role="foo checkbox" tabindex="0">a</div>', 'role="checkbox" needs aria-checked'),
    ('<div role="bogus button" tabindex="0" aria-checked="true">a</div>', 'aria-checked isn\'t supported on role "button"'),
    ('<div role="tablist x" aria-label="t"></div>', 'role="tablist" holds no "tab"'),
    ('<div role="foo grid" aria-label="g"><div role="foo"></div></div>', 'role="grid" holds no "rowgroup" or "row"'),
    ('<main><div role="listitem button" tabindex="0">a</div></main>',
     'must sit inside "list"; on its own, a screen reader can\'t tell what it belongs to (Chromium reads it as '
     '"button", the next word in its role)'),
    ('<div role="list"><section><div role="listitem link">a</div></section></div>',
     'so Chromium reads it as "link", the next word in its role, not a listitem'),
])
def test_problems_with_the_word_chromium_uses_are_named(html, part):
    assert any(part in s for s in _all(html)), _all(html)


@pytest.mark.parametrize("html,wrong", [
    ('<div role="foo list" aria-label="s"><div role="listitem">a</div></div>', "must sit inside"),
    ('<div role="list foo" aria-label="s"><div role="listitem">a</div></div>', "must sit inside"),
    ('<div role="region list"><div role="listitem">a</div></div>', "must sit inside"),
    ('<div role="foo list" aria-label="s"><div role="listitem">a</div></div>', "isn't an ARIA role"),
    ('<div role="foo list&#11;" aria-label="s"><div role="listitem">a</div></div>', "isn't an ARIA role"),
])
def test_no_message_chromium_contradicts(html, wrong):
    assert not any(wrong in s for s in _all(html)), _all(html)


@pytest.mark.parametrize("html,said", [   # one word: as before 0.5.308
    ('<div role="foo">a</div>', "<div>: role='foo' isn't an ARIA role; screen readers ignore it"),
    ('<div role="widget">a</div>', "<div>: role='widget' is an abstract role, for the ARIA spec only; pick a real one"),
    ('<div role="Button" tabindex="0">a</div>', "<div>: write the role in lowercase ('button')"),
])
def test_one_word_roles_say_what_they_said(html, said):
    assert said in _all(html)


def test_generic_is_named_as_a_browser_role():
    said = _all('<div role="generic">a</div>')
    assert len(said) == 1 and "is for browsers, not pages" in said[0] and "isn't an ARIA role" not in said[0]


# ------------------------------------------------------------------ `charref-v1`: the page reader

def test_python_drops_exactly_the_references_now_kept():
    dropped = {cp for cp in range(0x110000) if not 0xD800 <= cp <= 0xDFFF and html_mod.unescape(f"&#{cp};") == ""}
    assert dropped == set(ac._PY_DROPS) and len(dropped) == 94


@pytest.mark.parametrize("written,read", [
    ("a&#11;b", "a\x0bb"), ("a&#x0B;b", "a\x0bb"), ("&#1;", "\x01"), ("&#127;", "\x7f"), ("&#xFFFF;", "\uffff"),
    ("&#xFDD0;", "\ufdd0"), ("&#x10FFFF;", "\U0010ffff"), ("a&#11b", "a\x0bb"),
    # left to Python, which decodes these the way the standard does
    ("&#0;", "\ufffd"), ("&#x80;", "\u20ac"), ("&#13;", "\r"), ("&#xD800;", "\ufffd"), ("&#60;", "<"),
    ("&amp;#11;", "&#11;"), ("&#x110000;", "\ufffd"), ("&#9999999999;", "\ufffd"),
])
def test_references_are_read_as_browsers_read_them(written, read):
    nodes = _nodes(f'<div id="x" title="{written}">{written}</div>')
    assert nodes[2].attrs["title"] == read
    assert "".join(c for c in nodes[2].children if isinstance(c, str)) == read


def test_an_id_with_a_control_character_is_its_own_id():
    """A browser keeps `&#1;` in an id, so a label pointing at the id without it finds nothing,
    and two ids that differ only by it are two ids (0.5.307 passed the first and failed the second)."""
    broken = ac.parse_html('<!DOCTYPE html><html lang="en"><body><span id="tip&#1;">Tip</span>'
                           '<button aria-labelledby="tip">?</button></body></html>')
    ids = {n.attrs.get("id") for n in broken.root.walk() if n.attrs.get("id")}
    assert ids == {"tip\x01"}


def _findings_printed(tmp_path: Path, extra: str) -> str:
    site = tmp_path / "site"
    site.mkdir()
    page = (SITE / "mine.html").read_text("utf-8").replace('<main id="main">', '<main id="main">' + extra, 1)
    (site / "mine.html").write_text(page, "utf-8")
    r = subprocess.run([sys.executable, "-m", "app.a11y_check", "--root", str(site)], cwd=PROTO,
                       capture_output=True, text=True, timeout=120)
    return r.stdout


def test_findings_print_no_terminal_control_codes(tmp_path):
    """`charref-v1` keeps `&#27;` (ESC) in what a page says, so findings that quote the page go
    through `screen.say`: a page can't clear the screen or recolour the checker's output."""
    out = _findings_printed(tmp_path, '<div role="foo&#27;[2J list"><div role="listitem">a</div></div>'
                                      '<span id="a&#27;[31m">x</span><span id="a&#27;[31m">y</span>')
    assert "mine.html" in out and "lists 2 roles" in out and "used more than once" in out
    assert not any(ch in out for ch in "\x1b\x07\x9b")


def test_a_passed_over_word_is_quoted_safely():
    said = _all('<div role="foo&#27;[2J list"></div>')[0]
    assert "passing over 'foo\\x1b[2J'" in said and "\x1b" not in said


def test_the_a11y_printer_cleans_any_finding(monkeypatch, capsys):
    """The safety net itself: even a finding that quoted page text raw prints no control codes."""
    fake = {"ok": False, "counts": {"fail": 1}, "checks": [
        {"status": "fail", "name": "aria", "detail": "x.html: \x1b[2Jcleared \x9b31m \x07 \u202eevil"}]}
    monkeypatch.setattr(ac, "check_site", lambda *a, **k: fake)
    ac.main(["--root", str(SITE)])
    out = capsys.readouterr().out
    assert "cleared" in out and not any(ch in out for ch in "\x1b\x9b\x07\u202e")


def test_the_aria_printer_cleans_any_finding(monkeypatch, capsys, tmp_path):
    p = tmp_path / "p.html"
    p.write_text("<p>x</p>", "utf-8")
    monkeypatch.setattr(ar, "check_nodes", lambda nodes: ["\x1b[2Jcleared \x9b31m"])
    assert ar.main([str(p)]) == 1
    out = capsys.readouterr().out
    assert "cleared" in out and "\x1b" not in out and "\x9b" not in out


def test_aria_check_prints_no_terminal_control_codes(tmp_path):
    p = tmp_path / "p.html"
    p.write_text('<div role="foo&#27;[2J list"><div role="listitem">a</div></div>', "utf-8")
    r = subprocess.run([sys.executable, "-m", "app.aria_check", str(p)], cwd=PROTO,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "lists 2 roles" in r.stdout and "\x1b" not in r.stdout
    assert "aria-v10" in subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                                        capture_output=True, text=True, timeout=60).stdout


# ------------------------------------------------------------------ the real site

def test_no_site_page_writes_a_role_with_several_words_or_a_kept_reference():
    pages = sorted(SITE.glob("*.html"))
    assert len(pages) > 10
    for page in pages:
        text = page.read_text("utf-8")
        assert not any(ord(ch) in ac._PY_DROPS for ch in ac._keep_charrefs(text) if ch not in text), page
        for n in ac.parse_html(text).root.walk():
            if "role" in n.attrs:
                assert len(ar.role_words(n)) == 1, (page.name, n.attrs["role"])
