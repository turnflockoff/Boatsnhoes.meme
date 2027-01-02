"""`paste-limit-v1` and `paste-fit-v1` (0.5.232): a paste that doesn't fit is never cut silently.

Shown on 0.5.231 in Chromium at 390 px wide, with a real paste (clipboard, then Ctrl+V):
  * 14,147 characters of hardware output pasted into the GPU page's "Hardware check output"
    field kept the first 12,000. The project probe's JSON at the end was gone, the status line
    said nothing, the field counted as valid and the form would have sent the rest. The
    script's own "the limit is 12,000" message could never show for a paste, because the
    browser's `maxlength` cut the text before the script saw it.
  * The same silent cut on every other limited field: a 75-character handle kept 60, a
    350-character meme description (the text a blind visitor hears) kept 300.
Now the report field's script removes `maxlength` (the page keeps it for visitors without
scripts), so the whole paste stays and the check names the size and blocks sending; every
other limited field gets a note from `/assets/nav.js` saying how much was left out, also
spoken; and `a11y_check` fails a page with a limited text field and no `paste` listener.
"""
from __future__ import annotations

import functools
import http.server
import json
import re
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from app import a11y_check as ac

from tests.test_a11y_check import BODY, make_site, page

REPO = Path(__file__).resolve().parents[2]
NAV = (REPO / "assets" / "nav.js").read_text(encoding="utf-8")
CONTRIB_JS = (REPO / "assets" / "contribute.js").read_text(encoding="utf-8")
CONTRIB = (REPO / "contribute.html").read_text(encoding="utf-8")

needs_node = pytest.mark.skipif(shutil.which("node") is None,
                                reason="needs Node to run the page's own code")


# ---------------------------------------------------------------- the page code, under Node

def _paste_cut_source() -> str:
    start = NAV.index("  function pasteCut(f, pasted) {")
    end = NAV.index("  document.addEventListener('paste'")
    return NAV[start:end]


def _cut(cases: list[dict]) -> list[int]:
    """Run nav.js's own pasteCut on stand-in fields: {tag, type, value, max, sel, text}."""
    script = (_paste_cut_source()
              + "\nconst out = JSON.parse(process.argv[1]).map((c) => {\n"
              + "  const f = {tagName: c.tag, type: c.type || '', value: c.value || '', maxLength: c.max,\n"
              + "    selectionStart: c.sel ? c.sel[0] : (c.nosel ? null : (c.value || '').length),\n"
              + "    selectionEnd: c.sel ? c.sel[1] : (c.nosel ? null : (c.value || '').length)};\n"
              + "  return pasteCut(f, c.text);\n});\nconsole.log(JSON.stringify(out));\n")
    done = subprocess.run(["node", "-e", script, json.dumps(cases)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_paste_cut_counts_what_the_browser_drops():
    got = _cut([
        {"tag": "TEXTAREA", "max": 300, "text": "a" * 350},                 # 50 dropped
        {"tag": "TEXTAREA", "max": 300, "text": "a" * 300},                 # fits exactly
        {"tag": "TEXTAREA", "max": 300, "text": ""},                        # nothing pasted
        {"tag": "INPUT", "type": "text", "max": 60, "value": "abc", "text": "h" * 60},  # 3 over
        {"tag": "INPUT", "type": "text", "max": 60, "value": "x" * 60, "text": "y"},    # full
    ])
    assert got == [50, 0, 0, 3, 1]


@needs_node
def test_line_breaks_count_the_way_the_browser_counts_them():
    got = _cut([
        # Windows line breaks become one character each in a textarea: 10 × 35 = 350.
        {"tag": "TEXTAREA", "max": 300, "text": ("a" * 34 + "\r\n") * 10},
        {"tag": "TEXTAREA", "max": 300, "text": ("a" * 34 + "\r") * 10},
        # A one-line field drops line breaks, so 20 × "RX 470" = 120 fits a 120 field.
        {"tag": "INPUT", "type": "text", "max": 120, "text": "RX 470\n" * 20},
        {"tag": "INPUT", "type": "text", "max": 120, "text": "RX 470\r\n" * 21},
    ])
    assert got == [50, 50, 0, 6]


@needs_node
def test_a_paste_over_selected_text_gets_that_room_back():
    got = _cut([
        {"tag": "TEXTAREA", "max": 10, "value": "0123456789", "sel": [0, 10], "text": "abcdefghij"},
        {"tag": "TEXTAREA", "max": 10, "value": "0123456789", "sel": [2, 5], "text": "abcd"},
        # No selection API (never for the field types handled, but never a crash either).
        {"tag": "TEXTAREA", "max": 10, "value": "01234", "nosel": True, "text": "abcdefg"},
    ])
    assert got == [0, 1, 2]


def _report_problem(texts: list[str]) -> list[str]:
    start = CONTRIB_JS.index("const REPORT_MAX = ")
    end = CONTRIB_JS.index("const field = $('#reportfield')")
    script = (CONTRIB_JS[start:end] + "\nconsole.log(JSON.stringify("
              "JSON.parse(process.argv[1]).map(reportProblem)));\n")
    done = subprocess.run(["node", "-e", script, json.dumps(texts)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_report_says_how_much_has_to_go():
    many, one, edge = _report_problem(["x" * 14147, "x" * 12001, "x" * 12000])
    assert many == ("This output is 14,147 characters; the limit is 12,000, so 2,147 have to go. "
                    "Keep the GPU and Vulkan parts.")
    assert "12,001 characters; the limit is 12,000, so 1 has to go." in one
    assert edge == ""


# ---------------------------------------------------------------- the pages as written

def test_report_field_keeps_maxlength_for_visitors_without_scripts():
    assert 'id="reportfield" rows="5" maxlength="12000"' in CONTRIB


def test_report_script_removes_maxlength_before_its_first_check():
    at = CONTRIB_JS.index("field.removeAttribute('maxlength');")
    assert at < CONTRIB_JS.index("field.addEventListener('input', checkReport)")
    assert at < CONTRIB_JS.index('checkReport(); // a value the browser restored after "Back"')


def test_nav_js_listens_for_paste_and_clears_the_note_on_the_next_change():
    assert "document.addEventListener('paste'" in NAV
    assert "document.addEventListener('input'" in NAV
    assert "e.clipboardData.getData('text/plain')" in NAV
    assert "say(n.textContent)" in NAV  # spoken too, not only shown
    assert "setAttribute('aria-hidden', 'true')" in NAV  # not read as part of the field's name


# ---------------------------------------------------------------- the checker rule

def _checks(tmp_path: Path, field: str, js: str = "", name: str = "p.html", **kw):
    body = BODY.replace("</form>", field + "</form>")
    tag = '<script src="/assets/x.js" defer></script>' if js else ""
    root = make_site(tmp_path, {name: page(body + tag)})
    (root / "assets" / "x.js").write_text(js)
    return ac.check_site(root, **kw)["checks"]


def _paste(checks, status="fail"):
    return [c for c in checks if c["name"] == "paste-fit" and c["status"] == status]


LISTENER = "document.addEventListener('paste', (e) => note(e));\n"


@pytest.mark.parametrize("field", [
    '<label>Bio<textarea name="bio" maxlength="300"></textarea></label>',
    '<label>Handle<input name="handle" maxlength="60"></label>',
    '<label>Handle<input name="handle" type="TEXT" maxlength="60"></label>',
    '<label>Site<input name="site" type="url" maxlength="200"></label>',
])
def test_a_limited_text_field_without_a_paste_listener_fails(tmp_path, field):
    found = _paste(_checks(tmp_path, field, "/* nothing about pasting */"))
    assert len(found) == 1
    assert "maxlength=" in found[0]["detail"] and "nav.js" in found[0]["detail"]


def test_a_paste_listener_anywhere_on_the_page_passes(tmp_path):
    field = '<label>Bio<textarea name="bio" maxlength="300"></textarea></label>'
    assert not _paste(_checks(tmp_path, field, LISTENER))


@pytest.mark.parametrize("js", ["// document.addEventListener('paste', f);\n",
                                "/* addEventListener('paste', f) */\n",
                                "el.onpaste = f; // the word paste alone\n"])
def test_a_listener_only_in_a_comment_or_by_another_name_does_not_count(tmp_path, js):
    field = '<label>Bio<textarea name="bio" maxlength="300"></textarea></label>'
    assert len(_paste(_checks(tmp_path, field, js))) == 1


@pytest.mark.parametrize("field", [
    '<label>Bio<textarea name="bio"></textarea></label>',               # no limit
    '<label>Mail<input name="m" type="email" maxlength="200"></label>',  # not handled here
    '<label>Age<input name="age" type="number"></label>',
])
def test_fields_the_rule_is_not_about_have_no_finding(tmp_path, field):
    assert not _paste(_checks(tmp_path, field))


def test_owner_page_finding_is_a_note(tmp_path):
    field = '<label>Bio<textarea name="bio" maxlength="300"></textarea></label>'
    checks = _checks(tmp_path, field, name="index.html", owner_pages=["index.html"])
    assert not _paste(checks) and len(_paste(checks, "note")) == 1


def test_the_old_nav_js_fails(tmp_path):
    old = NAV[:NAV.index("  // ---- Pastes that don't fit (paste-fit-v1)")] + "})();\n"
    field = '<label>Bio<textarea name="bio" maxlength="300"></textarea></label>'
    assert len(_paste(_checks(tmp_path, field, old))) == 1


def test_real_site_passes_the_rule():
    data = ac.check_site(REPO)
    assert not [c for c in data["checks"] if c["name"] == "paste-fit"]
    assert data["ok"]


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
def phone():
    sync_playwright = _chromium()
    handler = functools.partial(_Quiet, directory=str(REPO))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        with sync_playwright() as p:
            try:
                b = p.chromium.launch()
            except Exception as exc:  # noqa: BLE001 - no browser here: skip, don't fail
                pytest.skip(f"Chromium didn't start: {type(exc).__name__}")
            ctx = b.new_context(viewport={"width": 390, "height": 844})
            ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=base)
            pg = ctx.new_page()
            pg.errors = []
            pg.on("pageerror", lambda e: pg.errors.append(str(e)))
            pg.base = base
            yield pg
            b.close()
    finally:
        srv.shutdown()


def _paste_into(pg, selector: str, text: str) -> None:
    pg.evaluate("t => navigator.clipboard.writeText(t)", text)
    pg.click(selector)
    pg.keyboard.press("Control+V")


def _note(pg, selector: str):
    return pg.evaluate("""s => {
        const f = document.querySelector(s);
        const n = (f.getAttribute('aria-describedby') || '').split(' ')
            .map((i) => document.getElementById(i)).find((x) => x && x.id.startsWith('paste-note'));
        return n && !n.hidden ? n.textContent : null; }""", selector)


PROBE = '{"probe":"gpu_probe_cli","cards":[{"card":"card0","vram_mb":4096}]}'


def test_a_long_report_paste_is_kept_whole_and_blocks_sending(phone):
    phone.goto(phone.base + "/contribute.html")
    text = "GPU0:\n\tdeviceName = AMD Radeon RX 470 Graphics (RADV POLARIS10)\n" * 220 + PROBE
    assert len(text) == 14147
    _paste_into(phone, "#reportfield", text)
    got = phone.evaluate("""() => { const f = document.querySelector('#reportfield');
        return {len: f.value.length, end: f.value.slice(-3), valid: f.checkValidity(),
                status: document.querySelector('#report-status').textContent}; }""")
    assert got["len"] == 14147 and got["end"] == "}]}"  # the probe JSON is still there
    assert not got["valid"]
    assert "14,147 characters; the limit is 12,000, so 2,147 have to go" in got["status"]
    assert _note(phone, "#reportfield") is None  # the field's own status explains it
    assert phone.errors == []


def test_a_cut_paste_says_how_much_was_left_out_and_is_spoken(phone):
    phone.goto(phone.base + "/meme-lab.html")
    sel = "textarea[name=description]"
    _paste_into(phone, sel, ("a" * 34 + "\r\n") * 10)
    assert phone.eval_on_selector(sel, "f => f.value.length") == 300
    msg = "This field holds up to 300 characters, so the last 50 you pasted were left out."
    assert _note(phone, sel) == msg
    phone.wait_for_function("m => [...document.querySelectorAll('[role=status]')]"
                            ".some((n) => n.textContent === m)", arg=msg, timeout=3000)
    # Not read out as part of the field's name: only as its description.
    assert phone.eval_on_selector(sel, "f => f.closest('label').querySelector('[id^=paste-note]')"
                                       ".getAttribute('aria-hidden')") == "true"
    phone.keyboard.press("Backspace")  # the next change clears it
    assert _note(phone, sel) is None
    assert phone.evaluate("document.documentElement.scrollWidth") <= 390
    assert phone.errors == []


def test_a_paste_that_fits_says_nothing_and_one_character_reads_right(phone):
    phone.goto(phone.base + "/contribute.html")
    _paste_into(phone, "input[name=handle]", "h" * 60)
    assert _note(phone, "input[name=handle]") is None
    _paste_into(phone, "input[name=gpus]", "RX 470\n" * 20)  # line breaks dropped: 120 fits
    assert phone.eval_on_selector("input[name=gpus]", "f => f.value.length") == 120
    assert _note(phone, "input[name=gpus]") is None
    phone.fill("input[name=handle]", "h" * 59)
    _paste_into(phone, "input[name=handle]", "xy")
    assert _note(phone, "input[name=handle]") == ("This field holds up to 60 characters, so the "
                                                  "last 1 you pasted was left out.")
    ids = phone.get_attribute("input[name=handle]", "aria-describedby").split()
    assert len(ids) == 1  # a second cut reuses the same note
    _paste_into(phone, "input[name=handle]", "zz")
    assert phone.get_attribute("input[name=handle]", "aria-describedby").split() == ids
    assert phone.errors == []
