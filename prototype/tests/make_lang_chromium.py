"""Write `tests/lang_chromium.json`: what axe-core and Chromium say about each language tag.

    npm install axe-core                                   # once, anywhere
    pip install playwright && playwright install chromium  # once, on a machine with a browser
    python tests/make_lang_chromium.py path/to/node_modules/axe-core/axe.min.js

Not a test (pytest skips this file); `tests/test_lang_tag.py` replays the answers with no
browser needed. For each case it loads one page into Chromium with `<html lang=TAG>` and
`<p lang=TAG>`, runs axe-core's `html-lang-valid` (the page language) and `valid-lang` (a part
of the page) rules, and asks `Intl.getCanonicalLocales(TAG)` (Chromium's own BCP 47 reader:
the canonical form, or `null` when it throws). The cases are the hand-written ones below plus
seeded generated sets (same seed, same cases), so the file can be rebuilt and compared.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path

if "app" not in sys.modules:  # run as a script; under pytest `app` is already importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import lang_subtags as reg  # noqa: E402

OUT = Path(__file__).with_name("lang_chromium.json")

HAND = [
    "en", "EN", "en-US", "en-us", "en-GB", "en-UK", "en_US", "english", "English", "en-",
    "-en", "en--US", " en", "en ", "\ten", "und", "mul", "mis", "zxx", "x-pirate", "en-x-twain",
    "zz", "xx", "qaa", "qtz", "iw", "in", "ji", "jw", "mo", "he", "id", "zh-yue", "yue",
    "zh-cmn-Hans-CN", "zh-Hans-CN", "zh-Hant-TW", "sr-Latn-RS", "es-419", "es-999", "de-1996",
    "de-1996-1996", "de-CH-1901", "sl-rozaj-biske", "en-u-ca-gregory", "en-t-ja",
    "en-a-bbb-x-a-ccc", "en-a-bbb-a-ccc", "en-u", "en-x", "x", "i-klingon", "i-default",
    "art-lojban", "zh-guoyu", "en-GB-oed", "no-bok", "abcd", "abcde", "toolongtag", "en-Latn",
    "en-Qaaa", "en-Zzzz", "en-ZZ", "en-AA", "en-XA", "en-BU", "en-DD", "en-001", "fr-FX",
    "en-US-POSIX", "ÉN", "en‐US", "e\u0301n", "en-ＵＳ", "", "-", "en-US-", "en-u-", "a",
    "ca-valencia", "en-arevela", "hy-arevela", "en-Latn-US-fonipa-x-a", "tlh", "ar-aao",
    "en-aao", "sgn-BE-FR", "sfb", "ja-Latn-hepburn-heploc", "root", "en-k\u212a",
]


def generated(seed: int, n: int) -> list[str]:
    """Tags built from real registry parts and wrong ones, then sometimes damaged."""
    r = random.Random(seed)
    two = sorted(c for c in reg.LANGUAGES if len(c) == 2)
    three = sorted(c for c in reg.LANGUAGES if len(c) == 3)
    langs = two * 4 + three + sorted(reg.DEPRECATED_LANGUAGES) + sorted(reg.SPECIAL_LANGUAGES) \
        + ["qab", "english", "abcd", "zz", "q", "a1"]
    scripts = [s.title() for s in sorted(reg.SCRIPTS)] + ["Abcd", "Latin"]
    regions = [x.upper() for x in sorted(reg.REGIONS)] + ["UK", "EU", "999", "12"]
    variants = sorted(reg.VARIANTS) + ["abcde", "1234", "12345"]
    ext = sorted(reg.EXTLANGS)
    out: dict[str, None] = {}
    while len(out) < n:
        parts = [r.choice(langs)]
        if r.random() < 0.08:
            parts.append(r.choice(ext))
        if r.random() < 0.3:
            parts.append(r.choice(scripts))
        if r.random() < 0.6:
            parts.append(r.choice(regions))
        for _ in range(r.choice([0, 0, 0, 0, 1, 1, 2])):
            parts.append(r.choice(variants))
        if r.random() < 0.08:
            parts += [r.choice("utab"), r.choice(["ca", "gregory", "nu-latn", "ab", "a"])]
        if r.random() < 0.08:
            parts += ["x", r.choice(["twain", "a", "toolongpart"])]
        s = "-".join(parts)
        if r.random() < 0.3:
            s = r.choice([s.lower(), s.upper(), s.replace("-", "_"), s + "-", "-" + s,
                          s.replace("-", "--", 1), " " + s, s[:-1], s[1:]])
        if r.random() < 0.2:
            s = list(s)
            i = r.randrange(len(s) + 1)
            s.insert(i, r.choice("-_ x1a\u00e9"))
            s = "".join(s)
        if s:
            out[s] = None
    return list(out)


CASES = list(dict.fromkeys(HAND + generated(4701, 1000) + generated(4702, 1000)))


async def ask(axe_js: str, cases: list[str]) -> dict:
    from playwright.async_api import async_playwright

    rows = []
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        await page.set_content("<!doctype html><meta charset=utf-8><title>t</title>"
                               "<main><h1>t</h1><p id=part>words</p></main>")
        await page.add_script_tag(content=axe_js)
        axe_version = await page.evaluate("axe.version")
        for tag in cases:
            row = await page.evaluate(
                """async (tag) => {
                    document.documentElement.setAttribute('lang', tag);
                    document.getElementById('part').setAttribute('lang', tag);
                    const r = await axe.run(document, {runOnly: ['html-lang-valid', 'valid-lang']});
                    const bad = r.violations.map(v => v.id);
                    let intl = null;
                    try { intl = Intl.getCanonicalLocales(tag)[0]; } catch (e) { intl = null; }
                    return [document.documentElement.getAttribute('lang'),
                            !bad.includes('html-lang-valid'), !bad.includes('valid-lang'), intl];
                }""", tag)
            rows.append(row)
        version = browser.version
        await browser.close()
    return {"about": "axe-core and Chromium on each lang value; rows are [lang as the page "
                     "holds it, axe html-lang-valid passes, axe valid-lang passes, "
                     "Intl.getCanonicalLocales or null]",
            "chromium": version, "axe_core": axe_version, "registry": reg.FILE_DATE,
            "rows": rows}


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__.strip().splitlines()[4], file=sys.stderr)
        return 2
    data = asyncio.run(ask(Path(argv[0]).read_text("utf-8"), CASES))
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=0) + "\n", "utf-8")
    print(f"wrote {OUT}: {len(data['rows'])} cases, Chromium {data['chromium']}, "
          f"axe-core {data['axe_core']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
