"""`logbook-page-v1` (0.5.231): the public logbook page (/reports/) tells the truth about
what it could load, and names the key that signed each period.

Shown on 0.5.230, with a real two-period index made by `publish_report add` and the real
page in Chromium at 390 px:
  * when `/reports/index.json` didn't load (an outage, a bad connection, a 404 or 500, an
    unreadable answer, or a list in a format the page doesn't know), the page kept its
    static text: "Nothing yet. No periods published." and "Coordinator signing key: not
    published yet." Both are false once a period is posted, on the one page meant to prove
    things;
  * the first period read "1970-01-01 00:00 UTC → ...": `publish_report` writes `since: 0`
    for it, meaning "from the start";
  * no card said which key signed it. After a key rotation an older period was signed by
    an earlier key, so the page's by-hand step (`rewards verify --public-key <coordinator
    key>`) failed for it with nothing on the page saying why;
  * one period entry the page couldn't read (a time that isn't a number, or out of range)
    threw inside the list, so *every* period vanished and the page went back to saying
    nothing was published.

Now: a failed load says "Couldn't load the list" and points to the GitHub folder; the
static text makes no claim either way; the first period reads "Start of the test network";
each card says "Signed with key <fingerprint>" and, when that isn't the current key, that
it is an earlier key and step 2 follows the handover history; a damaged entry becomes one
"can't be shown here" card and the rest still show; the list is marked busy while loading.

Most tests run the real `assets/reports.js` under Node with a stand-in page (so CI runs
them); one runs the real page in Chromium (skipped where Playwright isn't installed).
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

from tests.test_audits import pinned  # noqa: F401  (pytest fixture)
from tests.test_publish_report import add, two_periods

REPO = Path(__file__).resolve().parents[2]
JS = REPO / "assets" / "reports.js"
HTML = REPO / "reports" / "index.html"
GITHUB = "https://github.com/turnflockoff/Boatsnhoes.meme/tree/main/reports"

# A tiny stand-in page: elements with children, text, attributes and links, and a fetch that
# answers the way each test says. Setting innerHTML throws, so the script can't use it.
HARNESS = r"""
const fs = require('fs');
const [jsPath, mode, body] = process.argv.slice(1);
class Text { constructor(t) { this.text = String(t); } get textContent() { return this.text; } }
class El {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.className = ''; this.href = ''; }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren(...cs) { this.children = cs; }
  get textContent() { return this.children.map((c) => c.textContent).join(''); }
  set textContent(v) { this.children = [new Text(v)]; }
  set innerHTML(v) { throw new Error('innerHTML used'); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
}
const list = new El('div'); list.appendChild(new Text('STATIC LIST'));
const key = new El('p'); key.appendChild(new Text('STATIC KEY'));
const busy = [];
const origSet = list.setAttribute.bind(list);
list.setAttribute = (k, v) => { if (k === 'aria-busy') busy.push(String(v)); origSet(k, v); };
const els = { '#periodlist': list, '#keyline': key };
global.document = { querySelector: (s) => els[s] || null, getElementById: (id) => els['#' + id] || null,
  createElement: (t) => new El(t), createTextNode: (t) => new Text(t) };
global.fetch = async () => {
  if (mode === 'reject') throw new TypeError('Failed to fetch');
  if (mode.startsWith('status:')) return { ok: false, status: Number(mode.slice(7)), json: async () => ({}) };
  return { ok: true, status: 200, json: async () => JSON.parse(body) };
};
const errors = [];
process.on('unhandledRejection', (e) => errors.push(String(e)));
eval(fs.readFileSync(jsPath, 'utf8'));
function tree(n) {
  if (n instanceof Text) return { text: n.text };
  return { tag: n.tag, cls: n.className, href: n.href, attrs: n.attrs, text: n.textContent, children: n.children.map(tree) };
}
setTimeout(() => {
  process.stdout.write(JSON.stringify({ errors, busy, key: key.textContent, list: list.textContent,
    cards: list.children.map(tree), keytree: tree(key), listattrs: list.attrs }));
}, 30);
"""


def run(mode: str, index: dict | str | None = None) -> dict:
    if shutil.which("node") is None:
        pytest.skip("needs Node to run the page's own code")
    body = index if isinstance(index, str) else json.dumps(index)
    done = subprocess.run(["node", "-e", HARNESS, str(JS), mode, body or ""],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]
    out = json.loads(done.stdout)
    assert out["errors"] == [], out["errors"]
    return out


def links(node: dict) -> list[str]:
    found = [node["href"]] if node.get("tag") == "a" else []
    for c in node.get("children", []):
        found += links(c)
    return found


@pytest.fixture
def published(tmp_path: Path, pinned) -> dict:  # noqa: F811
    """A real index with two periods, as `publish_report add` writes it."""
    s = two_periods(tmp_path)
    add(s, 1)
    add(s, 2)
    return json.loads((s["dir"] / "index.json").read_text())


EMPTY = json.loads((REPO / "reports" / "index.json").read_text())


# -- a list that didn't load ---------------------------------------------------------------------

@pytest.mark.parametrize("mode,index", [
    ("reject", None),                       # offline, DNS, blocked
    ("status:404", None),
    ("status:500", None),
    ("json", "<html>not json</html>"),      # an error page served as the list
    ("json", {"format": "bnh-reports-index/2", "periods": []}),  # a newer format
    ("json", {"format": "bnh-reports-index/1", "periods": "nope"}),
    ("json", "null"),
])
def test_a_list_that_did_not_load_never_says_nothing_was_published(mode, index):
    out = run(mode, index)
    assert "Couldn't load the list" in out["list"]
    assert "No periods published" not in out["list"] and "STATIC" not in out["list"]
    assert GITHUB in links({"children": out["cards"]})
    assert "not published yet" not in out["key"] and "STATIC" not in out["key"]
    assert "couldn't load" in out["key"].lower()


def test_an_empty_list_says_nothing_is_published_yet():
    out = run("json", EMPTY)
    assert "No periods published." in out["list"]
    assert out["key"] == "Coordinator signing key: not published yet."
    assert GITHUB in links({"children": out["cards"]})


@pytest.mark.parametrize("mode,index", [("reject", None), ("json", EMPTY)])
def test_the_list_is_marked_busy_while_it_loads(mode, index):
    out = run(mode, index)
    assert out["busy"] == ["true"]
    assert "aria-busy" not in out["listattrs"]


def test_the_static_page_makes_no_claim_before_the_list_loads():
    html = HTML.read_text(encoding="utf-8")
    start = html.index('id="keyline"')
    static = html[start:html.index("</section>", start)]
    assert "No periods published" not in static and "not published yet" not in static
    assert GITHUB in static  # with no script (or before it runs) the folder is still one tap away


# -- periods that did load -----------------------------------------------------------------------

def test_the_first_period_starts_at_the_start_of_the_test_network(published):
    assert min(p["since"] for p in published["periods"]) == 0  # what publish_report writes
    out = run("json", published)
    assert len(out["cards"]) == 2
    # The date, not the bare year: each card also shows a random hex key fingerprint, which can
    # hold "1970" by chance (seen once, 0.5.338); a fingerprint never holds a dash.
    assert "1970-01-01" not in out["list"]
    oldest = out["cards"][-1]["text"]
    assert "Start of the test network → " in oldest
    newest = out["cards"][0]["text"]
    assert "Start of the test network" not in newest and " UTC → " in newest


def test_each_period_names_the_key_that_signed_it(published):
    out = run("json", published)
    for card, p in zip(out["cards"], sorted(published["periods"], key=lambda p: -p["until"])):
        assert f"Signed with key {p['signed_by']['fingerprint']}" in card["text"]
        assert "earlier key" not in card["text"]
    assert published["coordinator"]["fingerprint"] in out["key"]


def test_a_period_signed_by_an_earlier_key_says_so(published):
    old = sorted(published["periods"], key=lambda p: p["until"])[0]
    old["signed_by"] = {"fingerprint": "aaaa-bbbb-cccc-dddd", "public_key": "ab" * 32}
    out = run("json", published)
    newest, oldest = out["cards"][0]["text"], out["cards"][1]["text"]
    assert "Signed with key aaaa-bbbb-cccc-dddd" in oldest
    assert "earlier key" in oldest and "key-history.json" in oldest
    assert "earlier key" not in newest


@pytest.mark.parametrize("field,value", [
    ("since", "x"), ("until", None), ("published_at", 1e20), ("since", -5),
    ("published_at", "1800691600"),  # a time written as text is a damaged entry too
    ("signed_by", None), ("signed_by", {"fingerprint": 7}),
])
def test_one_damaged_period_does_not_hide_the_others(published, field, value):
    newest = max(published["periods"], key=lambda p: p["until"])
    good_fp = newest["signed_by"]["fingerprint"]
    oldest = min(published["periods"], key=lambda p: p["until"])
    oldest[field] = value
    out = run("json", published)
    texts = [c["text"] for c in out["cards"]]
    assert len(texts) == 2, texts
    assert sum("can't be shown here" in t for t in texts) == 1
    good = [t for t in texts if "can't be shown here" not in t][0]
    assert f"Signed with key {good_fp}" in good and "Signed report (JSON)" in good
    assert "No periods published" not in out["list"]
    broken = [c for c in out["cards"] if "can't be shown here" in c["text"]][0]
    assert GITHUB in links(broken)


def test_a_period_that_is_not_an_object_does_not_hide_the_others(published):
    published["periods"].append(None)
    published["periods"].append("period")
    out = run("json", published)
    texts = [c["text"] for c in out["cards"]]
    assert len(texts) == 4
    assert sum("can't be shown here" in t for t in texts) == 2
    assert sum("Signed report (JSON)" in t for t in texts) == 2


def test_the_script_still_builds_everything_without_innerHTML():
    js = JS.read_text(encoding="utf-8")
    assert "innerHTML" not in js.replace("never innerHTML", "")
    assert "insertAdjacentHTML" not in js and "outerHTML" not in js


# -- the page's by-hand step ---------------------------------------------------------------------

def test_the_by_hand_signature_step_uses_the_period_key():
    html = HTML.read_text(encoding="utf-8")
    step = re.search(r"<b>Signature and numbers</b><code>([^<]*(?:&lt;[^<]*)*)</code>", html)
    assert step, "the by-hand signature step is missing"
    assert "--public-key &lt;key that signed it&gt;" in step.group(1)
    assert "key-history.json" in html


# -- the real page -------------------------------------------------------------------------------

class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def test_chromium_real_index_on_a_phone(published):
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
            try:
                errors: list[str] = []
                for answer in ("real", "fail"):
                    pg = b.new_page(viewport={"width": 390, "height": 844})
                    pg.on("pageerror", lambda e: errors.append(str(e)))
                    if answer == "real":
                        pg.route("**/reports/index.json", lambda r: r.fulfill(
                            status=200, content_type="application/json",
                            body=json.dumps(published)))
                    else:
                        pg.route("**/reports/index.json", lambda r: r.fulfill(status=503, body="x"))
                    pg.goto(f"http://127.0.0.1:{srv.server_port}/reports/")
                    pg.wait_for_load_state("networkidle")
                    text = pg.locator("#periodlist").inner_text()
                    wide = pg.evaluate("document.documentElement.scrollWidth")
                    assert wide <= 390, (answer, wide)
                    assert pg.locator("#periodlist").get_attribute("aria-busy") is None
                    if answer == "real":
                        assert pg.locator("#periodlist article.period").count() == 2
                        assert "Start of the test network" in text and "1970" not in text
                    else:
                        assert "Couldn't load the list" in text
                        assert "No periods published" not in text
                    pg.close()
                assert errors == []
            finally:
                b.close()
    finally:
        srv.shutdown()


# -- the weekly live check (`logbook-livecheck-v1`, 0.5.338) ----------------------------------------

WORKFLOW = REPO / ".github" / "workflows" / "site-check.yml"
RUNS = "https://github.com/turnflockoff/Boatsnhoes.meme/actions/workflows/site-check.yml"


def _livecheck() -> str:
    html = HTML.read_text(encoding="utf-8")
    start = html.index('<section id="livecheck"')
    return html[start:html.index("</section>", start)]


def test_the_live_check_section_links_to_the_workflow_that_exists():
    section = _livecheck()
    assert f'href="{RUNS}"' in section
    assert WORKFLOW.is_file()  # the link names this file; renaming it breaks the link


def test_the_live_check_time_on_the_page_is_the_workflow_schedule():
    crons = re.findall(r'cron:\s*"([^"]+)"', WORKFLOW.read_text(encoding="utf-8"))
    assert crons == ["17 15 * * 1"]  # minute 17, hour 15 UTC, Mondays (day 1)
    section = _livecheck()
    assert "Mondays, 15:17 UTC" in section and "every Monday" in section


def test_the_live_check_section_fetches_nothing():
    """The page links to GitHub; it never asks GitHub for the result itself (the CSP's
    `default-src 'self'` would block it, and visitors' browsers would contact GitHub)."""
    section = _livecheck()
    assert "<script" not in section and "<img" not in section and "<iframe" not in section
    assert "api.github.com" not in HTML.read_text(encoding="utf-8")
    assert "api.github.com" not in JS.read_text(encoding="utf-8")
    headers = (REPO / "_headers").read_text(encoding="utf-8")
    assert "default-src 'self'" in headers and "connect-src" not in headers
