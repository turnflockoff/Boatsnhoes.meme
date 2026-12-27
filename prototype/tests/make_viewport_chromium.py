"""Write `tests/viewport_chromium.json`: how far Chromium lets a page zoom for each viewport tag.

    pip install playwright && playwright install chromium   # once, on a machine with a browser
    python tests/make_viewport_chromium.py

Not a test (pytest skips this file); `tests/test_viewport_meta.py` replays the answers with no
browser needed. For each case it loads a small page into Chromium in phone mode (390 x 800,
touch, `isMobile`), then asks for 10x and 0.01x zoom with the DevTools call
`Emulation.setPageScaleFactor`, which Chromium holds to the page's own zoom limits, and reads
`visualViewport.scale` each time. The cases are the hand-written ones below plus two seeded
generated sets (same seed, same cases), so the file can be rebuilt and compared.
"""
from __future__ import annotations

import asyncio
import html
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("viewport_chromium.json")

HAND: list = [
    "width=device-width, initial-scale=1",
    "width=device-width, initial-scale=1, viewport-fit=cover",
    "width=device-width,initial-scale=1",
    "width=device-width; initial-scale=1; maximum-scale=1",
    "width=device-width, initial-scale=1,\nmaximum-scale=1",
    "width=device-width,\tmaximum-scale=1",
    "width=device-width, maximum-scale=1.0x",
    "width=device-width, maximum-scale=no",
    "width=device-width, maximum-scale=one",
    "width=device-width, maximum-scale=yes",
    "width=device-width, maximum-scale=device-width",
    "width=device-width, maximum-scale=-1",
    "width=device-width, maximum-scale=0",
    "width=device-width, maximum-scale=1.5",
    "width=device-width, maximum-scale=2",
    "width=device-width, maximum-scale=20",
    "width=device-width, maximum-scale = 1",
    "width=device-width, maximum-scale=.5e1",
    "width=device-width, maximum-scale=+1",
    "width=device-width, maximum-scale=1e",
    "width=device-width, maximum-scale=1;user-scalable=yes",
    "width=device-width, MAXIMUM-SCALE=1",
    "width=device-width,\fmaximum-scale=1",
    "width=device-width, user-scalable=false",
    "width=device-width, user-scalable=none",
    "width=device-width, user-scalable=0.5",
    "width=device-width, user-scalable=-1",
    "width=device-width, user-scalable=2",
    "width=device-width, user-scalable=yes",
    "width=device-width, user-scalable=device-height",
    "width=device-width, user-scalable=",
    "width=device-width, user-scalable",
    "width=device-width, minimum-scale=5",
    "width=device-width, minimum-scale=3, maximum-scale=1",
    "width=device-width, initial-scale=3, user-scalable=no",
    "",
    ["width=device-width", "maximum-scale=1"],
    ["maximum-scale=1", "width=device-width"],
]


def tokens(seed: int, n: int) -> list[str]:
    """Viewport strings built from keys, values, separators and `=` written many ways."""
    r = random.Random(seed)
    keys = ["width", "initial-scale", "minimum-scale", "maximum-scale", "user-scalable",
            "MAXIMUM-SCALE", "User-Scalable", "maximum_scale", "height"]
    vals = ["1", "1.0", "1.0x", "2", "5", "0", "no", "yes", "false", "none", "-1", ".5", "1e1",
            "2e-1", "+1", "device-width", "", "one", "0.5", "10", "11", "1.99", "2.0", "3", "1.",
            "-0", "NO", "Yes", "0x2", "1,5", "2;"]
    seps = [",", ", ", ";", "; ", "\t", "\n", " ", " , ", ",,", ""]
    eqs = ["=", "=", "=", " = ", "= ", " =", "=="]
    out: dict[str, None] = {}
    while len(out) < n:
        parts = []
        for _ in range(r.randint(1, 5)):
            k = r.choice(keys)
            parts.append(k if r.random() < 0.1 else k + r.choice(eqs) + r.choice(vals))
        s = ""
        for p in parts:
            s += (r.choice(seps) if s else "") + p
        out[s] = None
    return list(out)


def mutations(seed: int, n: int) -> list[str]:
    """Real-looking viewport strings with characters inserted, dropped or swapped."""
    r = random.Random(seed)
    base = ["width=device-width, initial-scale=1, maximum-scale=1",
            "width=device-width, user-scalable=no",
            "width=device-width,initial-scale=1,minimum-scale=1,maximum-scale=5",
            "maximum-scale=2, user-scalable=yes",
            "initial-scale=1, viewport-fit=cover, maximum-scale=1.0, user-scalable=0"]
    alpha = list(" ,;=\t\n\f\v.0123456789eE+-xnoyes") + ["\u00a0", "\u3000", "\u2028", "\uff2d",
                                                         "'", '"', "&"]
    out: dict[str, None] = {}
    while len(out) < n:
        s = list(r.choice(base))
        for _ in range(r.randint(1, 6)):
            op, i = r.random(), r.randrange(len(s) + 1)
            if op < 0.4:
                s.insert(i, r.choice(alpha))
            elif op < 0.7 and s:
                s.pop(min(i, len(s) - 1))
            elif s:
                s[min(i, len(s) - 1)] = r.choice(alpha)
        out["".join(s)] = None
    return list(out)


async def ask(cases: list) -> dict:
    from playwright.async_api import async_playwright

    rows = []
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        ctx = await browser.new_context(viewport={"width": 390, "height": 800}, is_mobile=True,
                                        has_touch=True, device_scale_factor=1)
        page = await ctx.new_page()
        cdp = await ctx.new_cdp_session(page)
        for case in cases:
            metas = case if isinstance(case, list) else [case]
            tags = "".join('<meta name="viewport" content="%s">' % html.escape(m, quote=True)
                           for m in metas)
            await page.set_content('<!doctype html><meta charset=utf-8>%s<body style="margin:0">'
                                   '<div style="width:300px;height:3000px">x</div>' % tags)
            first = await page.evaluate("visualViewport.scale")
            await cdp.send("Emulation.setPageScaleFactor", {"pageScaleFactor": 10})
            top = await page.evaluate("visualViewport.scale")
            await cdp.send("Emulation.setPageScaleFactor", {"pageScaleFactor": 0.01})
            bottom = await page.evaluate("visualViewport.scale")
            seen = await page.evaluate("[...document.querySelectorAll('meta[name=viewport]')]"
                                       ".map(m => m.getAttribute('content'))")
            rows.append([seen, round(first, 4), round(top, 4), round(bottom, 4)])
        version = browser.version
        await browser.close()
    return {"about": "Chromium's zoom for each viewport tag; rows are [contents as the page "
                     "holds them, starting scale, top zoom, bottom zoom]. Written by "
                     "tests/make_viewport_chromium.py.",
            "chromium": version, "viewport": [390, 800], "rows": rows}


def main() -> int:
    cases = HAND + tokens(294, 1000) + mutations(2941, 1000)
    data = asyncio.run(ask(cases))
    OUT.write_text(json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("],[", "],\n[")
                   + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({len(data['rows'])} cases, Chromium {data['chromium']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
