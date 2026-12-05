"""`test-spread-v1` (code audit, thirty-sixth pass): hidden tests sent together came out in
the same second.

Every job's public page shows the second it was made (`job_created`), and its signed
deadline is that second plus a window that normal work shares (`test-window-v1`). Normal
work arrives when submitters send it; the private pool's `issue --count N` sent N hidden
tests back to back, so they were all made within a second or two of each other. A rig that
called any job "test" when another job was made in the same second (or the next) picked
out every test of the batch and no normal job (shown below with the hold switched off).

Now a new hidden test is stored *held*, like a re-check (`recheck-release-v1`): no public
event, not on the public job page, nobody can take it. After its own random wait
(TEST_DELAY_MIN/MAX_SECONDS, default 60-600 s when the coordinator starts normally) the
release timer brings it out: its life (`created_at`, `job_created`) starts then and its
deadline is counted and signed from then. Tests sent together come out at separate seconds.
"""
from __future__ import annotations

import random
from pathlib import Path

import pytest

from app import challenge_pool, ledger_copy
from app.config import Settings, get_settings
from app.main import create_app
from app.schemas import SIGNED_FIELDS
from app.security import sha256_text
from app.signing import verify_manifest
from tests.auth_helpers import OP, OPERATOR, WorkerClient, enroll, receipt
from tests.test_audits import MODEL_ID, Clock, pinned  # noqa: F401  (pytest fixture)

LO, HI = 60, 600
WINDOW = 300  # the default window of a normal job, so the one a test copies


def make(tmp_path: Path, lo: int = LO, hi: int = HI, seed: int = 5, **overrides):
    clock = Clock()
    fields = dict(database_path=tmp_path / "db" / "db.sqlite3", operator_token=OPERATOR,
                  rate_limit_per_minute=0, audit_rate=0.0, audit_rate_new=0.0,
                  audit_rate_suspect=0.0, public_settle_delay_seconds=0,
                  public_counts_interval_seconds=0,
                  test_delay_min_seconds=lo, test_delay_max_seconds=hi)
    app = create_app(Settings(**(fields | overrides)), clock=clock, rng=random.Random(seed))
    client = WorkerClient(app)
    for w in ("wk-a", "wk-b"):
        enroll(client, w)
    return client, clock, app


def work(client: WorkerClient, payload: str) -> str:
    r = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": payload})
    assert r.status_code == 200, r.text
    return r.json()["job_id"]


def hidden(client: WorkerClient, payload: str, **extra):
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": "demo:sha256", "payload": payload,
        "expected_result": sha256_text(payload), **extra})
    assert r.status_code == 200, r.text
    return r.json()


def claim(client: WorkerClient, worker: str = "wk-a"):
    return client.post("/v1/jobs/next", params={"worker_id": worker})


def do(client: WorkerClient, clock: Clock, job: dict, worker: str = "wk-a") -> None:
    result = sha256_text(job["payload"])
    r = client.post(f"/v1/jobs/{job['job_id']}/submit", json={
        "worker_id": worker, "result": result, "result_hash": sha256_text(result),
        "started_at": int(clock()), "completed_at": int(clock()),
        **receipt(client, job["job_id"])})
    assert r.status_code == 200, r.text


def created_public(client: WorkerClient, job_id: str) -> int:
    page = client.get(f"/v1/jobs/{job_id}").json()
    return next(e["at"] for e in page["events"] if e["event"] == "job_created")


def health(client: WorkerClient) -> dict:
    return client.get("/v1/operator/health", headers=OP).json()


def make_pool(tmp_path: Path, clock: Clock, n: int) -> Path:
    pool = tmp_path / "pool.json"
    challenge_pool.init_pool(pool, clock())
    p = challenge_pool.load_pool(pool)
    challenge_pool.add_tests(p, challenge_pool.make_demo_tests(n), "make-demo", clock())
    challenge_pool.save_pool(pool, p)
    return pool


# -- the leak, replayed ---------------------------------------------------------------------

def replay(tmp_path: Path, lo: int, hi: int) -> dict[str, dict[str, int]]:
    """30 normal jobs from submitters at their own random times (20-120 s apart), and one
    `challenge_pool issue --count 10` in the middle. One rig takes and does everything,
    second by second, then guesses "test" for any job made within a second of another job
    it saw. Returns how many of each kind it flagged."""
    client, clock, app = make(tmp_path, lo, hi)
    pool = make_pool(tmp_path, clock, 10)
    t0 = int(clock())
    gaps = random.Random(11)
    normal_at, t = set(), t0
    for _ in range(30):
        t += gaps.randint(20, 120)
        normal_at.add(t)
    issue_at = t0 + (t - t0) // 2
    kinds: dict[str, str] = {}
    seen: dict[str, int] = {}
    for second in range(t0, t + HI + 400):
        clock.t = second
        if second in normal_at:
            kinds[work(client, f"normal job {second}")] = "work"
        if second == issue_at:
            out = challenge_pool.issue_tests(pool, client, OPERATOR, 10, now=clock,
                                             wait=lambda s: None)
            assert len(out["issued"]) == 10, out
            kinds.update({i["job_id"]: "test" for i in out["issued"]})
        app.state.release_held()
        while (r := claim(client)).status_code == 200:
            job = r.json()
            seen[job["job_id"]] = created_public(client, job["job_id"])
            do(client, clock, job)
    assert set(seen) == set(kinds)  # the rig saw and did every job, tests included
    flagged = {j for j, at in seen.items()
               if any(abs(at - other) <= 1 for k, other in seen.items() if k != j)}
    return {kind: {"jobs": sum(1 for k in kinds.values() if k == kind),
                   "flagged": sum(1 for j in flagged if kinds[j] == kind)}
            for kind in ("test", "work")}


def test_without_the_hold_a_batch_of_tests_gives_itself_away(tmp_path: Path) -> None:
    """Guards the test below: the old behaviour (hold off) really leaks. All 10 tests were
    made in the same second; no two normal jobs were. Right 40 times out of 40."""
    out = replay(tmp_path, 0, 0)
    assert out == {"test": {"jobs": 10, "flagged": 10}, "work": {"jobs": 30, "flagged": 0}}


def test_with_the_hold_tests_sent_together_come_out_apart(tmp_path: Path) -> None:
    out = replay(tmp_path, LO, HI)
    # The same guess now spots at most a couple of tests, by chance (two random seconds a
    # second apart), and the price of guessing is the same for tests and normal work.
    assert out["test"]["flagged"] <= 2, out
    assert out["test"]["flagged"] <= out["work"]["flagged"] + 2, out


# -- held out of sight, then a normal job ---------------------------------------------------

def test_a_new_hidden_test_is_held_out_of_sight(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    before = client.get("/health").json()["jobs"].get("queued", 0)
    made_at = int(clock())
    reply = hidden(client, "held test")
    job_id = reply["job_id"]
    # The operator's reply says it is held and for how long; rigs see nothing of it.
    assert reply["release"]["rule"] == "test-spread-v1"
    assert LO <= reply["release"]["held_seconds"] <= HI
    stored = ledger.get_job(job_id)
    assert stored["release_at"] == made_at + reply["release"]["held_seconds"]
    assert claim(client, "wk-a").status_code == 404 and claim(client, "wk-b").status_code == 404
    assert client.get(f"/v1/jobs/{job_id}").status_code == 404
    assert [e["event"] for e in ledger.events(job_id)] == ["test_held"]
    assert client.get("/health").json()["jobs"].get("queued", 0) == before
    h = health(client)
    assert h["hidden_tests"]["waiting_for_release"] == 1
    assert h["audits"]["waiting_for_release"] == 0  # counted as a test, not a re-check
    assert not any("release time" in w for w in h["warnings"])


def test_it_comes_out_at_its_own_second_with_a_fresh_signed_deadline(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger, signer = app.state.ledger, app.state.signer
    work(client, "normal work first")  # gives the test a window to copy
    first = claim(client, "wk-b")
    assert first.status_code == 200
    # Answered, so its lease can't run out (and requeue it) before the test comes out:
    # the hold is a random 60-600 s and a lease is 60 s.
    do(client, clock, first.json(), "wk-b")
    made_at = int(clock())
    job_id = hidden(client, "a test")["job_id"]
    release_at = ledger.get_job(job_id)["release_at"]
    clock.t = release_at - 1
    assert app.state.release_held() == 0 and claim(client).status_code == 404
    clock.t = release_at + 2  # the timer runs a little late
    assert app.state.release_held() == 1 and app.state.release_held() == 0
    job = claim(client).json()
    assert job["job_id"] == job_id
    assert created_public(client, job_id) == release_at + 2 != made_at
    assert job["expires_at"] == release_at + 2 + WINDOW
    assert verify_manifest({k: job[k] for k in SIGNED_FIELDS}, job["signature"],
                           signer.public_key_hex)
    # The public page never mentions the wait.
    page = client.get(f"/v1/jobs/{job_id}").json()
    assert [e["event"] for e in page["events"]] == ["job_created", "job_leased"]
    # And it is still a hidden test, checked against its answer.
    do(client, clock, job)
    assert ledger.submission(job_id)["audit_status"] == "passed-challenge"


def test_the_wait_is_random_and_within_the_limits(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    made_at = int(clock())
    waits = [app.state.ledger.get_job(hidden(client, f"t{i}")["job_id"])["release_at"] - made_at
             for i in range(12)]
    assert all(LO <= w <= HI for w in waits)
    assert len(set(waits)) >= 10  # not one fixed delay, not one shared second


def test_an_aimed_test_is_assigned_when_it_comes_out(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    reply = hidden(client, "aimed", target_worker="wk-b")
    assert reply["assigned_worker"] is None  # picked at release, not now
    assert claim(client, "wk-b").status_code == 404
    # Held, it isn't "waiting for a rig" (no false alarm about the named rig).
    h = health(client)
    assert h["aimed_tests"]["waiting_for_rig"] == 0
    assert not any("waiting for a rig" in w for w in h["warnings"])
    clock.t = ledger.get_job(reply["job_id"])["release_at"]
    claim(client, "wk-a")  # keeps both rigs active
    claim(client, "wk-b")
    assert app.state.release_held() == 1
    stored = ledger.get_job(reply["job_id"])
    assert stored["assigned_worker"] == "wk-b"
    assert stored["assigned_until"] == stored["expires_at"]  # the named rig keeps it
    assert claim(client, "wk-a").status_code == 404
    assert claim(client, "wk-b").json()["job_id"] == reply["job_id"]


def test_a_tier_aimed_test_picks_its_rig_when_it_comes_out(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    reply = hidden(client, "aimed at new rigs", target_tier="new")
    clock.t = ledger.get_job(reply["job_id"])["release_at"]
    enroll(client, "wk-late")  # joins during the wait
    for w in ("wk-a", "wk-b"):
        claim(client, w)
    assert app.state.release_held() == 1
    assert ledger.get_job(reply["job_id"])["assigned_worker"] in {"wk-a", "wk-b", "wk-late"}


def test_hold_off_queues_at_once(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path, 0, 0)
    reply = hidden(client, "now")
    assert reply["release"]["held_seconds"] == 0
    assert app.state.ledger.get_job(reply["job_id"])["release_at"] is None
    assert claim(client).json()["job_id"] == reply["job_id"]


def test_a_revealed_test_is_still_refused_before_it_is_held(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    job_id = hidden(client, "used once")["job_id"]
    clock.t = ledger.get_job(job_id)["release_at"]
    app.state.release_held()
    do(client, clock, claim(client).json())
    clock.t += 10
    copy = tmp_path / "copy.sqlite3"
    ledger_copy.export_copy(app.state.settings.database_path, copy, until=int(clock.t),
                            now=int(clock.t))
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": "demo:sha256", "payload": "used once",
        "expected_result": sha256_text("used once")})
    assert r.status_code == 409 and "already a hidden test" in r.json()["detail"]


# -- the operator's view --------------------------------------------------------------------

def test_a_period_with_a_held_test_waits_before_it_can_be_shared(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    hidden(client, "not out yet")
    clock.t += 1
    with pytest.raises(ledger_copy.CopyError, match="still queued"):
        ledger_copy.export_copy(app.state.settings.database_path, tmp_path / "copy.sqlite3",
                                until=int(clock.t), now=int(clock.t))


def test_a_late_release_is_reported_for_tests_too(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    job_id = hidden(client, "late")["job_id"]
    clock.t = app.state.ledger.get_job(job_id)["release_at"] + 3600
    assert claim(client).status_code == 404  # requests sweep; a held test doesn't expire
    assert app.state.ledger.get_job(job_id)["status"] == "queued"
    h = health(client)
    assert h["hidden_tests"]["release_overdue"] == 1
    assert any("hidden test(s)" in w and "release timer isn't running" in w
               for w in h["warnings"])
    assert app.state.release_held() == 1
    assert claim(client).json()["expires_at"] == int(clock.t) + WINDOW


def test_window_and_settings_warnings_see_held_tests(pinned, tmp_path: Path) -> None:
    """`test-window-v1` and `test-settings-v1` warn about open tests. A held test counts: its
    window is measured from its release, and its settings are known from the start."""
    import json
    client, clock, app = make(tmp_path)

    def llm(prompt: str, max_tokens: int) -> str:
        return json.dumps({"model_id": MODEL_ID, "prompt": prompt, "max_tokens": max_tokens,
                           "seed": 7, "timeout_s": 30})
    for i in range(6):
        r = client.post("/v1/jobs", json={"task_type": "llm:generate",
                                          "payload": llm(f"q{i}", 16)})
        assert r.status_code == 200, r.text
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": "llm:generate", "payload": llm("odd one", 99),
        "expected_result": "x", "ttl_seconds": 777})
    assert r.status_code == 200, r.text
    assert app.state.ledger.get_job(r.json()["job_id"])["release_at"] is not None
    # A second test that matches normal work: copied window, usual settings. Not flagged,
    # even though its deadline is (release + 300 s), far from its creation second.
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": "llm:generate", "payload": llm("normal-looking", 16),
        "expected_result": "x"})
    assert r.status_code == 200, r.text
    h = health(client)
    assert h["hidden_tests"]["waiting_for_release"] == 2
    assert h["hidden_test_windows"]["open"] == 2
    assert h["hidden_test_windows"]["unlike_work"] == 1
    assert h["hidden_test_settings"]["unlike_work"] == 1


# -- settings -------------------------------------------------------------------------------

def test_the_coordinator_holds_tests_by_default(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "db.sqlite3"))
    for name in ("TEST_DELAY_MIN_SECONDS", "TEST_DELAY_MAX_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    s = get_settings()
    assert (s.test_delay_min_seconds, s.test_delay_max_seconds) == (60, 600)
    monkeypatch.setenv("TEST_DELAY_MAX_SECONDS", "0")  # one setting turns it off
    s = get_settings()
    assert (s.test_delay_min_seconds, s.test_delay_max_seconds) == (0, 0)
    monkeypatch.setenv("TEST_DELAY_MAX_SECONDS", "30")
    assert get_settings().test_delay_min_seconds == 30


def test_settings_refuse_a_minimum_above_the_maximum(monkeypatch, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="TEST_DELAY_MIN_SECONDS"):
        Settings(database_path=tmp_path / "x", test_delay_min_seconds=10,
                 test_delay_max_seconds=5)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "db.sqlite3"))
    monkeypatch.setenv("TEST_DELAY_MIN_SECONDS", "700")
    monkeypatch.setenv("TEST_DELAY_MAX_SECONDS", "600")
    with pytest.raises(ValueError, match="TEST_DELAY_MIN_SECONDS"):
        get_settings()


def test_only_rechecks_and_tests_can_be_held(tmp_path: Path) -> None:
    from app.ledger import Ledger
    from tests.test_audits import T0
    ledger = Ledger(tmp_path / "db.sqlite3")
    fields = {"job_id": "j1", "task_type": "demo:sha256", "payload": "x", "payload_hash": "h",
              "reward_points": 1, "expires_at": T0 + 300, "schema_version": "bnh-job/1",
              "model_sha256": None}
    with pytest.raises(ValueError, match="hidden tests"):
        with ledger._tx() as db:
            ledger._insert_job(db, fields, "sig", 2, T0, "work", release_at=T0 + 60)
    assert ledger.get_job("j1") is None
