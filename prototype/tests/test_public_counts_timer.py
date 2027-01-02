"""`public-counts-timer-v1`: each window's public counts are taken by the coordinator's own
timer when the window starts, not by whoever asks first.

`public-counts-v1` (threat model #14) batches the public job counts and ledger totals per
clock-aligned window so a rig can't see whether its submit queued a re-check. But the
reading for a window was taken at the *first request* in it. On a quiet coordinator the
rig asking is often the only one asking, so it chose both readings' moments: ask at the
last second of one window (reading A, after everyone else's work), submit, ask at the first
second of the next (reading B). B minus A is then one second of activity, its own submit
and nothing else, which is the exact tell the batching exists to blur.

Now the timer thread that already releases held re-checks (`recheck-release-v1`, every
RECHECK_RELEASE_TICK_SECONDS, 1 s by default) also takes both public readings at its first
tick in each window. A request still reads for itself if it comes before that tick (or
with no timer), which is within one tick of the window's start.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from app import public_counts
from app.config import Settings
from app.main import create_app
from tests.auth_helpers import OP, FirstPickRng, WorkerClient, enroll, flat_audit_rate
from tests.test_audits import Clock, claim, llm_payload, pinned, submit  # noqa: F401

INTERVAL = Settings(database_path=Path("x")).public_counts_interval_seconds


def make(tmp_path: Path, audit_rate: float = 1.0, **overrides):
    clock = Clock()
    start = (int(clock.t) // INTERVAL) * INTERVAL
    clock.t = start + 1  # one second into a window
    fields = dict(database_path=tmp_path / "db.sqlite3", lease_seconds=3600, max_attempts=2,
                  audit_rate=audit_rate, **flat_audit_rate(audit_rate),
                  operator_token=OP["X-Operator-Token"])
    app = create_app(Settings(**(fields | overrides)), clock=clock, rng=FirstPickRng(1))
    client = WorkerClient(app)
    for w in ("wk-a", "wk-b"):
        enroll(client, w)
    return client, clock, app, start


def wait_until(check, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return False


def queue_noise(client: WorkerClient) -> None:
    """Someone else's work: a plain job queued by a submitter."""
    assert client.post("/v1/jobs", json={"payload": "someone else"}).status_code == 200


# -- the leak, as a rig would use it --------------------------------------------------------
@pytest.mark.parametrize("audit_rate", [1.0, 0.0])
def test_a_rig_cant_place_both_readings_around_its_own_submit(pinned, tmp_path: Path,
                                                              audit_rate: float) -> None:
    """Before: reading A taken at the rig's late ask held everyone else's work, so B - A
    was exactly the rig's own submit (queued +1 if re-checked, +0 if not). Now A is the
    timer's reading from the window's start, so B - A also holds everyone else's work."""
    client, clock, app, start = make(tmp_path, audit_rate=audit_rate)
    app.state.refresh_public_counts()  # the timer's tick at the start of the window
    clock.t = start + INTERVAL - 100
    job = client.post("/v1/jobs", json={"task_type": "llm:generate", "payload": llm_payload()})
    assert claim(client, "wk-a").json()["job_id"] == job.json()["job_id"]
    queue_noise(client)  # someone else's job, late in the window
    clock.t = start + INTERVAL - 1  # the rig asks at the last second of the window
    a = client.get("/health").json()
    assert a["jobs_counted_at"] == start + 1  # taken at the window's start, not now
    assert a["jobs"] == {}  # neither the noise job nor the rig's lease is in it
    assert submit(client, job.json()["job_id"], "wk-a", "The Salty Hoe").status_code == 200
    clock.t = start + INTERVAL  # first second of the next window
    app.state.refresh_public_counts()
    b = client.get("/health").json()
    assert b["jobs_counted_at"] == start + INTERVAL
    # The difference holds the rig's own submit AND the noise job, not the submit alone.
    assert b["jobs"]["queued"] - a["jobs"].get("queued", 0) == 1 + int(audit_rate)


def test_the_ledger_totals_follow_the_same_timer(pinned, tmp_path: Path) -> None:
    """The public ledger's totals and consistency check are batched in the same windows, so
    they are taken by the same tick: accepted points from mid-window aren't in them."""
    client, clock, app, start = make(tmp_path, audit_rate=0.0)
    app.state.refresh_public_counts()
    before = client.get("/v1/ledger").json()
    assert before["totals_taken_at"] == start + 1
    clock.t = start + 100
    job = client.post("/v1/jobs", json={"task_type": "llm:generate", "payload": llm_payload()})
    assert claim(client, "wk-a").json()["job_id"] == job.json()["job_id"]
    assert submit(client, job.json()["job_id"], "wk-a", "The Salty Hoe").status_code == 200
    clock.t = start + INTERVAL - 1
    late = client.get("/v1/ledger").json()
    assert late["totals_taken_at"] == start + 1
    assert late["points_by_status"] == before["points_by_status"]
    assert late["total_simulated_points"] == before["total_simulated_points"]
    # The operator's view is live, as before.
    op = client.get("/v1/ledger", headers=OP).json()
    assert op["totals_taken_at"] == start + INTERVAL - 1
    assert op["total_simulated_points"] > before["total_simulated_points"]


def test_a_tick_inside_a_window_reads_nothing(pinned, tmp_path: Path) -> None:
    """One reading per window, however often the timer ticks (it ticks every second)."""
    client, clock, app, start = make(tmp_path)
    reads = []
    real = app.state.ledger.status_counts

    def counting():
        reads.append(1)
        return real()
    counts, summary = app.state.public_snapshots
    counts._read = counting
    for t in range(start + 1, start + 60):
        clock.t = t
        app.state.refresh_public_counts()
        client.get("/health")
    assert len(reads) == 1
    clock.t = start + INTERVAL
    app.state.refresh_public_counts()
    assert len(reads) == 2


def test_before_the_first_tick_a_request_still_reads(pinned, tmp_path: Path) -> None:
    """With no timer (tests, or a tick that hasn't come yet) a request reads for itself,
    as before: the counts are never missing."""
    client, clock, _, start = make(tmp_path)
    queue_noise(client)
    body = client.get("/health").json()
    assert body["jobs"] == {"queued": 1} and body["jobs_counted_at"] == start + 1


def test_live_counts_are_not_touched_by_the_timer(pinned, tmp_path: Path) -> None:
    """PUBLIC_COUNTS_INTERVAL_SECONDS=0 means live counts: the tick reads nothing."""
    client, clock, app, start = make(tmp_path, public_counts_interval_seconds=0)
    counts, _ = app.state.public_snapshots
    reads = []
    counts._read = lambda: reads.append(1) or {}
    app.state.refresh_public_counts()
    assert reads == []


def test_refresh_returns_whether_it_read() -> None:
    values = iter([{"queued": 1}, {"queued": 2}])
    batch = public_counts.BatchedCounts(60, lambda: next(values))
    assert batch.refresh(120) is True
    assert batch.refresh(179) is False
    assert batch.take(179) == ({"queued": 1}, 120, 180)
    assert batch.refresh(180) is True
    assert batch.take(200) == ({"queued": 2}, 180, 240)
    assert public_counts.BatchedCounts(0, lambda: {}).refresh(5) is False


def test_a_failed_refresh_caches_nothing() -> None:
    calls = []

    def read():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk hiccup")
        return {"queued": 3}
    batch = public_counts.BatchedCounts(60, read)
    with pytest.raises(OSError):
        batch.refresh(120)
    assert batch.take(130) == ({"queued": 3}, 130, 180)  # read again, not an empty {}


# -- the real timer thread ------------------------------------------------------------------
def test_the_coordinator_timer_takes_each_window_without_any_request(pinned, tmp_path: Path):
    client, clock, app, start = make(tmp_path, recheck_release_tick_seconds=0.02)
    counts, summary = app.state.public_snapshots
    with client:  # runs the app's startup and shutdown, like uvicorn
        assert wait_until(lambda: counts._window == (start + 1) // INTERVAL)
        queue_noise(client)
        clock.t = start + INTERVAL + 3  # next window; no request comes
        assert wait_until(lambda: counts._window == clock.t // INTERVAL
                          and summary._window == clock.t // INTERVAL)
        clock.t = start + 2 * INTERVAL - 1  # a rig asks at the last second of that window
        body = client.get("/health").json()
        assert body["jobs_counted_at"] == start + INTERVAL + 3
        assert body["jobs"] == {"queued": 1}
        assert client.get("/v1/ledger").json()["totals_taken_at"] == start + INTERVAL + 3
    assert not any(t.name == "bnh-recheck-release" for t in threading.enumerate())


def test_a_failing_read_doesnt_stop_the_timer_or_the_releases(pinned, tmp_path: Path):
    client, clock, app, start = make(tmp_path, recheck_release_tick_seconds=0.02)
    counts, _ = app.state.public_snapshots
    real, calls = counts._read, []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk hiccup")
        return real()
    counts._read = flaky
    releases = []
    real_release = app.state.release_held
    app.state.release_held = lambda: releases.append(1) or real_release()
    with client:
        assert wait_until(lambda: len(calls) >= 2 and counts._window is not None)
        assert wait_until(lambda: len(releases) >= 2)


def test_responses_name_the_rule_only_when_the_timer_runs(pinned, tmp_path: Path) -> None:
    client, _, _, _ = make(tmp_path, recheck_release_tick_seconds=1)
    assert public_counts.TIMER_RULE in client.get("/v1/ledger").json()["public_rules"]
    assert public_counts.TIMER_RULE not in client.get(
        "/v1/ledger", headers=OP).json()["public_rules"]
    # No timer (tick 0, only possible when the app is built in code): the rule isn't
    # claimed, because requests take the readings. Live counts: nothing is batched.
    for i, fields in enumerate([{}, {"public_counts_interval_seconds": 0,
                                     "recheck_release_tick_seconds": 1}]):
        other, _, _, _ = make(tmp_path / str(i), **fields)
        assert public_counts.TIMER_RULE not in other.get("/v1/ledger").json()["public_rules"]


def test_the_coordinator_started_from_its_settings_runs_the_timer(monkeypatch, tmp_path):
    """From the environment the tick is 1 to 60 seconds, never 0, so the real coordinator
    always has the timer that takes the readings."""
    from app import config
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "db.sqlite3"))
    monkeypatch.delenv("RECHECK_RELEASE_TICK_SECONDS", raising=False)
    assert config.get_settings().recheck_release_tick_seconds == 1
    monkeypatch.setenv("RECHECK_RELEASE_TICK_SECONDS", "0")
    with pytest.raises(ValueError):
        config.get_settings()
