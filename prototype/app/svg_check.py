"""Every SVG picture the site serves, read the way a browser reads a picture file (`svg-check-v1`).

The site check (app/site_check.py) checks that each picture a page names exists. Up to 0.5.288 it
never opened an SVG file. Shown with the real 0.5.288 checker on a copy of the site, with
`assets/mark-orange.svg` (the logo on every page) replaced each time, all 14 of these passed:

  * markup a browser can't read: a tag never closed, a missing `xmlns` (the file is then XML
    but not SVG), a `viewBox` of `0 0 0 64` (drawing switched off). A page showing the
    picture just shows nothing;
  * a `<script>`, an `onload="..."`, an `<a href="javascript:...">`, and an
    `<a>` whose address a `<set attributeName="href">` changes to `javascript:` while it plays.
    Through `<img>` none of them run, but anyone can open the file on its own at
    boatsnhoes.meme/assets/..., where it is a document of this site;
  * an `<image>` on another site, a `fill:url(https://...)` and an `@import` in its `<style>`:
    a picture shown through `<img>` may load nothing from outside itself, so the browser
    quietly leaves those parts out;
  * a `fill="url(#gone)"` naming no id, and two gradients with the same id (the browser uses
    the first, so a pasted copy silently changes colours);
  * a DOCTYPE with its own `<!ENTITY>` lines, which can make a few hundred bytes read as
    gigabytes ("billion laughs").

This module reads each `.svg` file Netlify serves (every one outside the folders `netlify.toml`
hides) with Python's own XML reader, expat, stopping at any DOCTYPE that carries declarations
before they are read, and fails a file that:

  * isn't well-formed XML, or whose top element isn't `<svg>` in the SVG namespace;
  * has no `viewBox` (browsers have not always agreed on how to scale such a picture), or a
    `viewBox`, `width` or `height` a browser refuses (a width or height of zero or less);
  * carries script: a `<script>` element, an `on...=` attribute, a `javascript:` address, an
    animation (`<set>`, `<animate>`) that changes an address or an `on...` attribute, or HTML
    (`<foreignObject>`, the XHTML namespace);
  * names anything outside itself: every `href` and `xlink:href` must be `#id` in the same
    file, except an `<image>` or `<feImage>` holding a `data:image/png`, `jpeg`, `gif` or `webp`
    picture; every `url()` in an attribute, a `style="..."` or a `<style>` block (read with
    app/css_refs.py, the way a browser tokenizes CSS) must be `#id`; no `@import`, no
    `<?xml-stylesheet?>`, no `xml:base`;
  * names an id that isn't in the file, or uses the same id twice;
  * holds CSS a browser would drop without a word (app/css_refs.py's own list).

Standard library only: the weekly GitHub site check runs with nothing installed.
"""
from __future__ import annotations

import re
import urllib.parse
from pathlib import Path
from xml.parsers import expat

from app import css_refs
from app import page_refs

RULE = "svg-check-v1"

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XHTML_NS = "http://www.w3.org/1999/xhtml"
XML_NS = "http://www.w3.org/XML/1998/namespace"
_SEP = "}"  # expat joins namespace and name with this: "http://www.w3.org/2000/svg}rect"

# Elements that load a picture by address; only these may hold a data: picture.
_PICTURE_ELEMENTS = ("image", "feImage")
_DATA_PICTURE = re.compile(r"data:image/(png|jpeg|gif|webp)[;,]", re.I)
_ANIMATIONS = ("set", "animate", "animateTransform", "animateMotion", "animateColor")
_ANIMATION_VALUES = ("to", "from", "by", "values")
_NUMBER = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")
_LENGTH = re.compile(r"\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*(px|pt|pc|mm|cm|in|em|ex|%)?\s*")
MAX_BYTES = 2_000_000  # a picture bigger than this is reported, not read


class _Stop(Exception):
    """Raised inside an expat handler to stop reading before a declaration is used."""


def _split(name: str) -> tuple[str, str]:
    """(namespace, local name) from expat's joined form."""
    ns, sep, local = name.rpartition(_SEP)
    return (ns, local) if sep else ("", name)


def parse_view_box(value: str) -> tuple[float, float, float, float] | None:
    """The four numbers of a viewBox (spaces and/or commas between them), or None."""
    parts = [p for p in re.split(r"[\s,]+", value.strip()) if p]
    if len(parts) != 4 or not all(_NUMBER.fullmatch(p) for p in parts):
        return None
    x, y, w, h = (float(p) for p in parts)
    return x, y, w, h


class _Reader:
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.ids: dict[str, int] = {}          # id -> line first seen
        self.wanted: list[tuple[str, int, str]] = []  # (id, line, where)
        self.stack: list[str] = []             # local names of open elements
        self.style_text: list[str] = []
        self.style_line = 0
        self.root_seen = False
        self.parser = expat.ParserCreate(namespace_separator=_SEP)
        p = self.parser
        p.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
        p.StartDoctypeDeclHandler = self._doctype
        p.EntityDeclHandler = self._entity
        p.ProcessingInstructionHandler = self._pi
        p.StartElementHandler = self._start
        p.EndElementHandler = self._end
        p.CharacterDataHandler = self._text

    # -------------------------------------------------------------- expat handlers
    def _line(self) -> int:
        return self.parser.CurrentLineNumber

    def _doctype(self, name, system_id, public_id, has_internal_subset) -> None:
        if has_internal_subset:
            self.problems.append(f"line {self._line()}: a DOCTYPE with its own declarations "
                                 "(the part in [ ]); they can define entities that make a small "
                                 "file read as a huge one, and a picture never needs them")
            raise _Stop

    def _entity(self, *args) -> None:  # a second guard: _doctype already stops at a subset
        self.problems.append(f"line {self._line()}: an <!ENTITY> declaration")
        raise _Stop

    def _pi(self, target, data) -> None:
        if target.lower() == "xml-stylesheet":
            self.problems.append(f"line {self._line()}: <?xml-stylesheet?> pulls in another "
                                 "file, which a picture shown through <img> can't load")

    def _start(self, name, attrs) -> None:
        ns, local = _split(name)
        line = self._line()
        if not self.root_seen:
            self.root_seen = True
            self._root(ns, local, attrs, line)
        if ns == XHTML_NS or local == "foreignObject":
            self.problems.append(f"line {line}: <{local}> puts HTML inside the picture; the "
                                 "site's page checks never read it")
        if local == "script":
            self.problems.append(f"line {line}: a <script>; a picture never needs one, and "
                                 "it runs when the file is opened on its own")
        for key, value in attrs.items():
            self._attr(local, key, value, line)
        if local in _ANIMATIONS:
            self._animation(local, attrs, line)
        self.stack.append(local)
        if local == "style":
            self.style_text = []
            self.style_line = line

    def _end(self, name) -> None:
        _, local = _split(name)
        if self.stack:
            self.stack.pop()
        if local == "style":
            self._css("".join(self.style_text), f"the <style> block from line {self.style_line}",
                      attribute=False)
            self.style_text = []

    def _text(self, data) -> None:
        if self.stack and self.stack[-1] == "style":
            self.style_text.append(data)

    # -------------------------------------------------------------- the checks
    def _root(self, ns: str, local: str, attrs: dict, line: int) -> None:
        if local != "svg" or ns != SVG_NS:
            shown = f"<{local}>" + (f" in {ns or 'no'} namespace" if local == "svg" else "")
            self.problems.append(f"line {line}: the top element is {shown}, not <svg "
                                 f'xmlns="{SVG_NS}">, so a browser shows no picture')
            return
        box = attrs.get("viewBox")
        if box is None:
            self.problems.append("no viewBox on <svg>; browsers have not always agreed on how to "
                                 "scale a picture without one, so the site's pictures always "
                                 "say theirs")
        else:
            numbers = parse_view_box(box)
            if numbers is None:
                self.problems.append(f'viewBox="{box}" isn\'t four numbers, so browsers ignore it')
            elif numbers[2] <= 0 or numbers[3] <= 0:
                self.problems.append(f'viewBox="{box}" has a width or height of zero or less, '
                                     "so the browser draws nothing")
        for side in ("width", "height"):
            value = attrs.get(side)
            if value is None:
                continue
            m = _LENGTH.fullmatch(value)
            if not m:
                if value.strip().lower() != "auto":
                    self.problems.append(f'{side}="{value}" on <svg> isn\'t a length a browser reads')
            elif float(m.group(1)) <= 0:
                self.problems.append(f'{side}="{value}" on <svg> is zero or less, so the browser '
                                     "draws nothing")

    def _attr(self, element: str, key: str, value: str, line: int) -> None:
        ns, local = _split(key)
        if ns == "" and local.lower().startswith("on"):
            self.problems.append(f"line {line}: {local}=\"...\" on <{element}> is script")
            return
        if ns == XML_NS and local == "base":
            self.problems.append(f"line {line}: xml:base on <{element}> changes what every "
                                 "address below it means")
            return
        if local == "id" and ns in ("", XML_NS):
            ident = value.strip()
            if ident in self.ids:
                self.problems.append(f"line {line}: id=\"{ident}\" is used again (first on line "
                                     f"{self.ids[ident]}); url(#{ident}) and href=\"#{ident}\" "
                                     "only ever find the first")
            else:
                self.ids[ident] = line
            return
        if local == "href" and ns in ("", XLINK_NS):
            self._href(element, value, line)
            return
        if local == "style" and ns == "":
            self._css(value, f'the style="..." on <{element}> (line {line})', attribute=True)
            return
        if ns == "" and "(" in value:  # presentation attributes: fill="url(#g)", filter, mask ...
            self._css(f"x:{value}", f'{local}="..." on <{element}> (line {line})', attribute=True)

    def _href(self, element: str, value: str, line: int) -> None:
        where = f"href on <{element}> (line {line})"
        text = value.strip()
        scheme = page_refs.scheme_of(value)
        if scheme == "javascript":
            self.problems.append(f"line {line}: a javascript: address on <{element}> is script")
        elif text.startswith("#"):
            self._want(text, line, where)
        elif element in _PICTURE_ELEMENTS and scheme == "data" and _DATA_PICTURE.match(text):
            pass
        elif element == "a":
            self.problems.append(f"line {line}: <a href=\"{text[:60]}\"> leaves the picture; "
                                 "links inside a picture don't work when a page shows it "
                                 "through <img>")
        else:
            self.problems.append(f"line {line}: href on <{element}> names \"{text[:60]}\", outside this "
                                 "file; a picture shown through <img> can't load it, so that "
                                 "part is left out")

    def _animation(self, element: str, attrs: dict, line: int) -> None:
        target = attrs.get("attributeName", "").strip()
        bare = target.rpartition(":")[2].lower()
        if bare == "href" or bare.startswith("on"):
            self.problems.append(f'line {line}: <{element} attributeName="{target}"> changes '
                                 "an address or an on... attribute while the picture plays")
        for key in _ANIMATION_VALUES:
            values = attrs.get(key, "")
            if any(page_refs.scheme_of(v) == "javascript" for v in values.split(";")):
                self.problems.append(f"line {line}: <{element} {key}=\"...\"> holds a "
                                     "javascript: address")

    def _css(self, text: str, where: str, attribute: bool) -> None:
        reading = css_refs.read(text, attribute=attribute)
        for problem in reading.problems:
            self.problems.append(f"{where}: {problem}")
        for ref in reading.refs:
            url = ref.url.strip()
            if ref.how == "url()" and url.startswith("#"):
                self._want(url, self._line(), where)
            else:
                self.problems.append(f"{where}: {ref.how} names \"{url[:60]}\", outside this "
                                     "file; a picture shown through <img> can't load it")

    def _want(self, fragment: str, line: int, where: str) -> None:
        ident = fragment[1:]
        if ident:
            self.wanted.append((ident, line, where))

    # -------------------------------------------------------------- run
    def read(self, data: bytes) -> list[str]:
        try:
            self.parser.Parse(data, True)
        except _Stop:
            return self.problems
        except expat.ExpatError as exc:
            return self.problems + [f"not well-formed XML ({expat.ErrorString(exc.code)}, line "
                                    f"{exc.lineno} column {exc.offset + 1}), so a browser shows "
                                    "no picture"]
        if not self.root_seen:
            return self.problems + ["no <svg> element"]
        for ident, line, where in self.wanted:
            if ident not in self.ids and urllib.parse.unquote(ident) not in self.ids:
                self.problems.append(f"{where} names #{ident}, but no element has "
                                     f'id="{ident}", so that part is drawn without it')
        return self.problems


def problems(data: bytes) -> list[str]:
    """What a browser would refuse, skip or run in one SVG file, given its bytes."""
    if len(data) > MAX_BYTES:
        return [f"{len(data):,} bytes, over this check's {MAX_BYTES:,}; not read"]
    return _Reader().read(data)


def svg_files(root: Path, hidden: list[str]) -> list[str]:
    """Every .svg Netlify serves: outside dot-folders, node_modules and the hidden folders."""
    found = []
    for path in sorted(Path(root).rglob("*")):
        if path.suffix.lower() != ".svg" or not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if any(p.startswith(".") or p == "node_modules" for p in rel.split("/")):
            continue
        if any(("/" + rel).startswith(h) for h in hidden):
            continue
        found.append(rel)
    return found


def check(root: Path, hidden: list[str]) -> list[tuple[str, str]]:
    """("fail" | "pass" | "note", detail) lines for site_check's report."""
    root = Path(root)
    files = svg_files(root, hidden)
    out: list[tuple[str, str]] = []
    for rel in files:
        for problem in problems((root / rel).read_bytes()):
            out.append(("fail", f"{rel}: {problem} ({RULE})"))
    if not files:
        out.append(("note", f"no SVG files served, nothing to read ({RULE})"))
    elif not out:
        out.append(("pass", f"all {len(files)} SVG pictures are well-formed SVG with a viewBox, "
                            f"no script, nothing loaded from outside, and every #id found ({RULE})"))
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    from app import netlify_rules

    ap = argparse.ArgumentParser(prog="python -m app.svg_check", description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    args = ap.parse_args(argv)
    root = Path(args.root)
    lines = check(root, netlify_rules.hidden_prefixes(root))
    for status, detail in lines:
        print(f"{status.upper():5} {detail}")
    return 1 if any(s == "fail" for s, _ in lines) else 0


if __name__ == "__main__":
    raise SystemExit(main())
