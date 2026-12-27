"""Every page and text file read in the encoding a browser picks for it (`charset-v1`, 0.5.293).

Code audit, hundred-and-eighty-third pass. A browser gets bytes, not text, and has to decide
which encoding turns them into letters. For a page it goes, in order (WHATWG HTML, "encoding
sniffing algorithm"): a byte-order mark at the very start; the `charset` in the server's
`Content-Type`; a `<meta charset>` (or `<meta http-equiv="Content-Type" content="...;
charset=...">`) found by the "prescan", a quick byte-level read of the **first 1024 bytes**
that skips comments and other tags; and otherwise a guess, which for most English setups is
Windows-1252. Guess wrong and every `é`, `—` or `'` on the page turns into `Ã©`, `â€”`, `â€™`.

The site checks read every page with `read_text(encoding="utf-8", errors="replace")`, so a
byte that isn't UTF-8 quietly became `�` and nothing looked at the declaration at all. Shown
on 0.5.292 with the real `site_check static` on a copy of the site, one edit at a time, 14 of
15 passed (exit 0):

  * index.html with no `<meta charset>`;
  * mine.html with `<meta charset="windows-1252">`;
  * tokenomics.html with a 1,100-byte comment before its `<meta charset>` (past the prescan);
  * casino.html with its `<meta charset>` only inside a comment;
  * stay-safe.html with `<meta http-equiv="Content-Type" content="text/html;
    charset=iso-8859-1">` before its `<meta charset="utf-8">` (the first one wins);
  * a Windows curly quote (byte 0x92) in litepaper.html's heading;
  * site.css starting `@charset "iso-8859-1";`;
  * site.css with its em dash saved as Windows-1252 (byte 0x97);
  * nav.js with a Latin-1 `é` (byte 0xE9);
  * `<script src="/assets/nav.js" charset="iso-8859-1">` on mine.html;
  * `_headers` giving every page `Content-Type: text/html; charset=iso-8859-1` (the server's
    charset beats the page's own `<meta>`);
  * favicon.svg starting `<?xml version="1.0" encoding="ISO-8859-1"?>`;
  * sitemap.xml saying `encoding="windows-1252"`;
  * meme-lab.html holding a `�` (U+FFFD) left by an earlier bad save.
The fifteenth, thanks.html saved as UTF-16, failed only by accident: the checks read it as
garbage and said it had no footer and wasn't in the sitemap, neither of which was the cause.

What this module checks now (`check()`, called by `site_check static`):

  * every page: no UTF-16 byte-order mark (save as UTF-8); a declaration the prescan finds
    in the first 1024 bytes, the whole element inside them (the HTML spec's own rule), saying
    exactly `utf-8` (a `utf8` or ` UTF-8 ` reads the same in browsers but isn't the one plain
    way; a `content` attribute must be exactly `text/html; charset=utf-8`); only one
    declaration in the document; no `<script charset>` other than utf-8 (utf-8 is a note: the
    attribute is obsolete);
  * every text file the site serves (`.html .css .js .mjs .json .webmanifest .ipynb .svg
    .xml .txt .md .map`): strict UTF-8 (the first few bad bytes named by line, column and
    hex, with what they'd be in Windows-1252, since that's the usual cause) and no `�`
    (U+FFFD) already in the text; JSON files carry no byte-order mark (RFC 8259); a UTF-8
    mark elsewhere is a note;
  * CSS: an `@charset` only as the exact `@charset "utf-8";` at byte 0 (CSS Syntax reads
    only that exact form; anywhere else, or in another form, browsers ignore it);
  * SVG and XML: an XML declaration's `encoding` must be `UTF-8`;
  * `_headers` and `netlify.toml` `[[headers]]`: any `Content-Type` with a `charset` must
    say utf-8.

The prescan is the HTML spec's, byte for byte ("prescan a byte stream to determine its
encoding", "get an attribute", "extracting a character encoding from a meta element"), and
labels are looked up in the WHATWG Encoding Standard's label table (`LABELS`; utf-16 labels
count as utf-8 there, as the spec says, and `x-user-defined` as windows-1252). Both are
written down from the standards, not fetched this session.

Standard library only: the weekly live check imports site_check on GitHub with nothing
installed.
"""

from __future__ import annotations

import codecs
import re
import threading
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable

RULE = "charset-v1"
PRESCAN_BYTES = 1024  # the HTML spec: the declaration must fit in the first 1024 bytes
MAX_BYTES = 5_000_000  # a text file bigger than this is reported, not read
MAX_SPOTS = 3  # bad-byte spots named per file (the total is still counted)
TEXT_SUFFIXES = frozenset({".html", ".htm", ".css", ".js", ".mjs", ".json", ".webmanifest", ".ipynb",
                           ".svg", ".xml", ".txt", ".md", ".map"})
JSON_SUFFIXES = frozenset({".json", ".webmanifest", ".ipynb", ".map"})
XML_SUFFIXES = frozenset({".svg", ".xml"})
UTF8 = "UTF-8"
BOM_UTF8 = b"\xef\xbb\xbf"
BOMS_UTF16 = (b"\xff\xfe", b"\xfe\xff")
_WS = b"\t\n\x0c\r "  # what the prescan calls whitespace
_SPACE_OR_SLASH = _WS + b"/"

# The WHATWG Encoding Standard's label table: encoding name -> its labels (lowercase).
_TABLE = {
    "UTF-8": "unicode-1-1-utf-8 unicode11utf8 unicode20utf8 utf-8 utf8 x-unicode20utf8",
    "IBM866": "866 cp866 csibm866 ibm866",
    "ISO-8859-2": "csisolatin2 iso-8859-2 iso-ir-101 iso8859-2 iso88592 iso_8859-2 iso_8859-2:1987 l2 latin2",
    "ISO-8859-3": "csisolatin3 iso-8859-3 iso-ir-109 iso8859-3 iso88593 iso_8859-3 iso_8859-3:1988 l3 latin3",
    "ISO-8859-4": "csisolatin4 iso-8859-4 iso-ir-110 iso8859-4 iso88594 iso_8859-4 iso_8859-4:1988 l4 latin4",
    "ISO-8859-5": "csisolatincyrillic cyrillic iso-8859-5 iso-ir-144 iso8859-5 iso88595 iso_8859-5 "
                  "iso_8859-5:1988",
    "ISO-8859-6": "arabic asmo-708 csiso88596e csiso88596i csisolatinarabic ecma-114 iso-8859-6 iso-8859-6-e "
                  "iso-8859-6-i iso-ir-127 iso8859-6 iso88596 iso_8859-6 iso_8859-6:1987",
    "ISO-8859-7": "csisolatingreek ecma-118 elot_928 greek greek8 iso-8859-7 iso-ir-126 iso8859-7 iso88597 "
                  "iso_8859-7 iso_8859-7:1987 sun_eu_greek",
    "ISO-8859-8": "csiso88598e csisolatinhebrew hebrew iso-8859-8 iso-8859-8-e iso-ir-138 iso8859-8 iso88598 "
                  "iso_8859-8 iso_8859-8:1988 visual",
    "ISO-8859-8-I": "csiso88598i iso-8859-8-i logical",
    "ISO-8859-10": "csisolatin6 iso-8859-10 iso-ir-157 iso8859-10 iso885910 l6 latin6",
    "ISO-8859-13": "iso-8859-13 iso8859-13 iso885913",
    "ISO-8859-14": "iso-8859-14 iso8859-14 iso885914",
    "ISO-8859-15": "csisolatin9 iso-8859-15 iso8859-15 iso885915 iso_8859-15 l9",
    "ISO-8859-16": "iso-8859-16",
    "KOI8-R": "cskoi8r koi koi8 koi8-r koi8_r",
    "KOI8-U": "koi8-ru koi8-u",
    "macintosh": "csmacintosh mac macintosh x-mac-roman",
    "windows-874": "dos-874 iso-8859-11 iso8859-11 iso885911 tis-620 windows-874",
    "windows-1250": "cp1250 windows-1250 x-cp1250",
    "windows-1251": "cp1251 windows-1251 x-cp1251",
    "windows-1252": "ansi_x3.4-1968 ascii cp1252 cp819 csisolatin1 ibm819 iso-8859-1 iso-ir-100 iso8859-1 "
                    "iso88591 iso_8859-1 iso_8859-1:1987 l1 latin1 us-ascii windows-1252 x-cp1252",
    "windows-1253": "cp1253 windows-1253 x-cp1253",
    "windows-1254": "cp1254 csisolatin5 iso-8859-9 iso-ir-148 iso8859-9 iso88599 iso_8859-9 iso_8859-9:1989 "
                    "l5 latin5 windows-1254 x-cp1254",
    "windows-1255": "cp1255 windows-1255 x-cp1255",
    "windows-1256": "cp1256 windows-1256 x-cp1256",
    "windows-1257": "cp1257 windows-1257 x-cp1257",
    "windows-1258": "cp1258 windows-1258 x-cp1258",
    "x-mac-cyrillic": "x-mac-cyrillic x-mac-ukrainian",
    "GBK": "chinese csgb2312 csiso58gb231280 gb2312 gb_2312 gb_2312-80 gbk iso-ir-58 x-gbk",
    "gb18030": "gb18030",
    "Big5": "big5 big5-hkscs cn-big5 csbig5 x-x-big5",
    "EUC-JP": "cseucpkdfmtjapanese euc-jp x-euc-jp",
    "ISO-2022-JP": "csiso2022jp iso-2022-jp",
    "Shift_JIS": "csshiftjis ms932 ms_kanji shift-jis shift_jis sjis windows-31j x-sjis",
    "EUC-KR": "cseuckr csksc56011987 euc-kr iso-ir-149 korean ks_c_5601-1987 ks_c_5601-1989 ksc5601 "
              "ksc_5601 windows-949",
    "replacement": "csiso2022kr hz-gb-2312 iso-2022-cn iso-2022-cn-ext iso-2022-kr replacement",
    "UTF-16BE": "unicodefffe utf-16be",
    "UTF-16LE": "csunicode iso-10646-ucs-2 ucs-2 unicode unicodefeff utf-16 utf-16le",
    "x-user-defined": "x-user-defined",
}
LABELS: dict[str, str] = {label: name for name, labels in _TABLE.items() for label in labels.split()}


def get_encoding(label: str | bytes) -> str | None:
    """The Encoding Standard's "get an encoding": strip ASCII whitespace, lowercase, look up.
    None when the label isn't in the table (the standard's "failure")."""
    if isinstance(label, bytes):
        label = label.decode("latin-1")
    return LABELS.get(label.strip("\t\n\x0c\r ").lower())


# ------------------------------------------------------------------ the HTML spec's prescan

@dataclass(frozen=True)
class Declaration:
    """A `<meta>` the prescan took: the encoding it names, the label as the prescan read it
    (lowercased), where its tag starts and where its `>` is, and which form it used."""
    encoding: str
    label: str
    start: int
    end: int
    form: str  # "charset" or "content"


class _End(Exception):
    """The prescan ran off the end of the bytes it may read."""


class _Bytes:
    def __init__(self, data: bytes, limit: int | None):
        self.data = data if limit is None else data[:limit]

    def __getitem__(self, i: int) -> int:
        if i >= len(self.data):
            raise _End
        return self.data[i]


def _get_attribute(b: _Bytes, pos: int) -> tuple[tuple[bytes, bytes] | None, int]:
    """The HTML spec's "get an attribute": ((name, value) or None at `>`, new position)."""
    while b[pos] in _SPACE_OR_SLASH:
        pos += 1
    if b[pos] == 0x3E:
        return None, pos
    name, value = bytearray(), bytearray()
    while True:  # attribute name
        c = b[pos]
        if c == 0x3D and name:
            pos += 1
            break
        if c in _WS:
            while b[pos] in _WS:  # spaces
                pos += 1
            if b[pos] != 0x3D:
                return (bytes(name), b""), pos
            pos += 1
            break
        if c in (0x2F, 0x3E):
            return (bytes(name), b""), pos
        name.append(c + 0x20 if 0x41 <= c <= 0x5A else c)
        pos += 1
    while b[pos] in _WS:  # value
        pos += 1
    c = b[pos]
    if c in (0x22, 0x27):
        quote = c
        while True:
            pos += 1
            c = b[pos]
            if c == quote:
                return (bytes(name), bytes(value)), pos + 1
            value.append(c + 0x20 if 0x41 <= c <= 0x5A else c)
    if c == 0x3E:
        return (bytes(name), b""), pos
    value.append(c + 0x20 if 0x41 <= c <= 0x5A else c)
    pos += 1
    while True:
        c = b[pos]
        if c in _WS or c == 0x3E:
            return (bytes(name), bytes(value)), pos
        value.append(c + 0x20 if 0x41 <= c <= 0x5A else c)
        pos += 1


def extract_from_content(value: str) -> tuple[str | None, str | None]:
    """The HTML spec's "extracting a character encoding from a meta element", on a `content`
    value: (encoding or None, the label it read or None)."""
    s, pos, low = value, 0, value.lower()
    while True:
        i = low.find("charset", pos)
        if i < 0:
            return None, None
        pos = i + 7
        while pos < len(s) and s[pos] in "\t\n\x0c\r ":
            pos += 1
        if pos >= len(s) or s[pos] != "=":
            continue
        pos += 1
        while pos < len(s) and s[pos] in "\t\n\x0c\r ":
            pos += 1
        if pos >= len(s):
            return None, None
        if s[pos] in "\"'":
            close = s.find(s[pos], pos + 1)
            if close < 0:
                return None, None
            label = s[pos + 1:close]
        else:
            m = re.match(r"[^\t\n\x0c\r ;]*", s[pos:])
            label = m.group(0) if m else ""
        return get_encoding(label), label


def prescan(data: bytes, limit: int | None = PRESCAN_BYTES) -> Declaration | None:
    """The HTML spec's "prescan a byte stream to determine its encoding" over `data[:limit]`
    (all of it with `limit=None`): the first `<meta>` that settles the encoding, or None."""
    b = _Bytes(data, limit)
    pos = 0
    try:
        while True:
            b[pos]  # stop at the end
            chunk = b.data[pos:pos + 6]
            if chunk[:4] == b"<!--":
                close = b.data.find(b"-->", pos + 2)
                if close < 0:
                    return None
                pos = close + 3
                continue
            if chunk[:5].lower() == b"<meta" and len(chunk) == 6 and chunk[5] in _SPACE_OR_SLASH:
                start, pos = pos, pos + 5
                seen: set[bytes] = set()
                got_pragma, need_pragma, charset, label, form = False, None, None, None, None
                failed = False
                while True:
                    attr, pos = _get_attribute(b, pos)
                    if attr is None:
                        break
                    name, value = attr
                    if name in seen:
                        continue
                    seen.add(name)
                    if name == b"http-equiv":
                        got_pragma = got_pragma or value == b"content-type"
                    elif name == b"content" and charset is None and not failed:
                        found, raw = extract_from_content(value.decode("latin-1"))
                        if found is not None:
                            charset, label, form, need_pragma = found, raw, "content", True
                    elif name == b"charset":
                        charset = get_encoding(value)
                        failed = charset is None
                        label, form, need_pragma = value.decode("latin-1"), "charset", False
                end = pos  # the `>` that closes the tag
                if need_pragma is None or (need_pragma and not got_pragma) or charset is None:
                    pos += 1
                    continue
                if charset in ("UTF-16LE", "UTF-16BE"):
                    charset = UTF8
                elif charset == "x-user-defined":
                    charset = "windows-1252"
                return Declaration(charset, (label or "").lower(), start, end, form or "charset")
            if chunk[:1] == b"<" and (chunk[1:2].isalpha() or (chunk[1:2] == b"/" and chunk[2:3].isalpha())):
                while b[pos] not in _WS and b[pos] != 0x3E:
                    pos += 1
                while True:
                    attr, pos = _get_attribute(b, pos)
                    if attr is None:
                        break
                pos += 1
                continue
            if chunk[:2] in (b"<!", b"</", b"<?"):
                close = b.data.find(b">", pos + 2)
                if close < 0:
                    return None
                pos = close + 1
                continue
            pos += 1
    except _End:
        return None


# ------------------------------------------------------------------ declarations in the document

class _Declarations(HTMLParser):
    """Every `<meta>` that declares an encoding and every `<script charset>`, as the HTML
    parser sees them (not inside text-only elements, which a browser reads as text)."""

    TEXT_ONLY = frozenset({"textarea", "title", "iframe", "noembed", "noframes", "xmp", "plaintext",
                           "script", "style"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.metas: list[tuple[int, dict[str, str]]] = []
        self.script_charsets: list[tuple[int, str]] = []
        self._text_only: str | None = None
        self._foreign = 0

    def handle_starttag(self, tag, attrs):
        if self._text_only is not None:
            return
        a: dict[str, str] = {}
        for name, value in attrs:
            a.setdefault(str(name).lower(), "" if value is None else value)  # first copy wins
        line = self.getpos()[0]
        if tag == "meta" and ("charset" in a or a.get("http-equiv", "").strip().lower() == "content-type"):
            self.metas.append((line, a))
        if tag == "script" and "charset" in a:
            self.script_charsets.append((line, a["charset"]))
        if tag in self.TEXT_ONLY and not self._foreign:
            self._text_only = tag
        elif tag in ("svg", "math"):
            self._foreign += 1

    def handle_endtag(self, tag):
        if self._text_only is not None:
            if tag == self._text_only:
                self._text_only = None
        elif tag in ("svg", "math") and self._foreign:
            self._foreign -= 1


_CONTENT_OK = re.compile(r"text/html;[\t\n\x0c\r ]*charset=utf-8", re.IGNORECASE)


def _line_col(data: bytes, offset: int) -> tuple[int, int]:
    line = data.count(b"\n", 0, offset) + 1
    return line, offset - (data.rfind(b"\n", 0, offset) + 1) + 1


_SPOTS = threading.local()


def _record(exc: UnicodeDecodeError) -> tuple[str, int]:
    """A codec error handler: note where the bad bytes are, carry on as the WHATWG decoder
    does (one U+FFFD per bad sequence)."""
    _SPOTS.found.append((exc.start, exc.end))
    return "\ufffd", exc.end


# One name per copy of this module: `python -m app.text_encoding` loads it twice (as __main__
# and, through site_check, as app.text_encoding), and a shared name would send one copy's
# bad bytes to the other copy's list.
_HANDLER = f"bnh-charset-v1:{__name__}"
codecs.register_error(_HANDLER, _record)


def bad_utf8(data: bytes) -> tuple[int, list[str]]:
    """(how many spots aren't UTF-8, a description of the first few). Strict, like the
    Encoding Standard's UTF-8 decoder: overlong forms, surrogates and cut-off sequences fail.
    One pass over the file, however many bad spots it has."""
    _SPOTS.found = []
    try:
        data.decode("utf-8", errors=_HANDLER)
        found = _SPOTS.found
    finally:
        _SPOTS.found = []
    spots = []
    for start, end in found[:MAX_SPOTS]:
        line, col = _line_col(data, start)
        try:
            as_1252 = data[start:start + 1].decode("cp1252")
        except UnicodeDecodeError:
            as_1252 = ""
        hint = f" ({as_1252!r} in Windows-1252)" if as_1252 and as_1252.isprintable() else ""
        spots.append(f"line {line} column {col}: byte {data[start:end].hex(' ').upper()}{hint}")
    return len(found), spots


def _utf8_problems(data: bytes) -> list[str]:
    count, spots = bad_utf8(data)
    out = []
    if count:
        more = f", and {count - len(spots)} more" if count > len(spots) else ""
        out.append(f"isn't UTF-8: {'; '.join(spots)}{more}. Browsers show these as \ufffd (or the "
                   "whole file as mojibake); the file, or this part, was probably saved in "
                   "Windows-1252 or Latin-1, so save it again as UTF-8")
        return out
    text = data.decode("utf-8")
    if "\ufffd" in text:
        at = text.index("\ufffd")
        line = text.count("\n", 0, at) + 1
        out.append(f"holds the replacement character U+FFFD (shown as \ufffd) at line {line}"
                   f"{'' if text.count(chr(0xFFFD)) == 1 else f' and {text.count(chr(0xFFFD)) - 1} more places'}: "
                   "the mark a converter leaves where it lost a character; put the real one back")
    return out


def page_problems(data: bytes) -> tuple[list[str], list[str]]:
    """(problems, notes) for one HTML page's bytes."""
    problems: list[str] = []
    notes: list[str] = []
    if data.startswith(BOMS_UTF16):
        return ["is saved as UTF-16 (it starts with a UTF-16 byte-order mark); every other file "
                "here and every check reads UTF-8, so save it as UTF-8"], notes
    body = data
    if data.startswith(BOM_UTF8):
        notes.append("starts with a UTF-8 byte-order mark: browsers read it as UTF-8 whatever "
                     "the <meta> says; harmless, but a <meta charset> is still required")
        body = data[3:]
    problems += _utf8_problems(body)
    found = prescan(body)
    if found is None:
        later = prescan(body, None)
        if later is not None and later.start < PRESCAN_BYTES:
            problems.append(f"its <meta> declaring the encoding starts at byte {later.start} but ends at "
                            f"byte {later.end + 1}, past the first {PRESCAN_BYTES} bytes it must fit in, "
                            "so a browser may not read it; move it to the top of <head>")
        elif later is not None:
            problems.append(f"its <meta> declaring the encoding starts at byte {later.start}, past the "
                            f"first {PRESCAN_BYTES} bytes a browser looks in, so the browser guesses "
                            "(Windows-1252 in most English setups, turning \u00e9 into \u00c3\u00a9); "
                            'put <meta charset="utf-8"> first in <head>')
        else:
            problems.append(f'has no <meta charset="utf-8"> a browser reads in its first {PRESCAN_BYTES} '
                            "bytes (one inside a comment, a content= without "
                            'http-equiv="Content-Type", or an unknown label doesn\'t count), so the '
                            "browser guesses (Windows-1252 in most English setups, turning \u00e9 into "
                            '\u00c3\u00a9); put <meta charset="utf-8"> first in <head>')
    elif found.encoding != UTF8:
        problems.append(f"declares {found.label!r} (the {found.encoding} encoding) in its <meta>, so a "
                        f"browser reads the UTF-8 bytes as {found.encoding}; it must say utf-8")
    elif found.form == "charset" and found.label != "utf-8":
        problems.append(f'its <meta charset="{found.label}"> reads as UTF-8 but isn\'t the one plain '
                        'way to write it; write <meta charset="utf-8">')
    parser = _Declarations()
    try:
        parser.feed(body.decode("utf-8", errors="replace"))
        parser.close()
    except Exception:  # noqa: BLE001  html.parser is lenient; never crash the site check on a page
        pass
    for line, a in parser.metas:
        if "charset" not in a and not _CONTENT_OK.fullmatch(a.get("content", "").strip()):
            problems.append(f"line {line}: its <meta http-equiv=\"Content-Type\"> has content "
                            f"{a.get('content', '')!r}; the one form allowed is "
                            '"text/html; charset=utf-8" (better: <meta charset="utf-8">)')
    if len(parser.metas) > 1:
        lines = ", ".join(str(line) for line, _ in parser.metas)
        problems.append(f"declares its encoding {len(parser.metas)} times (lines {lines}); a browser "
                        "uses the first one it finds, other readers may use another, so keep one "
                        '<meta charset="utf-8">')
    for line, value in parser.script_charsets:
        if get_encoding(value) != UTF8:
            problems.append(f"line {line}: <script charset=\"{value}\"> makes a browser read that "
                            "script's UTF-8 bytes in another encoding when the server doesn't say; "
                            "remove the attribute")
        else:
            notes.append(f"line {line}: <script charset=\"{value}\"> is obsolete (scripts are read "
                         "as UTF-8 here anyway); it can go")
    return problems, notes


_CSS_COMMENT = re.compile(rb"/\*.*?(\*/|\Z)", re.DOTALL)


def text_problems(rel: str, data: bytes) -> tuple[list[str], list[str]]:
    """(problems, notes) for a non-HTML text file the site serves."""
    suffix = Path(rel).suffix.lower()
    if data.startswith(BOMS_UTF16):
        return ["is saved as UTF-16 (it starts with a UTF-16 byte-order mark); save it as UTF-8"], []
    problems: list[str] = []
    notes: list[str] = []
    body = data
    if data.startswith(BOM_UTF8):
        body = data[3:]
        if suffix in JSON_SUFFIXES:
            problems.append("starts with a byte-order mark, which JSON may not have (RFC 8259); "
                            "many JSON readers refuse the file, so save it without one")
        else:
            notes.append("starts with a UTF-8 byte-order mark (harmless to browsers)")
    problems += _utf8_problems(body)
    if suffix == ".css":
        problems += _css_charset(body)
    elif suffix in XML_SUFFIXES:
        m = re.match(rb"<\?xml\s[^>]*?\bencoding\s*=\s*([\"'])([^\"']*)\1", body)
        if m and m.group(2).decode("latin-1").strip().lower() != "utf-8":
            problems.append(f"its XML declaration says encoding=\"{m.group(2).decode('latin-1')}\", so "
                            "an XML reader decodes the UTF-8 bytes as something else; say "
                            'encoding="UTF-8" (or leave the encoding out)')
    return problems, notes


def _css_charset(body: bytes) -> list[str]:
    """CSS Syntax reads `@charset` only as the exact bytes `@charset "<label>";` at byte 0."""
    exact = re.match(rb'@charset "([^"]*)";', body)
    if exact:
        label = exact.group(1).decode("latin-1")
        if get_encoding(label) not in (UTF8, "UTF-16LE", "UTF-16BE"):
            return [f'starts @charset "{label}"; so a browser that isn\'t told otherwise by the server '
                    "reads the UTF-8 bytes in another encoding; remove it (or make it "
                    '@charset "utf-8";)']
        if label != "utf-8":
            return [f'starts @charset "{label}"; which reads as UTF-8 but isn\'t the one plain way; '
                    'write @charset "utf-8"; or remove it']
        rest = body[exact.end():]
    else:
        rest = body
    if re.search(rb"@charset\b", _CSS_COMMENT.sub(b"", rest), re.IGNORECASE):
        return ["has an @charset that isn't the exact `@charset \"...\";` at its very first byte, "
                "so browsers ignore it as an encoding and drop it as a rule; remove it"]
    return []


def content_type_problems(where: str, value: str) -> list[str]:
    """A `Content-Type` header the site sets: a `charset` in it must say utf-8 (the server's
    charset beats a page's own <meta> and a stylesheet's @charset)."""
    out = []
    for param in value.split(";")[1:]:
        name, _, raw = param.partition("=")
        if name.strip().lower() != "charset":
            continue
        label = raw.strip().strip('"')
        if get_encoding(label) != UTF8:
            out.append(f"{where} sets Content-Type {value!r}: the server's charset beats the page's "
                       f"own <meta>, so every file it covers is read as {label!r}; say charset=utf-8 "
                       "or leave Content-Type out")
    return out


def text_files(root: Path, hidden: Iterable[str]) -> list[str]:
    """Every text file Netlify serves: outside dot-folders, node_modules and the hidden folders."""
    hidden = list(hidden)
    found = []
    for path in sorted(Path(root).rglob("*")):
        if path.suffix.lower() not in TEXT_SUFFIXES or not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if any(p.startswith(".") or p == "node_modules" for p in rel.split("/")):
            continue
        if any(("/" + rel).startswith(h) for h in hidden):
            continue
        found.append(rel)
    return found


def check(root: Path, hidden: Iterable[str], header_rules: dict | None = None,
          toml_headers: list | None = None) -> list[tuple[str, str]]:
    """("fail" | "pass" | "note", detail) lines for site_check's report. `header_rules` is
    site_check's parsed `_headers`; `toml_headers` is netlify.toml's `headers` list."""
    root = Path(root)
    out: list[tuple[str, str]] = []
    files = text_files(root, hidden)
    pages = 0
    for rel in files:
        path = root / rel
        size = path.stat().st_size
        if size > MAX_BYTES:
            out.append(("fail", f"{rel}: {size:,} bytes, over this check's {MAX_BYTES:,}; not read ({RULE})"))
            continue
        data = path.read_bytes()
        if Path(rel).suffix.lower() in (".html", ".htm"):
            pages += 1
            problems, notes = page_problems(data)
        else:
            problems, notes = text_problems(rel, data)
        out += [("fail", f"{rel}: {p} ({RULE})") for p in problems]
        out += [("note", f"{rel}: {n} ({RULE})") for n in notes]
    for path_rule, headers in (header_rules or {}).items():
        if "content-type" in headers:
            out += [("fail", f"{p} ({RULE})")
                    for p in content_type_problems(f"_headers for {path_rule}", headers["content-type"][1])]
    for number, entry in enumerate(toml_headers if isinstance(toml_headers, list) else [], 1):
        values = entry.get("values", {}) if isinstance(entry, dict) else {}
        for name, value in (values.items() if isinstance(values, dict) else []):
            if str(name).strip().lower() == "content-type":
                for v in value if isinstance(value, list) else [value]:
                    out += [("fail", f"{p} ({RULE})") for p in content_type_problems(
                        f"netlify.toml [[headers]] #{number} (for {entry.get('for')!r})", str(v))]
    if not any(s == "fail" for s, _ in out):
        out.append(("pass", f"all {len(files)} text files the site serves are UTF-8, and all {pages} "
                            f"pages say so in their first {PRESCAN_BYTES} bytes ({RULE})"))
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    from app import netlify_rules, site_check

    ap = argparse.ArgumentParser(prog="python -m app.text_encoding", description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    args = ap.parse_args(argv)
    root = Path(args.root)
    headers = root / "_headers"
    rules = site_check.parse_headers_file(headers.read_text(encoding="utf-8", errors="replace")) \
        if headers.is_file() else {}
    data, _rules, _problems = netlify_rules.load(root)
    lines = check(root, site_check.hidden_prefixes(root), rules, data.get("headers"))
    for status, detail in lines:
        print(f"{status.upper():5} {detail}")
    return 1 if any(s == "fail" for s, _ in lines) else 0


if __name__ == "__main__":
    raise SystemExit(main())
