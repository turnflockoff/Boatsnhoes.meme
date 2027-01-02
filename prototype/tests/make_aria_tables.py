"""Write `app/aria_tables.py`: the WAI-ARIA tables `aria-v1` and `aria-v2` read, from axe-core.

    npm install axe-core@4.14.1                 # once, anywhere
    python tests/make_aria_tables.py path/to/node_modules/axe-core

Not a test (pytest skips this file). axe-core carries the ARIA 1.2 (plus DPUB-ARIA) tables it
checks pages against; `axe.utils.getStandards()` hands them out. This asks Node for them and
writes them as plain Python with no imports, so the site checks still need nothing installed.
Running it twice gives the same file byte for byte. Run it again when axe-core is updated;
`tests/test_aria_check.py` checks the module against itself and against recorded axe answers.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "app" / "aria_tables.py"

DUMP = r"""
const axe = require(process.argv[1]);
const s = axe.utils.getStandards();
const attrs = {};
for (const [k, v] of Object.entries(s.ariaAttrs)) {
  attrs[k] = {type: v.type, values: v.values || null, allowEmpty: !!v.allowEmpty,
              global: !!v.global, deprecated: !!v.deprecated,
              minValue: v.minValue === undefined ? null : v.minValue};
}
const roles = {};
for (const [k, v] of Object.entries(s.ariaRoles)) {
  roles[k] = {type: v.type, required: v.requiredAttrs || [], allowed: v.allowedAttrs || [],
              prohibited: v.prohibitedAttrs || [], deprecated: !!v.deprecated,
              context: v.requiredContext || null, owned: v.requiredOwned || null};
}
const naming = [];
const implicit = {};
for (const [k, v] of Object.entries(s.htmlElms)) {
  if (v.namingProhibited) naming.push(k);
  if (v.implicitAttrs) implicit[k] = Object.keys(v.implicitAttrs).sort();
  for (const [vn, x] of Object.entries(v.variant || {})) {
    if (!x.implicitAttrs) continue;
    const t = x.matches && x.matches.properties && x.matches.properties.type;
    implicit[t ? k + ":" + t : k] = Object.keys(x.implicitAttrs).sort();
  }
}
console.log(JSON.stringify({version: axe.version, attrs, roles, naming: naming.sort(),
                            elements: Object.keys(s.htmlElms).sort(), implicit}));
"""


def _words(items, indent: str = "") -> str:
    out, line = [], indent
    for w in items:
        if len(line) + len(w) + 1 > 95:
            out.append(line.rstrip())
            line = indent
        line += w + " "
    out.append(line.rstrip())
    return "\n".join(out)


def build(axe_dir: Path) -> str:
    raw = subprocess.run(["node", "-e", DUMP, str(axe_dir.resolve())], check=True,
                         capture_output=True, text=True).stdout
    d = json.loads(raw)
    lines = [
        '"""WAI-ARIA roles and attributes, as axe-core reads them, for `aria-v1`/`-v2` (generated: do not edit).',
        "",
        f"Written by `tests/make_aria_tables.py` from axe-core {d['version']}'s `getStandards()`.",
        "ATTRS: name -> (type, allowed values or None, empty allowed, global, deprecated, minimum",
        "or None). ROLES: name -> (kind, required, allowed, prohibited, deprecated); kind",
        '"abstract" roles are for the spec only. NAMING_PROHIBITED: HTML elements that may not be',
        "named with aria-label/aria-labelledby when they have no role. IMPLICIT_ATTRS: elements",
        'whose HTML already supplies an ARIA state (an `<h2>` has its level). REQUIRED_CONTEXT',
        "(`aria-v2`): role -> the roles one of which must contain it (a `tab` sits in a `tablist`).",
        "REQUIRED_OWNED (`aria-v2`): role -> the roles at least one of which it must contain.",
        '"""',
        "",
        f'AXE_VERSION = "{d["version"]}"',
        "",
        "ATTRS = {",
    ]
    for k in sorted(d["attrs"]):
        a = d["attrs"][k]
        vals = None if a["values"] is None else tuple(a["values"])
        lines.append(f"    {k!r}: ({a['type']!r}, {vals!r}, {a['allowEmpty']!r}, {a['global']!r}, "
                     f"{a['deprecated']!r}, {a['minValue']!r}),")
    lines += ["}", "", "ROLES = {"]
    for k in sorted(d["roles"]):
        r = d["roles"][k]
        lines.append(f"    {k!r}: ({r['type']!r}, {tuple(r['required'])!r}, {tuple(r['allowed'])!r}, "
                     f"{tuple(r['prohibited'])!r}, {r['deprecated']!r}),")
    lines += ["}", "", 'NAMING_PROHIBITED = frozenset("""', _words(d["naming"]), '""".split())', "",
              'HTML_ELEMENTS = frozenset("""', _words(d["elements"]), '""".split())', "",
              "IMPLICIT_ATTRS = {"]
    for k in sorted(d["implicit"]):
        lines.append(f"    {k!r}: {tuple(d['implicit'][k])!r},")
    lines += ["}", ""]
    for name, key in (("REQUIRED_CONTEXT", "context"), ("REQUIRED_OWNED", "owned")):
        lines.append(f"{name} = {{")
        for k in sorted(d["roles"]):
            v = d["roles"][k][key]
            if v is not None:
                lines.append(f"    {k!r}: {tuple(v)!r},")
        lines += ["}", ""]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    OUT.write_text(build(Path(argv[0])), encoding="utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
