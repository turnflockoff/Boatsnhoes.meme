"""`test-points-v1` (code audit, fortieth pass): a hidden test's points.

Every job a rig takes carries its simulated `reward_points` in the signed job, before the
rig runs anything. With `POINTS_TABLE` set, every job of a type pays the table's number,
so points give nothing away. Without a table (the default), whoever queues a job picks its
points, and the private pool never sends any, so every hidden test paid the default 1
point while normal work paid whatever the submitter's script sent (10, say). A rig
guessing "test" whenever a job paid something else than usual was right every time (shown
before the fix: 40 of 40).

Now a hidden test sent without points, with no table, copies them from a random one of the
newest normal jobs of the same type; operator health warns about open tests whose points
no recent normal job of their type pays; and `blend_check` refuses such a test up front.
"""
from __future__ import annotations

import random
import secrets
from collections import Counter
from pathlib import Path

from app import challenge_pool
from app.config import Settings
from app.ledger import TEST_POINTS_RULE, WORK_WINDOW_SAMPLE
from app.main import create_app
from app.points import DEFAULT_POINTS
from app.security import sha256_text
from tests.auth_helpers import OP, OPERATOR, WorkerClient, enroll, receipt
from tests.test_audits import Clock


def make(tmp_path: Path, seed: int = 3, **extra):
    clock = Clock()
    options = {"rate_limit_per_minute": 0, "audit_rate": 0.0, "audit_rate_new": 0.0,
               "audit_rate_suspect": 0.0} | extra
    settings = Settings(database_path=tmp_path / "db" / "db.sqlite3", operator_token=OPERATOR,
                        **options)
    app = create_app(settings, clock=clock, rng=random.Random(seed))
    client = WorkerClient(app)
    enroll(client, "wk-a")
    return client, clock, app.state.ledger


def work(client: WorkerClient, payload: str, points: int | None = 10,
         task_type: str = "demo:sha256") -> str:
    body = {"task_type": task_type, "payload": payload}
    if points is not None:
        body["reward_points"] = points
    r = client.post("/v1/jobs", json=body)
    assert r.status_code == 200, r.text
    return r.json()["job_id"]


def hidden(client: WorkerClient, payload: str, points: int | None = None,
           blend_check: bool = False, task_type: str = "demo:sha256"):
    body = {"task_type": task_type, "payload": payload,
            "expected_result": sha256_text(payload)}
    if points is not None:
        body["reward_points"] = points
    if blend_check:
        body["blend_check"] = True
    return client.post("/v1/challenges", headers=OP, json=body)


def health(client: WorkerClient) -> dict:
    return client.get("/v1/operator/health", headers=OP).json()


def points_warnings(client: WorkerClient) -> list[str]:
    return [w for w in health(client)["warnings"] if "points" in w and "hidden test" in w]


def take_and_answer(client: WorkerClient, clock: Clock) -> dict:
    job = client.post("/v1/jobs/next", params={"worker_id": "wk-a"}).json()
    result = sha256_text(job["payload"])
    assert client.post(f"/v1/jobs/{job['job_id']}/submit", json={
        "worker_id": "wk-a", "result": result, "result_hash": sha256_text(result),
        "started_at": int(clock()), "completed_at": int(clock()),
        **receipt(client, job["job_id"])}).status_code == 200
    return job


# -- the leak, replayed ---------------------------------------------------------------------

def test_pool_tests_no_longer_stand_out_by_their_points(tmp_path: Path) -> None:
    """The old failure: normal work at 10 points (no table), hidden tests from the pool at
    the default 1. Now every job the rig sees pays 10, so the guess "the odd number out is
    a test" finds nothing."""
    client, clock, _ = make(tmp_path, test_delay_max_seconds=0)
    pool = tmp_path / "pool.json"
    challenge_pool.init_pool(pool, clock())
    p = challenge_pool.load_pool(pool)
    challenge_pool.add_tests(p, challenge_pool.make_demo_tests(10), "make-demo", clock())
    challenge_pool.save_pool(pool, p)
    kinds = {}
    for i in range(40):
        clock.t += 3
        if i % 4 != 3:  # normal work first: a test sent before any pays the default
            # Random hex like the pool's demo tests (`test-frame-v1`: "work 3" beside
            # "9f2c..." would give the tests away by their wording).
            kinds[work(client, secrets.token_hex(16))] = "work"
        else:
            out = challenge_pool.issue_tests(pool, client, OPERATOR, 1, now=clock,
                                             wait=lambda s: None)
            kinds[out["issued"][0]["job_id"]] = "hidden"
    seen: dict[str, Counter] = {"work": Counter(), "hidden": Counter()}
    for _ in range(40):
        job = take_and_answer(client, clock)
        seen[kinds[job["job_id"]]][job["reward_points"]] += 1
    assert seen["work"] == Counter({10: 30})
    assert seen["hidden"] == Counter({10: 10})
    assert points_warnings(client) == []


def test_reply_says_where_the_points_came_from(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    work(client, "normal", points=7)
    r = hidden(client, "secret")
    assert r.status_code == 200, r.text
    assert r.json()["points"] == {"rule": TEST_POINTS_RULE, "points": 7,
                                  "source": "copied-from-normal-work"}


# -- how the points are picked --------------------------------------------------------------

def test_points_follow_how_often_normal_work_pays_them(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path, seed=11)
    for i, pts in enumerate([10] * 6 + [5] * 3 + [50]):
        clock.t += 1
        work(client, f"w{i}", points=pts)
    picked = Counter(hidden(client, f"test {i}").json()["points"]["points"]
                     for i in range(400))
    assert set(picked) == {10, 5, 50}
    assert 190 <= picked[10] <= 290 and 80 <= picked[5] <= 160 and 15 <= picked[50] <= 70


def test_only_the_newest_normal_jobs_are_copied(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    for i in range(50):
        clock.t += 1
        work(client, f"old {i}", points=99)
    for i in range(WORK_WINDOW_SAMPLE):
        clock.t += 1
        work(client, f"new {i}", points=10)
    assert ledger.work_points("demo:sha256") == [10] * WORK_WINDOW_SAMPLE
    assert {hidden(client, f"t{i}").json()["points"]["points"] for i in range(30)} == {10}


def test_only_the_same_task_type_is_copied(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path)
    work(client, "demo work", points=42)
    assert ledger.work_points("llm:generate") == []
    assert ledger.work_points("demo:sha256") == [42]


def test_no_normal_work_falls_back_to_the_default(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    r = hidden(client, "lonely")
    assert r.json()["points"] == {"rule": TEST_POINTS_RULE, "points": DEFAULT_POINTS,
                                  "source": "default-no-normal-work"}


def test_hidden_tests_and_rechecks_are_never_copied(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path, audit_rate=1.0, audit_rate_new=1.0,
                                 recheck_delay_max_seconds=0)
    assert hidden(client, "first", points=777).json()["points"]["source"] == "as-asked"
    work(client, "normal", points=10)
    enroll(client, "wk-b")
    take_and_answer(client, clock)  # the test (oldest first) or the work; both get answered
    take_and_answer(client, clock)
    assert ledger.work_points("demo:sha256") == [10]
    assert {hidden(client, f"t{i}").json()["points"]["points"] for i in range(10)} == {10}


def test_a_number_the_operator_sends_is_used_as_is(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    work(client, "normal", points=10)
    r = hidden(client, "chosen", points=3)
    assert r.status_code == 200
    assert r.json()["points"] == {"rule": TEST_POINTS_RULE, "points": 3, "source": "as-asked"}


# -- with a points table nothing changes ----------------------------------------------------

def test_points_table_still_decides(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path, points_table=(("demo:sha256", 4), ("llm:generate", 10)))
    work(client, "normal", points=None)
    r = hidden(client, "table")
    assert r.json()["points"] == {"rule": TEST_POINTS_RULE, "points": 4,
                                  "source": "points-table"}
    assert hidden(client, "wrong", points=9).status_code == 422
    assert points_warnings(client) == []


# -- operator health ------------------------------------------------------------------------

def test_health_warns_about_tests_whose_points_stand_out(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    for i in range(5):
        work(client, f"w{i}", points=10)
    assert hidden(client, "odd", points=1).status_code == 200
    assert hidden(client, "fine").status_code == 200
    h = health(client)
    assert h["hidden_test_points"] == {"rule": TEST_POINTS_RULE, "open": 2, "unlike_work": 1,
                                       "work_jobs_compared": WORK_WINDOW_SAMPLE}
    warned = points_warnings(client)
    assert len(warned) == 1 and warned[0].startswith("1 open hidden test(s) pay")
    # Never the numbers themselves: the warning may be pasted somewhere public.
    assert " 1 point" not in warned[0] and "10" not in warned[0]


def test_health_stays_quiet_without_normal_work_to_compare(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    hidden(client, "alone", points=5)
    assert health(client)["hidden_test_points"]["unlike_work"] == 0
    assert points_warnings(client) == []


def test_health_ignores_finished_tests(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path, test_delay_max_seconds=0)
    hidden(client, "odd", points=1)
    take_and_answer(client, clock)
    work(client, "later", points=10)
    assert health(client)["hidden_test_points"]["open"] == 0
    assert points_warnings(client) == []


# -- blend check ----------------------------------------------------------------------------

def test_blend_check_refuses_odd_points_and_queues_nothing(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path)
    for i in range(3):
        work(client, f"w{i}", points=10)
    before = health(client)["hidden_test_points"]["open"]
    r = hidden(client, "odd", points=1, blend_check=True)
    assert r.status_code == 409
    assert "reward_points" in r.json()["detail"] and "nothing was queued" in r.json()["detail"]
    assert health(client)["hidden_test_points"]["open"] == before == 0
    assert ledger.blend_check("demo:sha256", "x", reward_points=1) == ["reward_points"]
    assert ledger.blend_check("demo:sha256", "x", reward_points=10) == []
    assert ledger.blend_check("demo:sha256", "x") == []


def test_blend_check_passes_copied_points(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    work(client, "w", points=10)
    r = hidden(client, "copied", blend_check=True)
    assert r.status_code == 200, r.text
    assert r.json()["points"]["points"] == 10


def test_without_blend_check_odd_points_are_queued_and_warned(tmp_path: Path) -> None:
    """`blend_check` stays off by default on the API (older scripts keep working): the
    test is queued as asked and operator health warns. The pool never sends points, so
    with no table its tests always copy them."""
    client, _, _ = make(tmp_path)
    work(client, "w", points=10)
    r = hidden(client, "explicit", points=1)  # blend_check off: queued, health warns
    assert r.status_code == 200
    assert len(points_warnings(client)) == 1
