"""`scroll-keys-v1` (0.5.247): a box that scrolls sideways must be reachable by keyboard.

Found with axe-core 4.14.1 in Chromium at 390 px on 0.5.246: the wide tables on /tokenomics
(2), /litepaper (2) and /meme-lab (1), and the diagram on /litepaper, sit in `overflow-x:auto`
boxes (`.tablewrap`, `.prose pre`) with nothing focusable inside, so someone using only a
keyboard (or a switch) could never scroll them and never saw the cut-off columns
(`scrollable-region-focusable`, WCAG 2.1.1). Our own `a11y_check` passed all of them.

The rule: an element a page stylesheet, `<style>` block or `style=""` gives `overflow`,
`overflow-x` or `overflow-y` of `auto` or `scroll` must either hold something focusable
(a link, button, field, `tabindex="0"`), or itself have `tabindex="0"`, `role="region"` and a
name (`aria-label`, or `aria-labelledby` naming text), so Tab reaches it, arrow keys scroll
it and a screen reader says what it is.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac
from tests.test_a11y_check import BODY, GOOD_CSS, make_site, page

REPO = Path(__file__).resolve().parents[2]
WIDE = ".tablewrap{overflow-x:auto}\n"
TABLE = "<table><tr><th>A</th><th>B</th></tr></table>"


def _checks(tmp_path: Path, box: str, css: str = WIDE, name: str = "p.html", **kw):
    body = BODY.replace("</section></main>", box + "</section></main>")
    root = make_site(tmp_path, {name: page(body)}, css=GOOD_CSS + css)
    return ac.check_site(root, **kw)["checks"]


def _scroll(checks, status="fail"):
    return [c for c in checks if c["name"] == "scroll-keys" and c["status"] == status]


# ---------------------------------------------------------------- what fails

@pytest.mark.parametrize("box", [
    f'<div class="tablewrap">{TABLE}</div>',                                      # 0.5.246 tables
    f'<div class="tablewrap" tabindex="-1" role="region" aria-label="T">{TABLE}</div>',
    f'<div class="tablewrap" tabindex="0">{TABLE}</div>',                          # no role, no name
    f'<div class="tablewrap" tabindex="0" role="region">{TABLE}</div>',            # no name
    f'<div class="tablewrap" tabindex="0" aria-label="T">{TABLE}</div>',           # no role
    f'<div class="tablewrap" tabindex="0" role="region" aria-label="  ">{TABLE}</div>',
    f'<div class="tablewrap" tabindex="0" role="region" aria-labelledby="nope">{TABLE}</div>',
    f'<div class="tablewrap" role="region" aria-label="T">{TABLE}</div>',          # no tabindex
    f'<div class="tablewrap"><a href="/x" tabindex="-1">x</a>{TABLE}</div>',     # Tab skips it
    f'<div class="tablewrap"><a>no href</a>{TABLE}</div>',                       # not focusable
])
def test_a_scroll_box_a_keyboard_cant_reach_or_a_reader_cant_name_fails(tmp_path, box):
    found = _scroll(_checks(tmp_path, box))
    assert len(found) == 1, found
    assert "<div.tablewrap>" in found[0]["detail"]
    assert 'tabindex="0"' in found[0]["detail"] and 'role="region"' in found[0]["detail"]


@pytest.mark.parametrize("css", [
    ".tablewrap{overflow-x:auto}", ".tablewrap{overflow-x:scroll}", ".tablewrap{overflow:auto}",
    ".tablewrap{overflow:hidden auto}", ".tablewrap{overflow-y:AUTO}",
    ".tablewrap{overflow-x:auto !important}", "section .tablewrap{overflow-x:auto}",
    "@media (max-width:600px){.tablewrap{overflow-x:auto}}",
    ":root{--o:auto}.tablewrap{overflow-x:var(--o)}",
])
def test_every_way_of_making_it_scroll_counts(tmp_path, css):
    assert len(_scroll(_checks(tmp_path, f'<div class="tablewrap">{TABLE}</div>', css))) == 1


def test_an_inline_style_counts_too(tmp_path):
    box = f'<pre style="overflow-x: auto">{TABLE}</pre>'
    found = _scroll(_checks(tmp_path, box, css=""))
    assert len(found) == 1 and "<pre>" in found[0]["detail"] and 'style=""' in found[0]["detail"]


def test_the_failure_names_the_rule_that_makes_it_scroll(tmp_path):
    found = _scroll(_checks(tmp_path, f'<div class="tablewrap">{TABLE}</div>'))
    assert "overflow-x:auto from `.tablewrap`" in found[0]["detail"]


# ---------------------------------------------------------------- what passes

@pytest.mark.parametrize("box", [
    f'<div class="tablewrap" tabindex="0" role="region" aria-label="Eras">{TABLE}</div>',
    f'<div class="tablewrap" tabindex="0" role="REGION" aria-labelledby="c">'
    f'<table><caption id="c">Eras</caption><tr><td>1</td></tr></table></div>',
    f'<div class="tablewrap"><table><tr><td><a href="/x">x</a></td></tr></table></div>',
    f'<div class="tablewrap"><button type="button">More</button>{TABLE}</div>',
    f'<div class="tablewrap" hidden>{TABLE}</div>',
    f'<div class="tablewrap" aria-hidden="true">{TABLE}</div>',
])
def test_reachable_named_boxes_and_boxes_with_focusable_insides_pass(tmp_path, box):
    assert not _scroll(_checks(tmp_path, box))


@pytest.mark.parametrize("css", [
    ".tablewrap{overflow-x:hidden}", ".tablewrap{overflow:clip}", ".tablewrap{overflow:visible}",
    ".tablewrap{overflow-wrap:anywhere}",               # not a scroll setting at all
    "@media print{.tablewrap{overflow-x:auto}}",        # nobody scrolls paper
    ".tablewrap::before{overflow:auto}",                # a pseudo-element isn't the box
    "body{overflow-x:auto}", "html{overflow-y:scroll}",  # the page itself scrolls by keyboard
])
def test_settings_that_dont_make_a_keyboard_trap_pass(tmp_path, css):
    assert not _scroll(_checks(tmp_path, f'<div class="tablewrap">{TABLE}</div>', css))


@pytest.mark.parametrize("css", ["body{overflow-x:auto}", "html{overflow:scroll}"])
def test_the_page_itself_never_fails_even_with_nothing_focusable(css):
    doc = ac.parse_html("<!DOCTYPE html><html lang=en><body><p>Just words.</p></body></html>")
    assert not ac.check_scroll_keys(doc, ac.parse_css(css))


def test_a_selector_beyond_the_checker_is_a_note_not_a_pass_or_a_fail(tmp_path):
    checks = _checks(tmp_path, f'<div class="tablewrap">{TABLE}</div>',
                     css=".tablewrap:has(> table){overflow-x:auto}")
    assert not _scroll(checks)
    assert len(_scroll(checks, "note")) == 1


def test_owner_page_finding_is_a_note(tmp_path):
    checks = _checks(tmp_path, f'<div class="tablewrap">{TABLE}</div>', name="index.html",
                     owner_pages=["index.html"])
    assert not _scroll(checks) and len(_scroll(checks, "note")) == 1


def test_one_box_matched_by_two_rules_is_one_finding(tmp_path):
    css = ".tablewrap{overflow-x:auto}\ndiv.tablewrap{overflow-y:auto}"
    assert len(_scroll(_checks(tmp_path, f'<div class="tablewrap">{TABLE}</div>', css))) == 1


# ---------------------------------------------------------------- the real site

def test_every_real_page_passes():
    checks = ac.check_site(REPO)["checks"]
    assert not _scroll(checks)
    assert not [c for c in checks if c["status"] == "fail"]


def test_the_0_5_246_pages_fail():
    """The five boxes axe found, put back the way 0.5.246 had them, all fail (the litepaper
    status table holds a link, so Tab already reached it; axe agrees)."""
    pages = {}
    for name in ("tokenomics.html", "litepaper.html", "meme-lab.html"):
        text = (REPO / name).read_text(encoding="utf-8")
        text = re.sub(r'<div class="tablewrap"[^>]*>', '<div class="tablewrap">', text)
        text = re.sub(r"<pre[^>]*>", "<pre>", text)
        pages[name] = text
    css = (REPO / "assets" / "site.css").read_text(encoding="utf-8")
    counts = {}
    for name, html in pages.items():
        doc = ac.parse_html(html)
        found = [f for f in ac.check_scroll_keys(doc, ac.parse_css(css)) if f.status == "fail"]
        counts[name] = len(found)
    assert counts == {"tokenomics.html": 2, "litepaper.html": 2, "meme-lab.html": 1}


def test_real_scroll_boxes_have_a_name_that_says_what_they_hold():
    names = []
    for name in ("tokenomics.html", "litepaper.html", "meme-lab.html"):
        doc = ac.parse_html((REPO / name).read_text(encoding="utf-8"))
        ids = {n.get("id"): n for n in doc.root.walk() if n.get("id")}
        for n in doc.root.walk():
            if n.get("role") == "region" and n.get("tabindex") == "0":
                names.append(ac._region_name(n, ids))
    assert len(names) == 5 and all(len(x) >= 5 for x in names), names


def test_the_shared_focus_ring_reaches_the_boxes():
    """The boxes get the site's one `:focus-visible` ring; nothing turns it off for them."""
    css = (REPO / "assets" / "site.css").read_text(encoding="utf-8")
    assert re.search(r"(^|\})\s*:focus-visible\s*\{[^}]*outline:\s*3px solid", css)
    for rule in ac.parse_css(css):
        if "tablewrap" in rule.selector or "pre" in rule.selector.split():
            assert "outline" not in rule.decls, rule


def test_cli_reports_the_rule(tmp_path):
    root = make_site(tmp_path, {"p.html": page(BODY.replace(
        "</section></main>", f'<div class="tablewrap">{TABLE}</div></section></main>'))},
        css=GOOD_CSS + WIDE)
    r = subprocess.run([sys.executable, "-m", "app.a11y_check", "--root", str(root)],
                       capture_output=True, text=True, cwd=REPO / "prototype")
    assert r.returncode == 1 and "scroll-keys" in r.stdout and "PROBLEMS FOUND" in r.stdout
