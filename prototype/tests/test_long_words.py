"""`long-words-v1` (0.5.248): text must reflow on a 320 CSS px screen (WCAG 1.4.10).

Found in Chromium at 320 px on 0.5.247: the GitHub address on /stay-safe
("github.com/turnflockoff/Boatsnhoes.meme", 39 characters, no place a browser breaks a line)
ran to x=329 in a card ending at x=300 on a 320 px screen. `body` has `overflow-x:hidden`, so
the page couldn't be scrolled sideways (`scrollX` stayed 0) and the end of the address was
simply cut off. With WCAG's text-spacing override, "received." on /meme-thanks was clipped
the same way. `a11y_check` passed both.

Fix: `overflow-wrap:break-word` on `body` in `/assets/site.css` (inherited by every subpage;
the homepage doesn't load site.css and is unchanged). Screenshots of every page at 320, 390
and 1440 px were identical before and after except /stay-safe at 320 px, where the address now
wraps onto two lines inside its card.

The rule: a run of LONG_RUN (30) or more characters with no place a browser breaks a line
(a space, or after `-`, an en or em dash, `?`, a soft hyphen, a zero-width space, `<wbr>`;
measured in Chromium, which does not break after `/`, `.`, `_`, `=`, `&`) fails unless a style
on it or an element above it sets `overflow-wrap:anywhere|break-word` (or `word-wrap`) or
`word-break:break-all|break-word`, or it sits in a box that scrolls. `white-space:nowrap`/`pre`
makes its spaces count as part of the run.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from app import a11y_check as ac
from tests.test_a11y_check import BODY, GOOD_CSS, make_site, page

REPO = Path(__file__).resolve().parents[2]
ADDRESS = "github.com/turnflockoff/Boatsnhoes.meme"


def _checks(tmp_path: Path, html: str, css: str = "", name: str = "p.html", **kw):
    body = BODY.replace("</section></main>", html + "</section></main>")
    root = make_site(tmp_path, {name: page(body)}, css=GOOD_CSS + css)
    return ac.check_site(root, **kw)["checks"]


def _long(checks, status="fail"):
    return [c for c in checks if c["name"] == "long-words" and c["status"] == status]


def _words(html: str, css: str = "") -> list[str]:
    doc = ac.parse_html(page(BODY.replace("</section></main>", html + "</section></main>")))
    return [f.detail for f in ac.check_long_words(doc, ac.parse_css(GOOD_CSS + css))]


# ---------------------------------------------------------------- what fails

@pytest.mark.parametrize("html", [
    f'<p>All code is at <a href="https://x">{ADDRESS}</a>.</p>',            # the 0.5.247 card
    f"<p>{ADDRESS}</p>",
    "<p>" + "a" * 30 + "</p>",                                               # exactly the limit
    "<p>aaaaaaaaaa/bbbbbbbbbb/cccccccccc</p>",                               # not after /
    "<p>aaaaaaaaaa.bbbbbbbbbb.cccccccccc</p>",                               # not after .
    "<p>aaaaaaaaaa_bbbbbbbbbb_cccccccccc</p>",                               # not after _
    "<p>aaaaaaaaaa=bbbbbbbbbb&amp;cccccccccc</p>",                           # not after = or &
    "<p>aaaaaaaaaa\u00a0bbbbbbbbbb\u00a0cccccccccc</p>",                     # no-break spaces
    "<p><span>aaaaaaaaaaaaaaa</span><strong>bbbbbbbbbbbbbbb</strong></p>",  # across inline tags
    '<p><a href="/a">aaaaaaaaaaaaaaa</a><code>bbbbbbbbbbbbbbb</code></p>',
    "<h2>" + "Boatsnhoes" * 3 + "</h2>",                                     # headings too
    "<li>" + "x" * 40 + "</li>",
    "<td>" + "x" * 40 + "</td>",
])
def test_a_run_too_long_for_a_phone_fails(tmp_path, html):
    found = _long(_checks(tmp_path, html))
    assert len(found) == 1, found
    d = found[0]["detail"]
    assert "320px" in d and "WCAG 1.4.10" in d and "overflow-wrap:break-word" in d


def test_the_message_names_the_element_the_text_and_its_length(tmp_path):
    d = _long(_checks(tmp_path, f'<p>See <a class="gh" href="/x">{ADDRESS}</a>.</p>'))[0]["detail"]
    assert d.startswith("p.html: <a.gh> holds 'github.com/turnflockoff/Boatsnhoes.meme.'")
    assert "40 characters" in d  # the full stop after the link is part of the run


def test_a_very_long_run_is_shortened_in_the_message():
    d = _words("<p>" + "z" * 200 + "</p>")[0]
    assert "'" + "z" * 57 + "...'" in d and "200 characters" in d


def test_nowrap_makes_spaces_part_of_the_run_and_says_so():
    found = _words('<p><span class="pill">a long label that is set never to wrap</span></p>',
                   ".pill{white-space:nowrap}")
    assert len(found) == 1 and "white-space:nowrap from `.pill`" in found[0]
    for css in (".pill{white-space:pre}", ".pill{text-wrap-mode:nowrap}",
                ".pill{text-wrap:nowrap}", "p{white-space:nowrap}"):
        assert len(_words('<p><span class="pill">a long label that is set never to wrap'
                          "</span></p>", css)) == 1, css


def test_one_run_is_reported_once_per_page():
    found = _words(f"<p>{ADDRESS}</p><p>{ADDRESS}</p><p>{'q' * 31}</p>")
    assert len(found) == 2


@pytest.mark.parametrize("css", [
    "",
    "body{overflow-wrap:normal}",
    "body{overflow-wrap:break-word}p{overflow-wrap:normal}",   # a nearer rule turns it off
    "body{word-break:normal}",
    "body{word-break:keep-all}",
    "body{overflow-wrap:normal}.x{overflow-wrap:inherit}",     # inherits "normal"
    "@media print{body{overflow-wrap:break-word}}",             # @media rules aren't read
])
def test_styles_that_dont_let_it_break_still_fail(tmp_path, css):
    html = f'<div><p class="x">{ADDRESS}</p></div>'
    assert len(_long(_checks(tmp_path, html, css))) == 1, css


# ---------------------------------------------------------------- what passes

@pytest.mark.parametrize("css", [
    "body{overflow-wrap:break-word}",                          # the 0.5.248 fix
    "body{overflow-wrap:anywhere}",
    "body{word-wrap:break-word}",
    "body{word-break:break-all}",
    "body{word-break:break-word}",
    "p{overflow-wrap:break-word}",
    ".gh{overflow-wrap:anywhere}",
    "body{overflow-wrap:BREAK-WORD !important}",
    ":root{--w:break-word}body{overflow-wrap:var(--w)}",
    "body{overflow-wrap:break-word}p{word-break:normal}",      # separate properties
    "body{overflow-wrap:break-word}.gh{overflow-wrap:inherit}",   # inherits break-word
    "body{overflow-wrap:break-word}.gh{overflow-wrap:unset}",     # unset = inherit here
])
def test_a_style_that_lets_it_break_passes(tmp_path, css):
    html = f'<p>See <a class="gh" href="/x">{ADDRESS}</a></p>'
    assert not _long(_checks(tmp_path, html, css)), css


def test_inline_style_counts():
    assert not _words(f'<p style="overflow-wrap:anywhere">{ADDRESS}</p>')
    assert _words(f'<p style="overflow-wrap:normal">{ADDRESS}</p>', "body{overflow-wrap:break-word}")


@pytest.mark.parametrize("html", [
    "<p>" + "a" * 29 + "</p>",                                               # under the limit
    "<p>Plenty of ordinary words in a sentence that goes on for quite a while.</p>",
    "<p>aaaaaaaaaa-bbbbbbbbbb-cccccccccc</p>",                               # after hyphens
    "<p>aaaaaaaaaa\u2013bbbbbbbbbb\u2014cccccccccc</p>",                     # en and em dash
    "<p>aaaaaaaaaa?bbbbbbbbbb?cccccccccc</p>",
    "<p>aaaaaaaaaa\u00adbbbbbbbbbb\u00adcccccccccc</p>",                     # soft hyphen
    "<p>aaaaaaaaaa\u200bbbbbbbbbbb\u200bcccccccccc</p>",                     # zero-width space
    "<p>aaaaaaaaaaaaaaa<wbr>bbbbbbbbbbbbbbb</p>",
    "<p>aaaaaaaaaaaaaaa<br>bbbbbbbbbbbbbbb</p>",
    "<div><p>aaaaaaaaaaaaaaa</p><p>bbbbbbbbbbbbbbb</p></div>",                # two blocks
    '<ul class="row"><li>aaaaaaaaaaaaaaa</li><li>bbbbbbbbbbbbbbb</li></ul>',
    f'<p hidden>{ADDRESS}</p>',
    f'<p class="gone">{ADDRESS}</p>',
    f'<span class="sr-only">{ADDRESS}</span>',                               # a 1px clipped box
    f"<script>var x = '{ADDRESS}';</script>",
    f"<style>.{'a' * 40}{{color:red}}</style>",
    f"<textarea>{ADDRESS}</textarea>",
    f'<div class="tablewrap" tabindex="0" role="region" aria-label="T"><table><tr><td>{ADDRESS}'
    "</td></tr></table></div>",                                              # it scrolls instead
    f'<pre class="code" tabindex="0" role="region" aria-label="C">{ADDRESS}</pre>',
])
def test_text_that_fits_breaks_or_isnt_drawn_passes(tmp_path, html):
    css = (".gone{display:none}.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;"
           "clip:rect(0 0 0 0);white-space:nowrap}.tablewrap{overflow-x:auto}"
           ".code{overflow-x:auto;white-space:pre}")
    assert not _long(_checks(tmp_path, html, css)), html


def test_flex_and_grid_children_are_boxes_of_their_own():
    """The nav's links sit side by side with no space between them in the HTML, but each is
    its own flex item; joining them gave 'HomeMineTokenomicsLitepaperMeme' on 0.5.247."""
    nav = ('<div class="links"><a href="/">Home</a><a href="/m">Mine</a><a href="/t">Tokenomics'
           '</a><a href="/l">Litepaper</a><a href="/x">Meme</a></div>')
    assert len(_words(nav)) == 1
    for css in (".links{display:flex}", ".links{display:inline-flex}", ".links{display:grid}",
                ".links a{display:block}", ".links a{display:inline-block}"):
        assert not _words(nav, css), css


def test_the_homepage_is_a_note_only(tmp_path):
    checks = _checks(tmp_path, f"<p>{ADDRESS}</p>", name="index.html")
    assert not _long(checks) and len(_long(checks, "note")) == 1


# ---------------------------------------------------------------- the real site

def test_every_real_page_passes():
    data = ac.check_site(REPO)
    assert not [c for c in data["checks"] if c["name"] == "long-words"], data


def test_the_0_5_247_stylesheet_fails_stay_safe_only():
    """Without the fix, the only run on any subpage too long for a phone is the address."""
    css = (REPO / "assets" / "site.css").read_text(encoding="utf-8")
    old = css.replace("overflow-x:hidden;overflow-wrap:break-word;", "overflow-x:hidden;")
    assert old != css
    hits = {}
    for path in sorted(REPO.glob("*.html")) + [REPO / "reports" / "index.html"]:
        if path.name == "index.html" and path.parent == REPO:
            continue  # the homepage doesn't load site.css
        doc = ac.parse_html(path.read_text(encoding="utf-8"))
        found = ac.check_long_words(doc, ac.parse_css(old) + [r for s in doc.styles
                                                              for r in ac.parse_css(s)])
        if found:
            hits[path.name] = found
    assert list(hits) == ["stay-safe.html"] and len(hits["stay-safe.html"]) == 1
    assert ADDRESS in hits["stay-safe.html"][0].detail


def test_the_fix_is_on_body_in_the_shared_stylesheet():
    css = ac.parse_css((REPO / "assets" / "site.css").read_text(encoding="utf-8"))
    body = [r for r in css if r.selector == "body" and not r.media]
    assert any(r.decls.get("overflow-wrap") == "break-word" for r in body)


def test_the_limit_and_the_break_characters_stay_as_measured():
    assert ac.LONG_RUN == 30
    assert ac._BREAK_AFTER == set("-\u00ad\u2013\u2014?")
    assert "/" not in ac._BREAK_AFTER and "." not in ac._BREAK_AFTER
    assert "\u00a0" not in ac._SPACE and "\u200b" in ac._SPACE


def test_cli_reports_the_rule(tmp_path):
    root = make_site(tmp_path, {"p.html": page(BODY.replace(
        "</section></main>", f"<p>{ADDRESS}</p></section></main>"))})
    r = subprocess.run([sys.executable, "-m", "app.a11y_check", "--root", str(root)],
                       capture_output=True, text=True, cwd=REPO / "prototype")
    assert r.returncode == 1 and "long-words" in r.stdout and "PROBLEMS FOUND" in r.stdout
