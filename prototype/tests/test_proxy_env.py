"""Proxy settings from the environment never carry a request to this machine, or plain http
(`proxy-env-v1`, code audit ninety-fifth pass; see app/net_route.py).

Shown on 0.5.169 with the real worker: with `http_proxy` set and no `no_proxy`, `--url
http://127.0.0.1:8000` went through the proxy. The proxy answered as the coordinator, the
worker pinned its key as a "first contact on this machine", and sent it the one-time code
and then the worker key in plain text. These tests use real HTTP servers on this machine: a
coordinator stand-in, and a "proxy" that records what reaches it and answers as an
impostor coordinator.
"""
from __future__ import annotations

import json
import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest

import demo_worker
from app import net_route
from app.operator_client import OperatorClient
from app.signing import ManifestSigner
from tests.test_first_contact import CODE, WORKER_KEY

PROTOTYPE = Path(__file__).resolve().parents[1]
PROXY_VARS = ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "all_proxy",
              "ALL_PROXY", "no_proxy", "NO_PROXY", "REQUEST_METHOD")
SECRET_IN_PROXY = "s3cretpw"


class Server:
    """A real HTTP server on 127.0.0.1 that answers like a coordinator serving `signer`'s
    key and records every request line, Authorization header and body. Used both as the
    coordinator stand-in and as the "proxy" (which receives absolute-form request lines)."""

    def __init__(self, signer: ManifestSigner) -> None:
        self.signer = signer
        self.seen: list[dict[str, Any]] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size).decode() if size else ""
                owner.seen.append({"line": self.requestline,
                                   "auth": self.headers.get("Authorization"), "body": body})
                path = self.path
                if "://" in path:  # absolute form: this request came to us as a proxy
                    path = "/" + path.split("://", 1)[1].split("/", 1)[-1]
                path = path.split("?", 1)[0]
                if path == "/v1/coordinator/key":
                    code, data = 200, {"algorithm": "ed25519",
                                       "public_key": owner.signer.public_key_hex,
                                       "fingerprint": owner.signer.fingerprint,
                                       "rotations": [], "handover_key": None}
                elif path == "/v1/workers/register":
                    code, data = 200, {"worker_id": "rig-1", "worker_key": WORKER_KEY,
                                       "status": "registered"}
                elif path == "/v1/ping":
                    code, data = 200, {"ok": True}
                else:
                    code, data = 404, {"detail": "No queued jobs"}
                raw = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = _answer

            def log_message(self, *args: Any) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)


@pytest.fixture
def coordinator(tmp_path: Path) -> Iterator[Server]:
    server = Server(ManifestSigner.load_or_create(tmp_path / "real.key"))
    yield server
    server.stop()


@pytest.fixture
def proxy(tmp_path: Path) -> Iterator[Server]:
    server = Server(ManifestSigner.load_or_create(tmp_path / "impostor.key"))
    yield server
    server.stop()


@pytest.fixture(autouse=True)
def clean_proxy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """This file decides every proxy variable itself (CI and cloud machines set some)."""
    for name in PROXY_VARS:
        monkeypatch.delenv(name, raising=False)


def free_port() -> int:
    """A port on 127.0.0.1 with nothing listening (taken, then let go)."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def proxy_url(proxy: Server) -> str:
    return f"http://bob:{SECRET_IN_PROXY}@127.0.0.1:{proxy.port}"


def run_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, url: str) -> str:
    """The real demo_worker.main() with a real httpx client; returns all it printed."""
    monkeypatch.setattr(demo_worker, "pause", lambda s: None)
    for name in ("BNH_COORDINATOR_KEY", "BNH_HANDOVER_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BNH_ENROLLMENT_CODE", CODE)
    work = tmp_path / "rig"
    work.mkdir(mode=0o700)
    monkeypatch.chdir(work)
    out: list[str] = []
    monkeypatch.setattr("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a))))
    try:
        demo_worker.main(["--url", url, "--worker-id", "rig-1", "--once"])
    except SystemExit as stop:
        out.append(str(stop.code))
    return "\n".join(out)


def pinned(tmp_path: Path) -> str | None:
    pin = tmp_path / "rig" / "data" / "coordinator.pub"
    return pin.read_text().strip() if pin.exists() else None


# --- the problem, shown again with the guard taken out -----------------------------------

def test_without_the_rule_the_proxy_becomes_the_local_coordinator(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, proxy: Server) -> None:
    """What 0.5.169 did: nothing listens on this machine's port, the proxy answers as the
    coordinator, its key is pinned as "this machine", and it reads the code and key."""
    monkeypatch.setattr(net_route, "direct_mounts", lambda url: {})
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{proxy.port}")
    out = run_worker(tmp_path, monkeypatch, f"http://127.0.0.1:{free_port()}")
    assert pinned(tmp_path) == proxy.signer.public_key_hex
    assert any(CODE in seen["body"] for seen in proxy.seen)
    assert any(seen["auth"] == f"Bearer {WORKER_KEY}" for seen in proxy.seen)
    assert "No queued jobs." in out


# --- the worker ----------------------------------------------------------------------------

@pytest.mark.parametrize("variable", ["http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"])
def test_worker_reaches_a_coordinator_on_this_machine_directly(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, coordinator: Server, proxy: Server,
        variable: str) -> None:
    monkeypatch.setenv(variable, proxy_url(proxy))
    out = run_worker(tmp_path, monkeypatch, f"http://127.0.0.1:{coordinator.port}")
    assert proxy.seen == []  # not one request went to the proxy
    assert pinned(tmp_path) == coordinator.signer.public_key_hex
    assert any(CODE in seen["body"] for seen in coordinator.seen)
    assert "No queued jobs." in out
    assert f"Note (proxy-env-v1): {variable} is set" in out
    assert SECRET_IN_PROXY not in out and str(proxy.port) not in out.split("Note")[1][:300]


def test_worker_sends_nothing_to_the_proxy_when_nothing_listens_here(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, proxy: Server) -> None:
    """The demo from the build log: the local port is closed, so the worker stops with
    "could not reach", instead of pinning whatever the proxy serves."""
    monkeypatch.setenv("HTTP_PROXY", proxy_url(proxy))
    out = run_worker(tmp_path, monkeypatch, f"http://127.0.0.1:{free_port()}")
    assert proxy.seen == []
    assert pinned(tmp_path) is None
    assert "could not reach the coordinator" in out
    note_at = out.index("Note (proxy-env-v1)")
    assert note_at < out.index("could not reach")  # said before anything was tried


def test_worker_with_no_proxy_listing_this_machine_prints_no_note(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, coordinator: Server,
        proxy: Server) -> None:
    monkeypatch.setenv("http_proxy", proxy_url(proxy))
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1,::1")
    out = run_worker(tmp_path, monkeypatch, f"http://127.0.0.1:{coordinator.port}")
    assert proxy.seen == [] and pinned(tmp_path) == coordinator.signer.public_key_hex
    assert "proxy-env-v1" not in out


def test_worker_without_any_proxy_setting_is_unchanged(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, coordinator: Server) -> None:
    out = run_worker(tmp_path, monkeypatch, f"http://127.0.0.1:{coordinator.port}")
    assert pinned(tmp_path) == coordinator.signer.public_key_hex
    assert "No queued jobs." in out and "proxy-env-v1" not in out


# --- the operator tools ----------------------------------------------------------------------

@pytest.mark.parametrize("variable", ["http_proxy", "HTTP_PROXY", "all_proxy"])
def test_operator_client_reaches_this_machine_directly(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
        coordinator: Server, proxy: Server, variable: str) -> None:
    monkeypatch.setenv(variable, proxy_url(proxy))
    with OperatorClient(f"http://127.0.0.1:{coordinator.port}") as client:
        reply = client.post("/v1/ping", headers={"X-Operator-Token": "tok-" + "T" * 40})
    assert reply.status_code == 200 and reply.json() == {"ok": True}
    assert proxy.seen == []
    assert [seen["line"].split()[1] for seen in coordinator.seen] == ["/v1/ping"]
    err = capsys.readouterr().err
    assert f"Note (proxy-env-v1): {variable} is set" in err and SECRET_IN_PROXY not in err


def test_operator_client_keeps_mounts_the_caller_gave(
        monkeypatch: pytest.MonkeyPatch, coordinator: Server, proxy: Server) -> None:
    monkeypatch.setenv("HTTP_PROXY", proxy_url(proxy))
    other = httpx.MockTransport(lambda request: httpx.Response(200, json={"mock": True}))
    with OperatorClient(f"http://127.0.0.1:{coordinator.port}",
                        mounts={"all://other.test": other}) as client:
        assert client.get("http://other.test/x").json() == {"mock": True}
        assert client.get("/v1/ping").json() == {"ok": True}
    assert proxy.seen == []


def test_operator_client_with_a_transport_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests (and anything else) that pass their own transport still get it."""
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={})

    with OperatorClient("http://127.0.0.1:8000",
                        transport=httpx.MockTransport(handler)) as client:
        client.get("/v1/ledger")
    assert seen == ["http://127.0.0.1:8000/v1/ledger"]


# --- the routing rule ------------------------------------------------------------------------

def route(url: str, mounts: dict[str, None]) -> str:
    """'direct' or 'proxy': where an httpx client that reads the environment sends `url`."""
    with httpx.Client(mounts=mounts) as client:
        transport = client._transport_for_url(httpx.URL(url))
        return "direct" if transport is client._transport else "proxy"


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000", "http://127.0.0.1", "http://localhost:8000",
    "http://LOCALHOST:8000", "http://[::1]:8000", "http://127.9.9.9:8000",
    "https://127.0.0.1:8443", "https://localhost", "http://192.0.2.5:8000",
    "http://coord.lab:8000",
])
def test_this_machine_and_plain_http_never_use_an_environment_proxy(
        monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://proxy.invalid:3128")
    assert route(url, {}) == "proxy"  # the hole: without the rule, httpx would use it
    assert route(url, net_route.direct_mounts(url)) == "direct"
    assert net_route.goes_direct(url)


@pytest.mark.parametrize("url", ["https://coord.example.org", "https://192.0.2.5:8443"])
def test_https_to_another_machine_still_uses_the_proxy(
        monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    assert net_route.direct_mounts(url) == {}
    assert not net_route.goes_direct(url)
    assert route(url, net_route.direct_mounts(url)) == "proxy"
    assert net_route.ignored_proxy(url) is None and net_route.proxy_note(url) is None


def test_the_rule_covers_only_the_coordinator_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    mounts = net_route.direct_mounts("http://127.0.0.1:8000")
    assert route("https://huggingface.co/x", mounts) == "proxy"


# --- the note --------------------------------------------------------------------------------

@pytest.mark.parametrize("env, expected", [
    ({}, None),
    ({"http_proxy": ""}, None),
    ({"http_proxy": "   "}, None),
    ({"https_proxy": "http://p:1"}, None),                      # wrong scheme for http://
    ({"http_proxy": "http://p:1"}, "http_proxy"),
    ({"HTTP_PROXY": "http://p:1"}, "HTTP_PROXY"),
    ({"http_proxy": "http://p:1", "HTTP_PROXY": "http://q:1"}, "http_proxy"),
    ({"all_proxy": "socks5://p:1"}, "all_proxy"),
    ({"ALL_PROXY": "http://p:1", "http_proxy": "http://q:1"}, "http_proxy"),
    ({"http_proxy": "http://p:1", "no_proxy": "127.0.0.1"}, None),
    ({"http_proxy": "http://p:1", "NO_PROXY": "*"}, None),
    ({"http_proxy": "http://p:1", "no_proxy": "example.org"}, "http_proxy"),
])
def test_which_variable_the_note_names(env: dict[str, str], expected: str | None) -> None:
    assert net_route.ignored_proxy("http://127.0.0.1:8000", env) == expected


def test_the_note_for_https_on_this_machine_reads_https_proxy() -> None:
    env = {"https_proxy": "http://p:1"}
    assert net_route.ignored_proxy("https://localhost:8443", env) == "https_proxy"


def test_the_note_never_shows_the_proxy_address() -> None:
    env = {"http_proxy": f"http://bob:{SECRET_IN_PROXY}@proxy.corp.example:3128"}
    for url in ("http://127.0.0.1:8000", "http://192.0.2.5:8000"):
        note = net_route.proxy_note(url, env)
        assert note is not None and note.startswith("Note (proxy-env-v1): http_proxy is set")
        assert SECRET_IN_PROXY not in note and "proxy.corp" not in note and "bob" not in note
    assert "this machine" in str(net_route.proxy_note("http://127.0.0.1:8000", env))
    assert "plain http" in str(net_route.proxy_note("http://192.0.2.5:8000", env))


def test_the_proxy_rule_is_documented() -> None:
    readme = (PROTOTYPE / "README.md").read_text()
    assert "proxy-env-v1" in readme and "no_proxy" in readme
