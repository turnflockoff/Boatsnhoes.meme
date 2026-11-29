"""`test-range-v1` (code audit, thirty-seventh pass, threat model #11): a hidden test's
number settings picked from another range than normal work's.

`test-settings-v1` (0.5.87) warns when an open hidden test uses a value that normal work
never uses, but only for settings normal work keeps to a few values: when every normal job
draws its own random seed, every seed is "new", so that check stays quiet. A test whose seed
comes from another range (normal work 1-1000, the pool 5000-5999) still stands out to a rig
that has seen enough normal jobs: split the seeds it has seen at their biggest gap and call
the smaller side "test" (shown before the fix below: 40 of 40 right, no warning).

Now operator health also warns (`hidden_test_ranges`) when an open hidden test's number
setting lies more than RANGE_GAPS average gaps past the lowest or highest of at least
RANGE_MIN_WORK normal values. Names only, never the values or which tests.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from app import tasks
from app.config import Settings
from app.main import create_app
from app.security import sha256_text
from tests.auth_helpers import OP, OPERATOR, WorkerClient, enroll
from tests.test_audits import MODEL_ID, Clock, pinned  # noqa: F401  (pytest fixture)
from tests.test_payload_form import claim_and_finish, hidden, job, llm, settings_warnings

pytestmark = pytest.mark.usefixtures("pinned")


def make(tmp_path: Path, seed: int = 1, **overrides):
    clock = Clock()
    fields = dict(database_path=tmp_path / "db" / "db.sqlite3", operator_token=OPERATOR,
                  rate_limit_per_minute=0, audit_rate=0.0, audit_rate_new=0.0,
                  audit_rate_suspect=0.0) | overrides
    app = create_app(Settings(**fields), clock=clock, rng=random.Random(seed))
    client = WorkerClient(app)
    enroll(client, "wk-a", capabilities=["demo:sha256", "llm:generate"])
    return client, clock, app


def health(client: WorkerClient) -> dict:
    return client.get("/v1/operator/health", headers=OP).json()


def range_warnings(client: WorkerClient) -> list[str]:
    return [w for w in health(client)["warnings"] if "well outside the range" in w]


def normal_work(client: WorkerClient, clock: Clock, values: list[dict]) -> None:
    for i, settings in enumerate(values):
        clock.t += 1
        assert job(client, json.dumps(llm(f"normal job {i}", **settings))).status_code == 200


def biggest_gap_guess(seeds: dict[str, int]) -> set[str]:
    """A rig's guess: sort every seed it has seen, cut at the biggest gap, smaller side is
    "test"."""
    order = sorted(seeds, key=seeds.__getitem__)
    cut = max(range(1, len(order)), key=lambda i: seeds[order[i]] - seeds[order[i - 1]])
    low, high = set(order[:cut]), set(order[cut:])
    return low if len(low) < len(high) else high


# -- the leak, replayed ---------------------------------------------------------------------


def test_seeds_from_another_range_gave_tests_away_and_are_now_warned_about(
        tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    rng = random.Random(37)
    normal_work(client, clock, [{"seed": rng.randint(1, 1000)} for _ in range(30)])
    tests = set()
    for i in range(10):
        out = hidden(client, json.dumps(llm(f"hidden {i}", seed=rng.randint(5000, 5999))))
        assert out.status_code == 200
        tests.add(out.json()["job_id"])
    # One rig takes every job and guesses before running any.
    seen = {}
    while len(seen) < 40:
        got = claim_and_finish(client, clock)
        seen[got["job_id"]] = json.loads(got["payload"])["seed"]
    assert biggest_gap_guess(seen) == tests  # 40 of 40 right
    # `test-settings-v1` can't see it: every normal seed is different.
    assert settings_warnings(client) == []


def test_the_operator_is_warned_while_such_tests_are_open(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = random.Random(37)
    normal_work(client, clock, [{"seed": rng.randint(1, 1000)} for _ in range(30)])
    for i in range(10):
        assert hidden(client, json.dumps(llm(f"hidden {i}", seed=rng.randint(5000, 5999)))
                      ).status_code == 200
    assert settings_warnings(client) == []  # still quiet, by design
    warns = range_warnings(client)
    assert len(warns) == 1 and warns[0].startswith("10 open hidden test(s) use a value for seed")
    assert "threat model #11" in warns[0] and "hidden_test_ranges" in warns[0]
    shown = health(client)["hidden_test_ranges"]
    assert shown == {"rule": tasks.TEST_RANGE_RULE, "open": 10, "outside_work_range": 10,
                     "settings": ["seed"], "work_jobs_compared": 200,
                     "min_work_jobs": tasks.RANGE_MIN_WORK}
    text = warns[0] + json.dumps(shown)
    assert "hidden" not in text.replace("hidden test", "").replace("hidden_test", "")
    assert not any(str(s) in text for s in range(5000, 6000))


def test_tests_drawn_like_normal_work_raise_no_warning(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = random.Random(4)
    normal_work(client, clock, [{"seed": rng.randint(1, 1000), "max_tokens": rng.randint(8, 200)}
                                for _ in range(60)])
    for i in range(20):
        assert hidden(client, json.dumps(llm(f"h{i}", seed=rng.randint(1, 1000),
                                             max_tokens=rng.randint(8, 200)))).status_code == 200
    assert range_warnings(client) == []
    assert health(client)["hidden_test_ranges"]["outside_work_range"] == 0


def test_a_value_below_the_range_counts_too(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    normal_work(client, clock, [{"seed": 5000 + 7 * i} for i in range(25)])
    assert hidden(client, json.dumps(llm("t", seed=3))).status_code == 200
    assert len(range_warnings(client)) == 1


def test_a_value_just_past_the_edge_is_not_flagged(tmp_path: Path) -> None:
    """Up to RANGE_GAPS average gaps past the edge still looks like normal work."""
    client, clock, _ = make(tmp_path)
    normal_work(client, clock, [{"seed": 100 + 10 * i} for i in range(21)])  # 100..300, gap 10
    assert hidden(client, json.dumps(llm("near", seed=330))).status_code == 200
    assert range_warnings(client) == []
    assert hidden(client, json.dumps(llm("far", seed=331))).status_code == 200
    assert health(client)["hidden_test_ranges"]["outside_work_range"] == 1


def test_too_little_normal_work_is_not_compared(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    normal_work(client, clock, [{"seed": i} for i in range(tasks.RANGE_MIN_WORK - 1)])
    assert hidden(client, json.dumps(llm("t", seed=10_000))).status_code == 200
    assert range_warnings(client) == []
    normal_work(client, clock, [{"seed": tasks.RANGE_MIN_WORK}])
    assert len(range_warnings(client)) == 1


def test_settings_kept_to_a_few_values_are_left_to_the_older_warning(tmp_path: Path) -> None:
    """One warning per cause: max_tokens always 16 in normal work is `test-settings-v1`'s."""
    client, clock, _ = make(tmp_path)
    normal_work(client, clock, [{"max_tokens": 16, "seed": i} for i in range(30)])
    assert hidden(client, json.dumps(llm("t", max_tokens=233, seed=4))).status_code == 200
    assert len(settings_warnings(client)) == 1
    assert range_warnings(client) == []


def test_every_setting_that_stands_out_is_named(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    normal_work(client, clock, [{"seed": i, "max_tokens": 10 + i, "timeout_s": 20 + i}
                                for i in range(30)])
    assert hidden(client, json.dumps(llm("a", seed=900, max_tokens=20, timeout_s=25))
                  ).status_code == 200
    assert hidden(client, json.dumps(llm("b", seed=5, timeout_s=200))).status_code == 200
    shown = health(client)["hidden_test_ranges"]
    assert shown["outside_work_range"] == 2 and shown["settings"] == ["seed", "timeout_s"]
    assert "seed, timeout_s" in range_warnings(client)[0]


def test_only_open_tests_of_the_same_type_count_and_held_ones_do(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path, test_delay_min_seconds=60, test_delay_max_seconds=60)
    normal_work(client, clock, [{"seed": i} for i in range(30)])
    odd = hidden(client, json.dumps(llm("t", seed=10_000)))
    assert odd.status_code == 200 and odd.json()["release"]["held_seconds"] == 60
    assert len(range_warnings(client)) == 1  # held, but it will come out with that seed
    assert job(client, "plain", task_type="demo:sha256").status_code == 200
    assert hidden(client, "x", expected=sha256_text("x"), task_type="demo:sha256").status_code \
        == 200
    assert health(client)["hidden_test_ranges"]["outside_work_range"] == 1
    clock.t += 61
    assert app.state.release_held() == 2
    ledger = app.state.ledger
    while ledger.get_job(odd.json()["job_id"])["status"] in ("queued", "leased"):
        claim_and_finish(client, clock)
    assert range_warnings(client) == []


def test_only_the_newest_normal_work_sets_the_range(tmp_path: Path) -> None:
    """Old normal work that used another range doesn't make a test look normal forever."""
    client, clock, _ = make(tmp_path)
    normal_work(client, clock, [{"seed": 5000 + i} for i in range(30)])
    normal_work(client, clock, [{"seed": i} for i in range(200)])
    assert hidden(client, json.dumps(llm("t", seed=5010))).status_code == 200
    assert len(range_warnings(client)) == 1


# -- the rule itself ------------------------------------------------------------------------


def test_outside_work_range_edges() -> None:
    f = tasks.outside_work_range
    spread = list(range(0, 200, 10))  # 20 values, gap 10
    assert not f(spread, 190 + 30) and f(spread, 190 + 31)
    assert not f(spread, -30) and f(spread, -31)
    assert not f(spread[:-1], 10_000)  # 19 values: too few
    assert not f([7] * 40, 8)  # a few values: the other rule's
    assert not f([1, 2] * 20, 99)
    assert not f([], 1)


def test_false_alarms_are_rare_and_other_ranges_are_caught() -> None:
    rng = random.Random(2026)
    trials = 4000
    false = sum(tasks.outside_work_range([rng.randint(1, 1000) for _ in range(20)],
                                         rng.randint(1, 1000)) for _ in range(trials))
    caught = sum(tasks.outside_work_range([rng.randint(1, 1000) for _ in range(20)],
                                          rng.randint(1500, 2500)) for _ in range(trials))
    assert false / trials < 0.015
    assert caught / trials > 0.95
