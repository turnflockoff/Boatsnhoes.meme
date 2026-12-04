"""`test-grid-v1` (code audit, fiftieth pass, threat model #11): a hidden test's number
setting inside normal work's range, but off the step normal work always uses.

`test-range-v1` (0.5.89) warns when an open hidden test's seed, `max_tokens` or timeout lies
well outside the range normal work spreads it over. Its own notes left one gap: "a value
inside the range but where normal work never puts one, e.g. odd seeds when normal work uses
even ones, still isn't caught". A submitter's script that draws `2 * randint(...)`, or
rounds `max_tokens` to a multiple of 64, or a timeout to a multiple of 30, puts every
normal value on one grid. A hand-written test that is off that grid (seed 4517 among even
seeds) stands out to a rig that has seen enough normal jobs: "odd seed = test" (shown
before the fix below: 10 of 10 tests spotted, no normal job flagged, no warning).

Now operator health also warns (`hidden_test_grids`) when every one of at least
RANGE_MIN_WORK spread-out normal values sits on one step (the largest whole number that
divides the distance between every pair of them, 2 or more) and an open test's value
doesn't. The blend check (`blend-check-v1`) refuses such a test before it is queued.
Names only, never the values, the step or which tests.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from app import tasks
from app.ledger import Ledger
from tests.auth_helpers import OP, WorkerClient
from tests.test_audits import MODEL_ID, Clock, pinned  # noqa: F401  (pytest fixture)
from tests.test_payload_form import claim_and_finish, hidden, llm, settings_warnings
from tests.test_test_range import health, make, normal_work, range_warnings

pytestmark = pytest.mark.usefixtures("pinned")


def grid_warnings(client: WorkerClient) -> list[str]:
    return [w for w in health(client)["warnings"] if "off the step" in w]


def even_seed_work(client: WorkerClient, clock: Clock, count: int = 30,
                   rng_seed: int = 50) -> random.Random:
    """Normal work from a script that only ever draws even seeds, 2-2000."""
    rng = random.Random(rng_seed)
    normal_work(client, clock, [{"seed": 2 * rng.randint(1, 1000)} for _ in range(count)])
    return rng


# -- the leak, replayed ---------------------------------------------------------------------


def test_odd_seeds_among_even_ones_gave_tests_away_and_are_now_warned_about(
        tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = even_seed_work(client, clock)
    tests = set()
    for i in range(10):
        out = hidden(client, json.dumps(llm(f"hidden {i}", seed=2 * rng.randint(1, 999) + 1)))
        assert out.status_code == 200
        tests.add(out.json()["job_id"])
    # One rig takes every job and guesses before running any.
    seen = {}
    while len(seen) < 40:
        got = claim_and_finish(client, clock)
        seen[got["job_id"]] = json.loads(got["payload"])["seed"]
    assert {j for j, s in seen.items() if s % 2} == tests  # 10 of 10, no normal job flagged
    # Neither older warning could see it: every seed is different and inside the range.
    assert settings_warnings(client) == [] and range_warnings(client) == []


def test_the_operator_is_warned_while_such_tests_are_open(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = even_seed_work(client, clock)
    for i in range(10):
        assert hidden(client, json.dumps(llm(f"h{i}", seed=2 * rng.randint(1, 999) + 1))
                      ).status_code == 200
    warns = grid_warnings(client)
    assert len(warns) == 1 and warns[0].startswith("10 open hidden test(s) use a value for seed")
    assert "threat model #11" in warns[0] and "hidden_test_grids" in warns[0]
    shown = health(client)["hidden_test_grids"]
    assert shown == {"rule": tasks.TEST_GRID_RULE, "open": 10, "off_work_grid": 10,
                     "settings": ["seed"], "work_jobs_compared": 200,
                     "min_work_jobs": tasks.RANGE_MIN_WORK}


def test_the_warning_gives_no_values_step_or_test_away(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    even_seed_work(client, clock)
    assert hidden(client, json.dumps(llm("h", seed=1001))).status_code == 200
    text = grid_warnings(client)[0] + json.dumps(health(client)["hidden_test_grids"])
    assert "1001" not in text and "even" not in text and "step 2" not in text
    assert "job_id" not in text and "hidden " not in text.replace("hidden test", "")


def test_tests_drawn_like_normal_work_raise_no_warning(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = even_seed_work(client, clock, count=60)
    for i in range(20):
        assert hidden(client, json.dumps(llm(f"h{i}", seed=2 * rng.randint(1, 1000)))
                      ).status_code == 200
    assert grid_warnings(client) == []
    assert health(client)["hidden_test_grids"]["off_work_grid"] == 0


def test_a_grid_that_does_not_start_at_zero_counts_too(tmp_path: Path) -> None:
    """Odd seeds only (1, 3, 5 ...): no number divides them all, but the distances between
    them are all even, so an even test seed is off their grid."""
    client, clock, _ = make(tmp_path)
    rng = random.Random(3)
    normal_work(client, clock, [{"seed": 2 * rng.randint(0, 999) + 1} for _ in range(30)])
    assert hidden(client, json.dumps(llm("on", seed=777))).status_code == 200
    assert grid_warnings(client) == []
    assert hidden(client, json.dumps(llm("off", seed=778))).status_code == 200
    assert health(client)["hidden_test_grids"]["off_work_grid"] == 1


@pytest.mark.parametrize("name, step, base, on, off", [
    ("max_tokens", 8, 0, 96, 100),        # rounded to 8
    ("timeout_s", 5, 0, 60, 62),          # rounded to 5 seconds
    ("seed", 1000, 7, 5007, 5000),        # 7, 1007, 2007 ...
])
def test_other_steps_and_settings(tmp_path: Path, name, step, base, on, off) -> None:
    client, clock, _ = make(tmp_path)
    # 30 jobs over 25 different grid points, so normal work spreads the setting out.
    values = [base + step * (1 + i % 25) for i in range(30)]
    normal_work(client, clock, [{name: v, "seed": 2 * i} if name != "seed" else {name: v}
                                for i, v in enumerate(values)])
    even = {} if name == "seed" else {"seed": 8}  # on normal work's seed grid
    assert hidden(client, json.dumps(llm("on", **{name: on} | even))).status_code == 200
    assert grid_warnings(client) == []
    assert hidden(client, json.dumps(llm("off", **{name: off} | even))).status_code == 200
    shown = health(client)["hidden_test_grids"]
    assert shown["off_work_grid"] == 1 and shown["settings"] == [name]


def test_too_little_normal_work_is_not_compared(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    normal_work(client, clock, [{"seed": 2 * (i + 1)} for i in range(tasks.RANGE_MIN_WORK - 1)])
    assert hidden(client, json.dumps(llm("t", seed=11))).status_code == 200
    assert grid_warnings(client) == []
    normal_work(client, clock, [{"seed": 2 * tasks.RANGE_MIN_WORK}])
    assert len(grid_warnings(client)) == 1


def test_settings_kept_to_a_few_values_are_left_to_the_older_warning(tmp_path: Path) -> None:
    """One warning per cause: max_tokens always 32 or 64 is `test-settings-v1`'s."""
    client, clock, _ = make(tmp_path)
    normal_work(client, clock, [{"max_tokens": 32 * (1 + i % 2), "seed": i} for i in range(30)])
    assert hidden(client, json.dumps(llm("t", max_tokens=33, seed=4))).status_code == 200
    assert len(settings_warnings(client)) == 1
    assert grid_warnings(client) == []


def test_far_outside_and_off_grid_is_named_by_both_rules(tmp_path: Path) -> None:
    """Each rule says what it sees; the operator gets both reasons."""
    client, clock, _ = make(tmp_path)
    even_seed_work(client, clock)
    assert hidden(client, json.dumps(llm("t", seed=99_999))).status_code == 200
    assert len(range_warnings(client)) == 1 and len(grid_warnings(client)) == 1


def test_every_setting_that_is_off_the_step_is_named(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    normal_work(client, clock, [{"seed": 2 * i, "max_tokens": 8 * (i + 1),
                                 "timeout_s": 10 + i} for i in range(30)])
    assert hidden(client, json.dumps(llm("a", seed=21, max_tokens=24, timeout_s=25))
                  ).status_code == 200
    assert hidden(client, json.dumps(llm("b", seed=20, max_tokens=100, timeout_s=26))
                  ).status_code == 200
    shown = health(client)["hidden_test_grids"]
    assert shown["off_work_grid"] == 2 and shown["settings"] == ["max_tokens", "seed"]
    assert "max_tokens, seed" in grid_warnings(client)[0]


def test_only_open_tests_count(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    even_seed_work(client, clock)
    odd = hidden(client, json.dumps(llm("t", seed=101))).json()["job_id"]
    assert len(grid_warnings(client)) == 1
    while app.state.ledger.get_job(odd)["status"] in ("queued", "leased"):
        claim_and_finish(client, clock)
    assert grid_warnings(client) == []


def test_only_the_newest_normal_work_sets_the_grid(tmp_path: Path) -> None:
    """Old normal work on another grid doesn't make an off-grid test look normal forever."""
    client, clock, _ = make(tmp_path)
    normal_work(client, clock, [{"seed": 2 * i + 1} for i in range(30)])  # old: odd
    normal_work(client, clock, [{"seed": 4 * i} for i in range(200)])  # newest 200: x4
    assert hidden(client, json.dumps(llm("t", seed=402))).status_code == 200
    assert len(grid_warnings(client)) == 1


# -- the blend check refuses such a test before it is queued -------------------------------


def checked(client: WorkerClient, payload: dict):
    return client.post("/v1/challenges", headers=OP, json={
        "task_type": "llm:generate", "payload": json.dumps(payload),
        "expected_result": "The Salty Hoe", "blend_check": True})


def test_the_blend_check_refuses_an_off_grid_test(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    even_seed_work(client, clock)
    before = health(client)["hidden_test_grids"]["open"]
    out = checked(client, llm("hidden job 1", seed=1001))  # as long as normal questions
    assert out.status_code == 409
    detail = out.json()["detail"]
    assert tasks.BLEND_CHECK_STANDS_OUT in detail and detail.endswith(
        "by: seed; nothing was queued (blend-check-v1)") and "1001" not in detail
    assert health(client)["hidden_test_grids"]["open"] == before  # nothing queued
    assert checked(client, llm("hidden job 1", seed=1002)).status_code == 200


def test_the_check_and_the_warning_always_agree(tmp_path: Path) -> None:
    """Property: for random seeds, the blend check names `seed` exactly when the grid
    warning would flag the test once queued (one rule, two places)."""
    client, clock, _ = make(tmp_path)
    even_seed_work(client, clock)
    ledger = Ledger(tmp_path / "db" / "db.sqlite3")
    rng = random.Random(8)
    for i in range(40):
        out = hidden(client, json.dumps(llm(f"p{i}", seed=rng.randint(1, 2000))))
        assert out.status_code == 200
        warned = bool(grid_warnings(client))
        with ledger._connect() as db:
            stored = db.execute("SELECT payload FROM jobs WHERE job_id=?",
                                (out.json()["job_id"],)).fetchone()[0]
            db.execute("UPDATE jobs SET status='expired' WHERE job_kind='challenge'")
        assert ("seed" in ledger.blend_check("llm:generate", stored)) == warned


# -- the rule itself ------------------------------------------------------------------------


def test_work_step() -> None:
    f = tasks.work_step
    assert f([2 * i for i in range(1, 21)]) == 2
    assert f([2 * i + 1 for i in range(20)]) == 2
    assert f([7 + 1000 * i for i in range(20)]) == 1000
    assert f(list(range(20))) == 1
    assert f([]) == 0 and f([5] * 20) == 0


def test_off_work_grid_edges() -> None:
    f = tasks.off_work_grid
    evens = [2 * i for i in range(20)]  # 20 different values, step 2
    assert f(evens, 1001) and f(evens, -1) and not f(evens, 1000) and not f(evens, -40)
    assert not f(evens[:-1], 1001)  # 19 values: too few
    assert not f([4, 8] * 20, 5)  # a few values: the other rule's
    assert not f(list(range(20)), 1001)  # step 1: no grid
    assert not f([], 1)


def test_false_alarms_are_rare_and_off_grid_tests_are_caught() -> None:
    """Random normal seeds almost never share a step (20 of them all even or all odd by
    chance: about 1 in 500,000), so a test drawn the same way is almost never flagged."""
    rng = random.Random(2026)
    trials = 4000
    false = sum(tasks.off_work_grid([rng.randint(1, 1000) for _ in range(20)],
                                    rng.randint(1, 1000)) for _ in range(trials))
    caught = sum(tasks.off_work_grid([2 * rng.randint(1, 500) for _ in range(20)],
                                     2 * rng.randint(1, 500) + 1) for _ in range(trials))
    assert false == 0
    assert caught == trials
