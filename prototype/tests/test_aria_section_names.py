"""Tests for `aria-v12`: a `<section>` tag is a region when Chromium's name rule says the page
wrote it a name, and a `<form>` tag keeps axe-core's rule on purpose.

Chromium's source (`ax_object.cc`: "Treat a named <section> as role="region"") makes a
`<section>` a region only when `IsNameFromAuthorAttribute()`, the rule `aria-v11` ported for
`role="region"`: an `aria-label` holding anything but ASCII whitespace, a `title` attribute at
all (even `title=""`), an `aria-labelledby` or `aria-labeledby` naming an id on the page. Unlike
`role="region"`, an `aria-roledescription` doesn't keep it. Until 0.5.310 a `<section>` took
axe-core's rule, and 130 of the 624 recorded `<section>` elements got another role than
Chromium's. A `<form>` is always a form in Chromium's own tree (`ax_node_object.cc`: "Each
platform decides how to expose named vs unnamed forms"); this checker keeps axe-core's rule (a
form landmark only with a name), and the tests name every place that differs.
`tests/section_names_chromium.json` (written by `tests/make_section_names_chromium.py`)
records Chromium 159's role for every element on 334 small pages. See the 0.5.310 BUILD-LOG
entry."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac, aria_check as ar

RECORD = Path(__file__).with_name("section_names_chromium.json")
MAKER = Path(__file__).with_name("make_section_names_chromium.py")
PROTO = Path(__file__).resolve().parents[1]
SITE = PROTO.parent
CHROMIUM_NAME = {"img": "image", "directory": "list"}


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


_NEW_IMPLICIT = ar.implicit_role


def _old_implicit(n, ids=None):
    """The 0.5.309 rule for a `<section>`, kept here to show the record tells them apart."""
    if n.tag == "section":
        return "region" if ar._named(n) else None
    return _NEW_IMPLICIT(n, ids)


@pytest.fixture
def old_rule(monkeypatch):
    monkeypatch.setattr(ar, "implicit_role", _old_implicit)


# ------------------------------------------------------------------ the recorded Chromium answers

@pytest.fixture(scope="module")
def record():
    return json.loads(RECORD.read_text("utf-8"))


@pytest.fixture(scope="module")
def pages(record):
    return [(case, *_page(case["html"])) for case in record["cases"]]


def test_the_record_says_what_made_it(record):
    assert record["generator"] == "tests/make_section_names_chromium.py"
    assert record["chromium"].startswith("159.")
    assert record["hand"] == 34 and record["generated"] == 300
    assert len(record["cases"]) == 334
    assert all(c["chromium"] is not None for c in record["cases"])   # Chromium answered every page


def test_the_record_is_what_the_maker_writes_today(record):
    spec = importlib.util.spec_from_file_location("make_section_names_chromium", MAKER)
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


def _compare(pages, tag: str) -> tuple[int, list]:
    n, out = 0, []
    for case, _nodes_, ids, taken in pages:
        for eid, want in case["chromium"]["roles"].items():
            v = ids[eid]
            if v.tag != tag:
                continue
            n += 1
            got = _chromium_says(v, ids, taken)
            if got != want:
                out.append((case["html"], eid, want, got))
    return n, out


def test_every_recorded_section_gets_the_role_chromium_gives_it(pages):
    n, wrong = _compare(pages, "section")
    assert n == 624
    assert wrong == []


def test_the_0_5_309_rule_gets_130_sections_wrong(pages, old_rule):
    """The record isn't easy to pass: axe-core's rule gives 99 named sections no role (a blank
    title, a label of Unicode spaces, aria-labeledby) and 31 unnamed ones a region (an
    aria-labelledby naming only ids that aren't on the page)."""
    _n, wrong = _compare(pages, "section")
    assert len(wrong) == 130
    assert sum(1 for *_x, want, got in wrong if (want, got) == ("region", "generic")) == 99
    assert sum(1 for *_x, want, got in wrong if (want, got) == ("generic", "region")) == 31
    attrs = " ".join(h for h, *_r in wrong)
    for kind in ('title=""', "aria-labeledby", "&#160;", "missing"):
        assert kind in attrs


def test_forms_differ_only_where_the_platform_decides(pages):
    """Chromium's tree calls every <form> a form; this checker (and axe-core, and HTML-AAM)
    gives an unnamed one no landmark role. Every difference is exactly that, and nothing else."""
    n, wrong = _compare(pages, "form")
    assert n == 305
    assert len(wrong) == 168
    for html, eid, want, got in wrong:
        assert (want, got) == ("form", "generic"), (html, eid)
    by_id = {}
    for case, _nodes_, ids, _t in pages:
        for eid in case["chromium"]["roles"]:
            by_id[(case["html"], eid)] = ids[eid]
    for html, eid, *_r in wrong:
        v = by_id[(html, eid)]
        assert not ar._named(v), html            # axe-core's "no name", so no form landmark
        assert ar.role_pick(v) in (None, "none", "presentation"), html   # the tag decides
    assert n - len(wrong) == 137   # the named ones, and roles Chromium keeps, agree


def test_the_record_holds_the_cases_that_matter(pages):
    seen = {"blank title": 0, "labeledby": 0, "unicode space": 0, "ascii space": 0,
            "missing id": 0, "roledescription": 0, "role falls back": 0, "nested": 0}
    for case, _nodes_, ids, _t in pages:
        for eid in case["chromium"]["roles"]:
            v = ids[eid]
            if v.tag != "section":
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
            if "missing" in (ar._attr(v, "aria-labelledby") or "") + (ar._attr(v, "aria-labeledby") or ""):
                seen["missing id"] += 1
            if ar._has(v, "aria-roledescription"):
                seen["roledescription"] += 1
            if ar._has(v, "role"):
                seen["role falls back"] += 1
            if v.parent is not None and v.parent.tag == "section":
                seen["nested"] += 1
    assert all(k >= 15 for k in seen.values()), seen


# ------------------------------------------------------------------ the tag rule

@pytest.mark.parametrize("attrs,role", [
    ("", None), ('title=""', "region"), ("title", "region"), ('title=" "', "region"), ('title="t"', "region"),
    ('aria-label=" "', None), ('aria-label="&#11;"', None), ('aria-label="&#160;"', "region"),
    ('aria-label="&#8195;"', "region"), ('aria-label="n"', "region"),
    ('aria-labelledby="empty"', "region"), ('aria-labelledby="missing"', None),
    ('aria-labelledby="missing lbl"', "region"), ('aria-labeledby="lbl"', "region"), ('aria-labeledby="missing"', None),
    ('aria-roledescription="zone"', None), ('aria-describedby="lbl"', None), ('name="n"', None),
    ('tabindex="0"', None),
])
def test_a_section_is_a_region_by_chromium_s_name_rule(attrs, role):
    _n, ids, _t = _page(f'<span id="lbl">L</span><span id="empty"></span><section id="x" {attrs}>t</section>')
    assert ar.implicit_role(ids["x"], ids) == role


@pytest.mark.parametrize("attrs,role", [
    ("", None), ('aria-label="n"', "form"), ('title="t"', "form"), ('aria-labelledby="lbl"', "form"),
])
def test_a_form_keeps_axe_core_s_rule(attrs, role):
    _n, ids, _t = _page(f'<span id="lbl">L</span><form id="x" {attrs}>t</form>')
    assert ar.implicit_role(ids["x"], ids) == role


def test_roledescription_keeps_role_region_but_doesn_t_make_a_section_one():
    _n, ids, taken = _page('<section id="x" aria-roledescription="zone">t</section>'
                           '<section id="y" role="region" aria-roledescription="zone">t</section>')
    assert _chromium_says(ids["x"], ids, taken) == "generic"
    assert _chromium_says(ids["y"], ids, taken) == "region"


@pytest.mark.parametrize("html,want", [
    ('<section role="region" id="x">t</section>', "generic"),
    ('<section role="region" title="" id="x">t</section>', "region"),
    ('<section role="foo" title="" id="x">t</section>', "region"),
    ('<section role="none" aria-label="n" id="x">t</section>', "region"),
    ('<section role="none" title="t" id="x">t</section>', "none"),
    ('<section role="none" tabindex="0" id="x">t</section>', "generic"),
])
def test_a_role_chromium_passes_over_falls_back_to_the_section_rule(html, want):
    _n, ids, taken = _page(html)
    assert _chromium_says(ids["x"], ids, taken) == want


# ------------------------------------------------------------------ what a person reads

def _msgs(html: str) -> list[str]:
    return ar.check_nodes(_nodes(html))


@pytest.mark.parametrize("container,item", [
    ("tablist", "tab"), ("menu", "menuitem"),
])
def test_a_blank_titled_section_between_container_and_item_is_named(container, item):
    """On 0.5.309 these passed: axe-core reads the section as no role and looks through it;
    Chromium reads it as a region, so the container doesn't hold its item."""
    html = f'<div role="{container}"><section title=""><div role="{item}">a</div></section></div>'
    got = _msgs(html)
    assert any(f'role="{container}" may only hold' in m and '<section> (role "region")' in m for m in got), got
    assert any(f'role="{item}" must sit inside' in m for m in got), got


def test_a_blank_titled_section_in_a_row_is_named(old_rule):
    html = '<div role="table" aria-label="t"><div role="row"><section title=""><div role="cell">c</div></section></div></div>'
    assert _msgs(html) == []   # 0.5.309 passed it


def test_a_blank_titled_section_in_a_row_now_fails():
    html = '<div role="table" aria-label="t"><div role="row"><section title=""><div role="cell">c</div></section></div></div>'
    assert any('<section> (role "region")' in m for m in _msgs(html))


def test_a_section_named_by_a_missing_id_is_no_region():
    """Chromium calls it `generic`, so (since `aria-v13`, 0.5.311) the tab list counts its tab
    through it; until then the section was a stray child "(no role)"."""
    got = _msgs('<div role="tablist"><section aria-labelledby="missing"><div role="tab">a</div></section></div>')
    assert not any('role "region"' in m for m in got)
    assert not any('role="tablist"' in m for m in got), got
    assert not ar._chromium_named(_nodes('<section aria-labelledby="missing">t</section>')[0])


def test_a_region_section_takes_region_s_attributes():
    # region allows aria-expanded (axe-core's tables); a section with no role doesn't
    assert _msgs('<section title="" aria-expanded="true">x</section>') == []
    assert any("aria-expanded isn't supported on a <section> with no role" in m
               for m in _msgs('<section aria-labelledby="missing" aria-expanded="true">x</section>'))


def test_help_names_the_rule():
    r = subprocess.run([sys.executable, "-m", "app.aria_check", "--help"], cwd=PROTO,
                       capture_output=True, text=True, timeout=60)
    assert "aria-v12" in r.stdout


# ------------------------------------------------------------------ the real site

def test_the_real_site_reads_the_same_under_both_rules():
    """The site's <section>s are named the same way by both rules, so `a11y_check` gives the
    same answer as 0.5.309. Its two forms (contribute, meme lab) have no name: Chromium's tree
    calls them forms, and this checker gives them no landmark role, as before."""
    pages = sorted(SITE.glob("*.html"))
    assert len(pages) > 10
    sections = forms = 0
    for page in pages:
        for n in list(ac.parse_html(page.read_text("utf-8")).root.walk())[1:]:
            if not hasattr(n, "attrs"):
                continue
            if n.tag == "section":
                sections += 1
                assert ar._chromium_named(n) == ar._named(n), page.name
            if n.tag == "form":
                forms += 1
                assert not ar._named(n), page.name
    assert sections > 20 and forms >= 1
