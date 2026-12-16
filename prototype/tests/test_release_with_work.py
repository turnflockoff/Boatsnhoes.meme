"""`release-with-work-v1` (code audit, fifty-second pass, threat model #5, #11): held
re-checks and hidden tests came out alone between bursts of normal work.

Since 0.5.71 (`recheck-release-v1`) and 0.5.88 (`test-spread-v1`) a new re-check or hidden
test is held and then released by the timer at its own random second. That hides *which*
result a re-check belongs to and keeps tests sent together apart, but the threat model
wrote down what it leaves open: "they still come out at random times rather than when
normal work does, so if normal work only ever arrives in big bursts, a lone job between
bursts is a hint". A submitter's script that queues a batch every half hour is exactly
that. A rig that calls any job made in a second with no other job near it "a test or a
re-check" picks them all out, and no normal job, before running any of them.

Now, when the newest normal jobs of a task type nearly all arrived together with others
(at least 80 % of at least 20 have another normal job within 2 s), a held job whose wait
is over stays held until the next normal job of its type is made and comes out in that
same second, at most one per normal job. If none arrives within
RELEASE_WITH_WORK_MAX_SECONDS (default 3600 when the coordinator starts normally, 0 = off)
the timer releases it alone as before, and operator health says so. Work that arrives one
job at a time at random moments is left to the timer, where a random second already blends.
"""
from __future__ import annotations

import random
import sqlite3
from pathlib import Path

import pytest

from app import challenge_pool
from app.config import Settings, get_settings
from app.ledger import BURST_MIN_WORK, RELEASE_WITH_WORK_RULE
from app.main import create_app
from app.security import sha256_text
from tests.auth_helpers import OP, OPERATOR, WorkerClient, enroll, receipt
from tests.test_audits import Clock, llm_payload, pinned  # noqa: F401  (pytest fixture)

LO, HI = 60, 600
MAX_WAIT = 3600


def make(tmp_path: Path, max_wait: int = MAX_WAIT, seed: int = 5, **overrides):
    clock = Clock()
    fields = {"database_path": tmp_path / "db" / "db.sqlite3", "operator_token": OPERATOR,
              "rate_limit_per_minute": 0, "audit_rate": 0.0, "audit_rate_new": 0.0,
              "audit_rate_suspect": 0.0, "public_settle_delay_seconds": 0,
              "public_counts_interval_seconds": 0,
              "test_delay_min_seconds": LO, "test_delay_max_seconds": HI,
              "recheck_delay_min_seconds": LO, "recheck_delay_max_seconds": HI,
              "release_with_work_max_seconds": max_wait}
    app = create_app(Settings(**(fields | overrides)), clock=clock, rng=random.Random(seed))
    client = WorkerClient(app)
    for w in ("wk-a", "wk-b"):
        enroll(client, w)
    return client, clock, app


def work(client: WorkerClient, payload: str, task_type: str = "demo:sha256") -> str:
    if task_type == "llm:generate":
        payload = llm_payload(payload)
    r = client.post("/v1/jobs", json={"task_type": task_type, "payload": payload})
    assert r.status_code == 200, r.text
    return r.json()["job_id"]


def hidden(client: WorkerClient, payload: str) -> str:
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": "demo:sha256", "payload": payload,
        "expected_result": sha256_text(payload)})
    assert r.status_code == 200, r.text
    return r.json()["job_id"]


def claim(client: WorkerClient, worker: str = "wk-a"):
    return client.post("/v1/jobs/next", params={"worker_id": worker})


def do(client: WorkerClient, clock: Clock, job: dict, worker: str) -> None:
    # demo:sha256's right answer; for an AI job, the same short text from every honest rig.
    result = sha256_text(job["payload"])
    if job["task_type"] == "llm:generate":
        result = f"The Salty {result[:6]}"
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


def burst(client: WorkerClient, tag: str, n: int, task_type: str = "demo:sha256") -> list[str]:
    """A submitter's script queuing a batch: n normal jobs in the same second."""
    return [work(client, f"batch {tag} item {i}", task_type) for i in range(n)]


def warm_up(client: WorkerClient, clock: Clock, bursts: int = 3, size: int = 8) -> None:
    """Enough bursty normal work for the coordinator to see the pattern (24 >= 20)."""
    for b in range(bursts):
        burst(client, f"warm-{b}", size)
        clock.t += 1800


# -- the leak, replayed ---------------------------------------------------------------------

def replay(tmp_path: Path, max_wait: int, audit: bool = False) -> dict[str, dict[str, int]]:
    """A script queues 8 normal jobs at once every 15-30 minutes, for 12 batches. The operator
    sends one hidden test at a time at 10 random moments between the 3rd and the last batch
    (or, with `audit`, the batches are AI jobs and every result is re-checked; only AI work
    is re-checked). Two rigs take and do everything as soon as it comes out; then a rig
    guesses "test or re-check" for any job made with no other job within 2 s.

    Counted for jobs made from the 3rd batch to the last: before it the coordinator has
    seen fewer than 20 normal jobs and can't judge (the timer releases alone, as before),
    and after the last batch nothing comes to release with (see the longest-wait test).
    The clock jumps between the seconds where something can happen (a batch, a test, a
    held job's release time or its longest wait), so the replay stays quick."""
    rates = {"audit_rate": 1.0, "audit_rate_new": 1.0} if audit else {}
    task_type = "llm:generate" if audit else "demo:sha256"
    client, clock, app = make(tmp_path, max_wait, **rates)
    t0 = int(clock())
    gaps = random.Random(11)
    batch_at, t = [], t0
    for _ in range(12):
        t += gaps.randint(900, 1800)
        batch_at.append(t)
    end = t + 2 * MAX_WAIT
    test_at = (set() if audit else
               set(random.Random(12).sample(range(batch_at[2] + 1, batch_at[-1]), 10)))
    kinds: dict[str, str] = {}
    seen: dict[str, int] = {}
    db = sqlite3.connect(tmp_path / "db" / "db.sqlite3")
    second = t0
    while second < end:
        clock.t = second
        if second in batch_at:
            kinds.update({j: "work" for j in burst(client, str(second), 8, task_type)})
        if second in test_at:
            kinds[hidden(client, f"batch {second} item 99")] = "test"
        app.state.release_held()
        for rig in ("wk-a", "wk-b"):
            while (r := claim(client, rig)).status_code == 200:
                job = r.json()
                seen[job["job_id"]] = created_public(client, job["job_id"])
                kinds.setdefault(job["job_id"], "recheck")
                do(client, clock, job, rig)
        held = [int(r[0]) for r in db.execute(
            "SELECT release_at FROM jobs WHERE release_at IS NOT NULL")]
        later = [x for x in (*batch_at, *test_at, *held, *(h + max_wait for h in held))
                 if x > second]
        second = min(later, default=end)
    db.close()
    assert set(seen) == set(kinds)  # every job came out and was done, tests included
    lone = {j for j, at in seen.items()
            if not any(abs(at - other) <= 2 for k, other in seen.items() if k != j)}
    steady = {j for j, at in seen.items() if batch_at[2] <= at <= batch_at[-1]}
    return {kind: {"jobs": sum(1 for j in steady if kinds[j] == kind),
                   "flagged": sum(1 for j in steady & lone if kinds[j] == kind)}
            for kind in ("test", "recheck", "work")}


def test_without_it_tests_between_bursts_give_themselves_away(tmp_path: Path) -> None:
    """Guards the test below: the old behaviour (timer only) really leaks."""
    out = replay(tmp_path, 0)
    assert out["test"] == {"jobs": 10, "flagged": 10}, out
    assert out["work"]["flagged"] == 0, out


def test_with_it_tests_come_out_inside_a_burst(tmp_path: Path) -> None:
    out = replay(tmp_path, MAX_WAIT)
    assert out["test"] == {"jobs": 10, "flagged": 0}, out
    assert out["work"]["flagged"] == 0, out


def test_without_it_rechecks_between_bursts_give_themselves_away(tmp_path: Path,
                                                                 pinned: None) -> None:  # noqa: F811
    out = replay(tmp_path, 0, audit=True)
    assert out["recheck"]["jobs"] >= 60, out
    # Most come out alone; the rest happen to land within 2 s of each other.
    assert out["recheck"]["flagged"] >= 0.8 * out["recheck"]["jobs"], out
    assert out["work"]["flagged"] == 0, out


def test_with_it_rechecks_come_out_inside_a_burst(tmp_path: Path,
                                                  pinned: None) -> None:  # noqa: F811
    out = replay(tmp_path, MAX_WAIT, audit=True)
    assert out["recheck"]["jobs"] >= 60, out
    assert out["recheck"]["flagged"] == 0, out
    assert out["work"]["flagged"] == 0, out


# -- the rule, piece by piece ----------------------------------------------------------------

def test_a_due_test_waits_for_the_next_normal_job_and_shares_its_second(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    warm_up(client, clock)
    job_id = hidden(client, "batch x item 99")
    release_at = ledger.get_job(job_id)["release_at"]
    clock.t = release_at + 120  # past the 60 s after which a late release is a warning
    assert app.state.release_held() == 0  # its wait is over, but no normal work came yet
    assert ledger.get_job(job_id)["release_at"] == release_at
    h = health(client)
    assert h["hidden_tests"]["waiting_for_work"] == 1
    assert h["hidden_tests"]["release_overdue"] == 0  # waiting on purpose, not a dead timer
    assert not any("release time" in w for w in h["warnings"])
    clock.t += 400
    batch = burst(client, "next", 3)
    assert ledger.get_job(job_id)["release_at"] is None
    assert created_public(client, job_id) == created_public(client, batch[0]) == clock.t


def test_one_held_job_comes_out_per_normal_job(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    warm_up(client, clock)
    tests = [hidden(client, f"batch y item {90 + i}") for i in range(3)]
    clock.t += HI + 1
    app.state.release_held()
    burst(client, "small", 2)
    out = [j for j in tests if ledger.get_job(j)["release_at"] is None]
    assert len(out) == 2
    clock.t += 1800
    burst(client, "later", 8)
    assert all(ledger.get_job(j)["release_at"] is None for j in tests)


def test_work_of_another_task_type_does_not_release_it(tmp_path: Path,
                                                      pinned: None) -> None:  # noqa: F811
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    for b in range(3):  # both task types' normal work comes in batches
        burst(client, f"warm-{b}", 8)
        burst(client, f"ai-{b}", 8, "llm:generate")
        clock.t += 1800
    assert health(client)["held_release"]["bursty_task_types"] == ["demo:sha256",
                                                                   "llm:generate"]
    job_id = hidden(client, "batch z item 99")
    clock.t += HI + 1
    app.state.release_held()
    burst(client, "ai-next", 8, "llm:generate")
    assert ledger.get_job(job_id)["release_at"] is not None
    burst(client, "next", 1)
    assert ledger.get_job(job_id)["release_at"] is None


def test_after_the_longest_wait_the_timer_releases_it_alone_and_says_so(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    warm_up(client, clock)
    job_id = hidden(client, "batch w item 99")
    release_at = ledger.get_job(job_id)["release_at"]
    clock.t = release_at + MAX_WAIT - 1
    assert app.state.release_held() == 0
    clock.t = release_at + MAX_WAIT
    assert app.state.release_held() == 1
    assert created_public(client, job_id) == clock.t
    h = health(client)
    assert h["held_release"]["rule"] == RELEASE_WITH_WORK_RULE
    assert h["held_release"]["released_alone_recently"] == 1
    assert any("without normal work" in w for w in h["warnings"])


def test_work_that_arrives_one_job_at_a_time_leaves_the_timer_alone(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    gaps = random.Random(3)
    for i in range(30):
        work(client, f"single {i}")
        clock.t += gaps.randint(20, 120)
    job_id = hidden(client, "single 99")
    release_at = ledger.get_job(job_id)["release_at"]
    clock.t = release_at
    assert app.state.release_held() == 1
    assert health(client)["held_release"]["bursty_task_types"] == []


def test_work_that_arrives_one_job_at_a_time_never_carries_a_held_job(tmp_path: Path) -> None:
    """If the timer runs late and a single normal job arrives first, the held job still
    waits for the timer: joining that job would make the only second with two jobs."""
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    gaps = random.Random(3)
    for i in range(30):
        work(client, f"single {i}")
        clock.t += gaps.randint(20, 120)
    job_id = hidden(client, "single 99")
    clock.t = ledger.get_job(job_id)["release_at"]
    work(client, "single 100")  # before the timer's next look
    assert ledger.get_job(job_id)["release_at"] is not None
    assert app.state.release_held() == 1


def test_too_little_normal_work_to_judge_leaves_the_timer_alone(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    assert BURST_MIN_WORK == 20
    burst(client, "only", 19)
    clock.t += 10
    job_id = hidden(client, "only one")
    clock.t = ledger.get_job(job_id)["release_at"]
    assert app.state.release_held() == 1


def test_off_means_the_timer_alone(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path, max_wait=0)
    ledger = app.state.ledger
    warm_up(client, clock)
    job_id = hidden(client, "batch v item 99")
    clock.t = ledger.get_job(job_id)["release_at"]
    assert app.state.release_held() == 1
    h = health(client)["held_release"]
    assert h["max_wait_seconds"] == 0 and h["waiting_for_work"] == 0
    assert h["released_alone_recently"] == 0  # the old behaviour, not a lone release


def test_health_lists_bursty_task_types(tmp_path: Path) -> None:
    client, clock, _app = make(tmp_path)
    warm_up(client, clock)
    h = health(client)["held_release"]
    assert h == {"rule": RELEASE_WITH_WORK_RULE, "schedule_rule": "steady-work-v1",
                 "max_wait_seconds": MAX_WAIT, "bursty_task_types": ["demo:sha256"],
                 "scheduled_task_types": {}, "waiting_for_work": 0,
                 "released_alone_recently": 0, "released_on_beat_recently": 0}


def test_the_public_page_of_a_released_test_shows_nothing_new(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    warm_up(client, clock)
    job_id = hidden(client, "batch u item 99")
    clock.t += HI + 1
    app.state.release_held()
    burst(client, "carrier", 2)
    page = client.get(f"/v1/jobs/{job_id}").json()
    assert [e["event"] for e in page["events"]] == ["job_created"]


# -- settings -----------------------------------------------------------------------------------

def test_started_normally_it_is_on_for_an_hour(monkeypatch: pytest.MonkeyPatch,
                                               tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "db.sqlite3"))
    monkeypatch.delenv("RELEASE_WITH_WORK_MAX_SECONDS", raising=False)
    assert get_settings().release_with_work_max_seconds == 3600
    monkeypatch.setenv("RELEASE_WITH_WORK_MAX_SECONDS", "0")
    assert get_settings().release_with_work_max_seconds == 0


def test_a_negative_wait_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        Settings(database_path=tmp_path / "db.sqlite3", release_with_work_max_seconds=-1)


def test_the_setting_name_is_known() -> None:
    from app.settings_names import COORDINATOR_SETTINGS
    assert "RELEASE_WITH_WORK_MAX_SECONDS" in COORDINATOR_SETTINGS


def test_the_pool_tool_still_issues_with_it_on(tmp_path: Path) -> None:
    client, clock, _app = make(tmp_path)
    warm_up(client, clock)
    pool = tmp_path / "pool.json"
    challenge_pool.init_pool(pool, clock())
    p = challenge_pool.load_pool(pool)
    challenge_pool.add_tests(p, challenge_pool.make_demo_tests(2), "make-demo", clock())
    challenge_pool.save_pool(pool, p)
    # Demo tests are random hex, unlike this normal work, so skip the blend check here.
    out = challenge_pool.issue_tests(pool, client, OPERATOR, 2, blend_check=False, now=clock,
                                     wait=lambda s: None)
    assert len(out["issued"]) == 2, out
