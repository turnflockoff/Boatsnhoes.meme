"""Every coordinator reply says "don't keep a copy" (`no-store-v1`, code audit
hundred-and-fifty-sixth pass; see app/reply_headers.py).

Found on 0.5.262: with a real nginx caching proxy in front of the real coordinator
(`proxy_cache_valid 200 1m;`), the operator's `GET /v1/operator/health` and live
`GET /v1/ledger` were kept by the cache, and the next request for the same address with no
token got the operator's reply (`X-Cache: HIT`). These tests check every reply carries
`Cache-Control: no-store` (and `X-Content-Type-Options: nosniff`) exactly once, whatever made
it, and run the nginx case itself when nginx is installed.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import reply_headers
from tests.auth_helpers import OP, OPERATOR
from tests.test_input_limits import SUBMITTER, join, make

WANT = {"cache-control": "no-store", "x-content-type-options": "nosniff"}


def assert_no_store(response: httpx.Response) -> None:
    for name, value in WANT.items():
        assert response.headers.get_list(name) == [value], (
            response.status_code, response.request.url.path, name,
            response.headers.get_list(name))


# -- the helper on its own --------------------------------------------------------------------

def test_headers_are_added_once() -> None:
    got = reply_headers.with_headers([(b"content-type", b"application/json")])
    assert got == [(b"content-type", b"application/json"), *reply_headers.HEADERS]


def test_a_header_of_ours_set_inside_is_replaced_not_doubled() -> None:
    got = reply_headers.with_headers([(b"Cache-Control", b"max-age=600"),
                                      (b"cache-control", b"public"),
                                      (b"X-Content-Type-Options", b"sniff"),
                                      (b"x-request-id", b"abc")])
    assert got == [(b"x-request-id", b"abc"), *reply_headers.HEADERS]


def test_no_headers_at_all() -> None:
    assert reply_headers.with_headers(None) == list(reply_headers.HEADERS)
    assert reply_headers.with_headers([]) == list(reply_headers.HEADERS)


def test_only_http_replies_are_touched() -> None:
    import asyncio

    seen: list[dict] = []

    async def inner(scope, receive, send) -> None:
        await send({"type": "lifespan.startup.complete"})

    async def send(message) -> None:
        seen.append(message)

    asyncio.run(reply_headers.NoStore(inner)({"type": "lifespan"}, None, send))
    assert seen == [{"type": "lifespan.startup.complete"}]


def test_body_messages_pass_unchanged() -> None:
    import asyncio

    seen: list[dict] = []

    async def inner(scope, receive, send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    async def send(message) -> None:
        seen.append(message)

    asyncio.run(reply_headers.NoStore(inner)({"type": "http"}, None, send))
    assert seen[0]["headers"] == list(reply_headers.HEADERS)
    assert seen[1] == {"type": "http.response.body", "body": b"{}"}


# -- through the app -------------------------------------------------------------------------

def concrete(path: str) -> str:
    return (path.replace("{job_id}", "job-does-not-exist")
            .replace("{worker_id}", "wk-a"))


def test_the_wrapper_is_outside_everything(tmp_path: Path) -> None:
    client = make(tmp_path)
    client.get("/health")
    assert isinstance(client.app.middleware_stack, reply_headers.NoStore)


def test_every_route_without_a_token(tmp_path: Path) -> None:
    client = make(tmp_path)
    routes = [r for r in client.app.routes if isinstance(r, APIRoute)]
    assert len(routes) >= 18
    for route in routes:
        for method in route.methods:
            response = client.request(method, concrete(route.path),
                                      json={} if method == "POST" else None)
            assert_no_store(response)


def test_every_get_route_with_the_operator_token(tmp_path: Path) -> None:
    client = make(tmp_path)
    for route in client.app.routes:
        if isinstance(route, APIRoute) and "GET" in route.methods:
            assert_no_store(client.get(concrete(route.path), headers=OP))


def test_the_operator_views_found_in_the_cache(tmp_path: Path) -> None:
    client = make(tmp_path)
    for path in ("/v1/operator/health", "/v1/ledger", "/v1/operator/review",
                 "/v1/operator/vouches", "/v1/audits"):
        response = client.get(path, headers=OP)
        assert response.status_code == 200, (path, response.text)
        assert_no_store(response)


def test_one_time_replies(tmp_path: Path) -> None:
    client = make(tmp_path)
    enrolled = client.post("/v1/enrollments", json={"owner": "alice"}, headers=OP)
    assert enrolled.status_code == 200, enrolled.text
    assert "enrollment_code" in enrolled.json()
    assert_no_store(enrolled)
    registered = client.post("/v1/workers/register",
                             json={"worker_id": "wk-a",
                                   "enrollment_code": enrolled.json()["enrollment_code"]})
    assert registered.status_code == 200, registered.text
    assert "worker_key" in registered.json()
    assert_no_store(registered)


def test_a_rigs_own_replies(tmp_path: Path) -> None:
    client = make(tmp_path)
    queued = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": "x"},
                         headers={"X-Submitter-Token": SUBMITTER})
    assert queued.status_code == 200, queued.text
    assert_no_store(queued)
    rig = join(client)
    leased = client.post("/v1/jobs/next", params={"worker_id": "wk-a"}, headers=rig)
    assert leased.status_code == 200, leased.text
    assert_no_store(leased)
    assert_no_store(client.post("/v1/jobs/next", params={"worker_id": "wk-a"}, headers=rig))


@pytest.mark.parametrize("method,path,kwargs,status", [
    ("GET", "/v1%2Fledger", {}, 400),                                   # plain-path-v1
    ("GET", "/v1/ledger?limit=010", {}, 422),                           # plain-query-v1
    ("POST", "/v1/jobs", {"content": b"{}",
                          "headers": {"Content-Type": "text/plain"}}, 415),  # plain-type-v1
    ("POST", "/v1/jobs", {"content": b"{}",
                          "headers": {"Content-Type": "application/json",
                                      "Content-Encoding": "gzip"}}, 415),  # plain-coding-v1
    ("POST", "/v1/jobs", {"content": b"{}",
                          "headers": {"Content-Type": "application/json",
                                      "Content-Range": "bytes 0-1/9"}}, 400),  # whole-body-v1
    ("POST", "/v1/jobs", {"content": b"{}",
                          "headers": {"Content-Type": "application/json",
                                      "Expect": "foo"}}, 417),  # plain-expect-v1
    ("GET", "/no/such/page", {}, 404),
    ("DELETE", "/v1/ledger", {}, 405),
    ("POST", "/v1/jobs", {"json": {"task_type": "demo:sha256", "payload": "x",
                                   "reward_point": 5},
                          "headers": {"X-Submitter-Token": SUBMITTER}}, 422),  # plain-fields-v1
    ("GET", "/v1/operator/health", {"headers": {"X-Operator-Token": "wrong-" + OPERATOR}}, 403),
    ("GET", "/v1/ledger", {"headers": {"Origin": "https://evil.example"}}, 403),  # browser
])
def test_refusals(tmp_path: Path, method: str, path: str, kwargs: dict, status: int) -> None:
    client = make(tmp_path)
    response = client.request(method, path, **kwargs)
    assert response.status_code == status, response.text
    assert_no_store(response)


def test_a_body_too_big(tmp_path: Path) -> None:
    client = make(tmp_path)
    response = client.post("/v1/jobs", content=b"{" + b" " * 2_000_000 + b"}",
                           headers={"Content-Type": "application/json",
                                    "X-Submitter-Token": SUBMITTER})
    assert response.status_code == 413
    assert_no_store(response)


def test_rate_limited(tmp_path: Path) -> None:
    client = make(tmp_path, per_minute=1)
    statuses = []
    for _ in range(3):
        response = client.get("/v1/ledger")
        statuses.append(response.status_code)
        assert_no_store(response)
    assert 429 in statuses


def test_paused(tmp_path: Path) -> None:
    client = make(tmp_path)
    paused = client.post("/v1/operator/pause", json={"reason": "upkeep"}, headers=OP)
    assert paused.status_code == 200, paused.text
    assert_no_store(paused)
    # enrolling a rig is refused while paused: a 503 with Retry-After
    response = client.post("/v1/enrollments", json={"owner": "bob"}, headers=OP)
    assert response.status_code == 503
    assert response.headers.get("retry-after")
    assert_no_store(response)


def test_the_frameworks_own_500(tmp_path: Path) -> None:
    client = make(tmp_path)

    @client.app.get("/boom-for-test")
    def boom() -> None:
        raise RuntimeError("a bug")

    response = client.get("/boom-for-test")
    assert response.status_code == 500
    assert_no_store(response)


def test_a_route_that_sets_its_own_cache_header_still_says_no_store(tmp_path: Path) -> None:
    client = make(tmp_path)

    @client.app.get("/cacheable-for-test")
    def cacheable() -> JSONResponse:
        return JSONResponse({"ok": True}, headers={"Cache-Control": "public, max-age=600",
                                                   "X-Content-Type-Options": "sniff"})

    response = client.get("/cacheable-for-test")
    assert response.status_code == 200
    assert_no_store(response)


def test_nothing_else_about_a_reply_changes(tmp_path: Path) -> None:
    client = make(tmp_path)
    response = client.get("/health")
    assert response.headers["content-type"] == "application/json"
    assert response.headers.get("x-request-id")
    assert response.json()["status"] in ("ok", "degraded")


# -- a real server, both of uvicorn's parsers ------------------------------------------------

def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.fixture(params=["h11", "httptools"])
def server(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[tuple[int, TestClient]]:
    client = make(tmp_path)
    port = free_port()
    srv = uvicorn.Server(uvicorn.Config(client.app, host="127.0.0.1", port=port,
                                        log_level="error", http=request.param))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.02)
    try:
        yield port, client
    finally:
        srv.should_exit = True
        thread.join(timeout=10)


def raw_head(port: int, request: bytes) -> list[bytes]:
    out = b""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(request)
        try:
            while chunk := conn.recv(65536):
                out += chunk
        except (socket.timeout, ConnectionResetError):
            pass
    return out.split(b"\r\n\r\n", 1)[0].lower().split(b"\r\n")


@pytest.mark.parametrize("target,token", [(b"/v1/operator/health", True),
                                          (b"/v1/ledger", True), (b"/v1/ledger", False),
                                          (b"/v1%2Fledger", False), (b"/nope", False)])
def test_a_real_server(server, target: bytes, token: bool) -> None:
    port, _ = server
    head = raw_head(port, b"GET " + target + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                    + (b"X-Operator-Token: " + OPERATOR.encode() + b"\r\n" if token else b"")
                    + b"Connection: close\r\n\r\n")
    assert head.count(b"cache-control: no-store") == 1, head
    assert head.count(b"x-content-type-options: nosniff") == 1, head
    assert sum(line.startswith(b"cache-control:") for line in head) == 1, head


# -- the finding itself: a caching nginx in front --------------------------------------------

NGINX = shutil.which("nginx") or next(
    (p for p in ("/usr/sbin/nginx", "/usr/local/sbin/nginx") if os.access(p, os.X_OK)), None)


@pytest.fixture
def cached_front(server, tmp_path: Path) -> Iterator[tuple[str, int]]:
    """nginx with the common `proxy_cache_valid 200 1m;` line in front of the real server."""
    if NGINX is None:
        pytest.skip("nginx is not installed")
    up, _ = server
    front = free_port()
    work = tmp_path / "nginx"
    work.mkdir()
    user = "user root;" if os.geteuid() == 0 else ""
    conf = work / "nginx.conf"
    conf.write_text(f"""
{user} daemon off; master_process on; worker_processes 1;
pid {work}/nginx.pid; error_log {work}/error.log;
events {{}}
http {{
  access_log off;
  client_body_temp_path {work}/body; proxy_temp_path {work}/proxy;
  fastcgi_temp_path {work}/fcgi; uwsgi_temp_path {work}/uwsgi; scgi_temp_path {work}/scgi;
  proxy_cache_path {work}/cache keys_zone=api:1m;
  server {{
    listen 127.0.0.1:{front};
    location / {{
      proxy_pass http://127.0.0.1:{up};
      proxy_http_version 1.1;
      proxy_set_header Host 127.0.0.1;
      proxy_cache api;
      proxy_cache_valid 200 1m;
      add_header X-Cache $upstream_cache_status always;
    }}
  }}
}}
""")
    proc = subprocess.Popen([NGINX, "-c", str(conf), "-p", str(work)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                socket.create_connection(("127.0.0.1", front), timeout=0.2).close()
                break
            except OSError:
                assert proc.poll() is None, (work / "error.log").read_text()
                assert time.monotonic() < deadline, "nginx did not start"
                time.sleep(0.05)
        yield f"http://127.0.0.1:{front}", up
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def test_a_cache_in_front_never_hands_the_operators_reply_to_a_stranger(cached_front) -> None:
    front, up = cached_front
    with httpx.Client(trust_env=False, timeout=10) as http:
        operator = http.get(front + "/v1/operator/health", headers=OP)
        assert operator.status_code == 200, operator.text
        assert operator.headers.get("x-cache") != "HIT"
        stranger = http.get(front + "/v1/operator/health")
        assert stranger.status_code == 403, stranger.text[:200]
        assert stranger.headers.get("x-cache") != "HIT"
        assert stranger.content != operator.content


def test_a_cache_in_front_never_hands_the_live_ledger_to_a_stranger(cached_front) -> None:
    front, up = cached_front
    with httpx.Client(trust_env=False, timeout=10) as http:
        operator = http.get(front + "/v1/ledger", headers=OP)
        assert operator.status_code == 200
        assert operator.json()["view"] == "operator-live"
        stranger = http.get(front + "/v1/ledger")
        assert stranger.status_code == 200
        assert stranger.headers.get("x-cache") != "HIT"
        assert stranger.json()["view"] != "operator-live"
        # and the other way round: the operator never gets a stranger's stored copy
        again = http.get(front + "/v1/ledger", headers=OP)
        assert again.headers.get("x-cache") != "HIT"
        assert again.json()["view"] == "operator-live"
