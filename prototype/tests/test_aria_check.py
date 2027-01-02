"""Tests for `aria-v1`: every `aria-*` attribute and `role` read against the WAI-ARIA 1.2 tables
axe-core uses, and `a11y_check` failing a page whose ARIA a screen reader would ignore."""
from __future__ import annotations

import json
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar, aria_tables as T

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
RECORDED = json.loads(Path(__file__).with_name("aria_axe.json").read_text("utf-8"))
sys.path.insert(0, str(Path(__file__).parent))
import make_aria_axe as mk  # noqa: E402


def _copy_site(tmp_path: Path) -> Path:
    root = tmp_path / "copy"
    shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", "prototype", "node_modules"))
    return root


def _aria(root: Path, page: str = "mine.html", status: str = "fail") -> list[str]:
    result = ac.check_site(root)
    return [c["detail"] for c in result["checks"]
            if c["status"] == status and c["name"] == "aria" and c["page"] == page]


def _el(snippet: str):
    """Parse `snippet` the way the recorder lays it out and return (element, ids)."""
    doc = ac.parse_html(mk.page([(0, snippet)]))
    nodes = list(doc.root.walk())[1:]
    ids = {}
    for n in nodes:
        if n.get("id") and n.get("id") not in ids:
            ids[n.get("id")] = n
    return ids["t0"], ids


def _problems(snippet: str) -> list[str]:
    el, ids = _el(snippet)
    return ar.check_element(el, ids)


# ------------------------------------------------------------------ the real site

def test_real_site_has_no_aria_failures():
    result = ac.check_site(REPO)
    assert not [c for c in result["checks"] if c["name"] == "aria" and c["status"] == "fail"]
    assert result["ok"]


def test_owner_homepage_carousel_dots_are_a_note_only():
    notes = _aria(REPO, "index.html", "note")
    assert len(notes) == 1
    assert "<div class='dots'>" in notes[0] and "aria-label" in notes[0]
    assert notes[0].endswith("(owner-approved page: noted only)")


def test_every_real_page_passes_the_module_directly():
    pages = [p for p in REPO.glob("*.html") if p.name != "index.html"] + [REPO / "reports" / "index.html"]
    assert len(pages) >= 11
    for p in pages:
        nodes = list(ac.parse_html(p.read_text("utf-8")).root.walk())[1:]
        assert ar.check_nodes(nodes) == [], p.name


# ------------------------------------------------------------------ the 18 breaks found on 0.5.296

BREAKS = {
    "aria-labeledby": ('aria-label="Main"', 'aria-labeledby="menubtn"', "did you mean 'aria-labelledby'"),
    "aria-lable": ('aria-label="Main"', 'aria-lable="Main"', "did you mean 'aria-label'"),
    "aria-control": ('aria-controls="navlinks"', 'aria-control="navlinks"', "did you mean 'aria-controls'"),
    "expanded no": ('aria-expanded="false"', 'aria-expanded="no"', "isn't one of: true, false, undefined"),
    "expanded empty": ('aria-expanded="false"', 'aria-expanded=""', "is empty"),
    "role buton": ('<button class="menu"', '<button role="buton" class="menu"', "did you mean 'button'"),
    "role nav": ('<nav class="links"', '<nav role="nav" class="links"', "isn't an ARIA role"),
    "role landmark": ('<main id="main">', '<main id="main" role="landmark">', "abstract role"),
    "role directory": ('<nav class="links"', '<nav role="directory" class="links"', "deprecated"),
    "switch no state": ('<main id="main">', '<main id="main"><span role="switch" tabindex="0">Dark mode</span>',
                        'role="switch" needs aria-checked'),
    "heading no level": ('<main id="main">', '<main id="main"><div role="heading">Mine</div>',
                         'role="heading" needs aria-level'),
    "pressed on link": ('aria-label="Boats n Hoes home"', 'aria-label="Boats n Hoes home" aria-pressed="true"',
                        "aria-pressed isn't supported on an <a> (role \"link\")"),
    "current yes": ('aria-label="Boats n Hoes home"', 'aria-label="Boats n Hoes home" aria-current="yes"',
                    "isn't one of: page, step"),
    "grabbed": ('<main id="main">', '<main id="main" aria-grabbed="false">', "'aria-grabbed' is deprecated"),
    "span label": ('<main id="main">', '<main id="main"><span aria-label="Mining guide"></span>',
                   "a <span> with no role can't be named"),
    "live loud": ('<main id="main">', '<main id="main" aria-live="loud">', "isn't one of: assertive, off, polite"),
    "owns missing": ('<nav class="links"', '<nav aria-owns="menu-list" class="links"', "'menu-list'"),
    "presentation label": ('<nav class="links"', '<nav role="presentation" class="links"',
                           'role="presentation" may not have aria-label'),
}


@pytest.fixture(scope="module")
def site_copy(tmp_path_factory):
    root = _copy_site(tmp_path_factory.mktemp("aria"))
    assert ac.check_site(root)["ok"]  # the untouched copy passes first
    return root


@pytest.mark.parametrize("name", sorted(BREAKS))
def test_each_break_fails_for_its_own_reason(site_copy, name):
    old, new, expect = BREAKS[name]
    page = site_copy / "mine.html"
    original = page.read_text("utf-8")
    assert original.count(old) == 1
    try:
        page.write_text(original.replace(old, new, 1), "utf-8")
        fails = _aria(site_copy)
        assert fails, name
        assert any(expect in f for f in fails), (name, fails)
        assert not ac.check_site(site_copy)["ok"]
    finally:
        page.write_text(original, "utf-8")


def test_a_break_on_the_owner_page_is_a_note(site_copy):
    page = site_copy / "index.html"
    original = page.read_text("utf-8")
    try:
        page.write_text(original.replace("<main", '<main aria-lable="x"', 1), "utf-8")
        result = ac.check_site(site_copy)
        assert result["ok"]
        assert any("aria-lable" in d for d in _aria(site_copy, "index.html", "note"))
    finally:
        page.write_text(original, "utf-8")


def test_command_exit_code(site_copy, tmp_path):
    page = site_copy / "mine.html"
    original = page.read_text("utf-8")
    run = lambda: subprocess.run([sys.executable, "-m", "app.a11y_check", "--root", str(site_copy)],
                                 cwd=PROTO, capture_output=True, text=True, timeout=120)
    assert run().returncode == 0
    try:
        page.write_text(original.replace('aria-expanded="false"', 'aria-expanded="no"', 1), "utf-8")
        r = run()
        assert r.returncode == 1 and "aria-expanded='no'" in r.stdout
    finally:
        page.write_text(original, "utf-8")


# ------------------------------------------------------------------ recorded axe-core answers

def test_recorded_cases_are_exactly_what_the_generator_writes():
    assert [c["html"] for c in RECORDED["cases"]] == mk.all_cases()
    assert RECORDED["axe_core"] == T.AXE_VERSION == "4.14.1"
    assert RECORDED["rules"] == mk.RULES
    assert len(RECORDED["cases"]) >= 3000


def _ref_problems(el, ids) -> list[str]:
    """What `a11y_check`'s own reference check says (it covers these three idref attributes)."""
    return [r for a in ("aria-controls", "aria-labelledby", "aria-describedby") if el.get(a) is not None
            for r in el.get(a).split() if r not in ids]


def test_nothing_passed_that_axe_core_refuses():
    looser = []
    for i, c in enumerate(RECORDED["cases"]):
        if not c["violations"]:
            continue
        el, ids = _el(c["html"])
        if not ar.check_element(el, ids) and not _ref_problems(el, ids):
            looser.append((c["html"], c["violations"]))
    assert looser == []
    assert sum(1 for c in RECORDED["cases"] if c["violations"]) > 2000


# Where this check is stricter than axe-core, on purpose. Each problem on a case axe-core
# passes outright must be one of these (axe-core also skips elements with aria-hidden="true",
# which is why some of these are plain mistakes on hidden elements).
STRICTER = [
    r"write it in lowercase", r"write the role in lowercase", r"lists \d roles", r"names no role",
    r"points at an id that doesn't exist", r"has spaces around it", r"isn't supported on",
    r"<x-widget[^>]*>: an? <x-widget> with no role can't be named", r"is deprecated",
    # aria-v21: axe-core's aria rules don't say when focus or a global attribute undoes role="none"
    # (its separate presentation-role-conflict rule does, and isn't in this record)
    r"doesn't hide this",
    # on aria-hidden elements only (axe-core skips those)
    r"isn't one of", r"isn't a whole number", r"isn't a number", r"is below its minimum", r"is empty",
    r"isn't an ARIA (attribute|role)", r"abstract role", r"needs aria-", r"may not have",
]
HIDDEN_ONLY = STRICTER[10:]


def test_stricter_than_axe_core_only_in_the_listed_ways():
    stricter = 0
    for i, c in enumerate(RECORDED["cases"]):
        if c["violations"] or c["incomplete"]:
            continue
        el, ids = _el(c["html"])
        for p in ar.check_element(el, ids):
            stricter += 1
            hit = [s for s in STRICTER if re.search(s, p)]
            assert hit, (c["html"], p)
            if all(s in HIDDEN_ONLY for s in hit):
                assert (el.get("aria-hidden") or "").strip().lower() == "true", (c["html"], p)
    assert 100 < stricter < 400


def test_every_case_axe_core_asks_about_is_failed_or_named():
    """axe-core's "incomplete" (a person should look): this check decides, and mostly fails them."""
    inc = [c for c in RECORDED["cases"] if c["incomplete"] and not c["violations"]]
    failed = sum(1 for c in inc if _problems(c["html"]) or _ref_problems(*_el(c["html"])))
    assert len(inc) > 100 and failed / len(inc) > 0.8


# ------------------------------------------------------------------ the tables

def test_tables_look_like_aria_1_2():
    assert len(T.ATTRS) == 52 and len(T.ROLES) == 142
    assert T.ATTRS["aria-expanded"][0] == "nmtoken" and T.ATTRS["aria-expanded"][1] == ("true", "false", "undefined")
    assert T.ATTRS["aria-level"][0] == "int" and T.ATTRS["aria-level"][5] == 1
    assert T.ATTRS["aria-label"][3] and not T.ATTRS["aria-pressed"][3]
    assert {k for k, v in T.ATTRS.items() if v[4]} == {"aria-grabbed", "aria-dropeffect"}
    assert T.ROLES["checkbox"][1] == ("aria-checked",)
    assert "aria-pressed" in T.ROLES["button"][2]
    assert T.ROLES["widget"][0] == "abstract" and T.ROLES["directory"][4]
    assert "aria-label" in T.ROLES["presentation"][3]
    assert {"div", "span", "p"} <= T.NAMING_PROHIBITED and "nav" not in T.NAMING_PROHIBITED
    assert T.IMPLICIT_ATTRS["h2"] == ("aria-level",) and T.IMPLICIT_ATTRS["input:checkbox"] == ("aria-checked",)


def test_tables_module_has_no_imports():
    src = (PROTO / "app" / "aria_tables.py").read_text("utf-8")
    assert not re.search(r"^\s*(import|from)\s", src, re.M)


# ------------------------------------------------------------------ values, piece by piece

@pytest.mark.parametrize("name,value,ok", [
    ("aria-expanded", "true", True), ("aria-expanded", "undefined", True), ("aria-expanded", "yes", False),
    ("aria-expanded", "", False), ("aria-expanded", "True", False), ("aria-expanded", "true ", False),
    ("aria-busy", "false", True), ("aria-busy", "1", False), ("aria-busy", "FALSE", False),
    ("aria-current", "page", True), ("aria-current", "Page", False), ("aria-current", "", True),
    ("aria-relevant", "additions text", True), ("aria-relevant", "Additions", False),
    ("aria-relevant", "additions bogus", False), ("aria-relevant", "", False),
    ("aria-level", "2", True), ("aria-level", "0", False), ("aria-level", "two", False),
    ("aria-level", "1.5", False), ("aria-level", "+2", True), ("aria-colcount", "-1", True),
    ("aria-colcount", "-2", False), ("aria-valuenow", ".5", True), ("aria-valuenow", "5.", True),
    ("aria-valuenow", ".", False), ("aria-valuenow", "1e3", False), ("aria-valuenow", "", False),
    ("aria-label", "", True), ("aria-label", "  ", True), ("aria-valuetext", "", True),
    ("aria-valuetext", "half", True),
])
def test_value_rules(name, value, ok):
    assert (ar.check_value(name, value) is None) is ok


def test_id_references():
    ids = {"a": object(), "b": object()}
    assert ar.check_value("aria-owns", "a b", ids) is None
    assert "doesn't exist" in ar.check_value("aria-owns", "a nope", ids)
    assert ar.check_value("aria-activedescendant", "a", ids) is None
    assert "exactly one id" in ar.check_value("aria-activedescendant", "a b", ids)
    assert "exactly one id" in ar.check_value("aria-activedescendant", " a ", ids)
    assert ar.check_value("aria-activedescendant", "", ids) is None


# ------------------------------------------------------------------ roles and what they allow

@pytest.mark.parametrize("snippet,expect", [
    ('<div role="buton">x</div>', "did you mean 'button'"),
    ('<div role="">x</div>', "names no role"),
    ('<div role="button link">x</div>', "lists 2 roles"),
    ('<div role="Button">x</div>', "write the role in lowercase"),
    ('<div role="command">x</div>', "abstract role"),
    ('<div role="doc-endnote">x</div>', "deprecated"),
    ('<span role="checkbox">x</span>', "needs aria-checked"),
    ('<div role="combobox" aria-expanded="true">x</div>', "needs aria-controls"),
    ('<div role="slider">x</div>', "needs aria-valuenow"),
    ('<div role="separator" tabindex="0"></div>', "needs aria-valuenow"),
    ('<div role="none" aria-label="x">x</div>', "may not have aria-label"),
    ('<span role="code" aria-labelledby="ref1">x</span>', "may not have aria-labelledby"),
    ('<a aria-label="x">x</a>', "an <a> with no role can't be named"),
    ('<x-widget aria-label="x">x</x-widget>', "can't be named"),
    ('<div aria-pressed="true">x</div>', "aria-pressed isn't supported on a <div> with no role"),
    ('<a href="/" aria-checked="true">x</a>', "isn't supported on an <a> (role \"link\")"),
    ('<form role="doc-prologue" aria-expanded="false">x</form>', "on a <form>"),
    ('<li role="doc-notice" aria-level="1">x</li>', 'role "doc-notice" on a <li>'),
    ('<div aria-hiden="true">x</div>', "did you mean 'aria-hidden'"),
    ('<div aria-dropeffect="copy">x</div>', "deprecated"),
])
def test_role_rules_fail(snippet, expect):
    probs = _problems(snippet)
    assert any(expect in p for p in probs), probs


@pytest.mark.parametrize("snippet", [
    '<span role="checkbox" aria-checked="false">x</span>',
    '<div role="heading" aria-level="2">x</div>', '<h2 role="heading">x</h2>',
    '<input type="checkbox" role="switch">', '<input type="checkbox" aria-checked="mixed">',
    '<div role="separator"></div>', '<div role="combobox" aria-expanded="false">x</div>',
    '<div role="slider" aria-valuetext="half">x</div>', '<button aria-pressed="true">x</button>',
    '<button aria-expanded="false" aria-controls="ref1">x</button>', '<a href="/" aria-current="page">x</a>',
    '<nav aria-label="Main">x</nav>', '<section aria-label="Part" aria-roledescription="slide">x</section>',
    '<div role="group" aria-label="Choose a slide">x</div>', '<div role="status" aria-live="polite">x</div>',
    '<li role="doc-notice" aria-expanded="false">x</li>', '<div aria-hidden="true">x</div>',
    '<input type="range" aria-valuenow="5">', '<img alt="A boat" aria-describedby="ref1">',
    '<div role="region" aria-label="x" aria-roledescription="carousel">x</div>',
])
def test_good_aria_passes(snippet):
    assert _problems(snippet) == []


@pytest.mark.parametrize("snippet,role", [
    ('<a href="/">x</a>', "link"), ("<a>x</a>", None), ("<button>x</button>", "button"),
    ('<input type="checkbox">', "checkbox"), ('<input type="range">', "slider"), ("<input>", "textbox"),
    ('<input type="search">', "searchbox"), ('<input type="submit">', "button"),
    ('<input type="email" list="ref1">', "textbox"), ("<h3>x</h3>", "heading"), ("<nav>x</nav>", "navigation"),
    ("<section>x</section>", None), ('<section aria-label="x">x</section>', "region"),
    ("<form>x</form>", None), ('<form title="x">x</form>', "form"), ("<footer>x</footer>", "contentinfo"),
    ('<img alt="">', "presentation"), ('<img alt="" aria-label="x">', "img"), ('<img alt="x">', "img"),
    ("<select>x</select>", "combobox"), ("<select multiple>x</select>", "listbox"),
    ('<select size="3">x</select>', "listbox"), ("<div>x</div>", None), ("<ul>x</ul>", "list"),
    ("<hr>", "separator"), ("<textarea>x</textarea>", "textbox"), ("<summary>x</summary>", "button"),
])
def test_implicit_roles(snippet, role):
    el, ids = _el(snippet)
    assert ar.implicit_role(el, ids) == role


def test_header_inside_a_section_has_no_landmark_role():
    doc = ac.parse_html("<body><article><header>x</header><footer>y</footer></article></body>")
    nodes = {n.tag: n for n in list(doc.root.walk())[1:]}
    assert ar.implicit_role(nodes["header"]) is None and ar.implicit_role(nodes["footer"]) is None


def test_td_in_a_grid_is_a_gridcell():
    doc = ac.parse_html('<table role="grid"><tr><td>x</td></tr></table><table><tr><td>y</td></tr></table>')
    tds = [n for n in list(doc.root.walk())[1:] if n.tag == "td"]
    assert [ar.implicit_role(t) for t in tds] == ["gridcell", "cell"]


def test_bare_attribute_reads_as_empty():
    probs = _problems("<button aria-expanded>x</button>")
    assert any("is empty" in p for p in probs)


# ------------------------------------------------------------------ the command

def _cmd(*args, **kw):
    return subprocess.run([sys.executable, *kw.pop("flags", []), "-m", "app.aria_check", *args],
                          cwd=PROTO, capture_output=True, text=True, timeout=60, **kw)


def test_command(tmp_path):
    good = tmp_path / "good.html"
    good.write_text('<button aria-pressed="false">x</button>', "utf-8")
    bad = tmp_path / "bad.html"
    bad.write_text('<button aria-presed="false">x</button>', "utf-8")
    r = _cmd(str(good))
    assert r.returncode == 0 and "ok" in r.stdout
    r = _cmd(str(good), str(bad))
    assert r.returncode == 1 and "did you mean 'aria-pressed'" in r.stdout
    assert _cmd(str(tmp_path / "missing.html")).returncode == 2
    assert _cmd().returncode == 2
    h = _cmd("--help")
    assert h.returncode == 0 and "aria-v1" in h.stdout
    s = _cmd(str(bad), flags=["-S"])
    assert s.returncode == 1


def test_standard_library_only():
    for f in ("aria_check.py", "aria_tables.py"):
        src = (PROTO / "app" / f).read_text("utf-8")
        mods = set(re.findall(r"^\s*(?:from|import)\s+([\w.]+)", src, re.M))
        assert mods <= {"__future__", "argparse", "collections", "difflib", "re", "sys", "pathlib", "app",
                        "app.a11y_check"}, (f, mods)


# ------------------------------------------------------------------ odd input

def test_odd_strings_never_crash():
    r = random.Random(7)
    alphabet = ["aria-", "role", "=", '"', " ", "\t", "<", ">", "true", "x", "\u2028", "\0", "é",
                "button", "-", "1", ".", "ref1", "/", "&amp;"]
    for _ in range(3000):
        s = "".join(r.choice(alphabet) for _ in range(r.randint(0, 40)))
        doc = ac.parse_html(f"<div {s}>{s}</div><span role='{s}' aria-label='{s}' aria-level='{s}'>")
        ar.check_nodes(list(doc.root.walk())[1:])


def test_a_huge_value_is_quick():
    big = "a" * 1_000_000
    t = time.monotonic()
    _problems(f'<div role="{big}" aria-owns="{big} {big}" aria-labeledby="{big}">x</div>')
    _problems(f'<div aria-level="{"1" * 1_000_000}x" aria-relevant="{"text " * 200_000}">x</div>')
    assert time.monotonic() - t < 10


def test_spaces_around_a_value_are_named_as_such():
    for name, value in (("aria-expanded", "true "), ("aria-level", " 3"), ("aria-valuenow", "5 "),
                        ("aria-live", " polite")):
        assert "has spaces around it" in ar.check_value(name, value), (name, value)
