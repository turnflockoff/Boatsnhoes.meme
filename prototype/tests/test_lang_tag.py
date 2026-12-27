"""Tests for `lang-v1`: every `lang` on the site read as a BCP 47 language tag (RFC 5646), and
`a11y_check` failing a page whose language a screen reader can't use (WCAG 3.1.1 and 3.1.2)."""
from __future__ import annotations

import json
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import a11y_check as ac, lang_subtags as reg, lang_tag as lt

REPO = Path(__file__).resolve().parents[2]
PROTO = REPO / "prototype"
RECORDED = json.loads(Path(__file__).with_name("lang_chromium.json").read_text("utf-8"))


def _copy_site(tmp_path: Path) -> Path:
    root = tmp_path / "copy"
    shutil.copytree(REPO, root, ignore=shutil.ignore_patterns(".git", "prototype", "node_modules"))
    return root


def _lang_checks(root: Path, page: str = "mine.html", status: str = "fail") -> list[str]:
    result = ac.check_site(root)
    return [c["detail"] for c in result["checks"]
            if c["status"] == status and c["name"] == "lang" and c["detail"].startswith(page + ":")]


def _page(body: str = "", html: str = '<html lang="en">', head: str = "") -> list:
    doc = ac.parse_html(f"<!DOCTYPE html>{html}<head><meta charset=\"utf-8\">{head}"
                        f"<title>t</title></head><body>{body}</body></html>")
    nodes = list(doc.root.walk())[1:]
    return [(n.tag, {k: ("" if v is None else v) for k, v in n.attrs.items()}) for n in nodes]


# ------------------------------------------------------------------ the real site

def test_real_site_languages_pass():
    result = ac.check_site(REPO)
    assert not [c for c in result["checks"] if c["name"] == "lang"]
    assert result["ok"]


def test_every_real_page_says_english_and_nothing_else():
    pages = list(REPO.glob("*.html")) + [REPO / "reports" / "index.html"]
    assert len(pages) >= 12
    for p in pages:
        doc = ac.parse_html(p.read_text("utf-8"))
        nodes = list(doc.root.walk())[1:]
        html = [n for n in nodes if n.tag == "html"]
        assert len(html) == 1 and html[0].get("lang") == "en", p.name
        assert lt.check_page([(n.tag, dict(n.attrs)) for n in nodes]) == [], p.name


# ------------------------------------------------------------------ the 13 breaks found on 0.5.294

BREAKS = {
    "english": ('<html lang="en">', '<html lang="english">', "did you mean 'en'"),
    "underscore": ('<html lang="en">', '<html lang="en_US">', "write 'en-US'"),
    "trailing dash": ('<html lang="en">', '<html lang="en-">', "empty part"),
    "space": ('<html lang="en">', '<html lang=" en">', "spaces around it"),
    "und": ('<html lang="en">', '<html lang="und">', "doesn't name a language"),
    "private only": ('<html lang="en">', '<html lang="x-pirate">', "private use only"),
    "zz": ('<html lang="en">', '<html lang="zz">', "isn't a registered language code"),
    "en-UK": ('<html lang="en">', '<html lang="en-UK">', "the United Kingdom is 'GB'"),
    "iw": ('<html lang="en">', '<html lang="iw">', "deprecated code (use 'he')"),
    "xml:lang": ('<html lang="en">', '<html lang="en" xml:lang="fr">', "same value"),
    "empty part lang": ('<main', '<p lang="">hi</p><main', "language unknown"),
    "espanol": ('<main', '<span lang="espanol">hola</span><main', "'espanol' isn't a registered"),
    "content-language": ('<meta charset="utf-8">',
                         '<meta charset="utf-8"><meta http-equiv="content-language" content="fr">',
                         "content-language"),
}


def test_copy_of_site_passes_before_any_break(tmp_path):
    root = _copy_site(tmp_path)
    assert _lang_checks(root) == [] and ac.check_site(root)["ok"]


@pytest.mark.parametrize("name", sorted(BREAKS))
def test_each_break_fails_for_its_own_reason(tmp_path, name):
    old, new, why = BREAKS[name]
    root = _copy_site(tmp_path)
    p = root / "mine.html"
    text = p.read_text("utf-8")
    assert old in text
    p.write_text(text.replace(old, new, 1), "utf-8")
    found = _lang_checks(root)
    assert found, name
    assert any(why in f for f in found), (name, found)
    assert not ac.check_site(root)["ok"]


def test_break_on_the_owner_page_is_a_note_not_a_failure(tmp_path):
    root = _copy_site(tmp_path)
    p = root / "index.html"
    p.write_text(p.read_text("utf-8").replace('<html lang="en">', '<html lang="en_US">', 1), "utf-8")
    assert _lang_checks(root, "index.html") == []
    notes = _lang_checks(root, "index.html", status="note")
    assert notes and all("owner-approved" in n for n in notes)


def test_breaks_also_fail_the_command(tmp_path):
    root = _copy_site(tmp_path)
    p = root / "mine.html"
    p.write_text(p.read_text("utf-8").replace('<html lang="en">', '<html lang="iw">', 1), "utf-8")
    r = subprocess.run([sys.executable, "-m", "app.a11y_check", "--root", str(root)], cwd=PROTO,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 1
    assert "deprecated code (use 'he')" in r.stdout


# ------------------------------------------------------------------ axe-core and Chromium's answers

ROWS = RECORDED["rows"]


def test_recording_is_big_and_says_what_made_it():
    assert len(ROWS) >= 2000
    assert RECORDED["chromium"].startswith("159.") and RECORDED["axe_core"] == "4.14.1"
    assert RECORDED["registry"] == reg.FILE_DATE


def test_recorded_cases_are_the_cases_written():
    sys.path.insert(0, str(Path(__file__).parent))
    try:
        import make_lang_chromium as mk
    finally:
        sys.path.pop(0)
    assert [r[0] for r in ROWS] == mk.CASES


def test_nothing_we_pass_for_the_page_is_refused_by_axe_or_chromium():
    passed = [r for r in ROWS if not lt.problems(r[0])]
    assert len(passed) >= 500
    assert [r for r in passed if not r[1]] == []        # axe html-lang-valid
    assert [r for r in passed if r[3] is None] == []    # Intl.getCanonicalLocales threw


def test_nothing_we_pass_for_a_part_is_refused_by_axe_or_chromium():
    passed = [r for r in ROWS if not lt.problems(r[0], page=False)]
    assert [r for r in passed if not r[2]] == []        # axe valid-lang
    assert [r for r in passed if r[3] is None] == []


def test_everything_axe_refuses_we_refuse_too():
    refused = [r[0] for r in ROWS if not r[1]]
    assert len(refused) >= 300
    assert [t for t in refused if not lt.problems(t)] == []


def test_we_refuse_what_axe_lets_through():
    # axe reads only the first part of the tag; these are all broken in their own way
    for tag in ["en-", " en", "en--US", "und", "en-UK", "iw", "zh-yue", "en-u-ca-gregory",
                "de-1996-1996", "en-ZZ", "qaa"]:
        row = next(r for r in ROWS if r[0] == tag)
        assert row[1] and lt.problems(tag), tag


CLDR_ALIASES = {"bh": "bho", "dhd": "mwr", "lbk": "bnc", "pbu": "ps", "quz": "qu", "sh": "sr",
                "src": "sc", "swc": "sw", "tw": "ak"}


def test_chromium_reads_what_we_pass_as_the_same_language():
    """Intl may reorder variants or fix letter case, and maps a few codes the registry still
    lists (CLDR aliases like 'sh' -> 'sr-Latn', 'tw' -> 'ak'); only those, and never 'en'."""
    for r in ROWS:
        if lt.problems(r[0]):
            continue
        ours, chrome = r[0].lower().split("-")[0], r[3].lower().split("-")[0]
        if ours != chrome:
            assert ours in CLDR_ALIASES and CLDR_ALIASES[ours] == chrome, r


# ------------------------------------------------------------------ RFC 5646 examples

RFC_VALID = ["de", "fr", "ja", "zh-Hant", "zh-Hans", "sr-Cyrl", "sr-Latn", "cmn-Hans-CN",
             "yue-HK", "zh-Hans-CN", "sr-Latn-RS", "sl-rozaj", "sl-rozaj-biske", "sl-nedis",
             "de-CH-1901", "sl-IT-nedis", "hy-Latn-IT-arevela", "de-DE", "en-US", "es-419",
             "de-CH-x-phonebk", "az-Arab-x-AZE-derbend"]


@pytest.mark.parametrize("tag", RFC_VALID)
def test_rfc_examples_are_well_formed(tag):
    assert isinstance(lt.parse(tag), lt.Tag)


@pytest.mark.parametrize("tag", RFC_VALID[:-8] + ["de-DE", "en-US", "es-419", "de-CH-x-phonebk"])
def test_rfc_examples_pass(tag):
    assert lt.problems(tag) == []


@pytest.mark.parametrize("tag,why", [
    ("de-419-DE", "where it can't go"),
    ("a-DE", "isn't 2 to 8 letters"),
    ("ar-a-aaa-b-bbb-a-ccc", "same extension letter twice"),
    ("x-whatever", "private use only"),
    ("qaa-Qaaa-QM-x-southern", "private-use code"),
    ("de-Qaaa", "private-use script"),
    ("sr-Latn-QM", "private-use region"),
    ("en-US-u-islamcal", "'-u-' extension"),
    ("zh-CN-a-myext-x-private", "'-a-' extension"),
    ("zh-cmn-Hans-CN", "long form; write 'cmn'"),
    ("zh-yue-HK", "long form; write 'yue'"),
    ("i-enochian", "old whole-tag code"),
    ("hy-Latn-IT-arevela", "deprecated variant"),
])
def test_rfc_examples_we_refuse(tag, why):
    got = lt.problems(tag)
    assert got and any(why in g for g in got), got


def test_parts_are_split_right():
    t = lt.parse("zh-Hant-TW-1996-u-ca-x-a-b")
    assert (t.language, t.script, t.region, t.variants, t.extensions, t.private) == \
        ("zh", "hant", "tw", ["1996"], [("u", ["ca"])], ["a", "b"])
    t = lt.parse("sgn-BE-FR")
    assert t.grandfathered
    t = lt.parse("zh-cmn-yue-wuu")
    assert t.extlangs == ["cmn", "yue", "wuu"]
    assert isinstance(lt.parse("zh-cmn-yue-wuu-gan"), str)      # a 4th 3-letter part fits nowhere
    assert lt.parse("en-1abc").variants == ["1abc"]            # digit + 3 is a variant
    assert isinstance(lt.parse("en-abcd-efgh"), str)           # one script only
    assert lt.parse("en-Latn").script == "latn" and lt.parse("en-001").region == "001"


@pytest.mark.parametrize("tag,why", [
    ("", "is empty"), ("-", "empty part"), ("en--US", "empty part"), ("en-US-", "empty part"),
    ("en\u2010US", "plain ASCII"), ("e\u0301n", "plain ASCII"), ("en-k\u212a", "plain ASCII"),
    ("\ten", "spaces around"), ("en\n", "spaces around"), ("en.US", "isn't a letter, digit"),
    ("en-abcdefghi", "longer than 8"), ("x", "nothing after it"), ("en-x", "'-x' and nothing"),
    ("en-u", "'u' with nothing"), ("en-u-a", "'u' with nothing"), ("1en", "isn't 2 to 8 letters"),
])
def test_not_well_formed_says_why(tag, why):
    got = lt.parse(tag)
    assert isinstance(got, str) and why in got, got


@pytest.mark.parametrize("tag,why", [
    ("English", "did you mean 'en'"), ("french", "did you mean 'fr'"),
    ("en-Abcd", "'Abcd' isn't a registered script"), ("en-OO", "'OO' isn't a registered region"),
    ("en-999", "'999' isn't"), ("en-AA", "private-use region"), ("en-XZ", "private-use region"),
    ("en-BU", "use 'MM'"), ("en-CS", "deprecated region code"), ("en-abcde", "registered variant"),
    ("ja-Latn-hepburn-heploc", "use 'alalc97'"), ("en-aao", "extended language of 'en'"),
    ("i-klingon", "use 'tlh'"), ("i-default", "old whole-tag"), ("mo", "use 'ro'"),
    ("mul", "special codes"), ("mis", "special codes"), ("zxx", "special codes"),
    ("qtz", "private-use code"), ("en-t-ja", "'-t-' extension"),
])
def test_valid_language_problems_say_why(tag, why):
    got = lt.problems(tag)
    assert got and any(why in g for g in got), got


@pytest.mark.parametrize("tag", ["en", "EN", "eN-gB", "en-x-twain", "sr-Latn-RS", "de-CH-1901",
                                 "en-Latn-US-fonipa-x-a", "es-419", "yue", "tlh", "zh-Hant-TW",
                                 "ca-valencia", "he", "fil", "ast"])
def test_good_tags_pass(tag):
    assert lt.problems(tag) == []


def test_zxx_only_on_a_part_of_the_page():
    assert lt.problems("zxx", page=False) == []
    assert lt.problems("zxx")
    assert lt.problems("und", page=False)


# ------------------------------------------------------------------ the page rules

def test_page_rules_pass_a_plain_page():
    assert lt.check_page(_page("<p>hi</p>")) == []


@pytest.mark.parametrize("html,why", [
    ("<html>", "no lang"), ('<html lang="">', "is empty"), ("<html lang>", "is empty"),
    ('<html lang="en_GB">', "write 'en-GB'"), ('<html xml:lang="en">', "no lang"),
])
def test_page_language_problems(html, why):
    got = lt.check_page(_page(html=html))
    assert got and any(why in g for g in got), got


def test_a_second_html_tag_fails_and_the_first_is_the_page_language():
    doc = ac.parse_html('<!DOCTYPE html><html lang="en"><head><title>t</title></head>'
                        '<body><html lang="zxx"><p>x</p></body></html>')
    tags = [(n.tag, dict(n.attrs)) for n in list(doc.root.walk())[1:]]
    got = lt.check_page(tags)
    assert any("2 <html> tags" in g for g in got)
    assert not any("special codes" in g for g in got), got     # zxx read as a part, not the page
    assert lt.check_page([("html", {}), ("html", {"lang": "en"})])[0].startswith("<html> has no lang")


def test_extended_language_only_after_a_short_language_code():
    assert isinstance(lt.parse("abcde-yue"), str)
    assert lt.parse("zh-yue").extlangs == ["yue"]


def test_no_html_element_at_all():
    assert any("no lang" in p for p in lt.check_page([("p", {})]))


@pytest.mark.parametrize("body,why", [
    ("<p lang>x</p>", "language unknown"), ('<p lang="">x</p>', "language unknown"),
    ('<code lang="und">x</code>', "special codes"), ('<span lang="fr_FR">x</span>', "'fr-FR'"),
    ('<svg lang="englsh"></svg>', "isn't a registered"),
    ('<p xml:lang="fr">x</p>', "needs a lang"), ('<p lang="fr" xml:lang="de">x</p>', "same value"),
])
def test_part_language_problems(body, why):
    got = lt.check_page(_page(body))
    assert got and any(why in g for g in got), got


@pytest.mark.parametrize("body", ['<pre lang="zxx">--&gt;</pre>', '<p lang="fr">oui</p>',
                                  '<p lang="FR" xml:lang="fr">oui</p>', '<q lang="es-419">si</q>'])
def test_good_part_languages_pass(body):
    assert lt.check_page(_page(body)) == []


@pytest.mark.parametrize("head", ['<meta http-equiv="content-language" content="en">',
                                  '<meta http-equiv=" Content-Language " content="en">'])
def test_content_language_meta_fails(head):
    assert any("content-language" in p for p in lt.check_page(_page(head=head)))


def test_xml_lang_matching_on_the_page_root_passes():
    assert lt.check_page(_page(html='<html lang="en" xml:lang="EN">')) == []


def test_each_problem_names_the_tag_and_value():
    got = lt.check_page(_page('<b lang="iw">x</b>'))
    assert got == ["<b lang='iw'> 'iw' is a deprecated code (use 'he')"]


# ------------------------------------------------------------------ the registry module

def test_registry_module_is_the_registry():
    assert reg.FILE_DATE >= "2025-08-25" and reg.SOURCE.startswith("npm language-subtag-registry")
    assert len(reg.LANGUAGES) > 8000 and len(reg.REGIONS) > 300 and len(reg.SCRIPTS) > 200
    assert len(reg.PRIVATE_LANGUAGES) == 520            # qaa..qtz
    assert {"qaa", "qtz", "qbz"} <= reg.PRIVATE_LANGUAGES <= reg.LANGUAGES
    assert len(reg.PRIVATE_SCRIPTS) == 50 and "qabx" in reg.PRIVATE_SCRIPTS   # Qaaa..Qabx
    assert {"aa", "zz", "qm", "qz", "xa", "xz"} <= reg.PRIVATE_REGIONS
    assert reg.SPECIAL_LANGUAGES == {"und", "mul", "mis", "zxx"}
    assert {"en", "he", "fil", "yue", "tlh"} <= reg.LANGUAGES and "english" not in reg.LANGUAGES
    assert {"us", "gb", "419", "001"} <= reg.REGIONS and "uk" not in reg.REGIONS
    assert reg.DEPRECATED_LANGUAGES["iw"] == "he" and reg.DEPRECATED_REGIONS["bu"] == "mm"
    assert reg.EXTLANGS["yue"] == "zh" and reg.GRANDFATHERED["i-klingon"] == "tlh"
    assert reg.NAMES["english"] == "en" and reg.NAMES["hebrew"] == "he"
    for table in (reg.LANGUAGES, reg.SCRIPTS, reg.REGIONS, reg.VARIANTS):
        assert all(c == c.lower() and c.isascii() for c in table)


def test_registry_generator_expands_ranges():
    sys.path.insert(0, str(Path(__file__).parent))
    try:
        import make_lang_subtags as mk
    finally:
        sys.path.pop(0)
    assert mk._expand("qaa..qtz")[:3] == ["qaa", "qab", "qac"] and len(mk._expand("qaa..qtz")) == 520
    assert mk._expand("Qaaa..Qabx")[-1] == "Qabx" and len(mk._expand("Qaaa..Qabx")) == 50
    assert mk._expand("QM..QZ") == [f"Q{c}" for c in "MNOPQRSTUVWXYZ"]
    assert mk._expand("en") == ["en"]


def test_registry_module_lines_fit():
    src = (PROTO / "app" / "lang_subtags.py").read_text("utf-8")
    assert max(len(line) for line in src.splitlines()) <= 100
    assert "generated: do not edit" in src


# ------------------------------------------------------------------ robustness

def test_odd_strings_never_crash():
    r = random.Random(2950)
    alpha = "aeiouxzqEN-_ 019\t\u00e9\u212a\u2010\uff21"
    for _ in range(3000):
        s = "".join(r.choice(alpha) for _ in range(r.randint(0, 30)))
        lt.problems(s)
        lt.problems(s, page=False)
        lt.parse(s)


def test_huge_value_is_quick():
    for s in ["en-" + "abcde-" * 170000 + "x", "a" * 1_000_000, "-" * 1_000_000]:
        t = time.monotonic()
        lt.problems(s)
        assert time.monotonic() - t < 2


def test_command_exit_codes():
    ok = subprocess.run([sys.executable, "-m", "app.lang_tag", "en", "en-GB"], cwd=PROTO,
                        capture_output=True, text=True, timeout=60)
    assert ok.returncode == 0 and "'en': ok" in ok.stdout
    bad = subprocess.run([sys.executable, "-S", "-m", "app.lang_tag", "en", "english"], cwd=PROTO,
                         capture_output=True, text=True, timeout=60)
    assert bad.returncode == 1 and "did you mean 'en'" in bad.stdout
    none = subprocess.run([sys.executable, "-m", "app.lang_tag"], cwd=PROTO,
                          capture_output=True, text=True, timeout=60)
    assert none.returncode == 2
    helped = subprocess.run([sys.executable, "-S", "-m", "app.lang_tag", "--help"], cwd=PROTO,
                            capture_output=True, text=True, timeout=60)
    assert helped.returncode == 0 and "TAG" in helped.stdout
    dash = subprocess.run([sys.executable, "-m", "app.lang_tag", "--", "-en"], cwd=PROTO,
                          capture_output=True, text=True, timeout=60)
    assert dash.returncode == 1 and "empty part" in dash.stdout


def test_standard_library_only():
    for name, allowed in [("lang_tag.py", {"__future__", "argparse", "dataclasses", "app"}),
                          ("lang_subtags.py", set())]:
        src = (PROTO / "app" / name).read_text("utf-8")
        imports = {line.split()[1].split(".")[0] for line in src.splitlines()
                   if line.startswith(("import ", "from "))}
        assert imports <= allowed, name
    assert "from app import lang_subtags as reg" in (PROTO / "app" / "lang_tag.py").read_text("utf-8")
