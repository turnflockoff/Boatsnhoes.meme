"""`browser-guard-v1`: web pages in a browser can't use the coordinator (app/browser_guard.py).

Before 0.5.85, with a real Chromium and a real uvicorn coordinator:
- a page whose name pointed at 127.0.0.1 ("DNS rebinding") sent 10 wrong operator tokens and
  the operator's own tool on that machine was then locked out (429 with the right token);
- a page on another site fired 400 plain requests and the next request from a worker on the
  same machine got 429.
These tests replay the same requests (same headers a browser sends) through the real app.
"""
from __future__ import annotations

import json
import logging
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from app import browser_guard as bg
from app import observability, workers
from app.config import Settings, get_settings
from app.main import create_app
from tests.auth_helpers import OP, OPERATOR

T0 = 1_800_000_000
LOCAL = "http://127.0.0.1:8000"
WRONG = {"X-Operator-Token": "wrong-token-wrong-token-wrong"}
# What Chromium sends on fetch() from a page on another site.
CROSS = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors"}


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def make(tmp_path: Path, base_url: str = LOCAL, per_minute: int = 240,
         allowed: tuple[str, ...] = ()) -> TestClient:
    settings = Settings(database_path=tmp_path / "db.sqlite3", operator_token=OPERATOR,
                        rate_limit_per_minute=per_minute, auth_failure_limit=10,
                        audit_rate=0.0, audit_rate_new=0.0, audit_rate_suspect=0.0,
                        allowed_hosts=allowed)
    return TestClient(create_app(settings, clock=lambda: T0, limiter_clock=Clock()),
                      base_url=base_url)


def worker(client: TestClient, worker_id: str = "wk-a") -> dict[str, str]:
    code, _ = workers.issue_code(client.app.state.ledger, f"owner-{worker_id}", 3600, T0)
    r = client.post("/v1/workers/register", json={"worker_id": worker_id,
                                                  "enrollment_code": code})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['worker_key']}"}


# -- the two attacks from the build log --------------------------------------------------

def test_address_trick_cannot_lock_the_operator_out(tmp_path: Path) -> None:
    """A page on evil.test (pointed at 127.0.0.1) sends wrong tokens: all refused before they
    are checked, so the operator's own tool on the same machine still gets in."""
    client = make(tmp_path)
    for _ in range(15):
        r = client.get("/v1/operator/health", headers=WRONG | {"Host": "evil.test:8000",
                                                               "Sec-Fetch-Site": "same-origin"})
        assert r.status_code == 421
        assert "ALLOWED_HOSTS" in r.json()["detail"]
    r = client.get("/v1/operator/health", headers=OP)
    assert r.status_code == 200, r.text
    assert r.json()["rate_limits"]["locked_out_clients"] == []


def test_address_trick_cannot_read_anything(tmp_path: Path) -> None:
    client = make(tmp_path)
    for path in ("/v1/coordinator/key", "/v1/ledger", "/v1/audits", "/v1/rewards/report"):
        r = client.get(path, headers={"Host": "evil.test:8000"})
        assert r.status_code == 421, path
        assert set(r.json()) == {"detail"}


def test_other_site_cannot_use_up_the_machines_allowance(tmp_path: Path) -> None:
    client = make(tmp_path, per_minute=240)
    key = worker(client)
    for _ in range(400):
        assert client.get("/v1/ledger", headers=CROSS).status_code == 403
    r = client.post("/v1/jobs/next", params={"worker_id": "wk-a"}, headers=key)
    assert r.status_code == 404 and r.json()["detail"] == "no queued jobs"  # not 429


def test_other_site_with_tokens_does_not_count_as_failed_logins(tmp_path: Path) -> None:
    client = make(tmp_path)
    for _ in range(15):
        r = client.post("/v1/jobs", json={"payload": "x"},
                        headers=WRONG | {"Origin": "http://evil.test"})
        assert r.status_code == 403
        assert bg.RULE in r.json()["detail"]
    assert client.get("/v1/operator/health", headers=OP).status_code == 200


# -- what is refused ---------------------------------------------------------------------

@pytest.mark.parametrize("site", ["cross-site", "same-site", "Cross-Site", "something-new"])
def test_sec_fetch_site_other_than_none_or_same_origin_is_refused(tmp_path, site) -> None:
    client = make(tmp_path)
    assert client.get("/v1/coordinator/key", headers={"Sec-Fetch-Site": site}).status_code == 403


@pytest.mark.parametrize("origin", [
    "http://evil.test", "null", "http://127.0.0.1:9137", "http://127.0.0.1",
    "https://127.0.0.1:8001", "http://localhost:8000", "file://", "http://127.0.0.1:8000/x",
    "http://user@127.0.0.1:8000", "not a url"])
def test_origin_other_than_this_coordinator_is_refused(tmp_path, origin) -> None:
    """A page on another port of the same machine is another site too."""
    client = make(tmp_path)
    r = client.post("/v1/jobs", json={"payload": "x"}, headers=OP | {"Origin": origin})
    assert r.status_code == 403, origin


@pytest.mark.parametrize("host", [
    "evil.test", "evil.test:8000", "127.0.0.1.nip.io:8000", "2130706433", "127.1:8000",
    "a..b", "exa mple", "x:99999", "[zz]:80", "", "évil.test".encode(), "localhost.evil.test",
    "evil.test:8000:1", "evillocalhost:8000", "localhost-evil.test"])
def test_host_names_that_are_not_allowed_are_refused(tmp_path, host) -> None:
    client = make(tmp_path)
    r = client.get("/v1/coordinator/key", headers={"Host": host})
    assert r.status_code == 421, host


def test_repeated_guard_headers_are_refused(tmp_path: Path) -> None:
    client = make(tmp_path)
    for name, value in (("Sec-Fetch-Site", "none"), ("Origin", LOCAL)):
        r = client.get("/v1/coordinator/key", headers=[(name, value), (name, value)])
        assert r.status_code == 400, name


# -- what still works ----------------------------------------------------------------------

@pytest.mark.parametrize("base", [
    "http://127.0.0.1:8000", "http://127.0.0.1", "http://[::1]:8000", "http://localhost:8000",
    "http://gpu-rig.localhost:8000", "http://192.168.1.20:8000", "http://LOCALHOST.:8000"])
def test_workers_and_tools_by_ip_or_localhost_are_unchanged(tmp_path, base) -> None:
    client = make(tmp_path, base_url=base)
    key = worker(client)
    assert client.get("/v1/coordinator/key").status_code == 200
    assert client.post("/v1/jobs", json={"payload": "hello"}, headers=OP).status_code == 200
    r = client.post("/v1/jobs/next", params={"worker_id": "wk-a"}, headers=key)
    assert r.status_code == 200, r.text


def test_names_in_allowed_hosts_work_and_others_do_not(tmp_path: Path) -> None:
    client = make(tmp_path, allowed=("coord.example.org",))
    for host in ("coord.example.org", "COORD.Example.org.", "coord.example.org:443"):
        assert client.get("/v1/coordinator/key", headers={"Host": host}).status_code == 200
    for host in ("evil.coord.example.org", "coord.example.org.evil.test", "example.org"):
        assert client.get("/v1/coordinator/key", headers={"Host": host}).status_code == 421


def test_the_operator_in_a_browser_on_the_coordinator_itself(tmp_path: Path) -> None:
    """Typing the address (none) or a request from the coordinator's own page works."""
    client = make(tmp_path)
    assert client.get("/v1/ledger", headers={"Sec-Fetch-Site": "none"}).status_code == 200
    r = client.post("/v1/jobs", json={"payload": "x"},
                    headers=OP | {"Sec-Fetch-Site": "same-origin", "Origin": LOCAL})
    assert r.status_code == 200, r.text


def test_behind_an_https_proxy_the_own_origin_matches(tmp_path: Path) -> None:
    client = make(tmp_path, allowed=("coord.example.org",))
    r = client.post("/v1/jobs", json={"payload": "x"},
                    headers=OP | {"Host": "coord.example.org",
                                  "Origin": "https://coord.example.org"})
    assert r.status_code == 200, r.text


def test_health_answers_any_host(tmp_path: Path) -> None:
    client = make(tmp_path)
    assert client.get("/health", headers={"Host": "lb.internal"} | CROSS).status_code == 200


# -- what the operator sees ----------------------------------------------------------------

def test_operator_health_counts_refusals_and_warns(tmp_path: Path) -> None:
    client = make(tmp_path, allowed=("coord.example.org",))
    body = client.get("/v1/operator/health", headers=OP).json()
    assert body["browser_guard"]["refused_total"] == 0
    assert not [w for w in body["warnings"] if "web pages" in w or "host name" in w]
    client.get("/v1/ledger", headers=CROSS)
    client.get("/v1/ledger", headers={"Origin": "null"})
    client.get("/v1/ledger", headers={"Host": "evil.test"})
    body = client.get("/v1/operator/health", headers=OP).json()
    guard = body["browser_guard"]
    assert guard["rule"] == bg.RULE and guard["allowed_hosts"] == ["coord.example.org"]
    assert guard["refused_since_start"] == {"unknown_host": 1, "cross_site": 1,
                                            "foreign_origin": 1, "bad_headers": 0}
    assert any(w.startswith("2 request(s) sent by web pages") for w in body["warnings"])
    assert any("ALLOWED_HOSTS" in w and w.startswith("1 request(s)") for w in body["warnings"])


def test_refusals_are_logged_with_a_screen_safe_host(tmp_path: Path, caplog) -> None:
    client = make(tmp_path)
    caplog.set_level(logging.INFO, logger="bnh")
    r = client.get("/v1/ledger", headers={"Host": "evil.test\u202e:8000".encode()})
    assert r.status_code == 421 and r.headers["X-Request-ID"]
    fmt = observability.JsonFormatter()
    lines = [json.loads(fmt.format(rec)) for rec in caplog.records if rec.name.startswith("bnh")]
    refused = [x for x in lines if x.get("msg") == "browser request refused"]
    assert refused and refused[0]["reason"] == "unknown_host"
    assert refused[0]["host"].isascii() and "\u202e" not in refused[0]["host"]
    assert any(x.get("msg") == "request" and x.get("status") == 421 for x in lines)


# -- settings ------------------------------------------------------------------------------

def test_allowed_hosts_setting_is_read_and_checked(monkeypatch) -> None:
    monkeypatch.setenv("ALLOWED_HOSTS", "Coord.Example.org., rig-1.lan 10.0.0.5")
    assert get_settings().allowed_hosts == ("coord.example.org", "rig-1.lan")
    monkeypatch.delenv("ALLOWED_HOSTS")
    assert get_settings().allowed_hosts == ()
    for bad in ("*", "*.example.org", "https://coord.example.org", "coord.example.org:443",
                "coord example!", "a..b"):
        monkeypatch.setenv("ALLOWED_HOSTS", bad)
        with pytest.raises(ValueError, match="ALLOWED_HOSTS"):
            get_settings()
    monkeypatch.setenv("ALLOWED_HOSTS", "*.example.org")
    with pytest.raises(ValueError, match="list each name"):
        get_settings()


def test_split_host() -> None:
    assert bg.split_host("127.0.0.1:8000") == ("127.0.0.1", 8000, True)
    assert bg.split_host("[0:0::1]") == ("[::1]", None, True)
    assert bg.split_host("Gpu.LOCALHOST.") == ("gpu.localhost", None, False)
    for bad in ("", " 127.0.0.1", "x:0", "x:65536", "[::1", "::1", "a/b", "ü.test",
                "127.0.0.1:\u0668\u0660\u0660\u0660", "user@127.0.0.1"):
        assert bg.split_host(bad) is None, bad


def test_check_without_any_browser_headers_lets_requests_through() -> None:
    assert bg.check(Headers({}), "/v1/ledger", ()) is None
    assert bg.check(Headers({"host": "127.0.0.1:8000"}), "/v1/ledger", ()) is None


# -- real server ---------------------------------------------------------------------------

@pytest.fixture
def server(tmp_path: Path) -> Iterator[str]:
    settings = Settings(database_path=tmp_path / "db.sqlite3", operator_token=OPERATOR,
                        rate_limit_per_minute=240, auth_failure_limit=10,
                        audit_rate=0.0, audit_rate_new=0.0, audit_rate_suspect=0.0)
    app = create_app(settings)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.should_exit = True
        thread.join(timeout=10)


def test_real_server_refuses_browser_requests_before_counting_them(server: str) -> None:
    with httpx.Client(base_url=server) as c:
        port = server.rsplit(":", 1)[1]
        for _ in range(12):
            r = c.get("/v1/operator/health", headers=WRONG | {"Host": f"evil.test:{port}"})
            assert r.status_code == 421
        for _ in range(300):
            assert c.get("/v1/ledger", headers=CROSS).status_code == 403
        r = c.get("/v1/operator/health", headers=OP)
        assert r.status_code == 200, r.text
        assert r.json()["browser_guard"]["refused_total"] == 312


def test_a_rig_using_an_unlisted_name_is_told_what_to_do(tmp_path: Path) -> None:
    """The worker's first request names ALLOWED_HOSTS instead of a bare "(421)"; with the
    name listed, the same worker pins the coordinator key as before."""
    import demo_worker

    client = make(tmp_path, base_url="http://coord.example.org")
    with pytest.raises(SystemExit) as stop:
        demo_worker.load_or_pin_coordinator_key(client, tmp_path / "pin.json")
    assert "(421)" in str(stop.value) and "ALLOWED_HOSTS" in str(stop.value)
    client = make(tmp_path / "b", base_url="http://coord.example.org",
                  allowed=("coord.example.org",))
    key = demo_worker.load_or_pin_coordinator_key(client, tmp_path / "pin.json")
    assert key == client.app.state.signer.public_key_hex
