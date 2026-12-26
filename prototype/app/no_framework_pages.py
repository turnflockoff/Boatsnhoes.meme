"""No pages the coordinator didn't write (`no-framework-pages-v1`, code audit
hundred-and-sixty-first pass).

Found on 0.5.267 with a real Chromium against the real `python -m app.serve` coordinator:
FastAPI adds four routes of its own unless told not to, and the coordinator never told it.

  GET /docs                  Swagger UI: an interactive page with a form field for
                             `X-Operator-Token` on every operator route and for a rig's
                             `Authorization` key on the worker routes
  GET /docs/oauth2-redirect  a helper page for that one
  GET /redoc                 a second documentation page
  GET /openapi.json          a machine-readable map of every route and parameter

The two pages load their code from outside: `swagger-ui-dist@5/swagger-ui-bundle.js` and
`redoc@2/.../redoc.standalone.js` from cdn.jsdelivr.net (a floating major version, with no
integrity check), plus fonts from Google and an icon from fastapi.tiangolo.com, each told the
coordinator's address in the `Referer`. That code runs *as the coordinator's own page*, so
`browser-guard-v1` treats its requests as the coordinator's (`Sec-Fetch-Site: same-origin`)
and lets them through, and it can read every reply. The prototype README even pointed the
operator at http://127.0.0.1:8000/docs.

The probe swapped the CDN file for a stand-in (what a hijacked package release or CDN would
serve). Opening /docs, the stand-in read the ledger, mapped all 18 routes from
/openapi.json, and copied the operator token the moment the page sent it, exactly what the
"Try it out" button does after you type the token into its form; the request itself got 200.

Now:

- The app is built with `OPTIONS` (all four switched off), so those paths are a plain 404
  like any unknown path. Nothing in the project used them.
- `ROUTES` is the full list of routes the coordinator serves. `create_app` stops with an
  error if the app has any other route (`check`), so a framework upgrade that adds a page,
  or a new route nobody listed here, fails the tests instead of going live unnoticed.
- Every reply also says `Content-Security-Policy: default-src 'none'; frame-ancestors 'none';
  base-uri 'none'; form-action 'none'` and `Referrer-Policy: no-referrer` (added to
  `reply_headers.HEADERS`): if a browser ever does show a coordinator reply as a page, it may
  load, run, frame or send nothing from it.
- Since 0.5.273 (`head-v1`, app/head_too.py) each GET route also answers HEAD (the same
  code, no body); `ALLOWED` lists those beside `ROUTES`, and HEAD anywhere else stops
  the app from starting.
- `python -m app.no_framework_pages` prints the route list, with who may call each one,
  with no server and no browser. It replaces the docs page.

Honest limits: this is about pages the coordinator serves. A browser open on the same machine
can still send requests (that is `browser-guard-v1`), and a program already on the machine can
send anything. The JSON replies were never run as code by a browser (`nosniff` and a JSON
type), so the new headers are a second lock, not the fix.

Standard library only.
"""
from __future__ import annotations

import sys
from typing import Any

RULE = "no-framework-pages-v1"

# What `FastAPI(...)` is built with: none of the framework's own pages.
OPTIONS: dict[str, None] = {
    "docs_url": None,
    "redoc_url": None,
    "openapi_url": None,
    "swagger_ui_oauth2_redirect_url": None,
}

# The framework's own paths, for the tests and the error message.
FRAMEWORK_PATHS = ("/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json")

# Every route the coordinator serves: (method, path, who may call it).
ROUTES: tuple[tuple[str, str, str], ...] = (
    ("GET", "/health", "anyone (says only up or down)"),
    ("GET", "/v1/coordinator/key", "anyone (the public signing key)"),
    ("GET", "/v1/ledger", "anyone (delayed public view); operator token: live view"),
    ("GET", "/v1/jobs/{job_id}", "anyone (public job page)"),
    ("POST", "/v1/workers/register", "a rig: one-time enrollment code, or its own key"),
    ("POST", "/v1/jobs/next", "a rig: its own key"),
    ("POST", "/v1/jobs/{job_id}/submit", "a rig: its own key"),
    ("POST", "/v1/jobs", "operator token or submitter token"),
    ("POST", "/v1/challenges", "operator token"),
    ("POST", "/v1/enrollments", "operator token"),
    ("POST", "/v1/workers/{worker_id}/revoke", "operator token"),
    ("POST", "/v1/operator/pause", "operator token"),
    ("GET", "/v1/operator/health", "operator token"),
    ("GET", "/v1/operator/review", "operator token"),
    ("GET", "/v1/operator/vouches", "operator token"),
    ("GET", "/v1/audits", "operator token"),
    ("GET", "/v1/workers/{worker_id}/trust", "operator token"),
    ("GET", "/v1/rewards/report", "operator token"),
)

# `head-v1` (app/head_too.py, 0.5.273): every GET route answers HEAD too (the same code, no
# body), and no other route does.
ALLOWED: frozenset[tuple[str, str]] = frozenset(
    [(m, p) for m, p, _ in ROUTES] + [("HEAD", p) for m, p, _ in ROUTES if m == "GET"])

# Added to every reply by `reply_headers` (names lower-case, as ASGI carries them).
CSP = b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"content-security-policy", CSP),
    (b"referrer-policy", b"no-referrer"),
)


def served(app: Any) -> set[tuple[str, str]]:
    """(method, path) for every route `app` answers; a route with no method list (a mount, a
    WebSocket route) counts as ("*", path)."""
    out: set[tuple[str, str]] = set()
    for route in getattr(app, "routes", []):
        path = getattr(route, "path", repr(route))
        methods = getattr(route, "methods", None)
        if not methods:
            out.add(("*", path))
            continue
        for method in methods:
            out.add((str(method).upper(), path))
    return out


def unexpected(app: Any) -> list[tuple[str, str]]:
    """Routes `app` serves that aren't in ROUTES, sorted."""
    return sorted(served(app) - ALLOWED)


def check(app: Any) -> None:
    """Stop (RuntimeError) if `app` serves any route not in ROUTES."""
    extra = unexpected(app)
    if extra:
        listed = ", ".join(f"{m} {p}" for m, p in extra)
        raise RuntimeError(f"{RULE}: the app serves routes that aren't in "
                           f"app/no_framework_pages.py ROUTES: {listed}. A route the "
                           "framework added must be switched off; a new route of ours "
                           "must be listed there.")


def route_table() -> str:
    width = max(len(m) for m, _, _ in ROUTES)
    pwidth = max(len(p) for _, p, _ in ROUTES)
    lines = [f"{m:<{width}}  {p:<{pwidth}}  {who}" for m, p, who in ROUTES]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in ("-h", "--help"):
        print("usage: python -m app.no_framework_pages\n\n"
              "Prints every route the coordinator serves and who may call it. Needs no server,\n"
              "no browser and none of the project's packages.")
        return 0
    if args:
        print(f"unknown argument: {args[0]!r} (try --help)", file=sys.stderr)
        return 2
    print(route_table())
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
