"""Every address and setting a page carries, read the way a browser reads it (`page-refs-v1`).

The site check (app/site_check.py) reads each page's scripts, styles, images, frames, forms and
links and checks them against the Content-Security-Policy in `_headers` and against the files
that exist. Up to 0.5.286 it read a fixed list of attributes (`src`, `href`, `action`) and
nothing else, so each of these got past it while a browser would act on them:

  * a `<base href>`: every relative address on the page then resolves against it instead of
    the page's own address, so links the check found could 404 on the site (or load from
    another site, if the CSP's `base-uri` allows it; if it doesn't, the browser ignores the
    element and the page's author meant something else). The check, the sitemap check and
    the forms check all read addresses against the page itself, so a page may not have a
    `<base>` element at all (a `<base target>` also opens links in new tabs no one sees);
  * addresses in attributes it never read: `srcset` on `<img>`/`<source>`, `imagesrcset`
    on `<link>`, `poster` on `<video>`, `<track src>`, `<object data>`, `<embed src>`,
    `formaction` on a button (which sends the form somewhere else), `ping` on a link (a
    POST to each address when it's clicked), SVG `<image href>`, and `<link rel=preload>`,
    `modulepreload` and `prefetch`. Each is now checked against the CSP directive a browser
    uses for it, and a local one must exist;
  * `<meta http-equiv="refresh">` (the page reloads or leaves on its own; redirects belong in
    `netlify.toml`), and `<meta http-equiv="Content-Security-Policy">` (browsers enforce it
    *as well as* the header, so it can block what the check approved; the policy lives in
    `_headers` only, `header-once-v1`). Other security headers written as `<meta>` are
    ignored by browsers, which is only a note;
  * `<meta name="referrer">` and a `referrerpolicy` attribute: each overrides `_headers`'
    Referrer-Policy for that page or that one request, so `unsafe-url` or
    `no-referrer-when-downgrade` there leaks full page addresses to other sites even though
    the header check passed. Values are read like the Referrer Policy and HTML specs read
    them (no case, the four legacy `<meta>` words, anything unknown ignored);
  * inline script that isn't a `<script>` element: `on...=` event attributes and
    `javascript:` addresses (in `href`, `action`, `formaction`, `src`, `data`), read after
    the URL parser drops tabs and newlines (`java&#9;script:` is still `javascript:`). The
    CSP blocks both unless `script-src` allows `'unsafe-inline'`.

Standard library only: the weekly GitHub site check runs with nothing installed.
"""
from __future__ import annotations

RULE = "page-refs-v1"

# HTML's "ASCII whitespace" (what srcset and attribute values split on).
_WS = " \t\n\x0c\r"

# The Referrer Policy tokens a browser knows (Referrer Policy spec), and the two that send a
# page's full address to other sites (the same list header_once uses for the header).
REFERRER_POLICIES = (
    "no-referrer", "no-referrer-when-downgrade", "same-origin", "origin", "strict-origin",
    "origin-when-cross-origin", "strict-origin-when-cross-origin", "unsafe-url",
)
LEAKY_REFERRER = ("unsafe-url", "no-referrer-when-downgrade")
# HTML: <meta name="referrer"> also takes four legacy words.
META_REFERRER_LEGACY = {
    "never": "no-referrer", "default": "strict-origin-when-cross-origin",
    "always": "unsafe-url", "origin-when-crossorigin": "origin-when-cross-origin",
}
# Elements whose `referrerpolicy` attribute changes the policy for the request they make.
REFERRERPOLICY_TAGS = ("a", "area", "img", "iframe", "link", "script")

# <meta http-equiv> values: refused, or ignored by browsers (only a note).
REFUSED_HTTP_EQUIV = {
    "refresh": "reloads or leaves the page on its own (redirects belong in netlify.toml)",
    "content-security-policy": "is enforced as well as _headers' policy, so it can block what "
                               "this check approved (the policy lives in _headers only)",
    "content-security-policy-report-only": "is ignored by browsers in a page (the policy lives in "
                                           "_headers only)",
    "set-cookie": "is ignored by browsers, and this site sets no cookies",
}
IGNORED_HTTP_EQUIV = (
    "strict-transport-security", "x-frame-options", "x-content-type-options",
    "referrer-policy", "permissions-policy",
)

# <link rel=preload as=...>: the CSP directive a browser checks for each destination.
PRELOAD_AS = {
    "script": "script-src", "style": "style-src", "image": "img-src", "font": "font-src",
    "fetch": "connect-src", "audio": "media-src", "video": "media-src", "track": "media-src",
    "document": "frame-src", "object": "object-src", "embed": "object-src",
    "manifest": "manifest-src", "worker": "script-src", "sharedworker": "script-src",
    "serviceworker": "script-src",
}
# Attributes whose value is one address a `javascript:` URL would run from.
_URL_ATTRS = ("href", "src", "action", "formaction", "data", "xlink:href")


def scheme_of(value: str) -> str:
    """The scheme a browser's URL parser reads from an attribute value, lowercased, or "".
    It strips leading and trailing C0 controls and spaces and drops every tab and newline,
    so `" java\\tscript:x"` is `javascript`."""
    text = value.strip("".join(chr(c) for c in range(0x21)))
    text = text.replace("\t", "").replace("\n", "").replace("\r", "")
    head, sep, _ = text.partition(":")
    if not sep or not head or not head[0].isascii() or not head[0].isalpha():
        return ""
    if not all(c.isascii() and (c.isalnum() or c in "+-.") for c in head):
        return ""
    return head.lower()


def parse_srcset(value: str) -> list[str]:
    """The addresses in a `srcset` (HTML's "parse a srcset attribute"): candidates are split
    at commas, but a comma inside an address or a parenthesised descriptor doesn't split."""
    urls: list[str] = []
    pos, end = 0, len(value)
    while True:
        while pos < end and (value[pos] in _WS or value[pos] == ","):
            pos += 1
        if pos >= end:
            return urls
        start = pos
        while pos < end and value[pos] not in _WS:
            pos += 1
        url = value[start:pos]
        if url.endswith(","):
            url = url.rstrip(",")
        else:
            depth = 0
            while pos < end:  # skip the descriptors up to a comma outside parentheses
                c = value[pos]
                if c == "(":
                    depth += 1
                elif c == ")" and depth:
                    depth -= 1
                elif c == "," and not depth:
                    pos += 1
                    break
                pos += 1
        if url:
            urls.append(url)


def meta_referrer_policy(content: str) -> str | None:
    """The policy `<meta name="referrer" content=...>` sets, or None if a browser ignores it."""
    value = content.strip(_WS).lower()
    value = META_REFERRER_LEGACY.get(value, value)
    return value if value in REFERRER_POLICIES else None


def attr_referrer_policy(value: str) -> str | None:
    """The policy a `referrerpolicy` attribute sets (an enumerated attribute: exact token, no
    case; anything else means "use the page's policy"), or None."""
    value = value.lower()
    return value if value in REFERRER_POLICIES else None


class PageReader:
    """Fed each start tag (lowercase name, attributes as {lowercase name: value}) by the site
    check's HTML parser. Collects the extra addresses to check, the page's own problems, and
    how many inline scripts the CSP must allow."""

    def __init__(self) -> None:
        self.refs: list[tuple[str, str, str]] = []  # (CSP directive or "link", address, where)
        self.problems: list[str] = []  # fails
        self.notes: list[str] = []
        self.inline_scripts = 0

    def start(self, tag: str, a: dict[str, str]) -> None:
        handlers = sorted(name for name in a if name.startswith("on") and len(name) > 2)
        if handlers:
            self.inline_scripts += 1
        if any(scheme_of(a[name]) == "javascript" for name in _URL_ATTRS if name in a):
            self.inline_scripts += 1
        if tag == "base":
            what = ", ".join(f'{k}="{a[k]}"' for k in ("href", "target") if k in a) or "no attributes"
            self.problems.append(
                f"<base> ({what}): it changes where every relative address and link on the page "
                "goes, and the site, sitemap and forms checks read addresses against the page's own "
                f"address, so pages have no <base> ({RULE})")
        elif tag == "meta":
            self._meta(a)
        if tag in REFERRERPOLICY_TAGS and "referrerpolicy" in a:
            policy = attr_referrer_policy(a["referrerpolicy"])
            if policy in LEAKY_REFERRER:
                target = a.get("href") or a.get("src") or ""
                self.problems.append(
                    f'<{tag} referrerpolicy="{a["referrerpolicy"]}"> {target}: overrides _headers\' '
                    "Referrer-Policy for this request and sends the page's full address to other "
                    f"sites ({RULE})")
        self._addresses(tag, a)

    def _meta(self, a: dict[str, str]) -> None:
        equiv = a.get("http-equiv", "").strip(_WS).lower()
        if equiv in REFUSED_HTTP_EQUIV:
            self.problems.append(f'<meta http-equiv="{a["http-equiv"]}"> {REFUSED_HTTP_EQUIV[equiv]} '
                                 f"({RULE})")
        elif equiv in IGNORED_HTTP_EQUIV:
            self.notes.append(f'<meta http-equiv="{a["http-equiv"]}"> is ignored by browsers; the '
                              f"header that counts is in _headers ({RULE})")
        if a.get("name", "").strip(_WS).lower() == "referrer" and "content" in a:
            policy = meta_referrer_policy(a["content"])
            if policy in LEAKY_REFERRER:
                self.problems.append(
                    f'<meta name="referrer" content="{a["content"]}"> overrides _headers\' '
                    f"Referrer-Policy for the whole page ({policy}) and sends its full address to "
                    f"other sites ({RULE})")

    def _add(self, directive: str, url: str, where: str) -> None:
        if url.strip(_WS):
            self.refs.append((directive, url.strip(_WS), where))

    def _addresses(self, tag: str, a: dict[str, str]) -> None:
        if tag in ("img", "source") and "srcset" in a:
            for url in parse_srcset(a["srcset"]):
                self._add("img-src", url, f"<{tag} srcset>")
        if tag == "video" and "poster" in a:
            self._add("img-src", a["poster"], "<video poster>")
        if tag == "track" and "src" in a:
            self._add("media-src", a["src"], "<track>")
        if tag == "object" and "data" in a:
            self._add("object-src", a["data"], "<object data>")
        if tag == "embed" and "src" in a:
            self._add("object-src", a["src"], "<embed>")
        if tag in ("button", "input") and a.get("formaction", "").strip(_WS):
            if scheme_of(a["formaction"]) != "javascript":
                self._add("form-action", a["formaction"], f"<{tag} formaction>")
        if tag in ("a", "area") and "ping" in a:
            for url in a["ping"].split():
                self._add("connect-src", url, f"<{tag} ping>")
        if tag == "area" and a.get("href"):
            self._add("link", a["href"], "<area>")
        if tag == "image":  # SVG <image>
            url = a.get("href") or a.get("xlink:href") or ""
            self._add("img-src", url, "<image> (SVG)")
        if tag == "link":
            self._link(a)

    def _link(self, a: dict[str, str]) -> None:
        rel = set(a.get("rel", "").lower().split())
        href = a.get("href", "")
        if "preload" in rel:
            kind = a.get("as", "").strip(_WS).lower()
            directive = PRELOAD_AS.get(kind, "default-src")
            self._add(directive, href, f'<link rel=preload as="{kind}">')
            if kind == "image" and "imagesrcset" in a:
                for url in parse_srcset(a["imagesrcset"]):
                    self._add("img-src", url, "<link imagesrcset>")
        elif "modulepreload" in rel:
            self._add("script-src", href, "<link rel=modulepreload>")
        elif "prefetch" in rel:
            self._add("default-src", href, "<link rel=prefetch>")
