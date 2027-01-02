"""Every address a stylesheet makes the browser fetch, read the way a browser reads CSS (`css-refs-v1`).

The site check (app/site_check.py) checks each address a page uses against the
Content-Security-Policy in `_headers` and against the files that exist. Up to 0.5.287 it found
the addresses inside CSS with two regular expressions, run on linked stylesheets only. Shown
with the real 0.5.287 checker on a copy of the site, each of these passed while a browser would
fetch (or silently refuse to fetch) the address:

  * `url()` inside a page's own `<style>` block or a `style="..."` attribute: never read at
    all, so a background image on another site (blocked by `img-src`) or a missing local
    file got through;
  * `URL(...)` in capitals and `u\\72l(...)` with an escape: CSS function names ignore case
    and may be escaped, the regular expression knew neither;
  * `url( "a b.png" )`: a quoted address may hold spaces;
  * `image-set("x.png" 1x)` and `-webkit-image-set(...)`: these take bare strings, no `url()`;
  * a stylesheet pulled in by `@import`: checked to exist, but never opened, so whatever it
    loads was never checked;
  * which CSP directive applies was guessed from the file's ending (`.woff2` meant a font).
    The browser decides by where the address sits: inside `@font-face` it's `font-src`, an
    `@import` is `style-src`, anything else is an image (`img-src`). A font address with no
    ending was checked against the wrong list, and so was `@import url(x.css)`.

This module tokenizes CSS the way the CSS Syntax spec (Level 3) does: comments, strings with
escapes and line continuations, `url(` read as one token when its address isn't quoted,
escaped names, numbers and dimensions (so `10url(x)` isn't a `url()`), and the bad-string and
bad-url tokens a browser throws away. Then it walks the tokens and reports each address with
the directive a browser checks it against. These fail too, because the browser drops them
without a word and the page quietly loses a rule:

  * a `url(` the browser can't read (a quote, bracket or space inside an unquoted address),
    and a quoted string broken across lines;
  * a comment that never closes, which turns the rest of the file into a comment;
  * an `@import` after other rules or inside a block, which browsers ignore.

An `@namespace` address is a name, not a download, so it isn't reported. Standard library
only: the weekly GitHub site check runs with nothing installed.
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass, field

RULE = "css-refs-v1"

_WS = " \t\n"
_HEX = "0123456789abcdefABCDEF"
# Functions whose string argument is an address: url("x"), src("x") (CSS Values 4), and the
# candidates of image-set() and its prefixed name.
_ADDRESS_FUNCTIONS = ("url", "src")
_IMAGE_SET = ("image-set", "-webkit-image-set")
# Statements that may come before @import without making browsers ignore it.
_BEFORE_IMPORT = ("charset", "import", "layer")
MAX_IMPORT_DEPTH = 8  # a chain of @import longer than this is reported, not followed


@dataclass(frozen=True)
class Ref:
    directive: str  # the CSP directive a browser checks: img-src, font-src or style-src
    url: str        # the address as written, escapes undone
    how: str        # "url()", "image-set()", "@import" or "src()"
    line: int


@dataclass
class Reading:
    refs: list[Ref] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Tok:
    kind: str  # ident function at string bad-string url bad-url number ( ) { } [ ] ; , : delim
    value: str
    pos: int


def _preprocess(text: str) -> str:
    return (text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")
            .replace("\x00", "\ufffd"))


def _name_start(c: str) -> bool:
    return ("a" <= c.lower() <= "z") or c == "_" or ord(c) >= 0x80


def _name_char(c: str) -> bool:
    return _name_start(c) or ("0" <= c <= "9") or c == "-"


def _non_printable(c: str) -> bool:
    o = ord(c)
    return o <= 0x08 or o == 0x0B or 0x0E <= o <= 0x1F or o == 0x7F


class _Tokenizer:
    def __init__(self, text: str) -> None:
        self.s = _preprocess(text)
        self.i = 0
        self.unclosed_comment: int | None = None

    def at(self, k: int = 0) -> str:
        j = self.i + k
        return self.s[j] if 0 <= j < len(self.s) else ""

    def valid_escape(self, k: int = 0) -> bool:
        return self.at(k) == "\\" and self.at(k + 1) not in ("\n", "")

    def starts_ident(self, k: int = 0) -> bool:
        c = self.at(k)
        if c == "-":
            n = self.at(k + 1)
            return (n != "" and _name_start(n)) or n == "-" or self.valid_escape(k + 1)
        if c and _name_start(c):
            return True
        return self.valid_escape(k)

    def starts_number(self, k: int = 0) -> bool:
        c, n, nn = self.at(k), self.at(k + 1), self.at(k + 2)
        if c in ("+", "-") and c:
            return n.isascii() and n.isdigit() or (n == "." and nn.isascii() and nn.isdigit())
        if c == ".":
            return n.isascii() and n.isdigit()
        return c.isascii() and c.isdigit() and c != ""

    def escape(self) -> str:
        """The backslash is already consumed."""
        c = self.at()
        if c == "":
            return "\ufffd"
        if c in _HEX:
            digits = ""
            while len(digits) < 6 and self.at() and self.at() in _HEX:
                digits += self.at()
                self.i += 1
            if self.at() and self.at() in _WS:
                self.i += 1
            value = int(digits, 16)
            if value == 0 or 0xD800 <= value <= 0xDFFF or value > 0x10FFFF:
                return "\ufffd"
            return chr(value)
        self.i += 1
        return c

    def name(self) -> str:
        out = []
        while True:
            c = self.at()
            if c and _name_char(c):
                out.append(c)
                self.i += 1
            elif self.valid_escape():
                self.i += 1
                out.append(self.escape())
            else:
                return "".join(out)

    def string(self, quote: str, pos: int) -> _Tok:
        out = []
        while True:
            c = self.at()
            if c == "":
                return _Tok("string", "".join(out), pos)
            if c == quote:
                self.i += 1
                return _Tok("string", "".join(out), pos)
            if c == "\n":
                return _Tok("bad-string", "".join(out), pos)  # the newline is left for later
            if c == "\\":
                n = self.at(1)
                if n == "":
                    self.i += 1
                elif n == "\n":
                    self.i += 2
                else:
                    self.i += 1
                    out.append(self.escape())
                continue
            out.append(c)
            self.i += 1

    def bad_url_rest(self) -> None:
        while True:
            c = self.at()
            if c == "":
                return
            if c == ")":
                self.i += 1
                return
            if self.valid_escape():
                self.i += 1
                self.escape()
            else:
                self.i += 1

    def url(self, pos: int) -> _Tok:
        out = []
        while self.at() and self.at() in _WS:
            self.i += 1
        while True:
            c = self.at()
            if c == "":
                return _Tok("url", "".join(out), pos)
            if c == ")":
                self.i += 1
                return _Tok("url", "".join(out), pos)
            if c in _WS:
                while self.at() and self.at() in _WS:
                    self.i += 1
                if self.at() in (")", ""):
                    if self.at():
                        self.i += 1
                    return _Tok("url", "".join(out), pos)
                self.bad_url_rest()
                return _Tok("bad-url", "", pos)
            if c in ("\"", "'", "(") or _non_printable(c):
                self.bad_url_rest()
                return _Tok("bad-url", "", pos)
            if c == "\\":
                if self.valid_escape():
                    self.i += 1
                    out.append(self.escape())
                    continue
                self.bad_url_rest()
                return _Tok("bad-url", "", pos)
            out.append(c)
            self.i += 1

    def ident_like(self, pos: int) -> _Tok:
        name = self.name()
        if self.at() != "(":
            return _Tok("ident", name, pos)
        self.i += 1
        if name.lower() != "url":
            return _Tok("function", name, pos)
        while self.at() in _WS and self.at(1) in _WS and self.at():
            self.i += 1
        c, n = self.at(), self.at(1)
        if c in ("\"", "'") or (c and c in _WS and n in ("\"", "'")):
            return _Tok("function", name, pos)
        return self.url(pos)

    def number(self, pos: int) -> _Tok:
        if self.at() in ("+", "-"):
            self.i += 1
        while self.at().isascii() and self.at().isdigit() and self.at():
            self.i += 1
        if self.at() == "." and self.at(1).isascii() and self.at(1).isdigit() and self.at(1):
            self.i += 2
            while self.at().isascii() and self.at().isdigit() and self.at():
                self.i += 1
        if self.at() in ("e", "E"):
            k = 2 if self.at(1) in ("+", "-") and self.at(1) else 1
            if self.at(k).isascii() and self.at(k).isdigit() and self.at(k):
                self.i += k
                while self.at().isascii() and self.at().isdigit() and self.at():
                    self.i += 1
        if self.starts_ident():
            self.name()  # a dimension such as 2x or 10px; its unit isn't an address
        elif self.at() == "%":
            self.i += 1
        return _Tok("number", "", pos)

    def tokens(self) -> list[_Tok]:
        out: list[_Tok] = []
        while self.i < len(self.s):
            pos = self.i
            c = self.s[self.i]
            if c == "/" and self.at(1) == "*":
                end = self.s.find("*/", self.i + 2)
                if end < 0:
                    self.unclosed_comment = pos
                    self.i = len(self.s)
                else:
                    self.i = end + 2
            elif c in _WS:
                while self.at() and self.at() in _WS:
                    self.i += 1
            elif c in ("\"", "'"):
                self.i += 1
                out.append(self.string(c, pos))
            elif c in "(){}[];,:":
                self.i += 1
                out.append(_Tok(c, c, pos))
            elif c == "@" and self.starts_ident(1):
                self.i += 1
                out.append(_Tok("at", self.name(), pos))
            elif self.starts_number():
                out.append(self.number(pos))
            elif self.starts_ident():
                out.append(self.ident_like(pos))
            else:
                self.i += 1
                out.append(_Tok("delim", c, pos))
            if self.i <= pos:  # never stall, whatever the input
                self.i = pos + 1
        return out


def read(text: str, attribute: bool = False) -> Reading:
    """The addresses in a stylesheet (or, with `attribute`, a `style="..."` value) and the
    problems a browser would silently drop rules over."""
    tok = _Tokenizer(text)
    tokens = tok.tokens()
    newlines = [i for i, c in enumerate(tok.s) if c == "\n"]

    def line(pos: int) -> int:
        return bisect.bisect_right(newlines, pos - 1) + 1

    reading = Reading()
    blocks: list[str] = []      # one entry per open "{": "font-face" or "block"
    parens: list[str] = []      # one entry per open "(" or function: its lowercased name, or "("
    prelude: str | None = None  # the at-rule whose prelude we're in
    prelude_done = False        # its first address has been taken (only @import uses it)
    import_ok = not attribute   # still at the top, before any rule that ends @import's turn

    def directive() -> str:
        return "font-src" if "font-face" in blocks else "img-src"

    for t in tokens:
        if t.kind == "bad-url":
            reading.problems.append(f"line {line(t.pos)}: a url( the browser can't read (a quote, "
                                    "bracket or space inside an unquoted address), so it drops "
                                    "that rule")
            continue
        if t.kind == "bad-string":
            reading.problems.append(f"line {line(t.pos)}: a quoted string broken across lines, so "
                                    "the browser drops that rule")
            continue
        if t.kind == "at":
            if prelude is None:
                prelude, prelude_done = t.value.lower(), False
                if prelude == "import" and not import_ok and not attribute:
                    where = "inside a block" if blocks else "after other rules"
                    reading.problems.append(f"line {line(t.pos)}: @import {where} is ignored by "
                                            "browsers (it must come first in the file)")
                    prelude = "ignored-import"
                elif prelude not in _BEFORE_IMPORT:
                    import_ok = False
            continue
        if t.kind == "{":
            blocks.append("font-face" if prelude == "font-face" else "block")
            prelude = None
            import_ok = False
            parens.clear()
            continue
        if t.kind == "}":
            if blocks:
                blocks.pop()
            prelude = None
            parens.clear()
            continue
        if t.kind == ";":
            prelude = None
            parens.clear()
            continue
        if t.kind in ("(", "["):
            parens.append(t.kind)
            continue
        if t.kind in (")", "]"):
            if parens:
                parens.pop()
            continue
        if t.kind == "function":
            parens.append(t.value.lower())
            continue
        if prelude == "ignored-import":
            continue
        address: tuple[str, str] | None = None
        if t.kind == "url":
            address = (t.value, "url()")
        elif t.kind == "string" and parens and parens[-1] in _ADDRESS_FUNCTIONS:
            address = (t.value, f"{parens[-1]}()")
        elif t.kind == "string" and parens and parens[-1] in _IMAGE_SET:
            address = (t.value, "image-set()")
        elif t.kind == "string" and prelude == "import" and not parens:
            address = (t.value, "@import")
        if address is None:
            continue
        value, how = address
        if prelude == "import":
            if prelude_done or attribute:
                continue
            prelude_done = True
            reading.refs.append(Ref("style-src", value, "@import", line(t.pos)))
        elif prelude is not None and prelude != "font-face":
            # an address in another at-rule's prelude (@namespace's is a name, and @media,
            # @supports and the rest take none): a browser fetches nothing for it
            continue
        else:
            reading.refs.append(Ref(directive(), value, how, line(t.pos)))
    if tok.unclosed_comment is not None:
        reading.problems.append(f"line {line(tok.unclosed_comment)}: a comment that never closes "
                                "(/* with no */), so the browser reads the rest of the file as "
                                "part of it")
    return reading
