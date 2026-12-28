"""Write `tests/table_rows_chromium.json`: how many columns Chromium lays each table row across.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_table_rows_chromium.py

Not a test (pytest skips this file); `tests/test_aria_rowspan.py` replays the answers with no
browser needed. Each case is one native `<table>` of `<thead>`, `<tbody>`, `<tfoot>` and runs
of `<tr>` straight in the table (sometimes a `<caption>` or a `<script type="text/plain">`
between rows), whose `<td>`/`<th>` cells carry `rowspan` (`0`, `1` to `4`, a huge one, and
values that aren't numbers) and `colspan`; some rows and cells have `hidden` or
`display:none` (not laid out at all), some cells `aria-hidden="true"` (laid out, but kept from
screen readers). Each table is loaded into Chromium with a ruler row of 40 one-column cells
in a `<tbody>` of its own after it, so every column has a cell that starts in it. For each
generated row this records whether Chromium laid it out, and how many ruler columns the cells
whose height takes in the row's on screen cover (all of them, and only the ones not `aria-hidden`): its own
cells plus any from rows above whose `rowspan` reaches down into it. Hand-written cases below
plus a seeded generated set (same seed, same cases).
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("table_rows_chromium.json")
SEED = 20261228
GENERATED = 600
RULER = 40
ROWSPANS = ["1", "1", "1", "2", "2", "3", "4", "0", "", "abc", "02", "70000", " 2", "+2"]
COLSPANS = ["1", "1", "1", "2", "3", "0", "abc"]

HAND = [
    # a rowspan holding a column in the row below
    '<tr><td rowspan="2">a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr>',
    # it stops at the end of its row group
    '<thead><tr><td rowspan="2">a</td><td>b</td></tr></thead><tbody><tr><td>c</td><td>d</td></tr></tbody>',
    # rowspan="0" reaches the end of the group
    '<tbody><tr><td rowspan="0">a</td><td>b</td></tr><tr><td>c</td></tr><tr><td>d</td></tr></tbody>',
    # a run of <tr> straight in the table, then a <tbody>: two groups
    '<tr><td rowspan="3">a</td><td>b</td></tr><tbody><tr><td>c</td></tr></tbody>',
    # a hidden row is skipped: the span reaches the next laid-out row
    '<tr><td rowspan="2">a</td><td>b</td></tr><tr hidden><td>h</td></tr><tr><td>c</td><td>d</td></tr>',
    # an aria-hidden span still holds its column
    '<tr><td rowspan="2" aria-hidden="true">a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr>',
    # a colspan running into a rowspan from above (HTML's "table model error")
    '<tr><td>a</td><td rowspan="2">b</td></tr><tr><td colspan="2">c</td></tr>',
    # a script between rows stays in the same group
    '<tr><td rowspan="2">a</td></tr><script type="text/plain">x</script><tr><td>c</td></tr>',
    # a caption first
    '<caption>c</caption><tr><td rowspan="2">a</td><td>b</td></tr><tr><td>c</td></tr>',
    # a tfoot written before the tbody (shown last, still its own group)
    '<tfoot><tr><td rowspan="2">f</td></tr><tr><td>g</td></tr></tfoot><tbody><tr><td>c</td></tr></tbody>',
    # a cell inside a <div> in a row: the parser moves the <div> out and the cell into the row
    '<tr><div><td rowspan="2">a</td></div><td>b</td></tr><tr><td>c</td><td>d</td></tr>',
]


def _cell(rng: random.Random) -> str:
    tag = "th" if rng.random() < 0.2 else "td"
    bits = []
    if rng.random() < 0.35:
        bits.append(f'rowspan="{rng.choice(ROWSPANS)}"')
    if rng.random() < 0.25:
        bits.append(f'colspan="{rng.choice(COLSPANS)}"')
    r = rng.random()
    if r < 0.05:
        bits.append("hidden")
    elif r < 0.08:
        bits.append('style="display:none"')
    elif r < 0.16:
        bits.append('aria-hidden="true"')
    return f'<{tag}{"".join(" " + b for b in bits)}>x</{tag}>'


def _row(rng: random.Random) -> str:
    r = rng.random()
    extra = " hidden" if r < 0.05 else ' style="display:none"' if r < 0.08 else ""
    return f"<tr{extra}>" + "".join(_cell(rng) for _ in range(rng.randint(0, 5))) + "</tr>"


def generated() -> list[str]:
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        parts = []
        if rng.random() < 0.15:
            parts.append("<caption>c</caption>")
        for _seg in range(rng.randint(1, 3)):
            kind = rng.choice(["tr", "tr", "thead", "tbody", "tbody", "tfoot"])
            rows = [_row(rng) for _ in range(rng.randint(1, 5))]
            if kind == "tr" and len(rows) > 1 and rng.random() < 0.2:
                rows.insert(1, '<script type="text/plain">x</script>')
            parts.append("".join(rows) if kind == "tr" else f"<{kind}>{''.join(rows)}</{kind}>")
        out.append("".join(parts))
    return out


def cases() -> list[str]:
    return HAND + generated()


def _numbered(inner: str) -> str:
    """Give each <tr> a data-r number, in page order, so its answer can be found."""
    out, i, at = [], 0, 0
    while True:
        j = inner.find("<tr", at)
        if j < 0:
            out.append(inner[at:])
            return "".join(out)
        out.append(inner[at:j + 3] + f' data-r="{i}"')
        i += 1
        at = j + 3


MEASURE = """(ruler) => {
  const out = {};
  for (const t of document.querySelectorAll('table[data-t]')) {
    const cols = [...t.querySelectorAll('tbody.ruler td')].map(td => {
      const b = td.getBoundingClientRect(); return (b.left + b.right) / 2; });
    const cells = [...t.querySelectorAll('td, th')].filter(c => !c.closest('tbody.ruler'));
    const rows = [];
    for (const tr of t.querySelectorAll('tr[data-r]')) {
      if (tr.getClientRects().length === 0) { rows.push(null); continue; }  // display:none
      const rb = tr.getBoundingClientRect();
      const all = new Set(), shown = new Set();
      for (const c of cells) {
        if (c.getClientRects().length === 0) continue;
        const b = c.getBoundingClientRect();
        // a cell covers a row when the row's whole height is inside the cell's (a row can be 0
        // high when all its cells span down; a cell from a later row starts below it)
        if (b.top > rb.top + 0.5 || b.bottom < rb.bottom - 0.5) continue;
        cols.forEach((x, i) => { if (x > b.left && x < b.right) {
          all.add(i); if (c.getAttribute('aria-hidden') !== 'true') shown.add(i); } });
      }
      rows.push({all: all.size, shown: shown.size});
    }
    out[t.dataset.t] = rows;
  }
  return out;
}"""


async def _run() -> dict:
    from playwright.async_api import async_playwright
    every = cases()
    ruler = '<tbody class="ruler"><tr>' + "<td>r</td>" * RULER + "</tr></tbody>"
    results: dict = {}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        page = await browser.new_page()
        for start in range(0, len(every), 100):
            chunk = list(enumerate(every[start:start + 100], start))
            body = "".join(f'<table data-t="t{i}">{_numbered(h)}{ruler}</table>' for i, h in chunk)
            await page.set_content('<!DOCTYPE html><html lang="en"><head><title>t</title><style>'
                                   'table{border-spacing:3px;margin:4px}td,th{padding:0;border:0;'
                                   'white-space:nowrap;font:10px monospace}</style></head>'
                                   f'<body>{body}</body></html>')
            results.update(await page.evaluate(MEASURE, RULER))
        version = browser.version
        await browser.close()
    return {"chromium": version, "results": results, "cases": every}


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    got = asyncio.run(_run())
    out = [{"id": f"t{i}", "html": h, "rows": got["results"][f"t{i}"]} for i, h in enumerate(got["cases"])]
    data = {"generator": "tests/make_table_rows_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "ruler": RULER, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    print(f"wrote {OUT} ({len(out)} tables, {sum(len(c['rows']) for c in out)} rows, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
