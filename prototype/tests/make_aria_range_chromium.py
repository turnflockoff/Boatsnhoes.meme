"""Write `tests/aria_range_chromium.json`: the number Chromium hands a screen reader for ranges.

    npm install axe-core@4.14.1                            # once, anywhere
    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_aria_range_chromium.py path/to/node_modules/axe-core/axe.min.js

Not a test (pytest skips this file); `tests/test_aria_range.py` replays the answers with no
browser needed. Each case is one element with a range role (`slider`, `scrollbar`,
`progressbar`, `meter`, `separator`, `spinbutton`), focusable or not, on a `<div>` or a
`<span>`, with some of `aria-valuemin`, `aria-valuemax` and `aria-valuenow` written (whole
numbers, decimals, negatives, and a few values that aren't numbers at all). Pages of 200 cases
are loaded into Chromium; for each element this records the `valuemin`, `valuemax` and value
Chromium's accessibility tree gives it (what a screen reader is handed), and which axe-core
rules call it a violation. Each element is found by its `aria-label`, which is its case id.
Hand-written cases below plus a seeded generated set (same seed, same cases).
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("aria_range_chromium.json")
SEED = 20261228
GENERATED = 2400
ROLES = ["slider", "scrollbar", "progressbar", "meter", "separator", "spinbutton"]
NUMBERS = ["0", "1", "5", "10", "50", "99", "100", "100.5", "101", "150", "200", "-1", "-5", "-10",
           "0.5", "2.25", "1000", "+7", ".5", "5.", "-0"]
NOT_NUMBERS = ["abc", "", " 5", "1e3", "5px"]

HAND = [
    # (role, focusable, {attr: value})
    ("slider", True, {"aria-valuemin": "0", "aria-valuemax": "10", "aria-valuenow": "50"}),
    ("slider", True, {"aria-valuemin": "20", "aria-valuemax": "80", "aria-valuenow": "5"}),
    ("progressbar", False, {"aria-valuenow": "150"}),
    ("progressbar", False, {"aria-valuenow": "-3"}),
    ("progressbar", False, {"aria-valuemin": "10", "aria-valuemax": "0", "aria-valuenow": "5"}),
    ("slider", True, {"aria-valuemin": "200", "aria-valuenow": "150"}),
    ("meter", False, {"aria-valuemin": "0", "aria-valuemax": "90", "aria-valuenow": "95"}),
    ("spinbutton", True, {"aria-valuemin": "1", "aria-valuemax": "2", "aria-valuenow": "0"}),
    ("spinbutton", True, {"aria-valuenow": "-500"}),
    ("spinbutton", True, {"aria-valuenow": "5000"}),
    ("scrollbar", True, {"aria-valuenow": "101"}),
    ("slider", True, {"aria-valuemin": "0", "aria-valuemax": "10", "aria-valuenow": "10"}),
    ("slider", True, {"aria-valuemin": "5", "aria-valuemax": "5", "aria-valuenow": "5"}),
    ("progressbar", False, {"aria-valuenow": "100"}),
    ("progressbar", False, {"aria-valuenow": "0"}),
    ("separator", True, {"aria-valuenow": "150"}),
    ("separator", False, {"aria-valuenow": "150"}),
    ("meter", False, {"aria-valuemin": "-10", "aria-valuemax": "-1", "aria-valuenow": "-5"}),
    ("slider", True, {"aria-valuemax": "-10", "aria-valuenow": "5"}),
    ("slider", True, {"aria-valuemin": "0.5", "aria-valuemax": "0.75", "aria-valuenow": "0.6"}),
]


def generated() -> list:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        role = rng.choice(ROLES)
        attrs = {}
        for a in ("aria-valuemin", "aria-valuemax", "aria-valuenow"):
            if rng.random() < 0.6:
                attrs[a] = rng.choice(NOT_NUMBERS) if rng.random() < 0.06 else rng.choice(NUMBERS)
        out.append((role, rng.random() < 0.7, attrs))
    return out


def cases() -> list[dict]:
    out = []
    for i, (role, focusable, attrs) in enumerate(HAND + generated()):
        tag = "span" if i % 5 == 4 else "div"
        out.append({"id": f"r{i}", "tag": tag, "role": role, "focusable": focusable, "attrs": attrs})
    return out


def html(case: dict) -> str:
    bits = [f'role="{case["role"]}"']
    if case["focusable"]:
        bits.append('tabindex="0"')
    bits.append(f'aria-label="{case["id"]}"')
    if case["role"] == "scrollbar":
        bits.append('aria-controls="scrolled"')
    bits += [f'{k}="{v}"' for k, v in case["attrs"].items()]
    return f'<{case["tag"]} id="{case["id"]}" {" ".join(bits)}></{case["tag"]}>'


async def _run(axe_js: str) -> dict:
    from playwright.async_api import async_playwright
    every = cases()
    results: dict = {}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        page = await browser.new_page()
        cdp = await page.context.new_cdp_session(page)
        for start in range(0, len(every), 200):
            chunk = every[start:start + 200]
            body = '<div id="scrolled">x</div>' + "".join(f"<div>{html(c)}</div>" for c in chunk)
            await page.set_content(f'<!DOCTYPE html><html lang="en"><head><title>t</title></head>'
                                   f'<body><main>{body}</main></body></html>')
            await page.add_script_tag(content=axe_js)
            axe = await page.evaluate("""async () => {
                const r = await axe.run(document, {resultTypes: ['violations']});
                const out = {};
                for (const v of r.violations) for (const n of v.nodes) {
                    const t = n.target[0]; (out[t] = out[t] || []).push(v.id); }
                return out; }""")
            tree = await cdp.send("Accessibility.getFullAXTree")
            for node in tree["nodes"]:
                name = (node.get("name") or {}).get("value")
                if not name or not name.startswith("r") or not name[1:].isdigit():
                    continue
                props = {p["name"]: p["value"].get("value") for p in node.get("properties", [])}
                results[name] = {"role": (node.get("role") or {}).get("value"),
                                 "valuemin": props.get("valuemin"), "valuemax": props.get("valuemax"),
                                 "value": (node.get("value") or {}).get("value")}
            for c in chunk:
                results.setdefault(c["id"], {})["axe"] = sorted(axe.get(f'#{c["id"]}', []))
        version = browser.version
        await browser.close()
    return {"chromium": version, "results": results, "cases": every}


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    axe_js = Path(argv[0]).read_text("utf-8")
    got = asyncio.run(_run(axe_js))
    axe_version = axe_js.split("axe v", 1)[1].split()[0] if "axe v" in axe_js else "?"
    cases_out = []
    for c in got["cases"]:
        r = got["results"].get(c["id"], {})
        cases_out.append({**c, "html": html(c), "chromium": {k: r.get(k) for k in ("role", "valuemin", "valuemax", "value")},
                          "axe": r.get("axe", [])})
    data = {"generator": "tests/make_aria_range_chromium.py", "chromium": got["chromium"], "axe_core": axe_version,
            "seed": SEED, "hand": len(HAND), "generated": GENERATED, "cases": cases_out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    print(f"wrote {OUT} ({len(cases_out)} cases, Chromium {got['chromium']}, axe-core {axe_version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
