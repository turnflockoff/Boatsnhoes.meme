"""`aria-v1`: every ARIA attribute and role on a page read against the WAI-ARIA 1.2 tables.

    python -m app.aria_check page.html [more.html ...]

A screen reader only obeys ARIA it recognises. `aria-labeledby` (one "l"), `role="buton"`,
`aria-expanded="yes"` or `aria-pressed` on a plain link look fine in the source, pass an HTML
validator, and are silently ignored, so the label, the role or the state never reaches the
person listening. This reads each one against the tables axe-core uses (`app.aria_tables`,
generated from axe-core 4.14.1 by `tests/make_aria_tables.py`):

  * every `aria-*` attribute is a real one (a near miss gets a hint) and not a deprecated one
    (`aria-grabbed`, `aria-dropeffect`);
  * its value fits its type: `true`/`false`, one of the listed words, a whole number at or
    above its minimum, a number, an id that exists on the page; written exactly, in lowercase
    and with no spaces around it (axe-core refuses `"true "`, and `aria-current="Page"`);
    an empty value only where ARIA allows one;
  * `role` holds exactly one role, which is real, not abstract (`widget`, `section`, ...) and
    not deprecated (`directory`, `doc-endnote`, ...);
  * a role's required states are there (`role="checkbox"` needs `aria-checked`, `heading`
    needs `aria-level` unless it's an `<h1>`-`<h6>`), with axe-core's three exceptions: a
    separator nobody can focus, a combobox marked closed, a slider with `aria-valuetext`;
  * a role's prohibited attributes aren't used (`role="presentation" aria-label`), and an
    element with no role that may not be named (`<div>`, `<span>`, `<p>`, a link with no
    `href`, an unknown tag) has no `aria-label`/`aria-labelledby`;
  * every attribute is one the element's role supports (its role, or the role its HTML gives
    it): `aria-pressed` belongs on a button, `aria-checked` on a checkbox, and an element with
    no role at all takes only the global ones.

Stricter than axe-core on purpose in four places (each one an attribute a screen reader would
ignore anyway): a value with a capital letter (`aria-hidden="True"`), an id list where only
some ids exist, a role followed by fallback roles, and `aria-label` on a `<div>` that also has
text (axe-core asks a person to look; this fails it). `tests/aria_axe.json` records axe-core's
own answers for thousands of snippets, and the tests prove nothing this passes is refused by
axe-core.

Standard library only. Exit 0 when nothing failed, 1 when something did, 2 on a usage error.
"""
from __future__ import annotations

import argparse
import difflib
import re
import sys
from pathlib import Path

from app import aria_tables as T

RULE = "aria-v1"
_WS = re.compile(r"[ \t\n\f\r]+")
_INT = re.compile(r"[-+]?[0-9]+\Z")
_DEC = re.compile(r"[-+]?([0-9]*)\.?([0-9]*)\Z")
_SPACE = " \t\n\f\r"
# idref attributes `a11y_check`'s reference check already follows (one finding is enough)
_REFS_ELSEWHERE = frozenset({"aria-controls", "aria-labelledby", "aria-describedby"})
_SECTIONING = frozenset({"article", "aside", "main", "nav", "section"})
_GLOBAL = frozenset(k for k, v in T.ATTRS.items() if v[3])


def _tokens(value: str | None) -> list[str]:
    return [t for t in _WS.split(value or "") if t]


def _attr(n, name: str) -> str | None:
    v = n.attrs.get(name, False)
    if v is False:
        return None
    return "" if v is None else v


def _has(n, name: str) -> bool:
    return name in n.attrs


def _ancestors(n):
    p = n.parent
    while p is not None:
        yield p
        p = p.parent


def _text(n) -> str:
    out = []
    for c in getattr(n, "children", []):
        out.append(c if isinstance(c, str) else _text(c))
    return "".join(out)


def _focusable(n) -> bool:
    ti = _attr(n, "tabindex")
    if ti is not None and re.fullmatch(r"\s*-?\d+\s*", ti):
        return True
    if n.tag in ("a", "area") and _has(n, "href"):
        return True
    if n.tag in ("button", "select", "textarea", "summary", "iframe"):
        return True
    if n.tag == "input" and (_attr(n, "type") or "").lower() != "hidden":
        return True
    return (_attr(n, "contenteditable") or "x").lower() in ("", "true", "plaintext-only")


def _named(n) -> bool:
    return bool((_attr(n, "aria-label") or "").strip() or (_attr(n, "aria-labelledby") or "").strip()
                or (_attr(n, "title") or "").strip())


def implicit_role(n, ids: dict | None = None) -> str | None:
    """The role an element's HTML gives it (a port of axe-core's `implicitHtmlRoles`, simplified
    where noted: `<aside>` is always complementary, a `<th>` always a column header)."""
    t = n.tag
    fixed = {"article": "article", "aside": "complementary", "body": "document", "button": "button",
             "datalist": "listbox", "dd": "definition", "dfn": "term", "details": "group",
             "dialog": "dialog", "dt": "term", "fieldset": "group", "figure": "figure",
             "hr": "separator", "li": "listitem", "main": "main", "math": "math", "menu": "list",
             "meter": "meter", "nav": "navigation", "ol": "list", "optgroup": "group",
             "option": "option", "output": "status", "progress": "progressbar", "search": "search",
             "summary": "button", "table": "table", "tbody": "rowgroup", "textarea": "textbox",
             "tfoot": "rowgroup", "thead": "rowgroup", "tr": "row", "ul": "list", "th": "columnheader"}
    if t in fixed:
        return fixed[t]
    if t in ("h1", "h2", "h3", "h4", "h5", "h6"):
        return "heading"
    if t in ("a", "area"):
        return "link" if _has(n, "href") else None
    if t in ("footer", "header"):
        if any(a.tag in _SECTIONING for a in _ancestors(n)):
            return None
        return "contentinfo" if t == "footer" else "banner"
    if t == "form":
        return "form" if _named(n) else None
    if t == "section":
        return "region" if _named(n) else None
    if t == "img":
        empty_alt = _has(n, "alt") and not _attr(n, "alt")
        global_aria = any(a in _GLOBAL for a in n.attrs)
        return "presentation" if empty_alt and not global_aria and not _focusable(n) else "img"
    if t == "select":
        size = (_attr(n, "size") or "").strip()
        return "listbox" if _has(n, "multiple") or (size.isdigit() and int(size) > 1) else "combobox"
    if t == "td":
        table = next((a for a in _ancestors(n) if a.tag == "table"), None)
        role = (_tokens(_attr(table, "role")) or [""])[0].lower() if table is not None else ""
        return "gridcell" if role in ("grid", "treegrid") else "cell"
    if t == "input":
        typ = (_attr(n, "type") or "").strip().lower()
        listed = False
        lid = _attr(n, "list")
        if lid and ids is not None and lid in ids and ids[lid].tag == "datalist":
            listed = True
        if typ == "checkbox":
            return "checkbox"
        if typ == "number":
            return "spinbutton"
        if typ == "radio":
            return "radio"
        if typ == "range":
            return "slider"
        if typ == "search":
            return "combobox" if listed else "searchbox"
        if typ in ("button", "image", "reset", "submit"):
            return "button"
        if typ in ("text", "tel", "url", "email", ""):
            return "combobox" if listed else "textbox"
        return "textbox"
    return None


def _implicit_attrs(n) -> tuple[str, ...]:
    if n.tag == "input":
        typ = (_attr(n, "type") or "").strip().lower()
        return T.IMPLICIT_ATTRS.get(f"input:{typ}", T.IMPLICIT_ATTRS.get("input", ()))
    return T.IMPLICIT_ATTRS.get(n.tag, ())


def _ident(n) -> str:
    i = _attr(n, "id")
    if i:
        return f" id={i!r}"
    c = " ".join(_tokens(_attr(n, "class")))
    return f" class={c!r}" if c else ""


def _a(tag: str) -> str:
    return f"an <{tag}>" if tag[:1] in "aeiou" else f"a <{tag}>"


def _near(name: str, choices) -> str:
    m = difflib.get_close_matches(name, sorted(choices), n=1, cutoff=0.75)
    return f" (did you mean '{m[0]}'?)" if m else ""


def check_value(name: str, value: str, ids: dict | None = None) -> str | None:
    """Why `value` isn't a value `name` takes, or None when it is."""
    typ, values, allow_empty, _g, _d, minimum = T.ATTRS[name]
    if allow_empty and value.strip(_SPACE) == "":
        return None
    if typ == "string":
        return None if value.strip(_SPACE) else "is empty, which ARIA doesn't allow here"
    if typ in ("idref", "idrefs"):
        refs = _tokens(value)
        if typ == "idref" and (len(refs) != 1 or value != value.strip(_SPACE)):
            return "must be exactly one id, with no spaces around it"
        if ids is not None:
            missing = [r for r in refs if r not in ids]
            if missing:
                return f"points at an id that doesn't exist ({missing[0]!r})"
        return None
    if value == "":
        return "is empty, which ARIA doesn't allow here"
    if value != value.strip(_SPACE):
        return "has spaces around it (write it with none; axe-core reads it as a different word)"
    if typ in ("boolean", "nmtoken"):
        allowed = ("true", "false") if typ == "boolean" else values
        if value.lower() not in allowed:
            return f"isn't one of: {', '.join(allowed)}"
        if value != value.lower():
            return f"write it in lowercase ({value.lower()!r})"
        return None
    if typ == "nmtokens":
        for tok in _tokens(value):
            if tok.lower() not in values:
                return f"{tok!r} isn't one of: {', '.join(values)}"
            if tok != tok.lower():
                return f"write it in lowercase ({tok.lower()!r})"
        return None
    if typ == "int":
        if not _INT.match(value):
            return "isn't a whole number"
        if minimum is not None and int(value) < minimum:
            return f"is below its minimum of {minimum}"
        return None
    if typ == "decimal":
        m = _DEC.match(value)
        if not (m and (m.group(1) or m.group(2))):
            return "isn't a number"
        return None
    return None  # pragma: no cover - every type in the table is handled above


def check_element(n, ids: dict | None = None) -> list[str]:
    """Everything wrong with one element's ARIA, as sentences for a person."""
    out: list[str] = []
    where = f"<{n.tag}{_ident(n)}>"
    aria = [a for a in n.attrs if a.startswith("aria-")]
    known = []
    for a in aria:
        if a not in T.ATTRS:
            out.append(f"{where}: '{a}' isn't an ARIA attribute{_near(a, T.ATTRS)}; screen readers ignore it")
            continue
        if T.ATTRS[a][4]:
            out.append(f"{where}: '{a}' is deprecated in ARIA 1.1 and screen readers no longer use it; drop it")
            continue
        known.append(a)
        if a in _REFS_ELSEWHERE:
            why = check_value(a, _attr(n, a) or "", None)
        else:
            why = check_value(a, _attr(n, a) or "", ids)
        if why:
            out.append(f"{where}: {a}={_attr(n, a)!r}: {why}")

    role = None
    explicit = False
    if _has(n, "role"):
        toks = _tokens(_attr(n, "role"))
        if not toks:
            out.append(f"{where}: role=\"\" names no role (drop the attribute)")
        elif len(toks) > 1:
            out.append(f"{where}: role={_attr(n, 'role')!r} lists {len(toks)} roles; give exactly one "
                       "(fallback roles confuse more screen readers than they help)")
        for tok in toks[:1]:
            r = tok.lower()
            if r not in T.ROLES:
                out.append(f"{where}: role={tok!r} isn't an ARIA role{_near(r, T.ROLES)}; screen readers ignore it")
            elif T.ROLES[r][0] == "abstract":
                out.append(f"{where}: role={tok!r} is an abstract role, for the ARIA spec only; pick a real one")
            elif T.ROLES[r][4]:
                out.append(f"{where}: role={tok!r} is deprecated; screen readers may not support it")
            else:
                role, explicit = r, True
            if tok != r and r in T.ROLES:
                out.append(f"{where}: write the role in lowercase ({r!r})")
    if role is None and not _has(n, "role"):
        role = implicit_role(n, ids)

    if explicit:
        _kind, required, allowed, prohibited, _dep = T.ROLES[role]
        skip = (role == "separator" and not _focusable(n)) \
            or (role == "combobox" and (_attr(n, "aria-expanded") or "").strip().lower() == "false") \
            or (role == "slider" and (_attr(n, "aria-valuetext") or "").strip())
        if not skip:
            have = set(_implicit_attrs(n))
            for req in required:
                if not (_attr(n, req) or "").strip() and req not in have:
                    out.append(f"{where}: role=\"{role}\" needs {req} (a screen reader can't tell its state without it)")
        for p in prohibited:
            if (_attr(n, p) or "").strip():
                out.append(f"{where}: role=\"{role}\" may not have {p} (screen readers ignore it there)")
    elif not _has(n, "role"):
        no_name = n.tag in T.NAMING_PROHIBITED or n.tag not in T.HTML_ELEMENTS \
            or (n.tag in ("a", "area") and not _has(n, "href"))
        if no_name:
            for p in ("aria-label", "aria-labelledby"):
                if (_attr(n, p) or "").strip():
                    out.append(f"{where}: {_a(n.tag)} with no role can't be named, so screen readers ignore "
                               f"its {p} (give it a role, or put the words in the text)")

    if _has(n, "role") and not explicit:
        return out  # the role itself is the problem; what it allows means nothing yet
    if role is not None:
        _kind, required, allowed, _p, _dep = T.ROLES[role]
        ok = _GLOBAL | set(required) | set(allowed)
        what = f"role \"{role}\"" if explicit else f"{_a(n.tag)} (role \"{role}\")"
        if explicit and role.startswith("doc-"):
            # axe-core reads a DPUB `doc-*` role as the element's own HTML role when it checks
            # which attributes fit, so take only what both readings allow
            base = implicit_role(n, ids)
            base_ok = _GLOBAL if base is None else _GLOBAL | set(T.ROLES[base][1]) | set(T.ROLES[base][2])
            ok &= base_ok
            what += f" on {_a(n.tag)}"
    else:
        ok = _GLOBAL
        what = f"{_a(n.tag)} with no role"
    for a in known:
        if a not in ok:
            out.append(f"{where}: {a} isn't supported on {what}, so screen readers ignore it")
    return out


def check_nodes(nodes) -> list[str]:
    """Check every element: `nodes` have `.tag`, `.attrs` (value None for a bare attribute),
    `.parent` and `.children` (elements or strings), like `app.a11y_check.Node`."""
    ids: dict = {}
    for n in nodes:
        i = _attr(n, "id")
        if i and i not in ids:
            ids[i] = n
    out: list[str] = []
    for n in nodes:
        out.extend(check_element(n, ids))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.aria_check",
                                 description="Check every ARIA attribute and role in HTML pages (aria-v1).")
    ap.add_argument("pages", nargs="+", type=Path, help="HTML files to check")
    args = ap.parse_args(argv)
    from app.a11y_check import parse_html
    bad = 0
    for page in args.pages:
        try:
            text = page.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            print(f"{page}: can't read it ({e.strerror or e})", file=sys.stderr)
            return 2
        nodes = list(parse_html(text).root.walk())[1:]
        problems = check_nodes(nodes)
        for p in problems:
            print(f"{page}: {p}")
        bad += len(problems)
        if not problems:
            print(f"{page}: ok")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
