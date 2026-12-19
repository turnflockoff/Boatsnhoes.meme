"""Every public page carries the approved disclaimer in its footer (`disclaimer-v1`).

The owner's lawyer approved one disclaimer on 2026-12-18. `docs/plan/COMPLIANCE-DRAFTS.md`
holds the approved words (the quote under "**Disclaimer**") and says it is "in every page
footer since 0.5.204". At 0.5.237 that was true for 9 of the 12 pages, not for the three a visitor
lands on after sending a form or following a broken link (`thanks.html`,
`meme-thanks.html`, `404.html`): they had no footer at all, and nothing checked it.

`site_check static` (run by CI on every site change) calls `check_page` for each public
page. A page passes when the visible text of one of its `<footer>` elements contains the
approved words, word for word, in order. Spacing, line breaks, `&nbsp;` and character
references (`&#36;` for `$`) don't matter; extra words around it are fine ("Draft project.",
"No gambling is offered on this site."). Text a visitor can't see doesn't count: HTML
comments, `<script>`, `<style>`, `<template>`, `<noscript>`, and anything inside an element
marked `hidden`, `aria-hidden="true"`, or styled `display:none` / `visibility:hidden` inline.

Changing the approved words means changing the doc first; the pages then fail until they
match, which is the point. If the doc isn't in the folder being checked (a test site), the
check is a note, not a failure. If the doc is there but the quote can't be found, that fails:
the check would otherwise quietly stop working.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

RULE = "disclaimer-v1"
DOC = Path("docs") / "plan" / "COMPLIANCE-DRAFTS.md"
_SKIP_TAGS = {"script", "style", "template", "noscript"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
         "track", "wbr"}
_HIDDEN_STYLE = re.compile(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse))\b",
                           re.I)


def normalize(text: str) -> str:
    """One space between words, whatever the spacing was (line breaks, tabs, nbsp)."""
    return " ".join(text.split())  # str.split() also splits on nbsp (U+00A0)


def approved_text(root: Path) -> str | None:
    """The approved words from the compliance doc, or None if the doc isn't there.

    Raises ValueError if the doc is there but has no quote under "**Disclaimer**"."""
    path = Path(root) / DOC
    if not path.is_file():
        return None
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if not line.startswith("**Disclaimer**"):
            continue
        quote: list[str] = []
        for later in lines[i + 1:]:
            if later.startswith(">"):
                quote.append(later[1:].strip())
            elif quote and later.strip():
                break
            elif quote:
                break
        text = normalize(" ".join(quote))
        if text:
            return text
    raise ValueError(f"{DOC.as_posix()} has no quoted text under a '**Disclaimer**' line")


class _FooterText(HTMLParser):
    """The visible text of each <footer>, one string per footer."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.footers: list[str] = []
        self._depth = 0  # how many <footer> elements we're inside
        self._parts: list[str] = []
        self._skip: list[str] = []  # open elements whose text is hidden

    def _hidden(self, tag: str, attrs: list[tuple[str, str | None]]) -> bool:
        if tag in _SKIP_TAGS:
            return True
        for name, value in attrs:
            name = name.lower()
            value = value or ""
            if name == "hidden":
                return True
            if name == "aria-hidden" and value.strip().lower() == "true":
                return True
            if name == "style" and _HIDDEN_STYLE.search(value):
                return True
        return False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if self._skip:
            if tag == self._skip[0]:
                self._skip.append(tag)
            return
        if tag not in _VOID and self._hidden(tag, attrs):
            self._skip.append(tag)
            return
        if tag == "footer":
            if self._depth == 0:
                self._parts = []
            self._depth += 1
        if self._depth:
            self._parts.append(" ")

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        if self._depth and not self._skip:
            self._parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if self._skip:
            if tag == self._skip[0]:
                self._skip.pop()
            return
        if self._depth:
            self._parts.append(" ")
        if tag == "footer" and self._depth:
            self._depth -= 1
            if self._depth == 0:
                self.footers.append(normalize("".join(self._parts)))

    def handle_data(self, data: str) -> None:
        if self._depth and not self._skip:
            self._parts.append(data)

    def close(self) -> None:
        super().close()
        if self._depth:  # a footer never closed: count what it had
            self.footers.append(normalize("".join(self._parts)))
            self._depth = 0


def footer_texts(html: str) -> list[str]:
    parser = _FooterText()
    parser.feed(html)
    parser.close()
    return parser.footers


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if s]


def check_page(page: str, html: str, approved: str) -> tuple[bool, str]:
    """(passes, one-line reason) for one page against the approved words."""
    footers = footer_texts(html)
    if not footers:
        return False, (f"{page}: has no visible <footer>, so it doesn't carry the approved "
                       f"disclaimer ({DOC.as_posix()}, {RULE})")
    if any(approved in text for text in footers):
        return True, f"{page}: footer carries the approved disclaimer"
    joined = " ".join(footers)
    missing = next((s for s in _sentences(approved) if s not in joined), None)
    if missing is None:
        why = "every sentence is there, but not together and in order"
    else:
        why = f"missing or reworded: \"{missing}\""
    return False, (f"{page}: footer doesn't carry the approved disclaimer word for word "
                   f"({why}; approved text in {DOC.as_posix()}, {RULE})")
