"""Language codes on the site's pages, read the way BCP 47 defines them (`lang-v1`, code audit
hundred-and-eighty-fifth pass).

    python -m app.lang_tag en-US english en_US      # say what's wrong with each code

Screen readers pick a voice from a page's `<html lang>` (and from `lang` on any part of it);
browsers use it for hyphenation, quotation marks and `:lang()` styles. The value is a BCP 47
language tag (RFC 5646): a language code from the IANA registry (`en`), then optional script
(`Latn`), region (`US` or `419`), variants, extensions and private use, joined with `-`.

Found on 0.5.294 (shown with the real `a11y_check` on a copy of the site, one edit to
mine.html at a time): `a11y_check` only asked that `<html lang>` wasn't empty, so **13 of 13**
broken edits passed (exit 0): `lang="english"`, `en_US`, `en-`, `" en"` (a space), `und`
("undetermined"), `x-pirate`, `zz`, `en-UK` (the UK's code is GB), `iw` (Hebrew's old code),
`xml:lang="fr"` next to `lang="en"`, `<p lang="">` ("language unknown"), `<span
lang="espanol">` and `<meta http-equiv="content-language" content="fr">`. axe-core 4.14.1,
the common accessibility checker, run in Chromium on the same 13 pages, flagged 6 of them.

The rules (`check_page`, used by `a11y_check`; problems are failures, notes on the owner page):

  1. `<html lang>` is a **well-formed** tag (RFC 5646 section 2.1: ASCII letters and digits in
     subtags of 1 to 8, joined by single `-`, in the order language, script, region,
     variants, extensions, private use), with no spaces around it, no `_`, nothing empty.
  2. It is **valid** (section 2.2.9): every subtag is in the registry (`app/lang_subtags.py`,
     written by `tests/make_lang_subtags.py`), no variant or extension letter twice.
  3. It names a real language, the way a screen reader needs it: not `und`, `mul`, `mis` or
     `zxx`, not private use (`qaa`-`qtz`, `x-...`, private scripts and regions such as `ZZ`),
     no deprecated code (`iw` -> `he`), no old "grandfathered" whole tag (`i-klingon`), no
     extended-language form (`zh-yue` -> `yue`, the canonical form), no `-u-`/`-t-`
     extension (those set formatting preferences, not the language; Chromium's `Intl`
     also refuses many shapes RFC 5646 allows). A private-use ending (`en-x-twain`) is fine.
  4. `lang` on any other element follows the same rules, except `zxx` ("no language", for
     things like code) is allowed; `lang=""` fails (it means "language unknown").
  5. One `<html>` tag. `xml:lang` is only allowed next to a `lang` with the same value (HTML
     spec); and no `<meta http-equiv="content-language">` (HTML calls it non-conforming; it can disagree
     with `<html lang>`, and some tools read it).

Checked against the real things (`tests/lang_chromium.json`, rebuilt by
`tests/make_lang_chromium.py`): for every recorded tag, axe-core's `html-lang-valid` rule and
Chromium's `Intl.getCanonicalLocales`. No tag this module passes for `<html lang>` is refused
by either. Standard library only.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field

from app import lang_subtags as reg

ASCII_SPACE = " \t\n\f\r"
_ALNUM = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")
_ALPHA = frozenset("abcdefghijklmnopqrstuvwxyz")
_DIGIT = frozenset("0123456789")


def _is(s: str, chars: frozenset, lo: int, hi: int) -> bool:
    return lo <= len(s) <= hi and all(c in chars for c in s)


@dataclass
class Tag:
    """A well-formed tag, split into its parts (all lowercase)."""
    text: str
    language: str = ""
    extlangs: list[str] = field(default_factory=list)
    script: str = ""
    region: str = ""
    variants: list[str] = field(default_factory=list)
    extensions: list[tuple[str, list[str]]] = field(default_factory=list)
    private: list[str] = field(default_factory=list)
    grandfathered: bool = False


def parse(text: str) -> Tag | str:
    """RFC 5646 well-formedness. Returns the parts, or a plain-language reason it isn't one."""
    if text == "":
        return "is empty"
    if not text.isascii():
        return "has characters that aren't plain ASCII letters, digits or '-'"
    if text.strip(ASCII_SPACE) != text:
        return "has spaces around it"
    if "_" in text:
        return f"uses '_'; language tags use '-' (write {text.replace('_', '-')!r})"
    low = text.lower()
    if low in reg.GRANDFATHERED:
        return Tag(text, language=low, grandfathered=True)
    subs = low.split("-")
    for s in subs:
        if s == "":
            return "has an empty part (a '-' at the start or end, or two in a row)"
        if not _is(s, _ALNUM, 1, 8):
            if len(s) > 8:
                return f"has a part longer than 8 characters ({s!r})"
            return f"has a character that isn't a letter, digit or '-' (in {s!r})"
    tag, i, n = Tag(text), 0, len(subs)
    if subs[0] == "x":
        if n == 1:
            return "is 'x' with nothing after it"
        tag.private = subs[1:]
        return tag
    first = subs[0]
    if not _is(first, _ALPHA, 2, 8):
        return f"doesn't start with a language code ({first!r} isn't 2 to 8 letters)"
    tag.language, i = first, 1
    if len(first) <= 3:
        while i < n and len(tag.extlangs) < 3 and _is(subs[i], _ALPHA, 3, 3):
            tag.extlangs.append(subs[i])
            i += 1
    if i < n and _is(subs[i], _ALPHA, 4, 4):
        tag.script, i = subs[i], i + 1
    if i < n and (_is(subs[i], _ALPHA, 2, 2) or _is(subs[i], _DIGIT, 3, 3)):
        tag.region, i = subs[i], i + 1
    while i < n and (_is(subs[i], _ALNUM, 5, 8)
                     or (len(subs[i]) == 4 and subs[i][0] in _DIGIT)):
        tag.variants.append(subs[i])
        i += 1
    while i < n and len(subs[i]) == 1 and subs[i] != "x":
        single, i = subs[i], i + 1
        parts = []
        while i < n and _is(subs[i], _ALNUM, 2, 8):
            parts.append(subs[i])
            i += 1
        if not parts:
            return f"has the extension letter {single!r} with nothing after it"
        tag.extensions.append((single, parts))
    if i < n and subs[i] == "x":
        if i + 1 == n:
            return "ends with '-x' and nothing after it"
        tag.private, i = subs[i + 1:], n
    if i < n:
        return f"has {subs[i]!r} where it can't go (order: language-Script-REGION-variant)"
    return tag


def _was(code: str, table: dict[str, str]) -> str:
    pref = table.get(code, "-")
    return f" (use {pref!r})" if pref != "-" else ""


def problems(text: str | None, *, page: bool = True) -> list[str]:
    """What's wrong with this `lang` value. `page` is `<html lang>`; otherwise another element."""
    if text is None:
        return ["is missing"]
    if text == "":
        return ["is empty" if page else "is empty, which means \"language unknown\""]
    got = parse(text)
    if isinstance(got, str):
        hint = reg.NAMES.get("".join(c for c in text.lower() if c.isascii() and c.isalpha()))
        return [got + (f" (did you mean {hint!r}?)" if hint and "'_'" not in got else "")]
    out: list[str] = []
    if got.grandfathered:
        return [f"is an old whole-tag code kept only for compatibility{_was(got.language, reg.GRANDFATHERED)}"]
    if not got.language:
        return ["is private use only ('x-...'), which no screen reader knows"]
    lang = got.language
    if lang not in reg.LANGUAGES:
        hint = reg.NAMES.get(lang)
        out.append(f"{lang!r} isn't a registered language code"
                   + (f" (did you mean {hint!r}?)" if hint else ""))
    elif lang in reg.PRIVATE_LANGUAGES:
        out.append(f"{lang!r} is a private-use code, which no screen reader knows")
    elif lang in reg.SPECIAL_LANGUAGES and not (lang == "zxx" and not page):
        out.append(f"{lang!r} doesn't name a language (und, mul, mis, zxx are special codes)")
    elif lang in reg.DEPRECATED_LANGUAGES:
        out.append(f"{lang!r} is a deprecated code{_was(lang, reg.DEPRECATED_LANGUAGES)}")
    for e in got.extlangs:
        if reg.EXTLANGS.get(e) != lang:
            out.append(f"{e!r} isn't a registered extended language of {lang!r}")
        else:
            out.append(f"'{lang}-{e}' is the long form; write {e!r}")
    if len(got.extlangs) > 1:
        out.append("has more than one extended-language part")
    if got.script:
        s = got.script
        if s not in reg.SCRIPTS:
            out.append(f"{s.title()!r} isn't a registered script code")
        elif s in reg.PRIVATE_SCRIPTS:
            out.append(f"{s.title()!r} is a private-use script code")
        elif s in reg.DEPRECATED_SCRIPTS:
            out.append(f"{s.title()!r} is a deprecated script code{_was(s, reg.DEPRECATED_SCRIPTS)}")
    if got.region:
        r = got.region
        if r not in reg.REGIONS:
            hint = " (the United Kingdom is 'GB')" if r == "uk" else ""
            out.append(f"{r.upper()!r} isn't a registered region code{hint}")
        elif r in reg.PRIVATE_REGIONS:
            out.append(f"{r.upper()!r} is a private-use region code")
        elif r in reg.DEPRECATED_REGIONS:
            pref = reg.DEPRECATED_REGIONS[r]
            out.append(f"{r.upper()!r} is a deprecated region code"
                       + (f" (use {pref.upper()!r})" if pref != "-" else ""))
    seen: set[str] = set()
    for v in got.variants:
        if v in seen:
            out.append(f"has the variant {v!r} twice")
        seen.add(v)
        if v not in reg.VARIANTS:
            out.append(f"{v!r} isn't a registered variant")
        elif v in reg.DEPRECATED_VARIANTS:
            out.append(f"{v!r} is a deprecated variant{_was(v, reg.DEPRECATED_VARIANTS)}")
    letters = [s for s, _ in got.extensions]
    if len(set(letters)) != len(letters):
        out.append("has the same extension letter twice")
    if letters:
        out.append(f"has a '-{letters[0]}-' extension; those set formatting preferences, "
                   "not the language, so leave them out")
    return out


def check_page(elements: list[tuple[str, dict[str, str | None]]]) -> list[str]:
    """`lang-v1` for one page. `elements` is every element in order: (tag name, attributes)."""
    out: list[str] = []
    root = next((a for t, a in elements if t == "html"), None)
    if root is None or root.get("lang") is None:
        out.append("<html> has no lang, so screen readers guess the language")
    elif root.get("lang") == "":
        out.append("<html lang=\"\"> is empty, so screen readers guess the language")
    roots = sum(1 for t, _ in elements if t == "html")
    if roots > 1:
        out.append(f"has {roots} <html> tags; browsers keep the first one's lang and only add "
                   "what it lacks from the others, so write one")
    for name, attrs in elements:
        is_root = name == "html" and attrs is root
        lang, xml = attrs.get("lang"), attrs.get("xml:lang")
        if lang is not None and not (is_root and lang == ""):
            for p in problems(lang, page=is_root):
                out.append(f"<{name} lang={lang!r}> {p}")
        if xml is not None and (lang is None or xml.lower() != lang.lower()):
            out.append(f"<{name} xml:lang={xml!r}> needs a lang with the same value next to it "
                       f"(lang is {lang!r}); in HTML only lang counts")
        if name == "meta" and (attrs.get("http-equiv") or "").strip(ASCII_SPACE).lower() \
                == "content-language":
            out.append("<meta http-equiv=\"content-language\"> isn't allowed in HTML and can "
                       "disagree with <html lang>; remove it")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.lang_tag",
                                 description="Say what's wrong with each language tag, as "
                                 "<html lang> (exit 1 if any is bad). Put -- before a tag that "
                                 "starts with '-'.")
    ap.add_argument("tags", nargs="+", metavar="TAG")
    args = ap.parse_args(argv)
    bad = 0
    for a in args.tags:
        ps = problems(a)
        bad += bool(ps)
        print(f"{a!r}: " + ("ok" if not ps else "; ".join(ps)))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
