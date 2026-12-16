"""`steady-work-v1` (code audit, fifty-third pass, threat model #5, #11): held re-checks and
hidden tests came out off the beat of normal work that arrives on a fixed schedule.

Since 0.5.106 (`release-with-work-v1`) a held job of a task type whose normal work comes in
batches waits for the next batch. Work that arrives one job at a time was left to the timer,
because a random second blends in with random arrivals. The 0.5.106 build log wrote down
what that leaves open: a submitter's script that queues one job *on a fixed schedule*
(every 2 minutes, say). Then every normal job sits on the beat, and a job made between
beats is a re-check or a hidden test. A rig that learns the beat from the public job pages
picks them all out, and no normal job, before running any of them.

Now, when the newest normal jobs of a task type (at least 20) arrived one at a time at
nearly the same gap (at least 80 % of the gaps within max(2 s, 10 %) of the middle gap, and
that gap at least 10 s), a held job whose wait is over waits for the next normal job of its
type and comes out in that same second, one per normal job, as for batches. That can't hide
everything: the second it shares has two jobs where normal ones have one, so a rig can tell
*one of the two* was held, but not which, so it has to do both honestly. Operator health
counts these and says so. Work at random moments is still left to the timer.
"""
from __future__ import annotations

import random
import sqlite3
from collections import Counter
from pathlib import Path

from app.ledger import BURST_MIN_WORK, RELEASE_WITH_WORK_RULE, STEADY_WORK_RULE
from tests.auth_helpers import WorkerClient
from tests.test_audits import Clock, pinned  # noqa: F401  (pytest fixture)
from tests.test_release_with_work import (
    HI,
    MAX_WAIT,
    burst,
    claim,
    created_public,
    do,
    health,
    hidden,
    make,
    work,
)

BEAT = 120  # one normal job every 2 minutes


def on_schedule(client: WorkerClient, clock: Clock, n: int, beat: int = BEAT,
                jitter: int = 0, tag: str = "tick", task_type: str = "demo:sha256",
                seed: int = 4) -> list[str]:
    """A submitter's script: one normal job every `beat` seconds (give or take `jitter`)."""
    wobble = random.Random(seed)
    out = []
    for i in range(n):
        out.append(work(client, f"batch {tag} item {i}", task_type))
        clock.t += beat + (wobble.randint(-jitter, jitter) if jitter else 0)
    return out


# -- the leak, replayed ---------------------------------------------------------------------

def replay(tmp_path: Path, max_wait: int, audit: bool = False) -> dict[str, dict[str, int]]:
    """A script queues one normal job every 120 s, 120 times (4 hours). The operator sends
    one hidden test at a time at 10 random moments from the 25th tick on (or, with `audit`,
    the work is AI jobs and every result is re-checked). Two rigs take and do everything
    as soon as it comes out. Then a rig learns the beat (the most common second modulo
    120) and guesses "test or re-check" for any job made more than 2 s off it.

    Also counted: jobs that share their second with another job (the best a rig can do
    once nothing is off the beat: "one of these two was held")."""
    rates = {"audit_rate": 1.0, "audit_rate_new": 1.0} if audit else {}
    task_type = "llm:generate" if audit else "demo:sha256"
    client, clock, app = make(tmp_path, max_wait, **rates)
    t0 = int(clock())
    ticks = [t0 + i * BEAT for i in range(120)]
    end = ticks[-1] + 2 * MAX_WAIT
    test_at = (set() if audit else
               set(random.Random(12).sample(range(ticks[24] + 1, ticks[-1]), 10)))
    kinds: dict[str, str] = {}
    seen: dict[str, int] = {}
    db = sqlite3.connect(tmp_path / "db" / "db.sqlite3")
    second = t0
    while second < end:
        clock.t = second
        if second in ticks:
            kinds[work(client, f"batch tick item {ticks.index(second)}", task_type)] = "work"
        if second in test_at:
            kinds[hidden(client, f"batch tick item {9000 + sorted(test_at).index(second)}")] = "test"
        app.state.release_held()
        for rig in ("wk-a", "wk-b"):
            while (r := claim(client, rig)).status_code == 200:
                job = r.json()
                seen[job["job_id"]] = created_public(client, job["job_id"])
                kinds.setdefault(job["job_id"], "recheck")
                do(client, clock, job, rig)
        held = [int(r[0]) for r in db.execute(
            "SELECT release_at FROM jobs WHERE release_at IS NOT NULL")]
        later = [x for x in (*ticks, *test_at, *held, *(h + max_wait for h in held))
                 if x > second]
        second = min(later, default=end)
    db.close()
    assert set(seen) == set(kinds)  # every job came out and was done, tests included
    phase = Counter(at % BEAT for at in seen.values()).most_common(1)[0][0]

    def off_beat(at: int) -> bool:
        d = (at - phase) % BEAT
        return min(d, BEAT - d) > 2

    per_second = Counter(seen.values())
    # From the 25th tick (the coordinator has seen 20+ normal jobs) to the last.
    steady = {j for j, at in seen.items() if ticks[24] <= at <= ticks[-1]}
    return {kind: {"jobs": sum(1 for j in steady if kinds[j] == kind),
                   "off_beat": sum(1 for j in steady if kinds[j] == kind and off_beat(seen[j])),
                   "shared": sum(1 for j in steady
                                 if kinds[j] == kind and per_second[seen[j]] > 1)}
            for kind in ("test", "recheck", "work")}


def test_without_it_tests_between_ticks_give_themselves_away(tmp_path: Path) -> None:
    """Guards the test below: the old behaviour (timer only) really leaks."""
    out = replay(tmp_path, 0)
    assert out["test"]["jobs"] == 10 and out["test"]["off_beat"] >= 9, out
    assert out["work"]["off_beat"] == 0, out


def test_with_it_tests_come_out_on_the_beat(tmp_path: Path) -> None:
    out = replay(tmp_path, MAX_WAIT)
    assert out["test"] == {"jobs": 10, "off_beat": 0, "shared": 10}, out
    assert out["work"]["off_beat"] == 0, out
    # The honest limit: each test shares its second with exactly one normal job.
    assert out["work"]["shared"] == 10, out


def test_without_it_rechecks_between_ticks_give_themselves_away(tmp_path: Path,
                                                                pinned: None) -> None:  # noqa: F811
    out = replay(tmp_path, 0, audit=True)
    assert out["recheck"]["jobs"] >= 80, out
    assert out["recheck"]["off_beat"] >= 0.9 * out["recheck"]["jobs"], out
    assert out["work"]["off_beat"] == 0, out


def test_with_it_rechecks_come_out_on_the_beat(tmp_path: Path,
                                               pinned: None) -> None:  # noqa: F811
    out = replay(tmp_path, MAX_WAIT, audit=True)
    assert out["recheck"]["jobs"] >= 80, out
    assert out["recheck"]["off_beat"] == 0, out
    assert out["work"]["off_beat"] == 0, out


# -- the rule, piece by piece ----------------------------------------------------------------

def test_a_due_test_waits_for_the_next_tick_and_shares_its_second(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    on_schedule(client, clock, 25)
    job_id = hidden(client, "batch tick item 99")
    release_at = ledger.get_job(job_id)["release_at"]
    clock.t = release_at + 1
    assert app.state.release_held() == 0  # its wait is over, but the next tick isn't here
    h = health(client)
    assert h["hidden_tests"]["waiting_for_work"] == 1
    assert h["hidden_tests"]["release_overdue"] == 0
    clock.t += 50
    tick = work(client, "batch tick item 100")
    assert ledger.get_job(job_id)["release_at"] is None
    assert created_public(client, job_id) == created_public(client, tick) == clock.t


def test_one_held_job_comes_out_per_tick(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    on_schedule(client, clock, 25)
    tests = [hidden(client, f"batch tick item {90 + i}") for i in range(3)]
    clock.t += HI + 1
    app.state.release_held()
    out = []
    for i in range(3):
        work(client, f"batch tick item {200 + i}")
        out.append(sum(1 for j in tests if ledger.get_job(j)["release_at"] is None))
        clock.t += BEAT
    assert out == [1, 2, 3]


def test_a_cron_job_that_wobbles_a_second_still_counts_as_a_schedule(tmp_path: Path) -> None:
    client, clock, _app = make(tmp_path)
    on_schedule(client, clock, 30, jitter=1)
    assert health(client)["held_release"]["scheduled_task_types"] == {"demo:sha256": BEAT}


def test_a_fast_cron_job_gets_at_least_two_seconds(tmp_path: Path) -> None:
    """Every 12 s, give or take 2: 10 % of 12 s is barely a second, so the 2 s floor decides."""
    client, clock, _app = make(tmp_path)
    on_schedule(client, clock, 40, beat=12, jitter=2)
    assert list(health(client)["held_release"]["scheduled_task_types"]) == ["demo:sha256"]


def mostly_on_schedule(client: WorkerClient, clock: Clock, on_beat: int, off_beat: int) -> None:
    """`on_beat` gaps of exactly 120 s and `off_beat` gaps far from it, shuffled."""
    gaps = [BEAT] * on_beat + [BEAT + 60 + 7 * i for i in range(off_beat)]
    random.Random(6).shuffle(gaps)
    for i, gap in enumerate([*gaps, 0]):
        work(client, f"batch tick item {i}")
        clock.t += gap


def test_at_least_four_gaps_in_five_must_be_on_the_beat(tmp_path: Path) -> None:
    client, clock, _app = make(tmp_path)
    mostly_on_schedule(client, clock, on_beat=21, off_beat=9)  # 70 %: not a schedule
    assert health(client)["held_release"]["scheduled_task_types"] == {}


def test_four_gaps_in_five_on_the_beat_is_a_schedule(tmp_path: Path) -> None:
    client, clock, _app = make(tmp_path)
    mostly_on_schedule(client, clock, on_beat=24, off_beat=6)  # 80 %
    assert health(client)["held_release"]["scheduled_task_types"] == {"demo:sha256": BEAT}


def test_a_slow_schedule_gets_a_wider_margin(tmp_path: Path) -> None:
    """Every 15 minutes, give or take 40 s (a script that first waits for something):
    10 % of 900 s is 90 s, so it is still a schedule."""
    client, clock, _app = make(tmp_path)
    on_schedule(client, clock, 30, beat=900, jitter=40)
    scheduled = health(client)["held_release"]["scheduled_task_types"]
    assert list(scheduled) == ["demo:sha256"]
    assert abs(scheduled["demo:sha256"] - 900) <= 40  # the middle gap, not the script's own


def test_work_at_random_moments_is_not_a_schedule(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    gaps = random.Random(3)
    for i in range(60):
        work(client, f"single {i}")
        clock.t += gaps.randint(20, 220)
    assert health(client)["held_release"]["scheduled_task_types"] == {}
    job_id = hidden(client, "single 99")
    clock.t = ledger.get_job(job_id)["release_at"]
    assert app.state.release_held() == 1  # the timer, as before


def test_random_waits_around_an_average_are_not_a_schedule(tmp_path: Path) -> None:
    """Gaps drawn the way independent arrivals fall (exponential, 2 minutes on average)."""
    client, clock, _app = make(tmp_path)
    gaps = random.Random(8)
    for i in range(200):
        work(client, f"single {i}")
        clock.t += max(1, round(gaps.expovariate(1 / BEAT)))
    assert health(client)["held_release"]["scheduled_task_types"] == {}


def test_a_fast_beat_is_left_to_the_timer(tmp_path: Path) -> None:
    """A job every 5 s already blends: the timer's own second sits between two of them."""
    client, clock, _app = make(tmp_path)
    on_schedule(client, clock, 40, beat=5)
    assert health(client)["held_release"]["scheduled_task_types"] == {}


def test_too_few_ticks_to_judge_leaves_the_timer_alone(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    assert BURST_MIN_WORK == 20
    on_schedule(client, clock, 19)
    job_id = hidden(client, "batch tick item 99")
    clock.t = ledger.get_job(job_id)["release_at"]
    assert app.state.release_held() == 1


def test_batches_on_a_schedule_are_batches(tmp_path: Path) -> None:
    client, clock, _app = make(tmp_path)
    for b in range(4):
        burst(client, f"warm-{b}", 8)
        clock.t += 1800
    h = health(client)["held_release"]
    assert h["bursty_task_types"] == ["demo:sha256"]
    assert h["scheduled_task_types"] == {}


def test_off_means_the_timer_alone(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path, max_wait=0)
    ledger = app.state.ledger
    on_schedule(client, clock, 25)
    job_id = hidden(client, "batch tick item 99")
    clock.t = ledger.get_job(job_id)["release_at"]
    assert app.state.release_held() == 1
    work(client, "batch tick item 100")
    assert health(client)["held_release"]["released_on_beat_recently"] == 0


def test_after_the_longest_wait_it_comes_out_alone_and_says_so(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    ledger = app.state.ledger
    on_schedule(client, clock, 25)
    job_id = hidden(client, "batch tick item 99")
    release_at = ledger.get_job(job_id)["release_at"]
    clock.t = release_at + MAX_WAIT  # the script stopped
    assert app.state.release_held() == 1
    h = health(client)
    assert h["held_release"]["released_alone_recently"] == 1
    assert any("without normal work" in w for w in h["warnings"])


def test_health_counts_jobs_that_shared_a_tick_and_says_what_that_shows(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    on_schedule(client, clock, 25)
    h = health(client)
    assert h["held_release"] == {
        "rule": RELEASE_WITH_WORK_RULE, "schedule_rule": STEADY_WORK_RULE,
        "max_wait_seconds": MAX_WAIT, "bursty_task_types": [],
        "scheduled_task_types": {"demo:sha256": BEAT}, "waiting_for_work": 0,
        "released_alone_recently": 0, "released_on_beat_recently": 0}
    assert not any("one at a time on a schedule" in w for w in h["warnings"])
    hidden(client, "batch tick item 99")
    clock.t += HI + 1
    app.state.release_held()
    work(client, "batch tick item 100")
    h = health(client)
    assert h["held_release"]["released_on_beat_recently"] == 1
    warning = next(w for w in h["warnings"] if "one at a time on a schedule" in w)
    assert "one of the two" in warning
    clock.t += 3601  # an hour later the count is gone
    assert health(client)["held_release"]["released_on_beat_recently"] == 0


def test_batches_still_say_nothing_about_beats(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    for b in range(3):
        burst(client, f"warm-{b}", 8)
        clock.t += 1800
    hidden(client, "batch x item 99")
    clock.t += HI + 1
    app.state.release_held()
    burst(client, "next", 4)
    assert health(client)["held_release"]["released_on_beat_recently"] == 0


def test_the_public_page_of_a_released_test_shows_nothing_new(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    on_schedule(client, clock, 25)
    job_id = hidden(client, "batch tick item 99")
    clock.t += HI + 1
    app.state.release_held()
    work(client, "batch tick item 100")
    page = client.get(f"/v1/jobs/{job_id}").json()
    assert [e["event"] for e in page["events"]] == ["job_created"]
