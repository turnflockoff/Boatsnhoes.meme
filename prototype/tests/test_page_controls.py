"""`menu-keys-v1` and `copy-buttons-v1` (0.5.229): the phone menu and the Copy buttons.

Shown on 0.5.228 in Chromium at 390 px wide:
  * on /mine, /contribute and /reports/ the open phone menu stayed open when Escape was
    pressed, and stayed open after a keyboard user tabbed past its last link;
  * a Copy button whose copy failed (clipboard refused, old-style copy refused too) still
    said "Copied ✓", so a volunteer would paste whatever was already on their clipboard
    into a terminal instead of the command;
  * two clicks within 1.4 s left the button saying "Copied ✓" for good (the second click
    saved "Copied ✓" as the label to put back).
Now `/assets/nav.js` is the one script for both (the GPU page and the logbook load it before
their own script), and `a11y_check` fails a subpage whose script opens a menu that no script
lets Escape close (homepage: note only; its design is the owner's and unchanged).
"""
from __future__ import annotations

import functools
import http.server
import re
import threading
from pathlib import Path

import pytest

from app import a11y_check as ac

from tests.test_a11y_check import BODY, make_site, page

REPO = Path(__file__).resolve().parents[2]
MENU_PAGES = ["casino.html", "contribute.html", "litepaper.html", "meme-lab.html",
              "mine.html", "stay-safe.html", "tokenomics.html", "reports/index.html"]
TOGGLE = ("document.getElementById('menubtn').addEventListener('click', () => "
          "document.getElementById('navlinks').classList.toggle('open'));\n")
ESCAPE = "document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });\n"


def _checks(tmp_path: Path, js: str, name: str = "p.html", inline: bool = False, **kw):
    tag = f"<script>{js}</script>" if inline else '<script src="/assets/x.js" defer></script>'
    root = make_site(tmp_path, {name: page(BODY + tag)})
    (root / "assets" / "x.js").write_text(js)
    return ac.check_site(root, **kw)["checks"]


def _menu(checks, status="fail"):
    return [c for c in checks if c["name"] == "menu-keys" and c["status"] == status]


# ---------------------------------------------------------------- the real site

def test_real_site_has_no_menu_escape_failure():
    checks = ac.check_site(REPO)["checks"]
    assert not _menu(checks)
    notes = _menu(checks, "note")
    assert [c["page"] for c in notes] == ["index.html"]  # the owner's homepage: noted only


@pytest.mark.parametrize("name", MENU_PAGES)
def test_every_subpage_menu_loads_nav_js_first(name):
    html = (REPO / name).read_text(encoding="utf-8")
    scripts = re.findall(r'<script src="([^"]+)"', html)
    assert scripts and scripts[0] == "/assets/nav.js", scripts


def test_page_scripts_no_longer_carry_their_own_menu_or_copy():
    for js in ("contribute.js", "reports.js"):
        text = (REPO / "assets" / js).read_text(encoding="utf-8")
        assert "menubtn" not in text and "execCommand" not in text and "Copied" not in text, js
    assert "window.bnhCopy(reportText" in (REPO / "assets" / "contribute.js").read_text()


def test_nav_js_checks_the_old_style_copy_really_worked():
    js = (REPO / "assets" / "nav.js").read_text(encoding="utf-8")
    assert "ok = document.execCommand('copy') === true" in js
    assert "labels.has(btn)" in js and "clearTimeout(timers.get(btn))" in js
    assert ac.check_script(js, "nav.js") == []


def test_homepage_is_unchanged_by_this_rule():
    # the homepage's inline menu script has no Escape key; that stays a note, never a change
    assert "Escape" not in (REPO / "index.html").read_text(encoding="utf-8")


# ---------------------------------------------------------------- the rule itself

def test_a_menu_script_without_escape_fails(tmp_path):
    found = _menu(_checks(tmp_path, TOGGLE))
    assert len(found) == 1
    assert "#navlinks" in found[0]["detail"] and "/assets/x.js" in found[0]["detail"]
    assert "nav.js" in found[0]["detail"]


def test_inline_menu_script_without_escape_fails(tmp_path):
    found = _menu(_checks(tmp_path, TOGGLE, inline=True))
    assert len(found) == 1 and "inline script 1" in found[0]["detail"]


def test_a_menu_script_with_escape_passes(tmp_path):
    assert not _menu(_checks(tmp_path, TOGGLE + ESCAPE))


def test_escape_in_another_script_on_the_page_counts(tmp_path):
    root = make_site(tmp_path, {"p.html": page(BODY + '<script src="/assets/a.js"></script>'
                                               '<script src="/assets/b.js"></script>')})
    (root / "assets" / "a.js").write_text(ESCAPE)
    (root / "assets" / "b.js").write_text(TOGGLE)
    assert not _menu(ac.check_site(root)["checks"])


@pytest.mark.parametrize("comment", ["// press 'Escape' to close\n", "/* 'Escape' */\n",
                                     "/*\n * e.key === 'Escape'\n */\n"])
def test_escape_only_in_a_comment_does_not_count(tmp_path, comment):
    assert len(_menu(_checks(tmp_path, comment + TOGGLE))) == 1


def test_the_word_escape_unquoted_does_not_count(tmp_path):
    assert len(_menu(_checks(tmp_path, TOGGLE + "const Escape = 1;\n"))) == 1


def test_a_page_with_no_script_naming_the_menu_has_no_finding(tmp_path):
    assert not _menu(_checks(tmp_path, "console.log('menubtnX navlinks2');\n"))


def test_a_button_without_aria_controls_is_still_checked(tmp_path):
    body = BODY.replace(' aria-controls="navlinks"', "")
    root = make_site(tmp_path, {"p.html": page(body + "<script>" + TOGGLE + "</script>")})
    found = _menu(ac.check_site(root)["checks"])
    assert len(found) == 1 and "opens a menu" in found[0]["detail"]


def test_owner_page_finding_is_a_note(tmp_path):
    checks = _checks(tmp_path, TOGGLE, name="index.html")
    assert not _menu(checks) and len(_menu(checks, "note")) == 1


def test_the_old_nav_js_fails(tmp_path):
    old = ("(() => {\n  const menu = document.getElementById('menubtn'), nav = "
           "document.getElementById('navlinks');\n  if (!menu || !nav) return;\n"
           "  menu.addEventListener('click', () => menu.setAttribute('aria-expanded', "
           "String(nav.classList.toggle('open'))));\n})();\n")
    assert len(_menu(_checks(tmp_path, old))) == 1


# ---------------------------------------------------------------- in a real browser

def _chromium():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("needs Playwright (pre-installed on the build machine, not in CI)")
    return sync_playwright


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # keep test output readable
        pass


@pytest.fixture
def browser():  # one per test: the leftovers guard checks nothing outlives its test
    sync_playwright = _chromium()
    handler = functools.partial(_Quiet, directory=str(REPO))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            try:
                b = p.chromium.launch()
            except Exception as exc:  # noqa: BLE001 - no browser here: skip, don't fail
                pytest.skip(f"Chromium didn't start: {type(exc).__name__}")
            b.base = f"http://127.0.0.1:{srv.server_port}"
            yield b
            b.close()
    finally:
        srv.shutdown()


def _phone(browser, path):
    pg = browser.new_page(viewport={"width": 390, "height": 844})
    pg.goto(browser.base + "/" + path)
    pg.wait_for_load_state("load")
    return pg


def _open(pg) -> bool:
    return pg.eval_on_selector("#navlinks", "n => n.classList.contains('open')")


@pytest.mark.parametrize("path", ["mine.html", "contribute.html", "reports/index.html"])
def test_escape_closes_the_menu_and_returns_focus(browser, path):
    pg = _phone(browser, path)
    try:
        pg.click("#menubtn")
        pg.keyboard.press("Tab")  # into the first menu link
        assert _open(pg) and pg.evaluate("document.getElementById('navlinks')"
                                         ".contains(document.activeElement)")
        pg.keyboard.press("Escape")
        assert not _open(pg)
        assert pg.evaluate("document.activeElement.id") == "menubtn"
        assert pg.get_attribute("#menubtn", "aria-expanded") == "false"
    finally:
        pg.close()


@pytest.mark.parametrize("path", ["mine.html", "contribute.html", "reports/index.html"])
def test_tabbing_past_the_menu_closes_it(browser, path):
    pg = _phone(browser, path)
    try:
        pg.click("#menubtn")
        links = pg.eval_on_selector_all("#navlinks a", "a => a.length")
        for _ in range(links):
            pg.keyboard.press("Tab")
        assert _open(pg)  # still inside: open
        pg.keyboard.press("Tab")
        assert not _open(pg)
        assert pg.get_attribute("#menubtn", "aria-expanded") == "false"
    finally:
        pg.close()


def test_shift_tab_back_from_the_button_closes_it_and_menu_still_toggles(browser):
    pg = _phone(browser, "mine.html")
    try:
        pg.click("#menubtn")
        pg.keyboard.press("Shift+Tab")
        assert not _open(pg)
        pg.click("#menubtn")
        assert _open(pg)
        pg.click("#menubtn")
        assert not _open(pg)
    finally:
        pg.close()


def _copy_page(browser, clipboard: str, old_way: str):
    """clipboard: 'ok' or 'refuse'; old_way: 'ok', 'refuse' or 'throw'."""
    pg = browser.new_page(viewport={"width": 1200, "height": 900})
    pg.add_init_script(f"""
      window.__copied = [];
      Object.defineProperty(navigator, 'clipboard', {{ configurable: true, value: {{
        writeText: (t) => {'(window.__copied.push(t), Promise.resolve())' if clipboard == 'ok'
                            else 'Promise.reject(new Error("denied"))'} }} }});
      document.execCommand = () => {{ {'return true' if old_way == 'ok' else
                                       'return false' if old_way == 'refuse' else
                                       'throw new Error("no")'}; }};""")
    pg.goto(browser.base + "/contribute.html")
    pg.wait_for_load_state("load")
    return pg


def _live(pg) -> str:
    pg.wait_for_timeout(120)
    return pg.evaluate("[...document.querySelectorAll('.sr-only[role=status]')]"
                       ".map(n => n.textContent).join('|')")


@pytest.mark.parametrize("old_way", ["refuse", "throw"])
def test_a_failed_copy_never_says_copied_and_selects_the_command(browser, old_way):
    pg = _copy_page(browser, "refuse", old_way)
    try:
        btn = pg.locator(".cmd .copy").first
        command = pg.locator(".cmd code").first.text_content()
        btn.click()
        pg.wait_for_timeout(50)
        assert btn.text_content() == "Not copied"
        assert pg.evaluate("getSelection().toString()") == command
        assert "Ctrl+C" in _live(pg)
        assert pg.evaluate("document.activeElement.textContent") == "Not copied"  # focus kept
        pg.wait_for_timeout(4200)
        assert btn.text_content() == "Copy"
    finally:
        pg.close()


def test_a_working_copy_says_copied_and_announces_it(browser):
    pg = _copy_page(browser, "ok", "refuse")
    try:
        btn = pg.locator(".cmd .copy").first
        btn.click()
        pg.wait_for_timeout(50)
        assert btn.text_content() == "Copied ✓"
        assert pg.evaluate("window.__copied") == [pg.locator(".cmd code").first.text_content()]
        assert _live(pg) == "Copied."
    finally:
        pg.close()


def test_old_style_copy_that_works_says_copied_and_keeps_focus(browser):
    pg = _copy_page(browser, "refuse", "ok")
    try:
        btn = pg.locator(".cmd .copy").nth(1)
        btn.focus()
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(50)
        assert btn.text_content() == "Copied ✓"
        assert pg.evaluate("document.activeElement.className") == "copy"
        assert pg.evaluate("document.querySelectorAll('textarea[readonly]').length") == 0
    finally:
        pg.close()


def test_quick_clicks_never_leave_the_button_stuck(browser):
    pg = _copy_page(browser, "ok", "refuse")
    try:
        btn = pg.locator(".cmd .copy").first
        btn.click()
        pg.wait_for_timeout(150)
        btn.click()
        pg.wait_for_timeout(150)
        btn.click()
        pg.wait_for_timeout(1700)
        assert btn.text_content() == "Copy"
    finally:
        pg.close()


def test_report_copy_failure_points_to_add_to_the_form(browser):
    pg = _copy_page(browser, "refuse", "refuse")
    try:
        pg.click("#runcheck")
        pg.wait_for_selector("#report:not([hidden])")
        label = pg.locator("#copyreport").text_content()
        pg.click("#copyreport")
        pg.wait_for_timeout(50)
        assert pg.locator("#copyreport").text_content() == "Not copied"
        assert "Add to the form" in _live(pg)
        pg.wait_for_timeout(4200)
        assert pg.locator("#copyreport").text_content() == label
    finally:
        pg.close()


def test_logbook_copy_buttons_use_the_shared_script(browser):
    pg = _copy_page(browser, "refuse", "refuse")
    try:
        pg.goto(browser.base + "/reports/index.html")
        pg.wait_for_load_state("load")
        if not pg.locator(".cmd .copy").count():
            pytest.skip("the logbook page has no command to copy")
        pg.locator(".cmd .copy").first.click()
        pg.wait_for_timeout(50)
        assert pg.locator(".cmd .copy").first.text_content() == "Not copied"
    finally:
        pg.close()
