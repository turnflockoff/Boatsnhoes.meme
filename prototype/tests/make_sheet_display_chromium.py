"""Write `tests/sheet_display_chromium.json`: which elements the Tab key lands on in Chromium when a
stylesheet's `display` takes things out of the page, at two window sizes, and the same for the
site's own pages.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_sheet_display_chromium.py

Not a test (pytest skips this file); `tests/test_a11y_sheet_display.py` replays the answers with no
browser needed. It reuses `tests/make_tab_stops_chromium.py`'s pieces (`_tabs`, `_dom`, `FOCUS`)
and opens each page twice, in a 1280 x 720 window and a 390 x 844 one (`a11y_check.SHEET_WIDTHS`).
Until 0.5.329 `a11y_check`'s Tab order read `display` from the `style` attribute and SVG's own
`display` attribute only; the 0.5.328 BUILD-LOG entry wrote down that "a `.hidden { display: none }`
class still leaves a link a Tab stop here". Each page puts its `<style>` in the `<body>` (a browser
applies it there too). The hand pages check the cascade (`!important` in `style`, then in a sheet,
then `style`, then a sheet; specificity, then order), `hidden`, a closed `<dialog>` and a
`<datalist>` shown by a sheet, `revert` and `revert-layer` from a sheet and in `style` over a
sheet, `@media` and `media` attributes at both widths, combinators and the pseudo-classes the
checker reads. None uses a rule the checker skips on purpose (`@supports`, `@layer`, `+`, `~`,
`:not()`, a `:focus` rule, which Tab itself would change), since the record is there to say the
checker reads what it reads the way Chromium does.

The site part opens every page of the site from a local web server with scripts off (the checker
reads the HTML and CSS as written; no page has a `<noscript>`) and writes each Tab stop as
`tag:k`, the element's place among the page's elements with that tag, with a hash of the page and its
stylesheets (`site_sha256`) so a later change to a page skips its replay instead of failing it.
"""
from __future__ import annotations

import asyncio
import functools
import http.server
import json
import random
import sys
import threading
from pathlib import Path

if str(Path(__file__).parent) not in sys.path:   # run as a script; pytest has it already
    sys.path.insert(0, str(Path(__file__).parent))
if str(Path(__file__).parents[1]) not in sys.path:   # `app`, for the site's page list
    sys.path.insert(0, str(Path(__file__).parents[1]))
import make_tab_stops_chromium as base  # noqa: E402  (the recorder this file reuses)

OUT = Path(__file__).with_name("sheet_display_chromium.json")
SITE = Path(__file__).resolve().parents[2]
SEED = 20270106
GENERATED = 300
SIZES = ((1280, 720), (390, 844))
_IMG = 'src="data:," width="9" height="9"'
_A = '<a href="#" id="{}">x</a>'


def _s(css: str) -> str:
    return f"<style>{css}</style>"


HAND = [
    # the limit 0.5.328 wrote down: a class with display: none
    _s(".h{display:none}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><a href="#" id="t2">x</a>',
    _s(".h{display:none}") + '<a href="#" class="h" id="t1">x</a><button class="h" id="t2">x</button><a href="#" class="hh" id="t3">x</a>',
    _s("a{display:none}") + '<a href="#" id="t1">x</a><button id="t2">x</button>',
    _s(".h{display:none}") + '<div class="h" id="w1"><div style="display:block" id="w2"><a href="#" id="t1">x</a></div></div>',
    # specificity, then order
    _s("#w1{display:block}.h{display:none}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div>',
    _s(".h{display:none}.h{display:block}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div>',
    _s(".h{display:block}.h{display:none}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div>',
    _s("div.h{display:none}.h.k{display:block}") + '<div class="h k" id="w1"><a href="#" id="t1">x</a></div>',
    _s(".k .h{display:none}.h{display:block}") + '<div class="k" id="w0"><div class="h" id="w1"><a href="#" id="t1">x</a></div></div>',
    _s("div{display:none}*{display:block}") + '<div id="w1"><a href="#" id="t1">x</a></div>',
    _s(".h{display:none;display:block}.g{display:block;display:none}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="g" id="w2"><a href="#" id="t2">x</a></div>',
    _s(".h{display:none;display:bogus}.g{display:none !important;display:block}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="g" id="w2"><a href="#" id="t2">x</a></div>',
    _s(".h{DISPLAY: NONE}/* .g{display:none} */.k{dis/**/play:none}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="g" id="w2"><a href="#" id="t2">x</a></div><div class="k" id="w3"><a href="#" id="t3">x</a></div>',
    _s(".a,.b{display:none}") + '<div class="a" id="w1"><a href="#" id="t1">x</a></div><div class="b" id="w2"><a href="#" id="t2">x</a></div><a href="#" id="t3">x</a>',
    # style against a sheet, and !important
    _s(".h{display:none}") + '<div class="h" style="display:block" id="w1"><a href="#" id="t1">x</a></div>',
    _s(".h{display:none !important}") + '<div class="h" style="display:block" id="w1"><a href="#" id="t1">x</a></div>',
    _s(".h{display:none !important}#w1{display:block}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div>',
    _s(".h{display:block !important}") + '<div class="h" style="display:none !important" id="w1"><a href="#" id="t1">x</a></div>',
    _s(".h{display:block !important}") + '<div class="h" style="display:none" id="w1"><a href="#" id="t1">x</a></div>',
    _s("#w1{display:none !important}.h{display:block !important}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div>',
    # hidden, <dialog> and <datalist>, shown by a sheet
    _s("[hidden]{display:block}") + '<div hidden id="w1"><a href="#" id="t1">x</a></div>',
    _s(".s{display:block}") + '<div hidden class="s" id="w1"><a href="#" id="t1">x</a></div><div hidden id="w2"><a href="#" id="t2">x</a></div>',
    _s("[hidden]{display:none !important}") + '<div hidden style="display:block" id="w1"><a href="#" id="t1">x</a></div>',
    _s("[hidden]{display:none}") + '<div hidden style="display:block" id="w1"><a href="#" id="t1">x</a></div>',
    _s("dialog{display:block}") + '<dialog id="w1"><button id="t1">x</button></dialog>',
    _s("datalist{display:block}") + '<datalist id="w1"><a href="#" id="t1">x</a></datalist>',
    _s("dialog{display:none}") + '<dialog open id="w1"><button id="t1">x</button></dialog>',
    # revert and revert-layer
    _s(".s{display:revert}") + '<div hidden class="s" id="w1"><a href="#" id="t1">x</a></div><dialog class="s" id="w2"><button id="t2">x</button></dialog>',
    _s(".s{display:revert-layer}") + '<div hidden class="s" id="w1"><a href="#" id="t1">x</a></div><dialog class="s" id="w2"><button id="t2">x</button></dialog>',
    _s(".h{display:none}") + '<div class="h" style="display:revert" id="w1"><a href="#" id="t1">x</a></div><div class="h" style="display:revert-layer" id="w2"><a href="#" id="t2">x</a></div>',
    _s(".h{display:none}.h{display:revert}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="h" style="display:revert-layer" hidden id="w2"><a href="#" id="t2">x</a></div>',
    _s(".h{display:inherit}.p{display:none}") + '<div class="p" id="w0"><div class="h" id="w1"><a href="#" id="t1">x</a></div></div><div class="h" id="w2"><a href="#" id="t2">x</a></div>',
    # @media at two widths
    _s("@media(max-width:760px){.h{display:none}}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><a href="#" id="t2">x</a>',
    _s(".m{display:none}@media(max-width:760px){.m{display:block}}") + '<button class="m" id="t1">x</button><a href="#" id="t2">x</a>',
    _s("@media (min-width: 800px){.h{display:none}}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div>',
    _s("@media screen and (max-width:760px){.h{display:none}}@media print{.g{display:none}}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="g" id="w2"><a href="#" id="t2">x</a></div>',
    _s("@media not print{.h{display:none}}@media only screen{.g{display:none}}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="g" id="w2"><a href="#" id="t2">x</a></div><a href="#" id="t3">x</a>',
    _s("@media(prefers-reduced-motion:reduce){.h{display:none}}@media(prefers-reduced-motion:no-preference){.g{display:none}}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="g" id="w2"><a href="#" id="t2">x</a></div>',
    _s("@media(orientation:portrait){.h{display:none}}@media(max-width:48em){.g{display:none}}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="g" id="w2"><a href="#" id="t2">x</a></div><a href="#" id="t3">x</a>',
    _s("@media(max-width:390px){.h{display:none}}@media(min-width:1280px){.g{display:none}}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="g" id="w2"><a href="#" id="t2">x</a></div>',
    _s("@media(max-width:389px){.h{display:none}}@media(min-width:1281px){.g{display:none}}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="g" id="w2"><a href="#" id="t2">x</a></div><a href="#" id="t3">x</a>',
    _s("@media(forced-colors:active){.h{display:none}}@media(prefers-color-scheme:dark){.g{display:none}}@media(prefers-color-scheme:light){.k{display:none}}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="g" id="w2"><a href="#" id="t2">x</a></div><div class="k" id="w3"><a href="#" id="t3">x</a></div>',
    _s("@media(max-width:900px){@media(min-width:500px){.h{display:none}}}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><a href="#" id="t2">x</a>',
    _s("@media print,(max-width:600px){.h{display:none}}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><a href="#" id="t2">x</a>',
    '<style media="(max-width:600px)">.h{display:none}</style><style media="print">.g{display:none}</style>' + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="g" id="w2"><a href="#" id="t2">x</a></div>',
    # a phone menu like the site's
    _s(".menu{display:none}@media(max-width:760px){.menu{display:block}.links{display:none}.links.open{display:flex}}") + '<nav id="w0"><button class="menu" id="t1">Menu</button><div class="links" id="w1"><a href="#" id="t2">a</a><a href="#" id="t3">b</a></div></nav><div class="links open" id="w2"><a href="#" id="t4">c</a></div>',
    # combinators and the pseudo-classes read
    _s(".p>a{display:none}") + '<div class="p" id="w1"><a href="#" id="t1">x</a><span id="w2"><a href="#" id="t2">x</a></span></div>',
    _s(".p a{display:none}") + '<div class="p" id="w1"><a href="#" id="t1">x</a><span id="w2"><a href="#" id="t2">x</a></span></div><a href="#" id="t3">x</a>',
    _s(".p > .q .r{display:none}") + '<div class="p" id="w1"><div class="q" id="w2"><span id="w3"><a href="#" class="r" id="t1">x</a></span></div><div id="w4"><div class="q" id="w5"><a href="#" class="r" id="t2">x</a></div></div></div>',
    _s(":root .h{display:none}html .g{display:none}body>.k{display:none}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="g" id="w2"><a href="#" id="t2">x</a></div><div class="k" id="w3"><a href="#" id="t3">x</a></div><div id="w4"><div class="k" id="w5"><a href="#" id="t4">x</a></div></div>',
    _s(".p a:first-child{display:none}.p button:last-child{display:none}") + '<div class="p" id="w1"><a href="#" id="t1">x</a><a href="#" id="t2">x</a><button id="t3">x</button><button id="t4">x</button></div>',
    _s(":link{display:none}") + '<a href="#" id="t1">x</a><a id="t2" tabindex="0">x</a><button id="t3">x</button>',
    _s("a:visited{display:none}a:hover{display:none}a:active{display:none}") + '<a href="#" id="t1">x</a><a href="#" id="t2">x</a>',
    _s("a::before{display:none}a::after{display:none}") + '<a href="#" id="t1">x</a>',
    _s("[data-x]{display:none}[data-y=b]{display:none}[data-z=\"c d\"]{display:none}") + '<div data-x id="w1"><a href="#" id="t1">x</a></div><div data-y="b" id="w2"><a href="#" id="t2">x</a></div><div data-y="bb" id="w3"><a href="#" id="t3">x</a></div><div data-z="c d" id="w4"><a href="#" id="t4">x</a></div>',
    _s("DIV.h{display:none}#W1{display:none}") + '<div class="h" id="w1"><a href="#" id="t1">x</a></div><div class="H" id="w2"><a href="#" id="t2">x</a></div>',
    _s("a#t1.h{display:none}") + '<a href="#" class="h" id="t1">x</a><a href="#" class="h" id="t2">x</a>',
    '<template><style>.h{display:none}</style></template><div class="h" id="w1"><a href="#" id="t1">x</a></div>',
    # display: contents, replaced elements, <details>
    _s(".c{display:contents}") + '<div class="c" tabindex="0" id="t1"><a href="#" id="t2">x</a></div><button class="c" id="t3">x</button><input class="c" id="t4"><a href="#" class="c" id="t5">x</a>',
    _s("details{display:contents}") + '<a href="#" id="t0">x</a><details tabindex="1" id="t1">y</details><details open id="w1"><summary id="t2">s</summary></details>',
    _s("img{display:none}") + '<map name="m" id="w1"><area href="#" id="t1"></map><img usemap="#m" ' + _IMG + ' id="i1">',
    _s(".h{display:none}") + '<input type="radio" name="r" id="t1"><input type="radio" name="r" class="h" id="t2" checked><input type="radio" name="r" id="t3">',
    # hidden="until-found" and the box a sheet gives it
    _s(".i{display:inline}") + '<div hidden="until-found" class="i" id="w1"><a href="#" id="t1">x</a></div><div hidden="until-found" id="w2"><a href="#" id="t2">x</a></div>',
    _s(".f{display:flex}") + '<div class="f" id="w1"><span hidden="until-found" id="w2"><a href="#" id="t1">x</a></span></div>',
    _s("span{display:block}") + '<span hidden="until-found" id="w1"><a href="#" id="t1">x</a></span>',
    # SVG: a sheet, and SVG's own display attribute
    _s("rect{display:none}") + '<svg id="w1"><rect tabindex="0" id="t1"/></svg><a href="#" id="t2">x</a>',
    _s(".s{display:inline}") + '<svg id="w1"><rect tabindex="0" display="none" class="s" id="t1"/><rect tabindex="0" display="none" id="t2"/></svg>',
    _s("g{display:none}") + '<svg id="w1"><g id="w2"><a href="#" id="t1"><text>x</text></a></g><rect tabindex="0" id="t2"/></svg>',
    _s("svg{display:none}") + '<svg id="w1"><rect tabindex="0" id="t1"/></svg><a href="#" id="t2">x</a>',
    _s(".s{display:none}") + '<svg id="w1"><foreignObject width="50" height="50" id="w2"><div class="s" id="w3"><button id="t1">x</button></div></foreignObject></svg>',
    # MathML
    _s("mi{display:none}") + '<math id="w1"><mi tabindex="0" id="t1">x</mi><mn tabindex="0" id="t2">1</mn></math>',
]

# the generated pages: a sheet of one to four rules, then wrappers and targets that may match them
SELECTORS = (".a", ".b", ".c", "#w1", "#w2", "div", "span", "a", "button", ".a .b", ".a > .b",
             "div.a", ".b.c", "[data-k]", ":root .c", "a:first-child", ".a a", "body > div")
VALUES = ("none",) * 4 + ("block", "contents", "inline", "flex", "revert", "revert-layer", "inherit")
MEDIA = ("",) * 5 + ("@media(max-width:760px)", "@media(min-width:761px)", "@media screen and (max-width:620px)",
                     "@media(prefers-reduced-motion:reduce)", "@media print")
INLINE = (None,) * 6 + ("display:none", "display:block", "display:block !important", "display:contents")
EXTRA = ("",) * 8 + (" hidden", ' hidden="until-found"', " data-k", ' tabindex="0"')
CLASSES = ("", "", "a", "b", "c", "a b", "b c")
TARGETS = ('<a href="#"{a}>x</a>', '<button{a}>x</button>', '<input{a}>', '<span tabindex="0"{a}>x</span>',
           '<select{a}><option>x</option></select>', '<details{a}><summary id="{id}s">s</summary></details>')


def _attrs(rng: random.Random, i: str) -> str:
    out = f' id="{i}"'
    cls = rng.choice(CLASSES)
    if cls:
        out += f' class="{cls}"'
    style = rng.choice(INLINE)
    if style:
        out += f' style="{style}"'
    return out + rng.choice(EXTRA)


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        rules = []
        for _ in range(rng.randint(1, 4)):
            decl = "display:" + rng.choice(VALUES) + (" !important" if rng.random() < 0.15 else "")
            rule = f"{rng.choice(SELECTORS)}{{{decl}}}"
            media = rng.choice(MEDIA)
            rules.append(f"{media}{{{rule}}}" if media else rule)
        body, n = "", 0
        for w in range(rng.randint(0, 2)):
            body += f'<div{_attrs(rng, f"w{w + 1}")}>'
        for t in range(rng.randint(1, 3)):
            tid = f"t{t + 1}"
            body += rng.choice(TARGETS).format(a=_attrs(rng, tid), id=tid)
            n += 1
        body += "</div>" * body.count("<div")
        out.append(_s("".join(rules)) + body)
    return out


def cases() -> list[str]:
    return HAND + generated()


WHERE_SITE = """() => { const e = document.activeElement;
  if (!e || e === document.body) return null;
  const t = e.tagName.toLowerCase();
  return t + ':' + Array.from(document.getElementsByTagName(t)).indexOf(e); }"""


async def _tabs(page, where: str) -> list[str]:
    await page.evaluate("() => { if (document.activeElement) document.activeElement.blur(); window.getSelection().removeAllRanges(); }")
    seq: list[str] = []
    for _ in range(base.MAX_TABS):
        await page.keyboard.press("Tab")
        got = await page.evaluate(where)
        if got is None:
            break
        if not seq or seq[-1] != got:
            seq.append(got)
    return seq


def _serve() -> tuple[http.server.ThreadingHTTPServer, str]:
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    handler = functools.partial(Quiet, directory=str(SITE))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def site_pages() -> list[str]:
    from app.site_check import _list_pages, hidden_prefixes
    return list(_list_pages(SITE, hidden_prefixes(SITE)))


def site_sha256(page: str) -> str:
    """The page's bytes and its local stylesheets', hashed: a test replays a site page's record
    only while this still matches (a page changed since is skipped, not failed)."""
    import hashlib
    import urllib.parse
    from app import a11y_check as ac
    doc = ac.parse_html((SITE / page).read_text(encoding="utf-8"))
    h = hashlib.sha256((SITE / page).read_bytes())
    origin = "https://site.invalid"
    for kind, value, _ in doc.sheet_sources:
        if kind == "link":
            url = urllib.parse.urljoin(f"{origin}/{page}", value)
            path = ac.resolve_local(SITE, urllib.parse.urlsplit(url).path) if url.startswith(origin + "/") else None
            h.update(path.read_bytes() if path is not None else b"-")
    return h.hexdigest()


async def _run() -> dict:
    from playwright.async_api import async_playwright
    every = cases()
    results: list[dict] = [{} for _ in every]
    site: dict[str, dict] = {}
    httpd, url = _serve()
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        for w, h in SIZES:
            key = str(w)
            for i, html in enumerate(every):   # a fresh tab each time (see make_tab_stops_chromium)
                page = await browser.new_page(viewport={"width": w, "height": h})
                cdp = await page.context.new_cdp_session(page)
                try:
                    await asyncio.wait_for(page.set_content(
                        f'<!DOCTYPE html><html lang="en"><head><title>t</title></head><body>{html}</body></html>'), base.WAIT)
                    doc = await asyncio.wait_for(cdp.send("DOM.getDocument", {"depth": -1, "pierce": False}), base.WAIT)
                    tabs = await asyncio.wait_for(_tabs(page, base.WHERE), base.WAIT * 4)
                    focus = dict(await asyncio.wait_for(page.evaluate(base.FOCUS), base.WAIT))
                    results[i][key] = {"tabs": tabs, "focus": focus, "parents": base._dom(doc)}
                except asyncio.TimeoutError:
                    results[i][key] = None
                await page.close()
            ctx = await browser.new_context(viewport={"width": w, "height": h}, java_script_enabled=False)
            for p in site_pages():
                page = await ctx.new_page()
                await page.goto(f"{url}/{p}", wait_until="load")
                site.setdefault(p, {"sha256": site_sha256(p)})[key] = await _tabs(page, WHERE_SITE)
                await page.close()
            await ctx.close()
        version = browser.version
        await browser.close()
    httpd.shutdown()
    return {"chromium": version, "results": results, "cases": every, "site": site}


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    got = asyncio.run(_run())
    out = [{"id": f"p{i}", "html": h, "chromium": got["results"][i]} for i, h in enumerate(got["cases"])]
    data = {"generator": "tests/make_sheet_display_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "sizes": [list(s) for s in SIZES],
            "cases": out, "site": got["site"]}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    runs = [r for c in out for r in c["chromium"].values()]
    done = [r for r in runs if r is not None]
    print(f"wrote {OUT} ({len(out)} pages x {len(SIZES)} sizes, {len(runs) - len(done)} with no answer, "
          f"{sum(len(r['focus']) for r in done)} element answers, {sum(len(r['tabs']) for r in done)} Tab stops, "
          f"{len(got['site'])} site pages, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
