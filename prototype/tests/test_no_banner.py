"""No software name in replies (`no-banner-v1`, code audit hundred-and-sixty-seventh pass).

Shown on 0.5.273: every reply from `python -m app.serve`, the app's own and uvicorn's own
400s alike, carried `server: uvicorn`, added by uvicorn after the app built the reply.
Now `python -m app.serve` runs uvicorn with `server_header=False`; `Date` stays.
"""
from __future__ import annotations

import socket
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from app import no_banner, serve, slow_client
from tests.test_input_limits import SUBMITTER, make
from tests.test_slow_client import _start, _stop, connect, free_port

PROTO = Path(__file__).resolve().parents[1]

# Each a request no token is needed to send, and the reply it gets.
REQUESTS: dict[str, bytes] = {
    "HEAD /health (200)": b"HEAD /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
    "GET /health (200)": b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
    "unknown path (404)": b"GET /nope HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
    "no token (403)": (b"GET /v1/operator/health HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                       b"Connection: close\r\n\r\n"),
    "bad body (422)": (b"POST /v1/jobs HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n"
                       b"Content-Type: application/json\r\nX-Submitter-Token: "
                       + SUBMITTER.encode() + b"\r\nContent-Length: 2\r\n\r\n{}"),
    "a guard's refusal (400)": (b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                                b"Upgrade: websocket\r\nConnection: Upgrade\r\n\r\n"),
    "uvicorn's own 400": b"NOT A REQUEST\r\n\r\n",
}


def reply_head(port: int, request: bytes) -> tuple[int, list[tuple[str, str]]]:
    """Status and header lines of the reply to `request` (read until closed)."""
    with connect(port) as conn:
        conn.sendall(request)
        conn.settimeout(5)
        raw = b""
        try:
            while b"\r\n\r\n" not in raw and (chunk := conn.recv(65536)):
                raw += chunk
        except (socket.timeout, ConnectionResetError):
            pass
    head = raw.split(b"\r\n\r\n", 1)[0].decode("latin-1").split("\r\n")
    assert head and head[0].startswith("HTTP/1.1 "), raw
    headers = [tuple(part.strip() for part in line.split(":", 1)) for line in head[1:]]
    return int(head[0].split(" ", 2)[1]), headers  # type: ignore[return-value]


def _thread_server(tmp_path: Path, http: str, **options: object
                   ) -> Iterator[int]:
    import threading
    client = make(tmp_path)
    port = free_port()
    srv = uvicorn.Server(uvicorn.Config(client.app, host="127.0.0.1", port=port,
                                        log_level="error", http=http, ws="none", **options))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.02)
    try:
        yield port
    finally:
        srv.should_exit = True
        srv.force_exit = True
        thread.join(timeout=15)


# -- the rule on its own ----------------------------------------------------------------------

def test_the_option_turns_uvicorns_banner_off() -> None:
    assert no_banner.RULE == "no-banner-v1"
    assert no_banner.UVICORN_OPTIONS == {"server_header": False}
    assert uvicorn.Config("app.main:app", **no_banner.UVICORN_OPTIONS).server_header is False
    assert uvicorn.Config("app.main:app").server_header is True  # uvicorn's default


@pytest.mark.parametrize("headers,expected", [
    ([], []),
    ([(b"server", b"uvicorn")], ["uvicorn"]),
    ([("Server", "nginx/1.27")], ["nginx/1.27"]),
    ([(b"SERVER", b"x"), (b"date", b"y"), (b"server", b"z")], ["x", "z"]),
    ([(b"x-server", b"no"), (b"servers", b"no")], []),
])
def test_banners_finds_every_server_line_in_any_case(headers: list, expected: list) -> None:
    assert no_banner.banners(headers) == expected


def test_serve_passes_the_option_to_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    try:
        assert serve.main(["--port", "8124"]) == 0
    finally:
        slow_client.uninstall()
    assert seen["server_header"] is False
    for name, value in no_banner.UVICORN_OPTIONS.items():
        assert seen[name] == value


# -- the finding, kept as a record: uvicorn's default names itself on every reply -------------

@pytest.fixture(params=["h11", "httptools"])
def default_server(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[int]:
    yield from _thread_server(tmp_path, request.param)


@pytest.mark.parametrize("what", ["HEAD /health (200)", "unknown path (404)",
                                  "no token (403)", "a guard's refusal (400)"])
def test_uvicorns_default_says_server_uvicorn(default_server: int, what: str) -> None:
    _, headers = reply_head(default_server, REQUESTS[what])
    assert no_banner.banners(headers) == ["uvicorn"], headers


def test_httptools_own_400_says_server_uvicorn_too(tmp_path: Path) -> None:
    """uvicorn's httptools reader adds the banner even to its own "Invalid HTTP request"
    reply (its h11 reader sends that one with no Server or Date line at all)."""
    for port in _thread_server(tmp_path, "httptools"):
        _, headers = reply_head(port, REQUESTS["uvicorn's own 400"])
        assert no_banner.banners(headers) == ["uvicorn"], headers


def _date_expected(what: str) -> bool:
    # uvicorn's h11 reader writes its own 400 with only Content-Type and Connection.
    return what != "uvicorn's own 400"


# -- with the option, under both of uvicorn's readers ------------------------------------------

@pytest.fixture(params=["h11", "httptools"])
def quiet_server(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[int]:
    yield from _thread_server(tmp_path, request.param, **no_banner.UVICORN_OPTIONS)


@pytest.mark.parametrize("what", sorted(REQUESTS))
def test_no_reply_names_the_software(quiet_server: int, what: str) -> None:
    code, headers = reply_head(quiet_server, REQUESTS[what])
    assert code in (200, 400, 403, 404, 422), (code, headers)
    assert no_banner.banners(headers) == [], headers
    if _date_expected(what):
        assert [v for n, v in headers if n.lower() == "date"], headers  # RFC 9110 6.6.1


# -- the real command, end to end -------------------------------------------------------------

def test_python_m_app_serve_replies_name_no_software(tmp_path: Path) -> None:
    proc, port, log = _start(["-m", "app.serve", "--port", "{port}"], tmp_path,
                             SUBMITTER_TOKEN=SUBMITTER)
    try:
        seen = {what: reply_head(port, request) for what, request in REQUESTS.items()}
    finally:
        _stop(proc, 15)
    expected = {"HEAD /health (200)": 200, "GET /health (200)": 200,
                "unknown path (404)": 404, "no token (403)": 403, "bad body (422)": 422,
                "a guard's refusal (400)": 400, "uvicorn's own 400": 400}
    assert {what: code for what, (code, _) in seen.items()} == expected, log.read_text()
    for what, (_, headers) in seen.items():
        assert no_banner.banners(headers) == [], (what, headers)
        if _date_expected(what):
            assert [v for n, v in headers if n.lower() == "date"], (what, headers)
        # The app's own reply headers are still there (nothing else changed).
        if what != "uvicorn's own 400":
            assert ("cache-control", "no-store") in [(n.lower(), v) for n, v in headers], what


def test_the_docs_never_tell_anyone_to_read_the_server_header() -> None:
    """The worker and tools never needed the banner; keep it that way."""
    for path in (PROTO / "app").glob("*.py"):
        if path.name == "no_banner.py":
            continue
        text = path.read_text(encoding="utf-8")
        assert 'headers["server"]' not in text.lower() and ".headers.get(\"server\"" not in text.lower(), path
