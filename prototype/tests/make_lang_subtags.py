"""Write `app/lang_subtags.py`: the IANA language subtag registry, cut down to what `lang-v1` reads.

    npm install language-subtag-registry      # once, anywhere (a JSON copy of the IANA file)
    python tests/make_lang_subtags.py path/to/node_modules/language-subtag-registry

Not a test (pytest skips this file). The registry is the list BCP 47 (RFC 5646) uses to say
which language, script, region and variant codes exist; IANA publishes it as a text file and
the `language-subtag-registry` npm package carries the same records as JSON, with the
registry's own `File-Date`. The written module has no imports, so the site checks still need
nothing installed. Run it again when the registry changes; `tests/test_lang_tag.py` checks the
module against itself (sizes, private-use ranges, a few known codes).
"""
from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "app" / "lang_subtags.py"


def _expand(code: str) -> list[str]:
    """`qaa..qtz` -> every code in the range (the registry writes private-use blocks this way)."""
    if ".." not in code:
        return [code]
    lo, hi = code.split("..")
    out, cur = [], list(lo)
    while True:
        out.append("".join(cur))
        if "".join(cur) == hi:
            return out
        i = len(cur) - 1
        while True:
            if cur[i].lower() != "z":
                cur[i] = chr(ord(cur[i]) + 1)
                break
            cur[i] = "a" if cur[i].islower() else "A"
            i -= 1


def _words(name: str, codes) -> str:
    body = " ".join(sorted(codes))
    lines = textwrap.wrap(body, 88, break_on_hyphens=False)
    return f"{name} = frozenset(\"\"\"\n" + "\n".join(lines) + "\n\"\"\".split())\n"


def _pairs(name: str, mapping: dict[str, str]) -> str:
    body = " ".join(f"{k}={v}" for k, v in sorted(mapping.items()))
    lines = textwrap.wrap(body, 88, break_on_hyphens=False)
    return (f"{name} = dict(p.split(\"=\", 1) for p in \"\"\"\n" + "\n".join(lines)
            + "\n\"\"\".split())\n")


def build(pkg: Path) -> str:
    data = pkg / "data" / "json"
    records = json.loads((data / "registry.json").read_text("utf-8"))
    file_date = json.loads((data / "meta.json").read_text("utf-8"))["File-Date"]
    version = json.loads((pkg / "package.json").read_text("utf-8"))["version"]
    kinds: dict[str, set[str]] = {k: set() for k in ("language", "script", "region", "variant")}
    private: dict[str, set[str]] = {k: set() for k in kinds}
    deprecated: dict[str, dict[str, str]] = {k: {} for k in kinds}
    special, extlang, grandfathered, names = set(), {}, {}, {}
    for r in records:
        t = r["Type"]
        if t in ("grandfathered", "redundant"):
            if t == "grandfathered":
                grandfathered[r["Tag"].lower()] = (r.get("Preferred-Value") or "-").lower()
            continue
        sub = r["Subtag"].lower()
        if t == "extlang":
            extlang[sub] = r["Prefix"][0].lower()
            continue
        codes = [c.lower() for c in _expand(r["Subtag"])]
        kinds[t].update(codes)
        if r.get("Scope") == "private-use" or r.get("Description") == ["Private use"]:
            private[t].update(codes)
        if r.get("Scope") == "special":
            special.add(sub)
        if "Deprecated" in r:
            deprecated[t][sub] = (r.get("Preferred-Value") or "-").lower()
        if t == "language" and len(sub) == 2 and "Deprecated" not in r:
            for d in r["Description"]:
                key = "".join(c for c in d.lower() if c.isascii() and c.isalpha())
                if key and key not in names:
                    names[key] = sub
    parts = [
        '"""The IANA language subtag registry, cut down for `lang-v1` (generated: do not edit).\n\n'
        f"Written by `tests/make_lang_subtags.py` from the registry dated {file_date}\n"
        f"(npm `language-subtag-registry` {version}). Codes are lowercase. A deprecated code maps\n"
        "to the registry's Preferred-Value, or `-` when it names none. NAMES maps a two-letter\n"
        "language's English name (letters only, lowercase) to its code, for hints.\n"
        '"""\n',
        f'FILE_DATE = "{file_date}"\n',
        f'SOURCE = "npm language-subtag-registry {version}"\n',
        _words("LANGUAGES", kinds["language"]),
        _words("PRIVATE_LANGUAGES", private["language"]),
        _words("SPECIAL_LANGUAGES", special),
        _pairs("DEPRECATED_LANGUAGES", deprecated["language"]),
        _pairs("EXTLANGS", extlang),
        _words("SCRIPTS", kinds["script"]),
        _words("PRIVATE_SCRIPTS", private["script"]),
        _pairs("DEPRECATED_SCRIPTS", deprecated["script"]) if deprecated["script"]
        else "DEPRECATED_SCRIPTS: dict[str, str] = {}\n",
        _words("REGIONS", kinds["region"]),
        _words("PRIVATE_REGIONS", private["region"]),
        _pairs("DEPRECATED_REGIONS", deprecated["region"]),
        _words("VARIANTS", kinds["variant"]),
        _pairs("DEPRECATED_VARIANTS", deprecated["variant"]),
        _pairs("GRANDFATHERED", grandfathered),
        _pairs("NAMES", names),
    ]
    return "\n".join(parts)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__.strip().splitlines()[3], file=sys.stderr)
        return 2
    OUT.write_text(build(Path(argv[0])), "utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
