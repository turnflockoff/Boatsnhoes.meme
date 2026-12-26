"""Letters piled up or pulled apart can't hide the disclaimer either (`disclaimer-v7`, 0.5.244).

On 0.5.243 the disclaimer check worked out the text's size but never its spacing. Measured in
Chromium on the real `mine.html` with the real `site.css`, at 390 and 1440 px wide (each
character's box from a Range, and a picture of the paragraph):
  * `letter-spacing:-1em`: every letter in one spot, the whole line pushed 1,826px off the left
    edge (100% of neighbouring letters overlapping);
  * `-.3em`: 33% of letters overlapping, unreadable; `-.2em`: letters run into each other,
    unreadable in the picture; `-1vw` (-3.9px on a phone): 38% overlapping;
    `calc(1em - 30px)` (-18px): off the left edge;
  * `footer{font-size:24px;letter-spacing:-.1em}` with the paragraph back at 12px: the browser
    turns `-.1em` into -2.4px on the footer and the 12px text inherits that px, -0.2em of it;
  * `2em`: a column of loose letters, 29 lines on a phone; `3em`: the longest words run past
    the right edge (482px on a 390px screen, which the site clips);
  * `word-spacing:-.2em`: the words run together ("workonthisnetwork"); `-1em`: 38% overlapping.
All of them passed `site_check static`. Still readable there, and passing here: `-.1em` (tight
but clear), `-10%` (Chromium keeps the share: -10% of the text's own size), `1em` (spaced out
but readable), `normal`, `word-spacing:-.1em`, `word-spacing:50em` (one word a line), and the
invalid `letter-spacing:5` (a bare number: the browser drops it).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app import disclaimer_check as dc
from tests.test_disclaimer_styles import check, check_linked, styled
from tests.test_disclaimer_vars import _real_check

REPO = Path(__file__).resolve().parents[2]
LAST = "footer p:last-child"


# ------------------------------------------------------------------ measured on the real page

@pytest.mark.parametrize("extra, words", [
    (f"{LAST}{{letter-spacing:-1em}}", "letter-spacing comes out -1em of the 12px text"),
    (f"{LAST}{{letter-spacing:-.3em}}", "-0.3em"),
    (f"{LAST}{{letter-spacing:-.2em}}", "letters pile on top of each other"),
    (f"{LAST}{{letter-spacing:-.15em}}", "needs at least -0.1em"),
    (f"{LAST}{{letter-spacing:-20%}}", "letter-spacing:-20%"),
    (f"{LAST}{{letter-spacing:-1vw}}", "-0.325em of the 12px text, needs at least -0.1em on a 390px"),
    (f"{LAST}{{letter-spacing:calc(1em - 30px)}}", "-1.5em"),
    (f"footer{{font-size:24px;letter-spacing:-.1em}} {LAST}{{font-size:12px}}",
     "-0.2em of the 12px text"),
    (f"{LAST}{{letter-spacing:2em}}", "letters pulled too far apart: letter-spacing comes out 2em"),
    (f"{LAST}{{letter-spacing:3em}}", "at most 1em reads"),
    (f"{LAST}{{word-spacing:-.2em}}", "words run into each other: word-spacing comes out -0.2em"),
    (f"{LAST}{{word-spacing:-1em}}", "word-spacing:-1em"),
])
def test_piled_or_pulled_apart_disclaimer_fails_the_real_page(tmp_path, extra, words):
    ok, why = _real_check(tmp_path, extra)
    assert not ok, why
    assert "a visitor can't see it" in why and words in why, why
    assert dc.RULE in why


@pytest.mark.parametrize("extra", [
    "",
    f"{LAST}{{letter-spacing:-.1em}}",
    f"{LAST}{{letter-spacing:-10%}}",
    f"{LAST}{{letter-spacing:1em}}",
    f"{LAST}{{letter-spacing:normal}}",
    f"{LAST}{{letter-spacing:.2em}}",  # the site's own widest tracking (.badge, .kicker)
    f"{LAST}{{letter-spacing:-.065em}}",  # the site's own tightest (the subpage h1)
    f"{LAST}{{word-spacing:-.1em}}",
    f"{LAST}{{word-spacing:50em}}",
    f"{LAST}{{letter-spacing:5}}",  # invalid: dropped
    f"{LAST}{{letter-spacing:bogus}}",  # invalid: dropped
    f"{LAST}{{font:12px a;letter-spacing:.2em}}",
])
def test_readable_spacing_still_passes_the_real_page(tmp_path, extra):
    ok, why = _real_check(tmp_path, extra)
    assert ok, why


# ------------------------------------------------------------------ how the amount is worked out

def test_an_em_amount_counts_from_the_element_that_sets_it():
    # the browser makes -.1em into px on the footer (24px there), and the 12px text inherits px
    ok, why = check(styled("footer{font-size:24px;letter-spacing:-.1em} footer p{font-size:12px}"))
    assert not ok and "-0.2em of the 12px text" in why and "of that element's 24px font" in why
    # set on the paragraph itself, the same -.1em is fine
    assert check(styled("footer{font-size:24px} footer p{font-size:12px;letter-spacing:-.1em}"))[0]


def test_a_percentage_counts_from_the_texts_own_size():
    # Chromium keeps "-10%" as the computed value: it is a share of the text, wherever set
    assert check(styled("footer{font-size:24px;letter-spacing:-10%} footer p{font-size:12px}"))[0]
    ok, why = check(styled("footer{letter-spacing:-15%} footer p{font-size:12px}"))
    assert not ok and "-0.15em" in why


def test_an_em_amount_counts_from_the_largest_size_the_element_may_have():
    # two rules may give the footer 12px or 30px: -.1em of 30px on 12px text piles up
    ok, why = check(styled("footer{font-size:12px} footer.x, footer{font-size:30px;letter-spacing:-.1em}"
                           " footer p{font-size:12px}"))
    assert not ok and "-0.25em" in why


def test_rem_counts_from_the_root():
    ok, why = check(styled(f"html{{font-size:40px}} footer p{{font-size:12px;letter-spacing:-.1rem}}"))
    assert not ok and "-0.333em" in why


def test_viewport_units_are_worked_out_on_both_screens():
    # -.2vw is -0.78px on a phone (-0.065em of 12px: fine) and -2.88px on a desktop (-0.24em)
    ok, why = check(styled("footer p{font-size:12px;letter-spacing:-.2vw}"))
    assert not ok and "1440px-wide" in why


def test_an_invalid_value_leaves_the_inherited_one_in_place():
    ok, why = check(styled("footer{letter-spacing:-1em} footer p{letter-spacing:5}"))
    assert not ok and "letter-spacing:-1em from `footer" in why
    # a valid closer value wins over the bad one above it
    assert check(styled("footer{letter-spacing:-1em} footer p{letter-spacing:normal}"))[0]


def test_inherit_and_unset_take_the_parents_value():
    for word in ("inherit", "unset"):
        ok, why = check(styled(f"footer{{letter-spacing:-1em}} footer p{{letter-spacing:{word}}}"))
        assert not ok, word
    for word in ("initial", "revert"):
        assert check(styled(f"footer{{letter-spacing:-1em}} footer p{{letter-spacing:{word}}}"))[0], word


def test_variables_and_inline_styles_count():
    ok, why = check(styled(":root{--t:-1em} footer p{letter-spacing:var(--t)}"))
    assert not ok and "--t:-1em" in why
    ok, why = check(styled(body=f'<p style="word-spacing:-2em">{dc_approved()}</p>'))
    assert not ok and "the inline style on <p>" in why


def test_a_linked_stylesheet_counts(tmp_path):
    ok, why = check_linked(tmp_path, "footer p{letter-spacing:-.5em}")
    assert not ok and "/assets/site.css" in why


def test_an_amount_it_cant_work_out_counts_as_hidden():
    ok, why = check(styled("footer p{letter-spacing:round(1px, 1px)}"))
    assert not ok and "spacing this check can't work out" in why


def test_a_font_size_it_cant_work_out_makes_an_em_amount_unknown():
    ok, why = check(styled("footer{font-size:round(12px, 1px);letter-spacing:.1em}"))
    assert not ok  # the size floor or the spacing floor: either way it can't tell


def test_a_rule_that_may_not_apply_still_counts():
    ok, why = check(styled("footer p:has(a){letter-spacing:-1em}"))
    assert not ok and "can't fully read" in why


def test_text_elsewhere_on_the_page_is_not_checked():
    assert check(styled("main p{letter-spacing:-1em} header{word-spacing:-5em}"))[0]


@pytest.mark.parametrize("value, owner, text, want", [
    ("normal", 12, 12, 0.0), ("initial", 12, 12, 0.0), ("0", 12, 12, 0.0),
    ("-1px", 12, 12, -1.0), ("-.1em", 24, 12, -2.4), ("-10%", 24, 12, -1.2),
    ("1ch", 10, 12, 5.0), ("calc(1em - 30px)", 12, 12, -18.0), ("-1vw", 12, 12, -3.9),
    ("min(-1px, -2px)", 12, 12, -2.0), ("1pt", 12, 12, 4 / 3),
])
def test_spacing_px(value, owner, text, want):
    assert dc._spacing_px(value, owner, text, 16.0, (390, 844)) == pytest.approx(want)


@pytest.mark.parametrize("value, want", [
    ("5", dc._DROPPED), ("bogus", dc._DROPPED), ("round(1px, 1px)", dc._UNKNOWN),
])
def test_spacing_px_dropped_or_unknown(value, want):
    assert dc._spacing_px(value, 12, 12, 16.0, (390, 844)) == want


def test_the_bars_and_the_docs():
    assert dc.MIN_SPACING_EM == -0.1 and dc.MAX_LETTER_SPACING_EM == 1.0
    assert dc.RULE in ("disclaimer-v7", "disclaimer-v8", "disclaimer-v9")  # v8 (0.5.245): 3D transforms
    doc = " ".join(dc.__doc__.split())
    assert "`disclaimer-v7`" in doc and "MIN_SPACING_EM" in doc and "MAX_LETTER_SPACING_EM" in doc
    not_checked = doc.split("Not checked:")[-1]
    assert "letter-spacing" not in not_checked
    assert "font-stretch" in not_checked  # next gaps, honestly (v8 took perspective)
    site = (REPO / "prototype" / "app" / "site_check.py").read_text(encoding="utf-8")
    assert "disclaimer-v7" in site
    text = (REPO / "docs" / "plan" / "COMPLIANCE-DRAFTS.md").read_text(encoding="utf-8")
    assert "`disclaimer-v7`" in text and "letter-spacing" in text


def test_every_real_page_clears_the_spacing_bars():
    from app import site_check as sc
    approved = dc.approved_text(REPO)
    pages = sc._list_pages(REPO, sc.hidden_prefixes(REPO))
    assert len(pages) == 12
    for page in pages:
        ok, why = dc.check_page(page, (REPO / page).read_text(encoding="utf-8"), approved, REPO)
        assert ok, why


def dc_approved() -> str:
    from tests.test_disclaimer import APPROVED
    return APPROVED
