"""robots.txt read the way search crawlers read it: RFC 9309 (`robots-rfc-v1`, 0.5.285).

`sitemap-v1` (0.5.281) asked Python's own `urllib.robotparser` whether crawlers may fetch
each page in the sitemap. That gave two wrong answers:

  * **The answer depended on the Python version.** Python 3.13.18's robotparser follows
    RFC 9309 (the longest matching rule wins, `*` and `$` are wildcards). Python 3.11 and
    3.12, and CI runs 3.11, use the old reader: the *first* matching rule wins and `*`/`$`
    are plain characters. On CI these passed, while Google reads each as blocking pages:
    `Disallow: /*` (every page), `Disallow: /$` (the homepage), and `Allow: /` followed by
    `Disallow: /about` (the about page).
  * **It only asked as `*`.** A crawler follows the group with its own name and uses `*`
    only when it has none (RFC 9309 2.2.1). So a `User-agent: Googlebot` group saying
    `Disallow: /` hides the whole site from Google, and the check, on every Python, passed.

This module reads robots.txt itself, standard library only, so every Python gives the
same answer:

  * lines end at CR, LF or CRLF (RFC 9309 2.2), a UTF-8 byte-order mark at the start is
    skipped, `#` starts a comment, field names have no case and may have spaces around
    the colon;
  * one or more `User-agent` lines in a row start a group (blank lines don't end it); a
    `User-agent` line after a rule starts a new one; groups naming the same crawler are
    combined; rules before any `User-agent` line belong to nobody;
  * a crawler's name is matched without case, on the leading letters, `_` and `-` of the
    value, the way Google's own parser does it (`Googlebot/2.1` names Googlebot); a crawler
    with a group of its own ignores `*`, even if its group has no rules;
  * of the rules that match a path, the longest pattern wins and, when an Allow and a
    Disallow are equally long, Allow wins; `*` matches anything, `$` at the very end means
    "the path ends here" (anywhere else it's an ordinary character); an empty `Disallow:`
    is no rule; `/robots.txt` itself may always be fetched;
  * paths are compared percent-encoded: characters outside printable ASCII are encoded as
    UTF-8, and `%xx` is compared with upper-case hex, so `/café` and `/caf%c3%a9` agree.

`MAX_BYTES` is RFC 9309's 500 KiB: crawlers must read at least that much, and Google reads
no more, so a longer file can lose its last rules.
"""
from __future__ import annotations

import re
import urllib.parse

RULE = "robots-rfc-v1"
MAX_BYTES = 500 * 1024
STAR = "*"
# Crawlers of the search engines people use. The sitemap check asks as each of these too,
# besides `*`, because each follows its own group when robots.txt has one.
SEARCH_CRAWLERS = ("Googlebot", "Bingbot", "Applebot", "DuckDuckBot")

_LINE_END = re.compile(r"\r\n|\r|\n")
_TOKEN = re.compile(r"[A-Za-z_-]+")
_PCT = re.compile(r"%([0-9A-Fa-f]{2})")


def escape(path: str) -> str:
    """Percent-encode what isn't printable ASCII (as UTF-8) and upper-case `%xx` hex."""
    out = []
    for ch in path:
        if 0x21 <= ord(ch) <= 0x7E:
            out.append(ch)
        else:
            out.append("".join(f"%{b:02X}" for b in ch.encode("utf-8", "surrogatepass")))
    return _PCT.sub(lambda m: "%" + m.group(1).upper(), "".join(out))


def _agent(value: str) -> str:
    """The crawler a `User-agent:` value names: '*', a lower-case name, or '' (nobody)."""
    if value == STAR or (value.startswith(STAR) and value[1:2].isspace()):
        return STAR
    m = _TOKEN.match(value)
    return m.group(0).lower() if m else ""


def matches(pattern: str, path: str) -> bool:
    """Does an Allow/Disallow pattern (already escaped) match the path (already escaped)?"""
    anchored = pattern.endswith("$")
    if anchored:
        pattern = pattern[:-1]
    regex = ".*".join(re.escape(piece) for piece in pattern.split("*"))
    return re.match(regex + (r"\Z" if anchored else ""), path, re.DOTALL) is not None


class Robots:
    """A parsed robots.txt: the groups (crawler -> rules) and the `Sitemap:` values."""

    def __init__(self) -> None:
        self.groups: dict[str, list[tuple[bool, str]]] = {}  # name or '*' -> [(allow, pattern)]
        self.sitemaps: list[str] = []

    def group_for(self, crawler: str) -> str | None:
        """Which group a crawler follows: its own, else '*', else None (no rules at all)."""
        name = _agent(crawler)
        if name in self.groups and name:
            return name
        return STAR if STAR in self.groups else None

    def agents(self) -> list[str]:
        """Crawlers the file names a group for, besides '*'."""
        return [a for a in self.groups if a not in (STAR, "")]

    def allowed(self, crawler: str, url: str) -> bool:
        """May this crawler fetch this URL (or path)?"""
        parts = urllib.parse.urlsplit(url)
        path = escape((parts.path or "/") + (f"?{parts.query}" if parts.query else ""))
        if path == "/robots.txt":
            return True
        group = self.group_for(crawler)
        if group is None:
            return True
        best, verdict = -1, True
        for allow, pattern in self.groups[group]:
            if matches(pattern, path):
                if len(pattern) > best or (len(pattern) == best and allow):
                    best, verdict = len(pattern), allow
        return verdict


def parse(text: str) -> Robots:
    robots = Robots()
    if text.startswith("\ufeff"):
        text = text[1:]
    current: list[str] = []  # crawlers of the group being read
    rules_seen = False       # has the current group had a rule yet?
    for raw in _LINE_END.split(text):
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if rules_seen:
                current, rules_seen = [], False
            name = _agent(value)
            current.append(name)
            robots.groups.setdefault(name, [])
        elif key in ("allow", "disallow"):
            if not current:
                continue
            rules_seen = True
            if not value:
                continue
            for name in current:
                robots.groups[name].append((key == "allow", escape(value)))
        elif key == "sitemap":
            robots.sitemaps.append(value)
    return robots
