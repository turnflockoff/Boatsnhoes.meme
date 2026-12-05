"""Tests for the Netlify form wiring check (`netlify-forms-v1`), part of `site_check static`.

Netlify Forms reads each form's fields from the HTML when the site is deployed, then stores
only those fields when someone sends it. Every mistake below loses what a visitor typed
without any error on the page: the post goes nowhere, a field is dropped, a file arrives as
just its name, or the spam trap catches nobody. The checks are offline; they never contact
Netlify.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import netlify_forms as nf
from app import site_check as sc
from tests.test_site_check import make_site, problems

REPO = Path(__file__).resolve().parents[2]
ORIGIN = "https://example.test"

GOOD = """<form name="signup" method="POST" action="/about" data-netlify="true" netlify-honeypot="bot-field">
  <input type="hidden" name="form-name" value="signup">
  <p class="hide"><label>Leave empty <input name="bot-field" tabindex="-1"></label></p>
  <label>Handle <input name="handle" type="text" required></label>
  <label>Rig <select name="os"><option>Linux</option></select></label>
  <label>Notes <textarea name="notes"></textarea></label>
  <label><input type="checkbox" name="ok" required> I understand</label>
  <button type="submit">Send</button>
</form>"""

UPLOAD = """<form name="pics" method="post" action="/about" enctype="multipart/form-data" data-netlify="true" data-netlify-honeypot="bot-field">
  <input name="bot-field">
  <input type="file" name="pic" accept="image/png">
  <input type="submit" value="Send">
</form>"""


def form_problems(tmp_path: Path, body: str, **kw) -> list[str]:
    site = make_site(tmp_path, body, **kw)
    return [p for p in problems(sc.static_check(site, origin=ORIGIN)) if p.startswith("form")]


def form_checks(result: dict, status: str) -> list[str]:
    return [c["detail"] for c in result["checks"] if c["name"] == "form" and c["status"] == status]


# ------------------------------------------------------------------ the real site

def test_real_site_forms_are_wired_for_netlify():
    result = sc.static_check(REPO, origin="https://boatsnhoes.meme")
    assert [p for p in problems(result) if p.startswith("form")] == []
    passed = " ".join(form_checks(result, "pass"))
    assert "gpu-testers" in passed and "memes" in passed


def test_real_forms_match_what_netlify_registered_on_2026_12_05():
    """Netlify's own list of each form's fields (read from the project on 2026-12-05, read-only,
    names and field types only) is exactly what the parser finds in the pages today."""
    registered = {
        "gpu-testers": {"bot-field", "handle", "email", "gpus", "vram", "os", "report", "understands"},
        "memes": {"bot-field", "meme", "description", "credit", "email", "made-it", "follows-rules",
                  "ok-to-post"},
    }
    found = {}
    for page in ("contribute.html", "meme-lab.html"):
        for form in nf.parse_forms((REPO / page).read_text(encoding="utf-8")):
            found[form.name] = set(form.field_names())
    assert found == registered


def test_parser_reads_fields_in_order_and_skips_buttons():
    (form,) = nf.parse_forms(GOOD)
    assert form.name == "signup" and form.is_netlify and form.method == "post"
    assert form.field_names() == ["bot-field", "handle", "os", "notes", "ok"]  # form-name is Netlify's own
    assert form.honeypot == "bot-field"
    assert form.form_name_values == ["signup"]


# ------------------------------------------------------------------ clean forms pass

def test_good_forms_pass_with_a_line_each(tmp_path):
    site = make_site(tmp_path, GOOD + UPLOAD)
    result = sc.static_check(site, origin=ORIGIN)
    assert problems(result) == [], problems(result)
    passed = form_checks(result, "pass")
    assert any("signup" in p and "5 fields" in p for p in passed), passed
    assert any("pics" in p and "2 fields" in p for p in passed), passed


def test_a_get_search_form_is_left_alone(tmp_path):
    assert form_problems(tmp_path, '<form action="/about" method="get"><input name="q"></form>') == []


# ------------------------------------------------------------------ each mistake is caught

@pytest.mark.parametrize("old, new, needle", [
    ('method="POST"', 'method="GET"', "must be sent with POST"),
    ('method="POST" ', "", "must be sent with POST"),                     # GET is the default
    ('name="signup" ', "", "has no name"),
    ('value="signup"', 'value="sign-up"', "form-name"),
    ('netlify-honeypot="bot-field"', 'netlify-honeypot="bot_field"', "honeypot"),
    ('<input name="bot-field" tabindex="-1">', '<input name="bot-field" tabindex="-1" required>',
     "honeypot"),
    ('<textarea name="notes">', '<textarea>', "no name"),
    ('<select name="os">', '<select>', "no name"),
    ('data-netlify="true" ', "", "not a Netlify form"),
])
def test_each_wiring_mistake_is_a_problem(tmp_path, old, new, needle):
    assert old in GOOD
    found = form_problems(tmp_path, GOOD.replace(old, new, 1))
    assert any(needle in p for p in found), found


def test_bare_netlify_attribute_counts(tmp_path):
    body = GOOD.replace('data-netlify="true"', "netlify")
    assert form_problems(tmp_path, body) == []
    (form,) = nf.parse_forms(body)
    assert form.is_netlify


def test_file_field_needs_multipart(tmp_path):
    found = form_problems(tmp_path, UPLOAD.replace(' enctype="multipart/form-data"', ""))
    assert any("multipart/form-data" in p for p in found), found


def test_one_file_per_field(tmp_path):
    found = form_problems(tmp_path, UPLOAD.replace('name="pic"', 'name="pic" multiple'))
    assert any("one file" in p for p in found), found


def test_two_fields_with_one_name_are_a_problem_but_checkbox_and_radio_groups_are_not(tmp_path):
    dup = GOOD.replace('<textarea name="notes">', '<textarea name="handle">')
    assert any("twice" in p for p in form_problems(tmp_path, dup))
    group = GOOD.replace('<label>Notes', '<input type="radio" name="vram" value="4"><input type="radio" '
                         'name="vram" value="8"><label>Notes')
    assert form_problems(tmp_path / "g", group) == []


def test_same_form_name_on_two_pages_with_different_fields(tmp_path):
    other = ('<!doctype html><html><head></head><body>'
             + GOOD.replace('<textarea name="notes"></textarea>', '<input name="phone">')
             + "</body></html>")
    found = form_problems(tmp_path, GOOD, extra={"other.html": other})
    assert any("signup" in p and "different fields" in p for p in found), found
    same = "<!doctype html><html><head></head><body>" + GOOD + "</body></html>"
    assert form_problems(tmp_path / "s", GOOD, extra={"other.html": same}) == []


# ------------------------------------------------------------------ scripts that add fields

@pytest.mark.parametrize("script, needle", [
    ("const i = document.createElement('input'); i.name = 'extra'; form.append(i);", "name"),
    ("el.setAttribute('name', 'extra');", "name"),
    ("box.innerHTML = '<input name=\"extra\">';", "name"),
    ("const d = new FormData(form); d.append('extra', 1); fetch('/', {method: 'POST', body: d});", "extra"),
])
def test_a_script_that_adds_fields_netlify_never_saw(tmp_path, script, needle):
    site = make_site(tmp_path, GOOD)
    (site / "assets" / "app.js").write_text(script)
    found = [p for p in problems(sc.static_check(site, origin=ORIGIN)) if p.startswith("form")]
    assert any(needle in p and "app.js" in p for p in found), found


def test_formdata_with_fields_already_in_the_html_is_fine(tmp_path):
    site = make_site(tmp_path, GOOD)
    (site / "assets" / "app.js").write_text(
        "const d = new FormData(form); d.set('handle', 'x'); d.append('form-name', 'signup');"
        " const n = file.name; if (a.name === 'b') {}")
    assert [p for p in problems(sc.static_check(site, origin=ORIGIN)) if p.startswith("form")] == []


def test_inline_script_is_checked_too(tmp_path):
    # The fixture CSP blocks inline scripts, so check the inline path directly...
    found = nf.script_problems("inline script", "x.name = 'extra'", {"handle"})
    assert found and "inline script" in found[0]
    # ...and through the page parser with a CSP that allows them.
    loose = sc_headers_with_inline_scripts()
    site = make_site(tmp_path, GOOD + "<script>el.setAttribute('name','extra')</script>", headers=loose)
    found = [p for p in problems(sc.static_check(site, origin=ORIGIN)) if p.startswith("form")]
    assert any("inline script" in p for p in found), found


def sc_headers_with_inline_scripts() -> str:
    from tests.test_site_check import HEADERS
    return HEADERS.replace("script-src 'self'", "script-src 'self' 'unsafe-inline'")


def test_a_script_on_a_page_without_netlify_forms_is_not_scanned(tmp_path):
    site = make_site(tmp_path)
    (site / "assets" / "app.js").write_text("err.name = 'TimeoutError';")
    assert problems(sc.static_check(site, origin=ORIGIN)) == []


def test_report_is_still_valid_json(tmp_path):
    result = sc.static_check(make_site(tmp_path, GOOD), origin=ORIGIN)
    assert json.loads(json.dumps(result))["ok"] is True
