"""A log a stranger can't fill without end (`log-budget-v1`, code audit hundred-and-
seventy-first pass).

Shown on 0.5.277 with the real `python -m app.serve`, raw sockets from one address, no token,
8 keep-alive connections for 10 s: `GET /health` (never rate-limited) wrote 1.1 MB of log,
`GET /v1/ledger/public` and `GET /nope` (mostly 429, two lines each) wrote 9.0 MB and 7.5 MB.
Now each request's lines are paid for from a per-client and a shared budget; over either, the
request is answered exactly as before but not logged, a "log lines skipped" warning counts
them at most once a minute, and operator health shows the totals. 5xx replies and exceptions
are always logged.
"""
from __future__ import annotations

import json
import logging
import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import config, log_budget, settings_names, slow_client
from app.config import Settings
from app.main import create_app
from tests.test_input_limits import OPERATOR, SUBMITTER, T0
from tests.test_slow_client import _start, _stop, connect, run_server

PROTO = Path(__file__).resolve().parents[1]
LB = log_budget


class Clock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


@pytest.fixture(autouse=True)
def _guard_off_after() -> Iterator[None]:
    yield
    slow_client.uninstall()


# -- the rule on its own ----------------------------------------------------------------------

def test_rule_name_and_defaults() -> None:
    assert LB.RULE == "log-budget-v1"
    assert (LB.DEFAULT_PER_CLIENT, LB.DEFAULT_TOTAL, LB.SUMMARY_SECONDS) == (480, 6000, 60.0)
    s = Settings(database_path=Path("unused.sqlite3"))
    assert (s.log_lines_per_client_per_minute, s.log_lines_per_minute) == (480, 6000)
    # Twice the default rate limit: an honest client at the limit never runs out.
    assert LB.DEFAULT_PER_CLIENT == 2 * s.rate_limit_per_minute


def test_a_client_gets_its_budget_then_nothing_until_it_refills() -> None:
    clock = Clock()
    b = LB.LogBudget(10, 100, clock)
    assert [b.allow("a") for _ in range(12)] == [True] * 10 + [False] * 2
    clock.t += 6  # 6 s at 10 a minute: one line back
    assert b.allow("a") is True
    assert b.allow("a") is False
    clock.t += 60
    assert sum(b.allow("a") for _ in range(20)) == 10  # never more than a full bucket
    snap = b.snapshot()["since_start"]
    assert snap["requests_logged"] == 21
    assert snap["not_logged_client_over_budget"] == 13
    assert snap["not_logged_all_clients_over_budget"] == 0


def test_one_noisy_client_does_not_use_up_everyone_elses_lines() -> None:
    clock = Clock()
    b = LB.LogBudget(10, 30, clock)
    for _ in range(10_000):
        b.allow("noisy")
    # The noisy client paid for 10 lines of the shared 30; the other 20 are still there.
    assert sum(b.allow("honest") for _ in range(10)) == 10
    assert sum(b.allow("other") for _ in range(10)) == 10
    assert b.snapshot()["since_start"]["not_logged_all_clients_over_budget"] == 0


def test_many_clients_together_are_held_to_the_shared_budget() -> None:
    clock = Clock()
    b = LB.LogBudget(10, 50, clock)
    allowed = sum(b.allow(f"client-{i}") for i in range(200))
    assert allowed == 50
    snap = b.snapshot()["since_start"]
    assert snap["not_logged_all_clients_over_budget"] == 150
    assert snap["not_logged_client_over_budget"] == 0
    clock.t += 60
    assert sum(b.allow(f"late-{i}") for i in range(200)) == 50


def test_off_means_everything_is_written() -> None:
    b = LB.LogBudget(0, 60, Clock())
    assert b.on is False
    assert all(b.allow("a") for _ in range(10_000))
    assert b.summary_due() is None
    assert b.warnings() == []


def test_one_summary_a_minute_at_most() -> None:
    clock = Clock()
    b = LB.LogBudget(5, 100, clock)
    for _ in range(8):
        b.allow("a")
    for _ in range(9):
        b.allow("b")
    assert b.summary_due() is None  # not a minute since start yet
    clock.t += 60
    assert b.summary_due() == {"requests_not_logged": 7, "clients": 2, "seconds": 60}
    assert b.summary_due() is None  # nothing new
    clock.t += 1
    for _ in range(10):
        b.allow("a")  # a little back (5/60 per s): still over
    assert b.summary_due() is None  # one a minute
    clock.t += 59
    due = b.summary_due()
    assert due is not None and due["clients"] == 1 and due["seconds"] == 60


def test_the_client_table_stays_bounded() -> None:
    clock = Clock()
    b = LB.LogBudget(5, 1_000_000, clock, max_clients=3)
    for name in ("a", "b", "c"):
        for _ in range(5):
            b.allow(name)  # each empties its bucket: can't be forgotten yet
    # Full of clients still paying back: a newcomer shares one bucket (fail closed).
    assert sum(b.allow("d") for _ in range(10)) == 5
    assert sum(b.allow("e") for _ in range(10)) == 0
    assert b.snapshot()["clients_tracked"] == 3
    assert b.snapshot()["since_start"]["overflow_requests"] >= 2
    clock.t += 120  # all full again: forgotten as new clients come
    assert sum(b.allow("f") for _ in range(10)) == 5
    assert b.snapshot()["clients_tracked"] <= 3


def test_settings_are_checked() -> None:
    with pytest.raises(ValueError, match="at least"):
        LB.LogBudget(500, 400, Clock())
    with pytest.raises(ValueError):
        LB.LogBudget(-1, 400, Clock())
    with pytest.raises(ValueError):
        LB.LogBudget(10, 400, Clock(), max_clients=0)
    LB.LogBudget(0, 60, Clock())  # off: the shared size doesn't matter


def test_silent_takes_any_logger_call() -> None:
    LB.SILENT.info("request", extra={"a": 1})
    LB.SILENT.warning("x")
    LB.SILENT.log(logging.INFO, "y", extra={})
    LB.SILENT.exception("z")


def test_warnings_name_the_setting() -> None:
    clock = Clock()
    b = LB.LogBudget(2, 4, clock)
    for _ in range(5):
        b.allow("a")
    for i in range(5):
        b.allow(f"x{i}")
    text = " ".join(b.warnings())
    assert "LOG_LINES_PER_CLIENT_PER_MINUTE" in text and "LOG_LINES_PER_MINUTE" in text
    assert "log-budget-v1" in text


def test_settings_names_and_env_example() -> None:
    for name in ("LOG_LINES_PER_CLIENT_PER_MINUTE", "LOG_LINES_PER_MINUTE"):
        assert name in settings_names.COORDINATOR_SETTINGS
        assert f"\n{name}=" in (PROTO / ".env.example").read_text()


def test_env_values(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "db.sqlite3"))
    monkeypatch.setenv("LOG_LINES_PER_CLIENT_PER_MINUTE", "0")
    monkeypatch.setenv("LOG_LINES_PER_MINUTE", "60")
    s = config.get_settings()
    assert (s.log_lines_per_client_per_minute, s.log_lines_per_minute) == (0, 60)
    monkeypatch.setenv("LOG_LINES_PER_MINUTE", "59")
    with pytest.raises(ValueError):
        config.get_settings()


def test_a_shared_budget_below_the_per_client_one_refuses_to_start(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "db.sqlite3", operator_token=OPERATOR,
                        log_lines_per_client_per_minute=1000, log_lines_per_minute=500)
    with pytest.raises(ValueError, match="LOG_LINES_PER_MINUTE"):
        create_app(settings, clock=lambda: T0)


# -- through the app --------------------------------------------------------------------------

def make(tmp_path: Path, clock: Clock, per_client: int = 20, total: int = 6000,
         per_minute: int = 0) -> TestClient:
    settings = Settings(database_path=tmp_path / "db.sqlite3", lease_seconds=30,
                        max_attempts=2, audit_rate=0.0, audit_rate_new=0.0,
                        audit_rate_suspect=0.0, operator_token=OPERATOR,
                        submitter_token=SUBMITTER, rate_limit_per_minute=per_minute,
                        auth_failure_limit=0, log_lines_per_client_per_minute=per_client,
                        log_lines_per_minute=total)
    return TestClient(create_app(settings, clock=lambda: T0, limiter_clock=clock),
                      raise_server_exceptions=False, base_url="http://127.0.0.1:8000")


def lines(caplog: pytest.LogCaptureFixture, name: str = "bnh.access",
          msg: str | None = None) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == name and (msg is None or r.msg == msg)]


def test_honest_traffic_is_all_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="bnh")
    clock = Clock()
    client = make(tmp_path, clock, per_client=480)
    for _ in range(120):  # a monitor every second for two minutes, and a rig's polls
        assert client.get("/health").status_code == 200
        assert client.post("/v1/jobs/next", params={"worker_id": "w1"}).status_code == 401
        clock.t += 1
    assert len(lines(caplog)) == 240
    assert client.app.state.line_budget.snapshot()["since_start"]["requests_logged"] == 240
    assert not lines(caplog, "bnh.coordinator", "log lines skipped")


def test_a_health_flood_is_answered_but_not_logged(tmp_path: Path,
                                                    caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="bnh")
    clock = Clock()
    client = make(tmp_path, clock, per_client=20)
    statuses = {client.get("/health").status_code for _ in range(300)}
    assert statuses == {200}  # every one answered
    assert len(lines(caplog)) == 20
    clock.t += 61
    client.get("/health")
    summary = lines(caplog, "bnh.coordinator", "log lines skipped")
    assert len(summary) == 1
    assert summary[0].requests_not_logged == 280 and summary[0].clients == 1
    assert summary[0].rule == "log-budget-v1"
    r = client.get("/v1/operator/health", headers={"X-Operator-Token": OPERATOR})
    body = r.json()
    assert body["log_budget"]["since_start"]["not_logged_client_over_budget"] == 280
    assert body["log_budget"]["rule"] == "log-budget-v1"
    assert any("LOG_LINES_PER_CLIENT_PER_MINUTE" in w for w in body["warnings"])


def test_rate_limited_requests_keep_their_answer_and_lose_both_lines(
        tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="bnh")
    clock = Clock()
    client = make(tmp_path, clock, per_client=20, per_minute=5)
    replies = [client.get("/v1/ledger/public") for _ in range(200)]
    assert [r.status_code for r in replies].count(429) == 195
    assert all("retry-after" in r.headers for r in replies if r.status_code == 429)
    assert len(lines(caplog)) == 20
    # The 15 logged refusals each kept their reason line; the 180 others lost both.
    assert len(lines(caplog, "bnh.coordinator", "request limited")) == 15
    assert client.app.state.limiter.snapshot()["since_start"]["rate_limited_requests"] == 195


def test_early_refusals_keep_their_answer(tmp_path: Path,
                                          caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="bnh")
    clock = Clock()
    client = make(tmp_path, clock, per_client=10)
    for _ in range(100):
        r = client.request("FOO", "/health")
        assert r.status_code == 501 and r.headers["connection"] == "close"
        r = client.get("/" + "a" * 300)
        assert r.status_code == 414
    assert len(lines(caplog)) == 10
    assert len(lines(caplog, "bnh.coordinator", "request line refused")) == 10


def test_a_fault_is_always_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture,
                                  monkeypatch: pytest.MonkeyPatch) -> None:
    caplog.set_level(logging.INFO, logger="bnh")
    clock = Clock()
    client = make(tmp_path, clock, per_client=5)
    for _ in range(50):
        client.get("/health")
    assert len(lines(caplog)) == 5
    ledger = client.app.state.ledger

    def broken() -> None:
        raise OSError("disk gone")
    monkeypatch.setattr(ledger, "ping", broken)
    assert client.get("/health").status_code == 503
    logged = lines(caplog)
    assert len(logged) == 6 and logged[-1].status == 503
    assert logged[-1].levelno == logging.WARNING


def test_an_exception_is_always_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture,
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    caplog.set_level(logging.INFO, logger="bnh")
    clock = Clock()
    client = make(tmp_path, clock, per_client=5)
    for _ in range(50):
        client.get("/health")
    ledger = client.app.state.ledger

    def broken(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("bug")
    monkeypatch.setattr(ledger, "pause_state", broken)
    monkeypatch.setattr(ledger, "ping", broken)
    r = client.get("/v1/operator/health", headers={"X-Operator-Token": OPERATOR})
    assert r.status_code == 500
    assert lines(caplog, "bnh.access", "request failed")


def test_off_logs_every_request(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="bnh")
    client = make(tmp_path, Clock(), per_client=0, total=60)
    for _ in range(300):
        client.get("/health")
    assert len(lines(caplog)) == 300
    assert client.app.state.line_budget.snapshot()["on"] is False


# -- real servers, raw sockets ----------------------------------------------------------------

def pipeline(port: int, request: bytes, count: int, source: str = "127.0.0.1") -> list[int]:
    """Send `count` copies of `request` on one connection; the statuses of the replies."""
    with connect(port, source) as conn:
        conn.sendall(request * count)
        conn.settimeout(10)
        got = b""
        while got.count(b"HTTP/1.1 ") < count:
            chunk = conn.recv(65536)
            if not chunk:
                break
            got += chunk
    return [int(part[:3]) for part in got.split(b"HTTP/1.1 ")[1:]]


HEALTH = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"


def can_use(source: str) -> bool:
    try:
        with socket.socket() as s:
            s.bind((source, 0))
        return True
    except OSError:
        return False


@pytest.mark.skipif(not can_use("127.0.0.2"), reason="needs 127.0.0.2 (Linux loopback)")
def test_two_addresses_two_budgets_on_a_real_server(tmp_path: Path,
                                                     caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="bnh")
    clock = Clock()
    app = make(tmp_path, clock, per_client=15).app
    srv, thread, port = run_server(app, slow_client.limits_from_env())
    try:
        assert pipeline(port, HEALTH, 200, source="127.0.0.2") == [200] * 200
        assert len(lines(caplog)) == 15
        assert pipeline(port, HEALTH, 10, source="127.0.0.1") == [200] * 10
        assert len(lines(caplog)) == 25  # the other address still has its own lines
    finally:
        srv.should_exit = True
        thread.join(10)


def test_the_real_command_end_to_end(tmp_path: Path) -> None:
    proc, port, log = _start(["-m", "app.serve", "--port", "{port}"], tmp_path,
                             LOG_LINES_PER_CLIENT_PER_MINUTE="60", LOG_LINES_PER_MINUTE="600",
                             MAX_CONNECTIONS_PER_ADDRESS="8")
    try:
        before = log.stat().st_size
        statuses: list[int] = []
        for _ in range(8):
            statuses += pipeline(port, HEALTH, 250)
            statuses += pipeline(port, b"GET /nope HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n", 250)
        assert len(statuses) == 4000
        assert set(statuses) <= {200, 404, 429}
        grew = log.stat().st_size - before
        # Before: about 200-400 bytes per request, some 1 MB for these 4,000. Now at most the
        # budget's 60 requests (two lines each) plus start-up noise.
        assert grew < 60_000, grew
        access = [json.loads(line) for line in log.read_text().splitlines()
                  if line.startswith("{") and '"bnh.access"' in line]
        # The budget, what refilled while the test ran (one a second) and start-up's polls:
        # far below the 4,000 requests sent.
        assert len(access) < 120, len(access)
    finally:
        assert _stop(proc, 15)
