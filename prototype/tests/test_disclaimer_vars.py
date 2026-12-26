"""CSS variables, calc() sums and a negative opacity can't hide the disclaimer either (`disclaimer-v4`).

On 0.5.240 the disclaimer check only understood plain values. `display:var(--d)` with
`:root{--d:none}`, `display:var(--missing, none)`, `left:calc(50% - 99999px)`,
`left:min(-9999px, 0px)`, `opacity:calc(1 - 1)`, `opacity:-1` (the browser treats it as 0) and
`font-size:calc(0px)` all hid the words from every visitor while `site_check static` still said
the page carried them. Measured in Chromium on the real `mine.html` with the real `site.css`, at
390 and 1440 px wide: every one of those left 0 visible pixels or an opacity of 0, while
`left:calc(50% - 10px)`, a variable set nowhere, and `top:clamp(0px, 9999px, 99999px)` stayed
visible.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app import disclaimer_check as dc
from app import site_check as sc
from tests.test_disclaimer import APPROVED
from tests.test_disclaimer_styles import P, check, check_linked, styled

REPO = Path(__file__).resolve().parents[2]
LAST = "footer p:last-child"


def _real_mine(tmp_path: Path, extra_css: str = "", attr: str = "") -> tuple[Path, str]:
    root = tmp_path / "real"
    (root / "assets").mkdir(parents=True)
    css = (REPO / "assets" / "site.css").read_text(encoding="utf-8") + "\n" + extra_css
    (root / "assets" / "site.css").write_text(css, encoding="utf-8")
    html = (REPO / "mine.html").read_text(encoding="utf-8")
    if attr:
        foot = html.rindex("<footer")
        last = html.rindex("<p", foot)
        assert html[last:last + 3] == "<p>", "the disclaimer is the footer's last plain <p>"
        html = html[:last] + f"<p {attr}>" + html[last + 3:]
    (root / "mine.html").write_text(html, encoding="utf-8")
    return root, html


def _real_check(tmp_path, extra_css="", attr=""):
    root, html = _real_mine(tmp_path, extra_css, attr)
    return dc.check_page("mine.html", html, dc.approved_text(REPO), root)


# ------------------------------------------------------------------ the real site

def test_the_real_pages_still_pass_with_their_variables():
    # site.css styles the footer with var(--muted), var(--line)...: none of that may trip it.
    approved = dc.approved_text(REPO)
    css = (REPO / "assets" / "site.css").read_text(encoding="utf-8")
    assert "var(--" in css and "calc(" in css and "min(" in css and "clamp(" in css
    pages = sc._list_pages(REPO, sc.hidden_prefixes(REPO))
    assert len(pages) == 12
    for page in pages:
        ok, why = dc.check_page(page, (REPO / page).read_text(encoding="utf-8"), approved, REPO)
        assert ok, why


def test_a_variable_added_to_the_real_site_css_fails_the_real_page(tmp_path):
    ok, why = _real_check(tmp_path, f":root{{--quiet:none}} {LAST}{{display:var(--quiet)}}")
    assert not ok
    assert "a visitor can't see it" in why
    assert "display:none" in why and "--quiet:none from `:root` in /assets/site.css" in why
    assert "written display:var(--quiet)" in why


def test_a_fallback_on_the_real_page_fails_it(tmp_path):
    ok, why = _real_check(tmp_path, attr='style="display:var(--nope, none)"')
    assert not ok
    assert "the fallback in var(--nope, none)" in why


def test_the_real_variables_resolve_to_the_real_colours(tmp_path):
    # --bg is the page background; a rule that makes the disclaimer transparent through a
    # variable is caught, the real var(--muted) is not.
    ok, why = _real_check(tmp_path, f":root{{--see-through:#0000}} {LAST}{{color:var(--see-through)}}")
    assert not ok and "color:#0000" in why
    assert _real_check(tmp_path / "b", f"{LAST}{{color:var(--muted)}}")[0]


@pytest.mark.parametrize("extra", [
    f"{LAST}{{position:absolute;left:calc(50% - 99999px)}}",
    f"{LAST}{{opacity:-1}}",
    f"{LAST}{{opacity:calc(1 - 1)}}",
])
def test_the_measured_cases_on_the_real_page(tmp_path, extra):
    assert not _real_check(tmp_path, extra)[0]


# ------------------------------------------------------------------ variables

@pytest.mark.parametrize("css, shows", [
    (f":root{{--d:none}} {LAST}{{display:var(--d)}}", "display:none"),
    (f"footer{{--d:none}} {LAST}{{display:var(--d)}}", "display:none"),
    (f"{LAST}{{--d:none;display:var(--d)}}", "display:none"),
    (f"{LAST}{{display:var(--nope, none)}}", "display:none"),
    (f"{LAST}{{display:var(--nope, var(--also-nope, none))}}", "display:none"),
    (f":root{{--a:var(--b);--b:none}} {LAST}{{display:var(--a)}}", "display:none"),
    (f":root{{--o:0}} {LAST}{{opacity:var(--o)}}", "opacity:0"),
    (f":root{{--x:-9999px}} {LAST}{{position:absolute;left:var(--x)}}", "left:-9999px"),
    (f":root{{--p:absolute}} {LAST}{{position:var(--p);left:-9999px}}", "position:absolute"),
    (f":root{{--m:-9999px}} {LAST}{{margin:var(--m) 0}}", "margin:-9999px 0"),
    (f":root{{--clear:transparent}} footer{{color:var(--clear)}}", "color:transparent"),
    (f":root{{--v:hidden}} footer{{visibility:var(--v)}}", "visibility:hidden"),
    (f":root{{--s:0}} {LAST}{{font-size:var(--s)}}", "font-size:0"),
    (f":root{{--t:scale(0)}} {LAST}{{transform:var(--t)}}", "transform:scale(0)"),
    (f":root{{--a:-5000px;--b:5000px}} {LAST}{{position:absolute;left:calc(var(--a) - var(--b))}}",
     "left:calc(-5000px - 5000px)"),
    (f":root{{--w:1px}} {LAST}{{width:var(--w);height:var(--w);overflow:hidden}}", "width:1px"),
    (f":root{{--D:none}} {LAST}{{display:var(--D)}}", "display:none"),
])
def test_a_variable_that_hides_it_fails(css, shows):
    ok, why = check(styled(css))
    assert not ok, css
    assert "a visitor can't see it" in why
    assert shows in why


def test_an_inline_custom_property_counts():
    ok, why = check(styled(body=f'<p style="--gone:none;display:var(--gone)">{APPROVED}</p>'))
    assert not ok
    assert "--gone:none from the inline style on <p>" in why


def test_a_custom_property_from_a_linked_stylesheet_counts(tmp_path):
    ok, why = check_linked(tmp_path, f":root{{--gone:none}}\n{LAST}{{display:var(--gone)}}")
    assert not ok
    assert "--gone:none from `:root` in /assets/site.css" in why


def test_a_closer_setting_wins_like_in_the_browser():
    # The footer sets --d again, nearer the paragraph than :root, so the paragraph is shown.
    assert check(styled(f":root{{--d:none}} footer{{--d:block}} {LAST}{{display:var(--d)}}"))[0]


def test_two_rules_on_the_same_element_both_count():
    # No cascade is run: either value may be the one a visitor gets, so the hiding one counts.
    ok, why = check(styled(f"footer{{--d:block}} footer .wrap{{--d:none}} {LAST}{{display:var(--d)}}"))
    assert not ok and "--d:none" in why


def test_a_setting_from_a_selector_it_cant_read_doesnt_stop_the_search():
    # footer:has(a) may not match; if it doesn't, :root's value is the one used.
    ok, why = check(styled(f":root{{--d:none}} footer:has(a){{--d:block}} {LAST}{{display:var(--d)}}"))
    assert not ok and "--d:none from `:root`" in why


def test_initial_means_the_fallback_is_used():
    ok, why = check(styled(f":root{{--d:block}} footer{{--d:initial}} {LAST}{{display:var(--d, none)}}"))
    assert not ok and "the fallback in var(--d, none)" in why


def test_inherit_keeps_looking_further_up():
    ok, _ = check(styled(f":root{{--d:none}} footer{{--d:inherit}} {LAST}{{display:var(--d)}}"))
    assert not ok


def test_print_only_variables_are_skipped():
    assert check(styled(f"@media print{{:root{{--d:none}}}} {LAST}{{display:var(--d, block)}}"))[0]


def test_a_phone_only_variable_counts():
    ok, _ = check(styled(f"@media (max-width:600px){{:root{{--d:none}}}} {LAST}{{display:var(--d)}}"))
    assert not ok


@pytest.mark.parametrize("css", [
    f"{LAST}{{display:var(--missing)}}",                     # dropped by the browser: inline
    f":root{{--muted:#aaa29b}} body{{background:#090705}} footer{{color:var(--muted)}}",  # dark page, as on the site
    f":root{{--d:block}} {LAST}{{display:var(--d, none)}}",  # set, so the fallback isn't used
    f":root{{--a:var(--b);--b:var(--a)}} {LAST}{{display:var(--a)}}",  # a loop: dropped
    f":root{{--x:-9999px}} {LAST}{{left:var(--x)}}",          # not positioned: does nothing
    f":root{{--half:50%}} {LAST}{{position:absolute;left:var(--half);transform:translateX(-50%)}}",
    f":root{{--d:none}} .menu{{display:var(--d)}}",           # a rule that misses the footer
    f":root{{--o:.6}} {LAST}{{opacity:var(--o)}}",
    f"{LAST}{{content:var(--x)}}",                            # a property that can't hide
    f"{LAST}{{width:var(--w, calc(100% - 40px))}}",
])
def test_variables_that_leave_it_visible_pass(css):
    ok, why = check(styled(css))
    assert ok, why


def test_too_many_combinations_count_as_hidden_with_a_message():
    # Each of the 9 variables is set twice on the same element (no cascade is run): 2**9 = 512.
    sets = " ".join(f"footer .wrap{{--v{i}:0px}} div.wrap{{--v{i}:1px}}" for i in range(9))
    total = " + ".join(f"var(--v{i})" for i in range(9))
    ok, why = check(styled(f"{sets} {LAST}{{margin-top:calc({total})}}"))
    assert not ok
    assert f"more than {dc.MAX_VAR_COMBOS} combinations of CSS variables" in why


def test_var_refs_reads_names_fallbacks_and_nesting():
    refs = dc._var_refs("calc(var(--a) - var(--b, var(--c, 1px)))")
    assert [(name, fb) for _s, _e, name, fb in refs] == [("--a", None), ("--b", "var(--c, 1px)")]
    assert dc._var_refs("navvar(--x)") == []           # part of another name
    assert dc._var_refs("var(--s, ')')")[0][3] == "')'"  # a bracket in quotes
    assert dc._var_refs("var(--open")[0][2] == "--open"  # unclosed runs to the end, as in CSS


# ------------------------------------------------------------------ calc(), min(), max(), clamp()

@pytest.mark.parametrize("css, shows", [
    (f"{LAST}{{position:absolute;left:calc(-9999px)}}", "left:calc(-9999px)"),
    (f"{LAST}{{position:absolute;left:calc(50% - 99999px)}}", "left:calc(50% - 99999px)"),
    (f"{LAST}{{position:absolute;left:min(-9999px, 0px)}}", "left:min(-9999px, 0px)"),
    (f"{LAST}{{position:absolute;left:max(-9999px, -10000px)}}", "left:max"),
    (f"{LAST}{{position:absolute;left:clamp(-99999px, -9999px, 0px)}}", "left:clamp"),
    (f"{LAST}{{position:absolute;left:calc(-1 * 600px)}}", "left:calc(-1 * 600px)"),
    (f"{LAST}{{position:absolute;left:calc(-1200px / 2)}}", "left:calc(-1200px / 2)"),
    (f"{LAST}{{position:absolute;left:calc((10px - 20px) * 100)}}", "left:calc"),
    (f"{LAST}{{position:absolute;left:calc(calc(-50vw) - 60vw)}}", "left:calc"),
    (f"{LAST}{{position:absolute;left:-webkit-calc(-9999px)}}", "left:-webkit-calc"),
    (f"{LAST}{{position:absolute;top:calc(-100vh - 1px)}}", "top:calc"),
    (f"{LAST}{{margin-left:calc(-9999px + 1em)}}", "margin-left:calc"),
    (f"{LAST}{{transform:translateX(calc(-9999px))}}", "transform:translatex(calc(-9999px))"),
    (f"{LAST}{{translate:calc(-100vw - 10px)}}", "translate:calc"),
    (f"{LAST}{{opacity:calc(1 - 1)}}", "opacity:calc(1 - 1)"),
    (f"{LAST}{{opacity:-1}}", "opacity:-1"),
    (f"{LAST}{{opacity:-50%}}", "opacity:-50%"),
    (f"{LAST}{{opacity:min(0, 1)}}", "opacity:min(0, 1)"),
    (f"{LAST}{{transform:scale(calc(1 - 1))}}", "transform:scale(calc(1 - 1))"),
    (f"{LAST}{{scale:calc(0)}}", "scale:calc(0)"),
    (f"{LAST}{{font-size:calc(0px)}}", "font-size:calc(0px)"),
    (f"{LAST}{{font-size:calc(1em - 1em)}}", "font-size:calc(1em - 1em)"),
    (f"{LAST}{{font-size:max(0px, calc(1px - 50vw))}}", "font-size:max"),
    (f"{LAST}{{text-indent:calc(-9999px)}}", "text-indent:calc(-9999px)"),
    (f"{LAST}{{width:calc(2px - 1px);height:calc(1px);overflow:hidden}}", "squeezed"),
    (f"{LAST}{{width:calc(1px - 100%);overflow:hidden}}", "squeezed"),
    (f"{LAST}{{clip-path:inset(calc(25% + 25%))}}", "clip-path:inset(calc(25% + 25%))"),
])
def test_a_sum_that_hides_it_fails(css, shows):
    ok, why = check(styled(css))
    assert not ok, css
    assert shows in why


@pytest.mark.parametrize("css", [
    f"{LAST}{{position:absolute;left:calc(50% - 10px);transform:translateX(-50%)}}",
    f"{LAST}{{position:absolute;left:calc(50% - 10px)}}",
    f"{LAST}{{position:relative;top:clamp(0px, 9999px, 99999px)}}",  # further down: scroll to it
    f"{LAST}{{position:absolute;left:calc(100% - 40px)}}",
    f"{LAST}{{width:min(1100px, calc(100% - 40px));overflow:hidden}}",  # the real .wrap
    f"{LAST}{{font-size:clamp(12px, 2vw, 16px)}}",
    f"{LAST}{{font-size:calc(1em + 2px)}}",
    f"{LAST}{{opacity:calc(1 - .4)}}",
    f"{LAST}{{opacity:1.5}}",
    f"{LAST}{{position:absolute;left:round(-9999px, 1px)}}",  # a math function it doesn't read
    f"{LAST}{{position:absolute;left:calc(-9999px}}",          # broken: the browser drops it
    f"{LAST}{{position:absolute;left:calc(1px / 0)}}",
    f"{LAST}{{position:absolute;left:calc(-9999ch)}}",         # a unit it doesn't read
    f"{LAST}{{width:calc(2px);height:2px;overflow:hidden}}",
    f"{LAST}{{transform:scale(calc(-1))}}",                    # mirrored, still visible
    f"{LAST}{{transform:scaleZ(0)}}",                          # flat already: still visible
    f"{LAST}{{position:absolute;left:calc(-1000px / 4)}}",     # -250px: a small nudge
])
def test_sums_that_leave_it_visible_pass(css):
    ok, why = check(styled(css))
    assert ok, why


def test_amounts_keep_one_unit_and_work_out_mixed_units_per_page_size():
    assert dc._amounts("calc(-9999px)") == [(-9999.0, "px")]
    assert dc._amounts("calc(10% * 3)") == [(30.0, "%")]
    assert dc._amounts("calc(2 * 3)") == [(6.0, "")]
    mixed = dc._amounts("calc(50% - 10px)")
    assert [u for _n, u in mixed] == ["vw", "vw"]
    assert mixed[0][0] == pytest.approx((195 - 10) * 100 / 390)
    assert mixed[1][0] == pytest.approx((720 - 10) * 100 / 1440)
    assert dc._amounts("calc(50% - 10px)", px=True) == [(185.0, "px"), (710.0, "px")]
    assert dc._amounts("clamp(1px, 5px, 3px)") == [(3.0, "px")]
    assert dc._amounts("min(1em, 20px)", px=True) == [(16.0, "px"), (16.0, "px")]
    assert dc._amounts("-12.5e1px") == [(-125.0, "px")]
    for broken in ("calc()", "calc(1px +)", "calc(1px 2px)", "calc(1px / 0)", "sin(1)",
                   "calc(" * 400 + "1px" + ")" * 400, "none", ""):
        assert dc._amounts(broken) == [], broken


def test_a_huge_or_deep_sum_doesnt_crash():
    assert check(styled(f"{LAST}{{left:calc(1e308px * 1e308)}}"))[0] in (True, False)
    deep = "calc(" * 600 + "1px" + ")" * 600
    assert check(styled(f"{LAST}{{position:absolute;left:{deep}}}"))[0]


# ------------------------------------------------------------------ bookkeeping

def test_the_rule_name_is_v4_and_site_check_says_so():
    assert dc.RULE in ("disclaimer-v4", "disclaimer-v5", "disclaimer-v6", "disclaimer-v7", "disclaimer-v8", "disclaimer-v9")  # v5 (0.5.242): colours, filters
    assert "disclaimer-v4" in (REPO / "prototype" / "app" / "site_check.py").read_text(encoding="utf-8")


def test_the_docstring_no_longer_says_variables_are_unchecked():
    doc = " ".join(dc.__doc__.split())
    not_checked = doc.split("Not checked:")[-1]
    assert "variable" not in not_checked and "calc()` or" not in not_checked
    assert "disclaimer-v4" in doc and "var()" in doc


def test_the_compliance_doc_says_variables_are_checked():
    text = (REPO / "docs" / "plan" / "COMPLIANCE-DRAFTS.md").read_text(encoding="utf-8")
    assert "`disclaimer-v4`" in text and "CSS variable" in text


def test_the_plain_paragraph_still_passes():
    assert check(styled())[0]
    assert check(styled(body=P))[0]
