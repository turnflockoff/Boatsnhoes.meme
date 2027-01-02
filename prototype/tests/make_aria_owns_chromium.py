"""Write `tests/aria_owns_chromium.json`: which rows and cells Chromium puts in each table once
`aria-owns` has moved things.

    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_aria_owns_chromium.py

Not a test (pytest skips this file); `tests/test_aria_owns.py` replays the answers with no
browser needed. Each case is a small page of two or three tables (`role="grid"` built from
`<div>`s, or a native `<table>` of `<tbody>`/`<tr>`/`<td>`), some rows inside a `role="rowgroup"`
or a plain `<div>`, plus rows and cells loose on the page. Tables, row groups and rows carry
`aria-owns` listing other elements' ids: rows and cells elsewhere, a wrapper around them, a
child of their own, an id that isn't there, the same id twice, the owner itself or something
around it. On most generated pages no id is owned by two elements; on the rest anything goes. Every table, row and cell has an `aria-label` equal to its id, so it can be found
in Chromium's accessibility tree. For each table this records, from that tree (`Accessibility.
getFullAXTree`, nodes Chromium leaves out of it skipped), its rows in reading order and each
row's cells, walking down through elements with no role and row groups, the way
`aria_check.table_parts` does. Hand-written cases below plus a seeded generated set (same seed,
same cases). A page Chromium gives no answer for within `WAIT` seconds (some `aria-owns` loops
do that) is recorded as `null`.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

OUT = Path(__file__).with_name("aria_owns_chromium.json")
SEED = 20261228
GENERATED = 400
WAIT = 5     # seconds to wait for Chromium's answer on one page
TIDY = 0.7   # share of generated pages where no id is owned twice (the rest may break that rule)

HAND = [
    # a table takes a row from outside: read after its own rows
    '<div role="grid" id="t1" aria-label="t1" aria-owns="r3"><div role="row" id="r1" aria-label="r1"><div role="gridcell" id="c1" aria-label="c1">a</div></div></div>'
    '<div role="row" id="r3" aria-label="r3"><div role="gridcell" id="c3" aria-label="c3">c</div></div>',
    # a native table takes a <tr> from another table, which loses it
    '<table id="t1" aria-label="t1" aria-owns="r3"><tbody><tr id="r1" aria-label="r1"><td id="c1" aria-label="c1">a</td></tr></tbody></table>'
    '<table id="t2" aria-label="t2"><tbody><tr id="r3" aria-label="r3"><td id="c3" aria-label="c3">c</td></tr>'
    '<tr id="r4" aria-label="r4"><td id="c4" aria-label="c4">d</td></tr></tbody></table>',
    # a row takes a cell from another row
    '<div role="grid" id="t1" aria-label="t1"><div role="row" id="r1" aria-label="r1" aria-owns="c2"><div role="gridcell" id="c1" aria-label="c1">a</div></div>'
    '<div role="row" id="r2" aria-label="r2"><div role="gridcell" id="c2" aria-label="c2">b</div><div role="gridcell" id="c9" aria-label="c9">x</div></div></div>',
    # owning its own first row moves it to the end
    '<div role="grid" id="t1" aria-label="t1" aria-owns="r1"><div role="row" id="r1" aria-label="r1"><div role="gridcell" id="c1" aria-label="c1">a</div></div>'
    '<div role="row" id="r2" aria-label="r2"><div role="gridcell" id="c2" aria-label="c2">b</div></div></div>',
    # owning something around itself is ignored
    '<div id="w"><div role="grid" id="t1" aria-label="t1"><div role="row" id="r1" aria-label="r1" aria-owns="w t1"><div role="gridcell" id="c1" aria-label="c1">a</div></div></div></div>',
    # two tables own the same row: the first one gets it
    '<div role="grid" id="t1" aria-label="t1" aria-owns="r3"><div role="row" id="r1" aria-label="r1"><div role="gridcell" id="c1" aria-label="c1">a</div></div></div>'
    '<div role="grid" id="t2" aria-label="t2" aria-owns="r3"><div role="row" id="r2" aria-label="r2"><div role="gridcell" id="c2" aria-label="c2">b</div></div></div>'
    '<div role="row" id="r3" aria-label="r3"><div role="gridcell" id="c3" aria-label="c3">c</div></div>',
    # a row group takes a row
    '<div role="grid" id="t1" aria-label="t1"><div role="rowgroup" id="g1" aria-owns="r3"><div role="row" id="r1" aria-label="r1"><div role="gridcell" id="c1" aria-label="c1">a</div></div></div></div>'
    '<div role="row" id="r3" aria-label="r3"><div role="gridcell" id="c3" aria-label="c3">c</div></div>',
    # a hidden row taken in stays out
    '<div role="grid" id="t1" aria-label="t1" aria-owns="r3"><div role="row" id="r1" aria-label="r1"><div role="gridcell" id="c1" aria-label="c1">a</div></div></div>'
    '<div role="row" id="r3" aria-label="r3" hidden><div role="gridcell" id="c3" aria-label="c3">c</div></div>',
    # a wrapper with no role taken in: its row comes with it
    '<div role="grid" id="t1" aria-label="t1" aria-owns="w"><div role="row" id="r1" aria-label="r1"><div role="gridcell" id="c1" aria-label="c1">a</div></div></div>'
    '<div id="w"><div role="row" id="r3" aria-label="r3"><div role="gridcell" id="c3" aria-label="c3">c</div></div></div>',
    # a row deep inside the owner is moved to the end too
    '<div role="grid" id="t1" aria-label="t1" aria-owns="r1"><div><div role="row" id="r1" aria-label="r1"><div role="gridcell" id="c1" aria-label="c1">a</div></div></div>'
    '<div role="row" id="r2" aria-label="r2"><div role="gridcell" id="c2" aria-label="c2">b</div></div></div>',
    # an unknown id and a repeated one
    '<div role="grid" id="t1" aria-label="t1" aria-owns="nope r3 r3"><div role="row" id="r1" aria-label="r1"><div role="gridcell" id="c1" aria-label="c1">a</div></div></div>'
    '<div role="row" id="r3" aria-label="r3"><div role="gridcell" id="c3" aria-label="c3">c</div></div>',
    # the owner names itself
    '<div role="grid" id="t1" aria-label="t1" aria-owns="t1 r3"><div role="row" id="r1" aria-label="r1"><div role="gridcell" id="c1" aria-label="c1">a</div></div></div>'
    '<div role="row" id="r3" aria-label="r3"><div role="gridcell" id="c3" aria-label="c3">c</div></div>',
]


def _owns(rng: random.Random, ids: list[str], here: str, free: set | None) -> str:
    """An `aria-owns` for `here`, or "". With `free`, only ids no other element owns yet (and
    never `here` itself), so no id gets two owners; without it, anything goes."""
    pool = [i for i in ids if i in free and i != here] if free is not None else ids
    if not pool or rng.random() > 0.45:
        return ""
    pick = rng.sample(pool, k=min(len(pool), rng.randint(1, 3)))
    if free is not None:
        free.difference_update(pick)
    if rng.random() < 0.15:
        pick.append("nope")
    if rng.random() < 0.1:
        pick.append(pick[0])
    if free is None and rng.random() < 0.08:
        pick.insert(0, here)
    return f' aria-owns="{" ".join(pick)}"'


def generated() -> list[str]:
    """Each case is built twice: once to hand out ids, then again with `aria-owns` pointing at them."""
    rng = random.Random(SEED)
    out = []
    for _ in range(GENERATED):
        plan = []   # (kind, table index, native?, [rows: (group?, [cells])])
        tables = []
        for t in range(rng.randint(2, 3)):
            native = rng.random() < 0.3
            rows = []
            for _r in range(rng.randint(1, 4)):
                rows.append((not native and rng.random() < 0.3, rng.randint(0, 3)))
            tables.append((native, rows))
        loose_rows = rng.randint(0, 2)
        loose_cells = rng.randint(0, 2)
        # hand out ids
        ids: list[str] = []
        counter = iter(range(10_000))
        def nid(prefix: str) -> str:
            v = f"{prefix}{next(counter)}"
            ids.append(v)
            return v
        built = []
        for native, rows in tables:
            tid = nid("t")
            rb = []
            for grouped, ncells in rows:
                gid = nid("g") if grouped else None
                rid = nid("r")
                cids = [nid("c") for _ in range(ncells)]
                rb.append((gid, rid, cids))
            built.append((native, tid, rb))
        loose = [(nid("w") if rng.random() < 0.3 else None, nid("r"), [nid("c") for _ in range(rng.randint(1, 2))])
                 for _ in range(loose_rows)]
        loose_c = [nid("c") for _ in range(loose_cells)]
        free = set(ids) if rng.random() < TIDY else None

        def hidden() -> str:
            return " hidden" if rng.random() < 0.04 else ""

        parts = []
        for native, tid, rb in built:
            if native:
                body = "".join(
                    f'<tr id="{rid}" aria-label="{rid}"{_owns(rng, ids, rid, free)}{hidden()}>'
                    + "".join(f'<td id="{c}" aria-label="{c}">x</td>' for c in cids) + "</tr>"
                    for _g, rid, cids in rb)
                parts.append(f'<table id="{tid}" aria-label="{tid}"{_owns(rng, ids, tid, free)}><tbody>{body}</tbody></table>')
            else:
                rows_html = []
                for gid, rid, cids in rb:
                    r = (f'<div role="row" id="{rid}" aria-label="{rid}"{_owns(rng, ids, rid, free)}{hidden()}>'
                         + "".join(f'<div role="gridcell" id="{c}" aria-label="{c}">x</div>' for c in cids) + "</div>")
                    if gid:
                        role = ' role="rowgroup"' if rng.random() < 0.6 else ""
                        r = f'<div{role} id="{gid}"{_owns(rng, ids, gid, free)}>{r}</div>'
                    rows_html.append(r)
                parts.append(f'<div role="grid" id="{tid}" aria-label="{tid}"{_owns(rng, ids, tid, free)}>{"".join(rows_html)}</div>')
        for wid, rid, cids in loose:
            r = (f'<div role="row" id="{rid}" aria-label="{rid}"{hidden()}>'
                 + "".join(f'<div role="gridcell" id="{c}" aria-label="{c}">x</div>' for c in cids) + "</div>")
            parts.append(f'<div id="{wid}">{r}</div>' if wid else r)
        for c in loose_c:
            parts.append(f'<div role="gridcell" id="{c}" aria-label="{c}">x</div>')
        rng.shuffle(parts)
        out.append("".join(parts))
    return out


def cases() -> list[str]:
    return HAND + generated()


ROWS = {"row", "LayoutTableRow"}
CELLS = {"cell", "gridcell", "columnheader", "rowheader", "LayoutTableCell"}
TABLES = {"table", "grid", "treegrid", "LayoutTable"}
THROUGH = {"generic", "none", "rowgroup", "group", "LayoutTableSection", "Section"}


def _tables(nodes: list[dict]) -> dict:
    """{table name: [[row name, [cell names]], ...]} from Chromium's accessibility tree."""
    by = {n["nodeId"]: n for n in nodes}
    role = lambda n: (n.get("role") or {}).get("value")
    name = lambda n: (n.get("name") or {}).get("value", "")

    def kids(n):
        out = []
        for c in n.get("childIds", []):
            m = by.get(c)
            if m is None:
                continue
            if m.get("ignored"):
                out.extend(kids(m))   # left out of the tree: look through it
            else:
                out.append(m)
        return out

    def cells(row):
        got, stack = [], list(reversed(kids(row)))
        while stack:
            v = stack.pop()
            if role(v) in CELLS:
                got.append(name(v))
            elif role(v) in ("generic", "none", "group"):
                stack.extend(reversed(kids(v)))
        return got

    out = {}
    for n in nodes:
        if n.get("ignored") or role(n) not in TABLES or not name(n):
            continue
        rows, stack = [], list(reversed(kids(n)))
        while stack:
            v = stack.pop()
            if role(v) in ROWS:
                rows.append([name(v), cells(v)])
            elif role(v) in THROUGH:
                stack.extend(reversed(kids(v)))
        out[name(n)] = rows
    return out


async def _run() -> dict:
    from playwright.async_api import async_playwright
    every = cases()
    results = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()

        async def fresh():
            page = await browser.new_page()
            cdp = await page.context.new_cdp_session(page)
            await cdp.send("Accessibility.enable")
            return page, cdp

        page, cdp = await fresh()
        for html in every:
            try:
                await asyncio.wait_for(page.set_content(
                    f'<!DOCTYPE html><html lang="en"><head><title>t</title></head><body>{html}</body></html>'), WAIT)
                tree = await asyncio.wait_for(cdp.send("Accessibility.getFullAXTree"), WAIT)
                results.append(_tables(tree["nodes"]))
            except asyncio.TimeoutError:
                # some aria-owns loops leave Chromium's accessibility tree with no answer at all
                results.append(None)
                await page.close()
                page, cdp = await fresh()
        version = browser.version
        await browser.close()
    return {"chromium": version, "results": results, "cases": every}


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    got = asyncio.run(_run())
    out = [{"id": f"p{i}", "html": h, "tables": got["results"][i]} for i, h in enumerate(got["cases"])]
    data = {"generator": "tests/make_aria_owns_chromium.py", "chromium": got["chromium"], "seed": SEED,
            "hand": len(HAND), "generated": GENERATED, "cases": out}
    OUT.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n", "utf-8")
    done = [c for c in out if c["tables"] is not None]
    rows = sum(len(r) for c in done for r in c["tables"].values())
    print(f"wrote {OUT} ({len(out)} pages, {len(out) - len(done)} with no answer, "
          f"{sum(len(c['tables']) for c in done)} tables, {rows} rows, Chromium {got['chromium']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
