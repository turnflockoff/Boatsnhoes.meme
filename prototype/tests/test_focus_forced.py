"""`focus-forced-v1` (0.5.249): a focus ring must survive Windows' contrast themes.

Found in Chromium on 0.5.248 with forced colours on (Windows "Contrast themes", emulated by
Playwright's `forcedColors: 'active'`): `/assets/site.css` had

    .form input:focus,.form select:focus,.form textarea:focus{border-color:var(--acid);
        outline:none;box-shadow:0 0 0 3px #ff9c2233}

Forced colours throw `box-shadow` away and paint every border in one system colour, so the
"replacement" for the removed outline was gone: Tab onto any of the 5 consent and option
checkboxes or the text-size slider (contribute, meme-lab) and not one pixel changed (pixel
diff of the element before and after focus: 0). Text fields only showed the caret. With
normal colours the same checkboxes' only sign of focus was a 3px glow at 20% orange,
about 1.4:1 against the page (WCAG 1.4.11 asks 3:1 for a focus indicator). `a11y_check`
passed it all, because it accepted any `box-shadow`, `border-color` or `background` as a
replacement.

Fix: the rule no longer says `outline:none`, so the site's own `:focus-visible` outline
(3px orange) shows on form fields like on every link and button; in forced colours the
browser paints it in the theme's colour. After: every focusable element on every subpage
changes when focused, with and without forced colours.

The rule: a `:focus` rule that removes the outline must draw something forced colours keep:
a thicker border than the element's own rule gives it, an underline, `forced-color-adjust:
none`, or an `@media (forced-colors: active)` rule for each of its selectors that puts an
outline or border back. A replacement drawn only with `box-shadow` must also reach 3:1
against the page.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app import a11y_check as ac

from tests.test_a11y_check import GOOD_CSS, make_site, page

REPO = Path(__file__).resolve().parents[2]


def focus_fails(css: str, tmp_path: Path) -> list[str]:
    root = make_site(tmp_path, {"p.html": page()}, css=GOOD_CSS + css)
    return [c["detail"] for c in ac.check_site(root, owner_pages=())["checks"]
            if c["status"] == "fail" and c["name"] == "focus"]


# --------------------------------------------------------------- what forced colours remove

@pytest.mark.parametrize("css", [
    # 0.5.248's own rule, word for word
    ".form input:focus,.form select:focus,.form textarea:focus{border-color:var(--acid);"
    "outline:none;box-shadow:0 0 0 3px #ff9c2233}",
    "input:focus{outline:none;box-shadow:0 0 0 3px #ff9c22}",
    "input:focus{outline:0;border-color:#ff9c22}",
    "button:focus{outline:none;background:#ff9c22;color:#000}",
    "button:focus-visible{outline-style:none;background-color:#ff9c22;color:#000}",
    "a:focus{outline-width:0;box-shadow:inset 0 -3px 0 #ff9c22}",
    # same width as the element's own border: only the colour changes, forced colours undo it
    "input{border:1px solid #3d332c}input:focus{outline:none;border:1px solid #ff9c22}",
    # a thicker border but the element's own rule is unknown: can't tell it's a change
    "input:focus{outline:none;border:2px solid #ff9c22}",
    # links are underlined already unless a rule says otherwise: an underline on focus changes nothing
    "a:focus{outline:none;text-decoration:underline}",
    "a{text-decoration:underline}a:focus{outline:none;text-decoration:underline;color:#ff9c22}",
    # thicker than the plain border, but phones already get that thickness
    "input{border:1px solid #333}@media (max-width:600px){input{border:2px solid #333}}"
    "input:focus{outline:none;border:2px solid #ff9c22}",
    # underline taken off on desktops only: phones see no change
    "a{text-decoration:underline}@media (min-width:700px){a{text-decoration:none}}"
    "a:focus{outline:none;text-decoration:underline}",
    # a forced-colours rule that covers only one of the two selectors
    "input:focus,select:focus{outline:none;box-shadow:0 0 0 3px #ff9c22}"
    "@media (forced-colors: active){input:focus{outline:2px solid}}",
    # a forced-colours rule that removes the outline again
    "input:focus{outline:none;box-shadow:0 0 0 3px #ff9c22}"
    "@media (forced-colors: active){input:focus{outline:none}}",
    # a forced-colours rule for the wrong mode
    "input:focus{outline:none;box-shadow:0 0 0 3px #ff9c22}"
    "@media (forced-colors: none){input:focus{outline:2px solid}}",
])
def test_replacements_forced_colours_remove_fail(css, tmp_path):
    found = focus_fails(css, tmp_path)
    assert any("forced colours" in d and "focus-forced-v1" in d for d in found), (css, found)


def test_failure_says_what_was_removed_and_how_to_fix(tmp_path):
    [detail] = [d for d in focus_fails("input:focus{outline:none;box-shadow:0 0 0 3px #ff9c22}", tmp_path)
                if "forced" in d]
    assert "`input:focus`" in detail and "box-shadow" in detail
    assert "outline:2px solid transparent" in detail and "@media (forced-colors: active)" in detail


# --------------------------------------------------------------- what forced colours keep

@pytest.mark.parametrize("css", [
    "input:focus{outline:none;box-shadow:0 0 0 3px #ff9c22}"
    "@media (forced-colors: active){input:focus{outline:2px solid}}",
    "input:focus{outline:none;box-shadow:0 0 0 3px #ff9c22}"
    "@media (forced-colors:active){input:focus{outline-style:solid}}",
    "input:focus,select:focus{outline:none;box-shadow:0 0 0 3px #ff9c22}"
    "@media (forced-colors: active){select:focus,input:focus{border:3px solid}}",
    "a{text-decoration:none}a:focus{outline:none;text-decoration:underline}",
    ".footlinks a{text-decoration:none}.footlinks a:focus-visible{outline:none;text-decoration-line:underline}",
    "input{border:1px solid #3d332c}input:focus{outline:none;border:3px solid #ff9c22}",
    "input{border-width:1px}input:focus{outline:none;border-width:2px;border-color:#ff9c22}",
    "button:focus{outline:none;box-shadow:0 0 0 3px #ff9c22;forced-color-adjust:none}",
    "input{border:thin solid #333}input:focus{outline:none;border:thick solid #ff9c22}",
    "input{border:none}input:focus{outline:none;border:2px solid #ff9c22}",
    "input{border-bottom:0}input:focus{outline:none;border-bottom:2px solid #ff9c22}",
    # a print-only border doesn't count as the element's own on screen
    "input{border:1px solid #333}@media print{input{border:4px solid}}input:focus{outline:none;border:2px solid #ff9c22}",
    # the trick the failure suggests: invisible normally, painted in forced colours
    "input:focus{outline:2px solid transparent;box-shadow:0 0 0 3px #ff9c22}",
    # not a removal at all
    "input:focus{border-color:#ff9c22}",
])
def test_replacements_forced_colours_keep_pass(css, tmp_path):
    assert focus_fails(css, tmp_path) == [], css


@pytest.mark.parametrize("css", [
    "@media (forced-colors: active){input:focus{outline:none;border:3px solid}}",
    "@media (forced-colors: active){input:focus{outline:none;background:Highlight}}",
])
def test_forced_colour_rules_are_not_themselves_checked_as_removals(css, tmp_path):
    # what a forced-colours-only rule draws in that mode is its own business (checked by eye)
    assert focus_fails(css, tmp_path) == []


@pytest.mark.parametrize("css", [
    "input:focus{outline:2px solid transparent}",
    "input:focus{outline:2px solid;outline-color:transparent}",
])
def test_transparent_outline_alone_shows_nothing_in_normal_colours(css, tmp_path):
    found = focus_fails(css, tmp_path)
    assert any("transparent outline only shows in forced" in d for d in found), (css, found)


def test_faint_shadow_beside_a_transparent_outline_fails(tmp_path):
    found = focus_fails("input:focus{outline:2px solid transparent;box-shadow:0 0 0 3px #ff9c2233}", tmp_path)
    assert any("box-shadow" in d and "3.0:1" in d for d in found), found


# --------------------------------------------------------------- a faint glow fails with any colours

@pytest.mark.parametrize("css", [
    "input:focus{outline:none;box-shadow:0 0 0 3px #ff9c2233}"
    "@media (forced-colors: active){input:focus{outline:2px solid}}",
    "input:focus{outline:none;box-shadow:0 0 0 3px rgba(255,156,34,.2)}"
    "@media (forced-colors: active){input:focus{outline:2px solid}}",
    "input:focus{outline:none;box-shadow:0 0 0 3px #1a1612}"
    "@media (forced-colors: active){input:focus{outline:2px solid}}",
])
def test_faint_box_shadow_ring_fails(css, tmp_path):
    found = focus_fails(css, tmp_path)
    assert any("3.0:1" in d and "box-shadow" in d for d in found), (css, found)


def test_faint_glow_beside_a_border_change_is_not_judged_on_the_glow(tmp_path):
    css = ("input:focus{outline:none;border-color:#ff9c22;box-shadow:0 0 0 3px #ff9c2233}"
           "@media (forced-colors: active){input:focus{outline:2px solid}}")
    assert focus_fails(css, tmp_path) == []


def test_strong_box_shadow_ring_passes_contrast(tmp_path):
    css = ("input:focus{outline:none;box-shadow:0 0 0 3px #ff9c22}"
           "@media (forced-colors: active){input:focus{outline:2px solid}}")
    assert focus_fails(css, tmp_path) == []


# --------------------------------------------------------------- the real site

def test_real_site_passes():
    result = ac.check_site(REPO)
    bad = [c for c in result["checks"] if c["status"] == "fail"]
    assert result["ok"], bad


def test_real_form_fields_keep_the_site_focus_outline():
    css = (REPO / "assets" / "site.css").read_text()
    rules = ac.parse_css(css)
    form_focus = [r for r in rules if ".form input:focus" in r.selector and not r.media]
    assert form_focus, "the form-field focus rule moved"
    for r in form_focus:
        assert r.decls.get("outline", "").strip() not in ("none", "0", "0px")
    assert any(r.selector == ":focus-visible" and "solid" in r.decls.get("outline", "") for r in rules)


def test_0_5_248_stylesheet_fails_only_on_the_form_rule(tmp_path):
    css = (REPO / "assets" / "site.css").read_text()
    old = css.replace(
        ".form input:focus,.form select:focus,.form textarea:focus{border-color:var(--acid);",
        ".form input:focus,.form select:focus,.form textarea:focus{border-color:var(--acid);outline:none;", 1)
    assert old != css
    root = tmp_path / "site"
    import shutil
    shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", "prototype", "docs", "kaggle"))
    (root / "assets" / "site.css").write_text(old)
    bad = [c for c in ac.check_site(root)["checks"] if c["status"] == "fail"]
    assert bad and all(c["name"] == "focus" and ".form input:focus" in c["detail"] for c in bad), bad
