"""`text-fit-v1` (0.5.230): every word typed in the Meme Lab ends up in the picture.

Shown on 0.5.229 in Chromium (the real page, `fillText` recorded):
  * a long top and bottom caption at the largest text size drew only 8 lines: 20 of the 39
    words typed were never drawn (the text kept at most 4 lines and never got smaller),
    while the preview's screen-reader label still read every word out;
  * even at the default size, a five-line caption lost its last word;
  * one long word was drawn 2,659 px wide on a 1,080 px picture (cut off at both edges);
  * the top and bottom text were drawn over each other (top ended at y=679, bottom began
    at y=401).
Also fixed: choosing a second "Your picture" while a slower first one was still loading
let the first one win when it finished, so the preview showed a picture the visitor had
already replaced.

Now the slider sets the largest size and the text only gets smaller when it wouldn't fit;
each caption keeps to its own 44% of the height; a word too wide for a line first shrinks
(down to 60% of the chosen size) and only then breaks; the label says what is drawn; the
status line says so once when the text had to get smaller.

Most tests run the page's real `assets/meme-lab.js` under Node with a stand-in canvas (so
CI runs them); two run the real page in Chromium (skipped where Playwright isn't installed).
"""
from __future__ import annotations

import functools
import http.server
import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
JS = REPO / "assets" / "meme-lab.js"

LONG_TOP = ("WHEN THE RIG FINALLY FINISHES ITS FIRST REAL AI JOB AND THE COORDINATOR SAYS "
            "THE ANSWER CHECKS OUT")
LONG_BOTTOM = ("AND THEN THE SECOND RX 470 WAKES UP AND ASKS FOR A TURN TOO, SO NOBODY "
               "SLEEPS THIS WEEKEND AT ALL")
SHRUNK = "The text is smaller than the size you picked, so all of it fits."
CUT = "Some of the text doesn't fit. Please shorten it."

# A tiny stand-in browser: just enough DOM for meme-lab.js, and a 2D context whose text is
# 0.6 font-sizes wide per character. It records every line drawn and every picture drawn.
HARNESS = r"""
const fs = require('fs');
const [jsPath, stepsJson] = process.argv.slice(1);
const steps = JSON.parse(stepsJson);
const listeners = new Map();
function el(id, props = {}) {
  const e = Object.assign({ id, value: '', checked: false, hidden: false, textContent: '',
    attrs: {}, files: null, dataset: {},
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k]; },
    addEventListener(t, f) { listeners.set(id + ':' + t, f); },
    scrollIntoView() {}, focus() {}, setCustomValidity() {}, reportValidity() {} }, props);
  return e;
}
const drawn = [], pictures = [];
let font = '', baseline = '';
const ctx = {
  set font(v) { font = v; }, get font() { return font; },
  set textBaseline(v) { baseline = v; }, get textBaseline() { return baseline; },
  measureText(t) { const px = Number(/ (\d+)px /.exec(font)[1]); return { width: [...t].length * px * 0.6 }; },
  fillText(t, x, y) { if (t !== 'boatsnhoes.meme') drawn.push({ t, y, px: Number(/ (\d+)px /.exec(font)[1]), base: baseline }); },
  strokeText() {}, fillRect() {}, clearRect() {}, beginPath() {}, arc() {}, stroke() {},
  drawImage(img) { pictures.push(img.src); },
  createLinearGradient() { return { addColorStop() {} }; },
  createRadialGradient() { return { addColorStop() {} }; },
};
const canvas = el('meme-canvas', { width: 1080, height: 1080, getContext: () => ctx,
  toBlob(cb) { cb(null); } });
const els = { 'meme-canvas': canvas,
  'meme-top': el('meme-top', { value: 'TWO RX 470S' }), 'meme-bottom': el('meme-bottom', { value: 'ONE DREAM' }),
  'meme-size': el('meme-size', { value: '96' }), 'meme-format': el('meme-format', { value: 'square' }),
  'meme-ink': el('meme-ink', { value: 'white' }), 'meme-mark': el('meme-mark', { checked: true }),
  'meme-own': el('meme-own'), 'meme-status': el('meme-status'), 'meme-own-row': el('meme-own-row'),
  'meme-download': el('meme-download'), 'meme-use': el('meme-use') };
global.document = { getElementById: (id) => els[id] || null, querySelectorAll: () => [],
  createElement: () => el('x'), body: { appendChild() {} } };
global.fetch = () => Promise.reject(new Error('offline'));
global.matchMedia = () => ({ matches: false });
global.Image = class { set src(v) { this._src = v; setImmediate(() => this.onload && this.onload()); }
  get src() { return this._src; } get width() { return 800; } get height() { return 600; } };
const readers = [];
global.FileReader = class { readAsDataURL(f) { this.file = f; readers.push(this); } };
process.on('unhandledRejection', () => {});
eval(fs.readFileSync(jsPath, 'utf8'));
const fire = (id, t) => listeners.get(id + ':' + t)();
function snapshot() {
  return { drawn: drawn.slice(), label: canvas.attrs['aria-label'], status: els['meme-status'].textContent,
           w: canvas.width, h: canvas.height, pictures: pictures.slice() };
}
(async () => {
  const out = [];
  for (const s of steps) {
    if (s.set) for (const [k, v] of Object.entries(s.set)) els[k].value = v;
    if (s.status !== undefined) els['meme-status'].textContent = s.status;
    if (s.pick) { els['meme-own'].files = [{ type: 'image/png', size: 100, name: s.pick }]; fire('meme-own', 'change'); }
    if (s.finish !== undefined) { const r = readers[s.finish]; r.result = 'data:' + r.file.name; r.onload(); }
    await new Promise((r) => setTimeout(r, 5));
    drawn.length = 0; pictures.length = 0;
    fire('meme-ink', 'input');
    out.push(snapshot());
  }
  process.stdout.write(JSON.stringify(out));
})();
"""


def run(steps, js: Path = JS):
    if shutil.which("node") is None:
        pytest.skip("needs Node to run the page's own code")
    done = subprocess.run(["node", "-e", HARNESS, str(js), json.dumps(steps)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


def caption(snap, base):
    return [d for d in snap["drawn"] if d["base"] == base]


def squash(text: str) -> str:
    return "".join(text.upper().split())


def check_fits(snap, top: str, bottom: str):
    w, h = snap["w"], snap["h"]
    tops, bots = caption(snap, "top"), caption(snap, "bottom")
    # every character typed is drawn, in order
    assert squash("".join(d["t"] for d in tops)) == squash(top)
    assert squash("".join(d["t"] for d in bots)) == squash(bottom)
    for d in tops + bots:  # no line wider than the 90% the text may use
        assert len(d["t"]) * d["px"] * 0.6 <= w * 0.9 + 1e-6, d
    if tops and bots:  # the two captions never meet
        top_end = max(d["y"] for d in tops) + tops[0]["px"]
        bottom_start = min(d["y"] for d in bots) - bots[0]["px"]
        assert top_end <= h * 0.5 <= bottom_start, (top_end, bottom_start)


# ---------------------------------------------------------------- what gets drawn

@pytest.mark.parametrize("fmt", ["square", "wide", "tall"])
@pytest.mark.parametrize("size", ["40", "96", "150"])
def test_long_captions_are_drawn_whole_and_apart(fmt, size):
    [snap] = run([{"set": {"meme-top": LONG_TOP, "meme-bottom": LONG_BOTTOM,
                           "meme-format": fmt, "meme-size": size}}])
    check_fits(snap, LONG_TOP, LONG_BOTTOM)


def test_the_longest_caption_the_page_allows_still_fits():
    word_soup = ("W" * 9 + " ") * 12  # 120 characters, the fields' maxlength
    [snap] = run([{"set": {"meme-top": word_soup[:120], "meme-bottom": word_soup[:120],
                           "meme-format": "wide", "meme-size": "150"}}])
    check_fits(snap, word_soup[:120], word_soup[:120])
    assert snap["status"] == SHRUNK and "cut short" not in snap["label"]


def test_one_long_word_is_broken_inside_the_picture():
    word = "SUPERCALIFRAGILISTICEXPIALIDOCIOUSBOATSNHOES"
    [snap] = run([{"set": {"meme-top": word}}])
    check_fits(snap, word, "ONE DREAM")
    assert len(caption(snap, "top")) > 1


def test_a_slightly_too_wide_word_shrinks_instead_of_breaking():
    # 11 letters at 150 px is 990 px, a little over the 972 px allowed on a square
    [snap] = run([{"set": {"meme-top": "COORDINATOR", "meme-size": "150"}}])
    [line] = caption(snap, "top")
    assert line["t"] == "COORDINATOR" and line["px"] < 150


def test_text_that_fits_keeps_the_size_picked():
    [snap] = run([{}])  # the page's own starting text
    assert [d["t"] for d in snap["drawn"]] == ["TWO RX 470S", "ONE DREAM"]
    assert {d["px"] for d in snap["drawn"]} == {96}
    assert snap["status"] == ""
    assert snap["label"] == "Meme preview: TWO RX 470S / ONE DREAM"


# ---------------------------------------------------------------- what people are told

def test_label_reads_the_typed_words_when_all_of_them_are_drawn():
    [snap] = run([{"set": {"meme-top": "  when   the rig\tboots ", "meme-bottom": LONG_BOTTOM,
                           "meme-size": "150"}}])
    assert snap["label"] == "Meme preview: when the rig boots / " + LONG_BOTTOM


def test_text_too_long_to_fit_is_labelled_as_cut_short():
    # more than the page's maxlength allows, set by a script: the only way to overflow now
    huge = "BOAT " * 2000
    [snap] = run([{"set": {"meme-top": huge}}])
    drawn_top = " ".join(d["t"] for d in caption(snap, "top"))
    assert snap["label"] == f"Meme preview: {drawn_top} (cut short) / ONE DREAM"
    assert snap["status"] == CUT
    assert all(len(d["t"]) * d["px"] * 0.6 <= 1080 * 0.9 for d in snap["drawn"])


def test_status_says_so_once_when_text_shrinks_and_clears_after():
    snaps = run([
        {"set": {"meme-top": LONG_TOP, "meme-size": "150"}},
        {"status": "Your picture is loaded (it stays on your device)."},  # another message
        {"set": {"meme-top": LONG_TOP + " MORE"}},  # still shrunk: no news, message stays
        {"set": {"meme-top": "SHORT"}},  # fits again; the other message isn't ours to clear
        {"set": {"meme-top": LONG_TOP}},
        {"set": {"meme-top": "SHORT"}},  # fits again: our own note goes
    ])
    assert [s["status"] for s in snaps] == [
        SHRUNK, "Your picture is loaded (it stays on your device).",
        "Your picture is loaded (it stays on your device).",
        "Your picture is loaded (it stays on your device).", SHRUNK, ""]


# ---------------------------------------------------------------- your own picture

def test_the_newest_picture_chosen_wins_however_long_an_older_one_takes(tmp_path):
    # the stand-in has no buttons to click, so this copy starts on "Your picture"
    js = JS.read_text(encoding="utf-8")
    assert js.count("  choose('boat');") == 1
    copy = tmp_path / "meme-lab.js"
    copy.write_text(js.replace("  choose('boat');", "  choose('own');"), encoding="utf-8")
    snaps = run([{"pick": "first.png"}, {"pick": "second.png"},
                 {"finish": 1},  # the second picture is read first...
                 {"finish": 0}],  # ...and the first, slower one, finishes last
                js=copy)
    assert snaps[2]["pictures"] == ["data:second.png"]
    assert snaps[3]["pictures"] == ["data:second.png"]
    assert snaps[3]["status"] == "Your picture is loaded (it stays on your device)."


def test_the_page_no_longer_caps_captions_at_four_lines():
    js = JS.read_text(encoding="utf-8")
    assert "slice(0, 4)" not in js and "text-fit-v1" in js


# ---------------------------------------------------------------- the real page, in Chromium

RECORD = """
window.__drawn = [];
const f = CanvasRenderingContext2D.prototype.fillText;
CanvasRenderingContext2D.prototype.fillText = function (t, x, y) {
  if (this.canvas.id === 'meme-canvas' && t !== 'boatsnhoes.meme')
    window.__drawn.push({t, y, w: this.measureText(t).width, base: this.textBaseline,
                         px: parseFloat(this.font.split(' ')[1])});
  return f.apply(this, arguments);
};
"""


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture
def page():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("needs Playwright (pre-installed on the build machine, not in CI)")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                          functools.partial(_Quiet, directory=str(REPO)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            try:
                b = p.chromium.launch()
            except Exception as exc:  # noqa: BLE001 - no browser here: skip, don't fail
                pytest.skip(f"Chromium didn't start: {type(exc).__name__}")
            pg = b.new_page(viewport={"width": 390, "height": 844})
            pg.add_init_script(RECORD)
            pg.goto(f"http://127.0.0.1:{srv.server_port}/meme-lab.html")
            pg.wait_for_load_state("networkidle")
            yield pg
            b.close()
    finally:
        srv.shutdown()


def _redraw(pg, top, bottom, size):
    pg.fill("#meme-top", top)
    pg.fill("#meme-bottom", bottom)
    pg.eval_on_selector("#meme-size", f"e => {{ e.value = '{size}'; e.dispatchEvent(new Event('input')); }}")
    pg.evaluate("window.__drawn = []; document.getElementById('meme-ink').dispatchEvent(new Event('input'))")
    return pg.evaluate("window.__drawn")


def test_chromium_long_captions_drawn_whole_and_apart(page):
    drawn = _redraw(page, LONG_TOP, LONG_BOTTOM, "150")
    tops = [d for d in drawn if d["base"] == "top"]
    bots = [d for d in drawn if d["base"] == "bottom"]
    assert squash("".join(d["t"] for d in tops)) == squash(LONG_TOP)
    assert squash("".join(d["t"] for d in bots)) == squash(LONG_BOTTOM)
    assert all(d["w"] <= 1080 * 0.9 + 0.5 for d in drawn)
    assert max(d["y"] for d in tops) + tops[0]["px"] <= 540 <= min(d["y"] for d in bots) - bots[0]["px"]
    assert page.get_attribute("#meme-canvas", "aria-label") == f"Meme preview: {LONG_TOP} / {LONG_BOTTOM}"
    assert page.text_content("#meme-status") == SHRUNK


def test_chromium_long_word_stays_inside_the_picture(page):
    word = "SUPERCALIFRAGILISTICEXPIALIDOCIOUSBOATSNHOES"
    drawn = _redraw(page, word, "OK", "96")
    assert squash("".join(d["t"] for d in drawn if d["base"] == "top")) == word
    assert all(d["w"] <= 1080 * 0.9 + 0.5 for d in drawn)
