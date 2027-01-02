"""A refusal sent before the body was asked for closes the connection (`expect-close-v1`,
code audit 162nd pass, 0.5.269).

Shown on 0.5.268 with raw sockets against the real coordinator (`GuardedH11Protocol` and
uvicorn's httptools reader): a request with `Expect: 100-continue` refused before anything
read its body (ambiguous query 400, browser guard 403, rate limit 429) got its final reply
with no `100 Continue` and no `Connection: close`, and the connection stayed open. A client
that then left the body out, as RFC 9110 10.1.1 allows, and sent two `GET /health` got only
one answer: the coordinator read the first as the refused request's body.
"""
from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol

from app import expect_close, reply_headers, slow_client
from app.slow_client import GuardedH11Protocol, Limits
from tests.test_input_limits import SUBMITTER, make
from tests.test_slow_client import after, connect, run_server

HEALTH = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
JOB = b'{"task_type":"demo:sha256","payload":"hi"}'
WEB_PAGE = b"Sec-Fetch-Site: cross-site\r\nOrigin: https://evil.example\r\n"


def head(path: bytes = b"/v1/jobs", length: int = len(HEALTH), extra: bytes = b"",
         expect: bytes | None = b"100-continue") -> bytes:
    return (b"POST " + path + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\n" + extra
            + (b"Expect: " + expect + b"\r\n" if expect is not None else b"")
            + b"Content-Length: %d\r\n\r\n" % length)


@pytest.fixture(autouse=True)
def _guard_off_after() -> Iterator[None]:
    yield
    slow_client.uninstall()


# -- the rule on its own ----------------------------------------------------------------------

def run(app: object, scope: dict, body: bytes = b"") -> list[dict]:
    sent: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: dict) -> None:
        sent.append(message)

    asyncio.run(expect_close.ExpectClose(app)(scope, receive, send))  # type: ignore[arg-type]
    return sent


def reply_app(read_body: bool, headers: list[tuple[bytes, bytes]] | None = None):
    async def app(scope, receive, send) -> None:
        if read_body:
            await receive()
        await send({"type": "http.response.start", "status": 400, "headers": headers or []})
        await send({"type": "http.response.body", "body": b"{}"})
    return app


def scope(headers: list[tuple[bytes, bytes]]) -> dict:
    return {"type": "http", "method": "POST", "headers": headers}


def connection_headers(sent: list[dict]) -> list[bytes]:
    return [v for n, v in sent[0]["headers"] if bytes(n).lower() == b"connection"]


@pytest.mark.parametrize("value", [b"100-continue", b"100-Continue", b"100-CONTINUE",
                                   b"something-else", b""])
def test_a_reply_before_the_body_was_asked_for_closes(value: bytes) -> None:
    sent = run(reply_app(read_body=False), scope([(b"expect", value)]))
    assert connection_headers(sent) == [b"close"]


def test_the_header_name_is_matched_whatever_its_case() -> None:
    sent = run(reply_app(read_body=False), scope([(b"Expect", b"100-continue")]))
    assert connection_headers(sent) == [b"close"]


def test_a_reply_after_the_body_was_asked_for_is_left_alone() -> None:
    sent = run(reply_app(read_body=True), scope([(b"expect", b"100-continue")]))
    assert connection_headers(sent) == []


def test_a_request_without_expect_is_left_alone() -> None:
    sent = run(reply_app(read_body=False), scope([(b"content-length", b"5")]))
    assert connection_headers(sent) == []


def test_any_other_connection_header_is_replaced_by_one_close() -> None:
    app = reply_app(False, [(b"Connection", b"keep-alive"), (b"connection", b"close"),
                            (b"x-other", b"1")])
    sent = run(app, scope([(b"expect", b"100-continue")]))
    assert connection_headers(sent) == [b"close"]
    assert (b"x-other", b"1") in sent[0]["headers"]


def test_the_body_part_of_the_reply_is_passed_on_unchanged() -> None:
    sent = run(reply_app(read_body=False), scope([(b"expect", b"100-continue")]))
    assert sent[1] == {"type": "http.response.body", "body": b"{}"}


def test_non_http_scopes_pass_straight_through() -> None:
    seen: list[str] = []

    async def app(scope, receive, send) -> None:
        seen.append(scope["type"])

    asyncio.run(expect_close.ExpectClose(app)({"type": "lifespan"}, None, None))  # type: ignore
    assert seen == ["lifespan"]


def test_a_scope_without_headers_does_not_crash() -> None:
    assert expect_close.expects({"type": "http"}) is False


# -- through the app --------------------------------------------------------------------------

def test_the_app_is_wrapped_just_inside_no_store(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.get("/health?x=1;y", headers={"Expect": "100-continue"})
    assert r.status_code == 400
    assert r.headers.get("connection") == "close"
    assert r.headers.get("cache-control") == "no-store"  # no-store-v1 still wraps it
    assert isinstance(client.app.middleware_stack, reply_headers.NoStore)
    assert isinstance(client.app.middleware_stack.app, expect_close.ExpectClose)
    assert client.app.state.expect_close is client.app.middleware_stack.app


def test_a_refused_web_page_request_with_expect_closes(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=JOB,
                    headers={"Content-Type": "application/json", "Expect": "100-continue",
                             "Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"})
    assert r.status_code == 403
    assert r.headers.get("connection") == "close"


def test_the_same_refusal_without_expect_stays_open(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.get("/health?x=1;y")
    assert r.status_code == 400
    assert "connection" not in r.headers


def test_an_honest_submission_with_expect_is_accepted_and_kept_open(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=JOB,
                    headers={"Content-Type": "application/json", "Expect": "100-continue",
                             "X-Submitter-Token": SUBMITTER})
    assert r.status_code in (200, 201), r.text
    assert "connection" not in r.headers


def test_wrapping_composes_with_no_store_in_either_order(tmp_path: Path) -> None:
    from fastapi import FastAPI

    for order in ((reply_headers.wrap, expect_close.wrap),
                  (expect_close.wrap, reply_headers.wrap)):
        app = FastAPI()

        @app.get("/x")
        def x() -> dict:
            return {}

        for w in order:
            w(app)
        from fastapi.testclient import TestClient
        r = TestClient(app).get("/x", headers={"Expect": "100-continue"})
        assert r.headers.get("connection") == "close"
        assert r.headers.get("cache-control") == "no-store"


# -- on real servers, with both of uvicorn's readers -------------------------------------------

READERS = {"guarded-h11": (GuardedH11Protocol,
                           Limits(request_seconds=3.0, max_connections=64, max_per_address=8)),
           "h11": (H11Protocol, None), "httptools": (HttpToolsProtocol, None)}


@pytest.fixture(params=sorted(READERS))
def server(request, tmp_path: Path) -> Iterator[int]:
    proto, limits = READERS[request.param]
    client = make(tmp_path, per_minute=3)
    srv, thread, port = run_server(client.app, limits, http=proto)
    try:
        yield port
    finally:
        srv.should_exit = True
        thread.join(timeout=15)


def leave_body_out(port: int, request_head: bytes) -> tuple[bytes, bytes | None]:
    """Send a head with Expect, take the final reply, then (as the RFC allows) leave the body
    out and send two GET /health on the same connection."""
    with connect(port) as conn:
        conn.sendall(request_head)
        first = after(conn, 0.8) or b""
        try:
            conn.sendall(HEALTH + HEALTH)
            rest = after(conn, 1.0)
        except OSError:
            rest = b""
        return first, rest


@pytest.mark.parametrize("request_head", [
    head(b"/v1/jobs?x=1;y"),           # plain-query-v1, 400
    head(extra=WEB_PAGE),              # browser-guard-v1, 403
], ids=["ambiguous-query", "web-page"])
def test_an_early_refusal_closes_so_no_request_is_swallowed(server: int,
                                                            request_head: bytes) -> None:
    first, rest = leave_body_out(server, request_head)
    assert b"100 Continue" not in first
    reply_head = first.split(b"\r\n\r\n")[0].lower()
    assert reply_head.split(b" ")[1] in (b"400", b"403")
    assert b"connection: close" in reply_head
    # Closed: nothing was read as the refused request's body, nothing answered after it.
    assert rest in (b"", None) or b"HTTP/1.1" not in rest
    assert rest != None  # noqa: E711 (not still open and silent)


def test_a_rate_limited_request_with_expect_closes(server: int) -> None:
    key = b"GET /v1/coordinator/key HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"  # /health isn't counted
    for _ in range(3):
        with connect(server) as conn:
            conn.sendall(key)
            after(conn, 0.3)
    first, rest = leave_body_out(server, head(b"/v1/jobs"))
    reply_head = first.split(b"\r\n\r\n")[0].lower()
    assert reply_head.split(b" ")[1] == b"429", first
    assert b"connection: close" in reply_head
    assert not rest or b"HTTP/1.1" not in rest


def test_a_route_that_asks_for_the_body_still_gets_100_continue(server: int) -> None:
    """The ordinary case: the body is asked for, `100 Continue` goes out, the client sends it,
    and the connection is reused for the next request."""
    with connect(server) as conn:
        conn.sendall(head(b"/v1/jobs", len(JOB), b"X-Submitter-Token: " + SUBMITTER.encode()
                          + b"\r\n"))
        assert (after(conn, 0.8) or b"").startswith(b"HTTP/1.1 100 Continue")
        conn.sendall(JOB)
        final = after(conn, 0.8) or b""
        assert final.split(b" ")[1] in (b"200", b"201"), final
        assert b"connection: close" not in final.lower()
        conn.sendall(HEALTH)
        assert (after(conn, 0.8) or b"").startswith(b"HTTP/1.1 200")


def test_without_expect_the_body_is_still_read_and_thrown_away(server: int) -> None:
    """No Expect: the client has already committed to sending the body, so the server reads
    and drops it (no-get-body-v1's standing test) and the connection stays usable."""
    with connect(server) as conn:
        conn.sendall(head(b"/v1/jobs?x=1;y", len(HEALTH), expect=None) + HEALTH + HEALTH)
        out = after(conn, 1.0) or b""
    assert out.split(b" ")[1] == b"400"
    assert out.count(b"HTTP/1.1 200") == 1  # the first GET was the body, as declared


@pytest.mark.skipif(shutil.which("curl") is None, reason="curl not installed")
def test_real_curl_with_a_long_body_and_expect_works(server: int) -> None:
    """curl adds Expect: 100-continue by itself for long bodies (curl 7.x over 1 KB); forced
    here so the test doesn't depend on the curl version."""
    body = b'{"task_type":"demo:sha256","payload":"' + b"x" * 4000 + b'"}'
    out = subprocess.run(
        ["curl", "-sS", "--max-time", "10", "-o", "/dev/null", "-w", "%{http_code}",
         "-H", "Content-Type: application/json", "-H", "Expect: 100-continue",
         "-H", f"X-Submitter-Token: {SUBMITTER}", "--data-binary", "@-",
         f"http://127.0.0.1:{server}/v1/jobs"],
        input=body, capture_output=True, timeout=20)
    assert out.stdout.decode() in ("200", "201"), (out.stdout, out.stderr)


@pytest.mark.skipif(shutil.which("curl") is None, reason="curl not installed")
def test_real_curl_refused_early_with_expect_gets_its_reply_quickly(server: int) -> None:
    body = b'{"task_type":"demo:sha256","payload":"' + b"x" * 4000 + b'"}'
    out = subprocess.run(
        ["curl", "-sS", "--max-time", "10", "-o", "/dev/null", "-w", "%{http_code}",
         "-H", "Content-Type: application/json", "-H", "Expect: 100-continue",
         "--data-binary", "@-", f"http://127.0.0.1:{server}/v1/jobs?x=1;y"],
        input=body, capture_output=True, timeout=20)
    assert out.stdout.decode() == "400", (out.stdout, out.stderr)
