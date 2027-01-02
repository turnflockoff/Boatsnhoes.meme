"""An attribute written twice on one tag is read the way a browser reads it (`attr-once-v1`, 0.5.291).

Code audit, hundred-and-eighty-first pass. The HTML spec's tokenizer says that when a start
tag already has an attribute with the same name, "this is a duplicate-attribute parse error
and the new attribute must be removed from the token": a browser keeps the **first** copy and
drops every later one. Python's `html.parser` hands over every copy, and five of the site's
six HTML readers turned them into a dict with `{k: v for k, v in attrs}`, which keeps the
**last** copy. Shown on 0.5.290 with the real checks on a copy of the site, each of these
passed `site_check static`, `a11y_check` and `frag_links` (exit 0), while the same pages
written with only the first copy failed:

  * `<script src="https://cdn.example.net/nav.js" src="/assets/nav.js">` (a script from
    another site, blocked by the CSP, so the phone menu stops working);
  * `<img src="/assets/gone.svg" src="/assets/mark-orange.svg">` (a missing picture);
  * `<a href="#gone" href="#faq">` (a jump link to nothing);
  * `<link rel="canonical" href="https://elsewhere.example/" href="https://boatsnhoes.meme/mine">`;
  * `<meta name="robots" content="index" content="noindex">` on /thanks (indexable, unlisted);
  * `<html lang="" lang="en">` (no page language for screen readers);
  * `<form name="gpu-tester" name="gpu-testers">` (a form name its `form-name` field doesn't match).

Now every reader builds its attributes with `first_copy()`, the way a browser does, and
`site_check static` fails any tag that carries an attribute more than once (`repeated()`),
naming the page, line, tag and attribute: there's no honest reason to write one twice, and a
reader that isn't a browser (an editor, a crawler, Netlify's form detection) may pick either.
`html.parser` already lowercases attribute names, so `href` and `HREF` count as the same
name, as they do in a browser; names are lowercased here again in case a caller didn't.

Standard library only: the weekly live check imports this on GitHub with nothing installed.
"""

from __future__ import annotations

from typing import Iterable

RULE = "attr-once-v1"

# Elements whose content a browser reads as text, never as tags (same list as `frag_links`).
# Python 3.11, which CI runs, still hands over tags written inside <textarea> or <title>; 3.13
# doesn't. `RepeatWatch` ignores them itself, so the rule gives the same answer on both.
TEXT_ONLY = frozenset({"textarea", "title", "iframe", "noembed", "noframes", "xmp", "plaintext",
                       "script", "style"})
FOREIGN = frozenset({"svg", "math"})  # inside these, <title> and <style> are ordinary elements


def first_copy(attrs: Iterable[tuple[str, str | None]]) -> dict[str, str]:
    """The tag's attributes as a browser keeps them: lowercased names, first copy of each, a
    bare attribute (`<p hidden>`) as the empty string."""
    out: dict[str, str] = {}
    for name, value in attrs:
        out.setdefault(str(name).lower(), "" if value is None else value)
    return out


def repeated(attrs: Iterable[tuple[str, str | None]]) -> list[str]:
    """Names written more than once on the tag, each once, in the order of their second copy."""
    seen: set[str] = set()
    twice: list[str] = []
    for name, _value in attrs:
        key = str(name).lower()
        if key in seen and key not in twice:
            twice.append(key)
        seen.add(key)
    return twice


class RepeatWatch:
    """Collects (line, tag, names) for each tag with a repeated attribute, fed by an HTMLParser's
    start and end tags (a `<x/>` arrives as a start and then an end, as HTMLParser sends it)."""

    def __init__(self) -> None:
        self.found: list[tuple[int, str, list[str]]] = []
        self._text_only: str | None = None
        self._foreign = 0

    def start(self, tag: str, attrs, line: int) -> None:
        if self._text_only is not None:
            return  # a browser reads this as text, not as a tag
        twice = repeated(attrs)
        if twice:
            self.found.append((line, tag, twice))
        if tag in TEXT_ONLY and not self._foreign:
            self._text_only = tag
        elif tag in FOREIGN:
            self._foreign += 1

    def end(self, tag: str) -> None:
        if self._text_only is not None:
            if tag == self._text_only:
                self._text_only = None
        elif tag in FOREIGN and self._foreign:
            self._foreign -= 1


def describe(page: str, line: int, tag: str, names: list[str]) -> str:
    """One failure line for a tag with repeated attributes."""
    which = ", ".join(f"`{n}`" for n in names)
    many = "s" if len(names) > 1 else ""
    return (f"{page} line {line}: <{tag}> has the attribute{many} {which} more than once; a browser "
            f"uses the first copy and drops the rest, other readers may pick another, so write "
            f"each attribute once ({RULE})")
