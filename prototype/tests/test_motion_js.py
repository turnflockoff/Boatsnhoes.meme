"""`motion-js-v1` (0.5.228): smooth scrolling started by a page script respects reduced motion.

A script's `scrollIntoView({behavior: 'smooth'})` animates whatever the stylesheet says, so
the site's `@media (prefers-reduced-motion: reduce) { html { scroll-behavior: auto } }` rule
can't stop it. Before 0.5.228 the GPU page's "Add to the form" button glided the page down
about 2,100 px for a visitor who had asked their system for less motion (shown in Chromium
with reduced motion on: the scroll position still crept 1359, 1361, 1368, ... frame by
frame), and the accessibility check passed because it only read CSS. Now the page asks the
same question the stylesheet does, moves focus to the field the report went into, and
`a11y_check` reads the page's scripts too.
"""
from __future__ import annotations

import functools
import http.server
import threading
from pathlib import Path

import pytest

from app import a11y_check as ac

from tests.test_a11y_check import BODY, HEAD, fails, make_site, page

REPO = Path(__file__).resolve().parents[2]
GUARD = "matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'"
# The line contribute.js had before 0.5.228, kept here so the test doesn't need git history.
OLD_LINE = "    $('#join').scrollIntoView({ behavior: 'smooth' });\n"


def _site_with_script(tmp_path: Path, js: str, name: str = "p.html", inline: bool = False,
                      **kw) -> list[dict]:
    tag = f"<script>{js}</script>" if inline else '<script src="/assets/x.js" defer></script>'
    root = make_site(tmp_path, {name: page(BODY + tag)})
    (root / "assets" / "x.js").write_text(js)
    return ac.check_site(root, **kw)["checks"]


def _motion_fails(checks: list[dict]) -> list[dict]:
    return [c for c in checks if c["status"] == "fail" and c["name"] == "motion"]


# ---------------------------------------------------------------- the real site

def test_real_site_has_no_unguarded_smooth_scroll():
    checks = ac.check_site(REPO)["checks"]
    assert not [c for c in checks if c["name"] == "motion" and c["status"] != "pass"
                and "scrolls smoothly" in c["detail"]]


def test_contribute_js_asks_the_reduced_motion_question_and_moves_focus():
    js = (REPO / "assets" / "contribute.js").read_text(encoding="utf-8")
    assert "scrollIntoView({ behavior: 'smooth' })" not in js
    assert f"$('#join').scrollIntoView({{ behavior: {GUARD} }});" in js
    assert "f.focus({ preventScroll: true });" in js
    assert ac.check_script(js, "contribute.js") == []


def test_the_old_contribute_line_fails_with_its_line_number():
    js = "// GPU page\nfunction add() {\n" + OLD_LINE + "}\n"
    found = ac.check_script(js, "/assets/contribute.js")
    assert len(found) == 1 and found[0].status == "fail" and found[0].name == "motion"
    assert "/assets/contribute.js line 3" in found[0].detail
    assert "prefers-reduced-motion" in found[0].detail  # says what to do


# ---------------------------------------------------------------- what fails

@pytest.mark.parametrize("call", [
    "el.scrollIntoView({behavior:'smooth'})",
    'el.scrollIntoView({ behavior: "smooth", block: "start" })',
    "window.scrollTo({top: 0, behavior: `smooth`})",
    "box.scrollBy({left: 300, behavior : 'smooth'})",
    "document.documentElement.style.scrollBehavior = 'smooth'",
])
def test_unguarded_smooth_scroll_fails_in_a_local_script(tmp_path, call):
    got = _motion_fails(_site_with_script(tmp_path, f"(() => {{ {call}; }})();\n"))
    assert len(got) == 1 and "/assets/x.js line 1" in got[0]["detail"]


def test_unguarded_smooth_scroll_fails_in_an_inline_script(tmp_path):
    got = _motion_fails(_site_with_script(tmp_path, "el.scrollIntoView({behavior:'smooth'})",
                                          inline=True))
    assert len(got) == 1 and "inline script 1" in got[0]["detail"]


def test_guard_in_another_statement_on_the_same_line_does_not_count(tmp_path):
    js = ("const calm = matchMedia('(prefers-reduced-motion: reduce)').matches; "
          "el.scrollIntoView({behavior: 'smooth'});\n")
    assert len(_motion_fails(_site_with_script(tmp_path, js))) == 1


def test_guard_on_another_line_does_not_count(tmp_path):
    js = ("const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;\n"
          "el.scrollIntoView({behavior: calm ? 'auto' : 'smooth'});\n")
    got = _motion_fails(_site_with_script(tmp_path, js))
    assert len(got) == 1 and "line 2" in got[0]["detail"]


def test_guard_the_wrong_way_round_fails(tmp_path):
    js = ("el.scrollIntoView({behavior: matchMedia('(prefers-reduced-motion: reduce)')"
          ".matches ? 'smooth' : 'auto'});\n")
    got = _motion_fails(_site_with_script(tmp_path, js))
    assert len(got) == 1 and "wrong way round" in got[0]["detail"]


def test_each_unguarded_call_is_reported(tmp_path):
    js = ("a.scrollIntoView({behavior:'smooth'});\n"
          f"b.scrollIntoView({{behavior: {GUARD}}});\n"
          "c.scrollTo({top:0, behavior:'smooth'});\n")
    got = _motion_fails(_site_with_script(tmp_path, js))
    assert sorted(c["detail"].split(" line ")[1][0] for c in got) == ["1", "3"]


# ---------------------------------------------------------------- what passes

@pytest.mark.parametrize("js", [
    f"el.scrollIntoView({{ behavior: {GUARD} }});\n",
    "el.scrollIntoView({behavior: matchMedia(\"(prefers-reduced-motion: reduce)\").matches"
    " ? \"auto\" : \"smooth\"})\n",
    "el.scrollIntoView({behavior:'auto'});\n",
    "el.scrollIntoView();\nwindow.scrollTo(0, 0);\n",
    "// a comment that says behavior: 'smooth' is not a call\n",
    "/* behavior: 'smooth' */\n",
    " * behavior: 'smooth' in a block comment's middle line\n",
])
def test_guarded_or_instant_scrolling_passes(tmp_path, js):
    checks = _site_with_script(tmp_path, js)
    assert not _motion_fails(checks)
    assert any(c["status"] == "pass" and c["name"] == "page" for c in checks)


def test_owner_page_findings_are_notes_only(tmp_path):
    checks = _site_with_script(tmp_path, "el.scrollIntoView({behavior:'smooth'})",
                               name="index.html", inline=True)
    assert not fails_in(checks)
    notes = [c for c in checks if c["status"] == "note" and "scrolls smoothly" in c["detail"]]
    assert len(notes) == 1 and "owner-approved page" in notes[0]["detail"]


def fails_in(checks: list[dict]) -> list[dict]:
    return [c for c in checks if c["status"] == "fail"]


def test_script_that_is_not_a_local_file_is_a_note(tmp_path):
    root = make_site(tmp_path, {"p.html": page(
        BODY + '<script src="https://cdn.example/x.js"></script>'
        '<script src="/assets/missing.js"></script>')})
    checks = ac.check_site(root)["checks"]
    notes = [c["detail"] for c in checks if c["name"] == "script"]
    assert len(notes) == 2 and all("not checked" in n for n in notes)
    assert not fails(root)


def test_inline_script_text_is_still_part_of_the_page(tmp_path):
    # Collecting inline scripts must not change what the rest of the checker sees.
    root = make_site(tmp_path, {"p.html": page(BODY + "<script>var a = 1;</script>", HEAD)})
    doc = ac.parse_html((root / "p.html").read_text())
    assert doc.inline_scripts == ["var a = 1;"] and doc.scripts == []
    assert not fails(root)


# ---------------------------------------------------------------- in a real browser

def _chromium():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("needs Playwright (pre-installed on the build machine, not in CI)")
    return sync_playwright


@pytest.mark.parametrize("motion", ["reduce", "no-preference"])
def test_add_to_form_scroll_in_chromium(motion):
    sync_playwright = _chromium()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(REPO))
    handler.log_message = lambda *a: None  # type: ignore[attr-defined]
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as exc:  # noqa: BLE001 - no browser here: skip, don't fail
                pytest.skip(f"Chromium didn't start: {type(exc).__name__}")
            try:
                pg = browser.new_page(viewport={"width": 390, "height": 800},
                                      reduced_motion=motion)
                pg.goto(f"http://127.0.0.1:{srv.server_port}/contribute.html")
                pg.click("#runcheck")
                pg.wait_for_selector("#report:not([hidden])")
                pg.click("#attachreport")
                frames = pg.evaluate("""() => new Promise(done => { const seen = [];
                    const tick = () => { seen.push(Math.round(scrollY));
                      seen.length < 6 ? requestAnimationFrame(tick) : done(seen); };
                    requestAnimationFrame(tick); })""")
                pg.wait_for_function("Math.abs(document.querySelector('#join')"
                                     ".getBoundingClientRect().top) < 2", timeout=5000)
                target = pg.evaluate("Math.round(scrollY)")
                focus = pg.evaluate("document.activeElement.id")
                value = pg.evaluate("document.querySelector('#reportfield').value")
            finally:
                browser.close()
    finally:
        srv.shutdown()
    assert focus == "reportfield" and "Boats N Hoes browser check" in value
    if motion == "reduce":
        assert frames == [target] * 6, frames  # there at once, no glide
    else:
        assert frames[0] < target, frames  # still smooth for everyone else
