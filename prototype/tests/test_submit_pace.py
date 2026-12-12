"""`submit-pace-v1`: a submitter tool that queues normal work at random moments.

0.5.106 and 0.5.107 made held re-checks and hidden tests come out with batched or scheduled
normal work, and both wrote down what the coordinator alone can't fix: a test that shares a
scheduled job's second makes a two-job second ("one of these two was held"), and a batch
one bigger than the usual fixed size carried a held job. The fix is on the sending side,
and there was no project tool for the sending side. `python -m app.submit` is that tool:
exponential gaps (a Poisson process) or geometric batch sizes, both memoryless, so nothing
about *when* or *how many* normal jobs arrive gives a held job away.
"""
from __future__ import annotations

import io
import json
import math
import random
import sqlite3
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

import httpx
import pytest

from app import submit
from app.ledger import BURST_GAP_SECONDS, BURSTY_SHARE, STEADY_SHARE
from tests.auth_helpers import OPERATOR
from tests.test_release_with_work import claim, created_public, do, health, hidden, make

MEAN_GAP = 120


# -- the plan --------------------------------------------------------------------------------

def test_random_pace_is_one_job_at_a_time_with_exponential_gaps() -> None:
    steps = submit.plan(20_000, "random", MEAN_GAP, rng=random.Random(1))
    assert [s.jobs for s in steps] == [(i,) for i in range(20_000)]
    gaps = [s.wait for s in steps]
    assert abs(sum(gaps) / len(gaps) - MEAN_GAP) < 0.03 * MEAN_GAP
    assert max(gaps) <= submit.MAX_GAP_FACTOR * MEAN_GAP
    # Exponential: the spread is as big as the mean (a fixed schedule has none).
    sd = math.sqrt(sum((g - MEAN_GAP) ** 2 for g in gaps) / len(gaps))
    assert 0.9 < sd / MEAN_GAP < 1.1


def test_random_pace_looks_like_neither_a_schedule_nor_batches() -> None:
    """The coordinator's own tests for a schedule (steady-work-v1) and for batches
    (release-with-work-v1), applied to the gaps: both stay far below their 80 % lines."""
    gaps = sorted(s.wait for s in submit.plan(5_000, "random", MEAN_GAP, rng=random.Random(2)))
    middle = gaps[len(gaps) // 2]
    margin = max(2, 0.1 * middle)
    on_beat = sum(abs(g - middle) <= margin for g in gaps) / len(gaps)
    assert on_beat < STEADY_SHARE / 4
    close = sum(g <= BURST_GAP_SECONDS for g in gaps) / len(gaps)
    assert close < BURSTY_SHARE / 10


def test_batch_sizes_are_geometric_so_one_extra_job_never_stands_out() -> None:
    """With geometric sizes, a batch of s + 1 is (1 - 1/mean) times as common as one of s,
    for every s: so "this batch is one bigger than usual" carries no information, except
    that a batch of 1 had nothing added. A fixed size, or sizes up to a cap, would make the
    biggest batches give a held job away."""
    mean = 6.0
    steps = submit.plan(300_000, "batches", MEAN_GAP, mean, rng=random.Random(3))
    sizes = Counter(len(s.jobs) for s in steps[:-1])  # the last batch is cut to fit
    n = sum(sizes.values())
    assert abs(sum(k * v for k, v in sizes.items()) / n - mean) < 0.05 * mean
    for s in range(1, 7):  # where there are enough batches to measure it
        ratio = sizes[s + 1] / sizes[s]
        assert abs(ratio - (1 - 1 / mean)) < 0.05, (s, ratio)
    assert max(sizes) <= submit.MAX_BATCH_FACTOR * mean
    assert sum(len(s.jobs) for s in steps) == 300_000


def test_a_batch_cut_at_the_end_still_sends_every_job_once() -> None:
    steps = submit.plan(7, "batches", 10, 20, rng=random.Random(4))
    assert [i for s in steps for i in s.jobs] == list(range(7))


@pytest.mark.parametrize("pace, gap, batch, words", [
    ("fixed", 120, 6, "--pace"), ("random", 0.5, 6, "--mean-gap"),
    ("random", 100_000, 6, "--mean-gap"), ("batches", 120, 1, "--batch-mean"),
    ("batches", 120, 101, "--batch-mean")])
def test_bad_plan_options_are_refused(pace: str, gap: float, batch: float, words: str) -> None:
    with pytest.raises(submit.SubmitError, match=words):
        submit.plan(5, pace, gap, batch)


def test_the_default_randomness_is_the_system_s() -> None:
    """Nobody can replay the plan from a seed: no rng given means secrets.SystemRandom."""
    a = submit.plan(50, "random", 60)
    b = submit.plan(50, "random", 60)
    assert [s.wait for s in a] != [s.wait for s in b]


# -- the job file ----------------------------------------------------------------------------

def write(tmp_path: Path, lines: list[Any]) -> Path:
    path = tmp_path / "jobs.jsonl"
    path.write_text("\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n",
                    encoding="utf-8")
    return path


def test_a_good_file_is_read_with_its_line_numbers(tmp_path: Path) -> None:
    path = write(tmp_path, [{"payload": "a"}, "", {"task_type": "demo:sha256", "payload": "b",
                                                   "reward_points": 3, "ttl_seconds": 300}])
    jobs = submit.read_jobs(path)
    assert [j["line"] for j in jobs] == [1, 3]
    assert jobs[1]["body"]["reward_points"] == 3


@pytest.mark.parametrize("line, words", [
    ('["payload"]', "not a JSON object"),
    ({"payload": "x", "expected_result": "y"}, "unknown field"),
    ({"payload": "x", "target_worker": "rig-1"}, "unknown field"),
    ({"task_type": "demo:sha256"}, "no payload"),
    ({"payload": 5}, "payload must be text"),
    ({"payload": ""}, "payload must be 1-"),
    ({"payload": "x" * 4097}, "payload must be 1-"),
    ({"payload": "x", "reward_points": True}, "whole number"),
    ({"payload": "x", "reward_points": 1001}, "0-1000"),
    ({"payload": "x", "ttl_seconds": 5}, "10-3600"),
    ({"payload": "x", "task_type": "shell:run"}, "task_type must be"),
    ({"task_type": "llm:generate", "payload": "not json"}, "JSON object"),
    ({"task_type": "llm:generate", "payload": json.dumps({"prompt": "hi"})}, "model_id"),
    ({"task_type": "llm:generate",
      "payload": json.dumps({"model_id": "m", "prompt": "hi", "temperature": 1})},
     "unknown key"),
    ('{"payload": "x", "payload": "y"}', "not plain JSON"),
    ('{"payload": NaN}', "not plain JSON"),
    ("{" * 40 + "}" * 40, "nested deeper"),
])
def test_a_bad_line_stops_the_run_before_anything_is_sent(tmp_path: Path, line: Any,
                                                          words: str) -> None:
    path = write(tmp_path, [{"payload": "fine"}, line, {"payload": "also fine"}])
    with pytest.raises(submit.SubmitError, match=words) as caught:
        submit.read_jobs(path)
    assert "nothing sent" in str(caught.value) and "line 2" in str(caught.value)


def test_bad_lines_are_all_named_up_to_ten(tmp_path: Path) -> None:
    path = write(tmp_path, [{"payload": 1}] * 13)
    with pytest.raises(submit.SubmitError, match=r"line 10: .*\(and 3 more\)"):
        submit.read_jobs(path)


def test_files_that_are_not_job_files_are_refused(tmp_path: Path) -> None:
    with pytest.raises(submit.SubmitError, match="no such file"):
        submit.read_jobs(tmp_path / "missing.jsonl")
    with pytest.raises(submit.SubmitError, match="not a regular file"):
        submit.read_jobs(tmp_path)
    (tmp_path / "empty.jsonl").write_text("\n\n", encoding="utf-8")
    with pytest.raises(submit.SubmitError, match="no jobs"):
        submit.read_jobs(tmp_path / "empty.jsonl")
    (tmp_path / "latin1.jsonl").write_bytes(b'{"payload": "caf\xe9"}\n')
    with pytest.raises(submit.SubmitError, match="UTF-8"):
        submit.read_jobs(tmp_path / "latin1.jsonl")


# -- sending ---------------------------------------------------------------------------------

class FakeCoordinator:
    """Answers POST /v1/jobs from a list of (status, body, headers); records what came."""

    def __init__(self, answers: list[Any]) -> None:
        self.answers = list(answers)
        self.bodies: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.bodies.append(json.loads(request.content))
        self.headers.append(dict(request.headers))
        answer = self.answers.pop(0) if self.answers else (200, None, {})
        if isinstance(answer, Exception):
            raise answer
        status, body, headers = answer
        if body is None:
            body = {"job_id": f"job-{len(self.bodies)}"}
        return httpx.Response(status, json=body, headers=headers)


def run(answers: list[Any], n: int = 3, start_at: int = 0) -> tuple[dict, FakeCoordinator,
                                                                   list[float], list[str]]:
    fake = FakeCoordinator(answers)
    client = httpx.Client(transport=httpx.MockTransport(fake), base_url="http://127.0.0.1:9")
    jobs = [{"line": i + 1, "body": {"payload": f"p{i}"}} for i in range(n)]
    waits: list[float] = []
    printed: list[str] = []
    steps = submit.plan(n, "random", 30, rng=random.Random(5))
    result = submit.send_jobs(client, jobs, {"X-Submitter-Token": "t" * 30}, steps,
                              start_at=start_at, sleep=waits.append, out=printed.append)
    return result, fake, waits, printed


def test_every_job_is_sent_after_its_wait() -> None:
    result, fake, waits, _ = run([])
    assert [q["job_id"] for q in result["queued"]] == ["job-1", "job-2", "job-3"]
    assert waits == [s.wait for s in submit.plan(3, "random", 30, rng=random.Random(5))]
    assert all(h["x-submitter-token"] == "t" * 30 for h in fake.headers)
    assert result["stopped_at"] is None


def test_a_request_limit_waits_and_tries_the_same_line_again() -> None:
    result, fake, waits, printed = run([(429, {"detail": "slow down"}, {"Retry-After": "7"}),
                                        (503, {"detail": "paused"}, {"Retry-After": "99999"})])
    assert [b["payload"] for b in fake.bodies] == ["p0", "p0", "p0", "p1", "p2"]
    assert waits[1:3] == [7, submit.MAX_RETRY_WAIT_SECONDS]
    assert result["retries"] == 2 and len(result["queued"]) == 3
    assert "429" in printed[0]


def test_retries_give_up_after_a_few_tries() -> None:
    result, fake, _, _ = run([(429, {"detail": "no"}, {"Retry-After": "1"})] * 10)
    assert len(fake.bodies) == submit.MAX_RETRIES + 1
    assert result["stopped_at"] == 1 and not result["maybe_queued"]


def test_a_refusal_stops_the_run_and_says_where_to_resume() -> None:
    result, fake, _, _ = run([(200, None, {}),
                              (422, {"detail": "\x1b[2Jbad \u202epayload"}, {})])
    assert len(fake.bodies) == 2 and result["stopped_at"] == 2
    assert "\x1b" not in result["reason"] and "\u202e" not in result["reason"]
    text = submit.result_text(result, 3)
    assert "--start-at 2" in text and "was not queued" in text


def test_lost_contact_says_the_line_may_have_been_queued() -> None:
    boom = httpx.ConnectError("reset")
    result, _, _, _ = run([(200, None, {}), boom])
    assert result["stopped_at"] == 2 and result["maybe_queued"]
    assert "may or may not" in submit.result_text(result, 3)


def test_a_reply_without_a_job_id_is_not_counted_as_queued() -> None:
    result, _, _, _ = run([(200, {"job_id": 5}, {})])
    assert result["stopped_at"] == 1 and result["maybe_queued"] and not result["queued"]


def test_resuming_skips_the_lines_already_sent() -> None:
    _, fake, waits, _ = run([], n=4, start_at=2)
    assert [b["payload"] for b in fake.bodies] == ["p2", "p3"]
    assert len(waits) == 2  # the skipped jobs' waits are skipped too


# -- the command line ------------------------------------------------------------------------

def main(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = submit.main(argv)
    return code, out.getvalue(), err.getvalue()


def test_dry_run_checks_the_file_and_sends_nothing(tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SUBMITTER_TOKEN", raising=False)
    monkeypatch.delenv("OPERATOR_TOKEN", raising=False)
    path = write(tmp_path, [{"payload": f"p{i}"} for i in range(30)])
    code, out, _ = main(["send", "--file", str(path), "--mean-gap", "60", "--pace", "batches",
                         "--dry-run"])
    assert code == 0 and "30 job(s)" in out and "Dry run: nothing sent." in out


def test_the_token_comes_from_the_environment_only(tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SUBMITTER_TOKEN", raising=False)
    monkeypatch.delenv("OPERATOR_TOKEN", raising=False)
    path = write(tmp_path, [{"payload": "p"}])
    code, _, err = main(["send", "--file", str(path), "--mean-gap", "60",
                         "--url", "http://127.0.0.1:8000"])
    assert code == 2 and "SUBMITTER_TOKEN" in err
    monkeypatch.setenv("OPERATOR_TOKEN", "o" * 30)
    assert submit.token_header() == {"X-Operator-Token": "o" * 30}
    monkeypatch.setenv("SUBMITTER_TOKEN", "s" * 30)
    assert submit.token_header() == {"X-Submitter-Token": "s" * 30}  # the narrower one wins


def test_plain_http_to_another_machine_is_refused(tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUBMITTER_TOKEN", "s" * 30)
    path = write(tmp_path, [{"payload": "p"}])
    code, _, err = main(["send", "--file", str(path), "--mean-gap", "60",
                         "--url", "http://192.0.2.7:8000"])
    assert code == 2 and "Refusing" in err and "token" in err


def test_start_at_past_the_end_is_refused(tmp_path: Path) -> None:
    path = write(tmp_path, [{"payload": "p"}, {"payload": "q"}])
    code, _, err = main(["send", "--file", str(path), "--mean-gap", "60", "--start-at", "3",
                         "--dry-run"])
    assert code == 2 and "past the last job" in err


# -- the leak, replayed against a real in-process coordinator --------------------------------

class Replay:
    """The tool queues normal work into an in-process coordinator while the operator sends
    hidden tests at random moments and two rigs take everything the moment it comes out.
    `sleep` (the tool's wait) moves the clock, stopping at every second where something can
    happen (a test is sent, a held job's release time), so the replay stays quick."""

    def __init__(self, tmp_path: Path, tests: int, start: int, end: int, seed: int) -> None:
        self.client, self.clock, self.app = make(tmp_path)
        self.db = sqlite3.connect(tmp_path / "db" / "db.sqlite3")
        t0 = int(self.clock())
        self.test_at = sorted(random.Random(seed).sample(range(t0 + start, t0 + end), tests))
        self.kinds: dict[str, str] = {}
        self.seen: dict[str, int] = {}
        self.sent_tests = 0

    def tick(self) -> None:
        while self.test_at and self.test_at[0] <= self.clock.t:
            self.test_at.pop(0)
            self.sent_tests += 1
            self.kinds[hidden(self.client, f"batch tick item {9000 + self.sent_tests}")] = "test"
        self.app.state.release_held()
        for rig in ("wk-a", "wk-b"):
            while (r := claim(self.client, rig)).status_code == 200:
                job = r.json()
                self.seen[job["job_id"]] = created_public(self.client, job["job_id"])
                self.kinds.setdefault(job["job_id"], "work")
                do(self.client, self.clock, job, rig)

    def held(self) -> list[int]:
        return [int(r[0]) for r in self.db.execute(
            "SELECT release_at FROM jobs WHERE release_at IS NOT NULL")]

    def sleep(self, seconds: float) -> None:
        target = self.clock.t + seconds
        while True:
            later = [x for x in (*self.test_at, *self.held()) if self.clock.t < x <= target]
            if not later:
                break
            self.clock.t = min(later)
            self.tick()
        self.clock.t = target

    def finish(self) -> None:
        self.sleep(10 ** 6)
        self.tick()
        self.db.close()


class TickingClient:
    """The tool's client: after each job is queued, held jobs and rigs get their turn in
    that same second (a held job waiting for batched work comes out with it)."""

    def __init__(self, replay: Replay) -> None:
        self.replay = replay

    def post(self, url: str, json: dict, headers: dict) -> Any:
        response = self.replay.client.post(url, json=json, headers=headers)
        self.replay.tick()
        return response


def replay(tmp_path: Path, pace: str, jobs: int = 200, tests: int = 20,
           seed: int = 21) -> tuple[Replay, dict[str, Any]]:
    """`pace` is the tool's ("random", "batches") or, to show the leak it removes, a
    script's: "fixed" (one job every MEAN_GAP s) or "fixed-batches" (6 jobs every 6 x
    MEAN_GAP s)."""
    if pace == "fixed":
        steps = [submit.Step(MEAN_GAP, (i,)) for i in range(jobs)]
    elif pace == "fixed-batches":
        steps = [submit.Step(6 * MEAN_GAP, tuple(range(i, i + 6))) for i in range(0, jobs, 6)]
    else:
        steps = submit.plan(jobs, pace, MEAN_GAP, 6.0, rng=random.Random(seed))
    # Tests go out between the time the coordinator has seen 30 normal jobs (it judges the
    # rhythm from 20) and the last batch, so a held one always has normal work to come.
    at, sent, start = 0.0, 0, None
    for step in steps:
        at += step.wait
        sent += len(step.jobs)
        if start is None and sent >= 30:
            start = int(at) + 1
    end = int(at - sum(s.wait for s in steps[-8:]))
    rp = Replay(tmp_path, tests, start, end, seed)
    body = [{"line": i + 1, "body": {"payload": f"batch tick item {i}"}} for i in range(jobs)]
    result = submit.send_jobs(TickingClient(rp), body,  # type: ignore[arg-type]
                              {"X-Operator-Token": OPERATOR}, steps, sleep=rp.sleep,
                              out=lambda _: None)
    assert result["stopped_at"] is None and len(result["queued"]) == jobs
    rp.finish()
    assert rp.sent_tests == tests
    assert set(rp.seen) == set(rp.kinds)  # every job came out and was done, tests included
    return rp, result


def nearest_gap_auc(rp: Replay) -> float:
    """How well "the gap to the nearest other job" separates tests from normal work: 0.5 is
    a coin toss, 1.0 picks out every test. (The chance a random test's gap is bigger than a
    random normal job's, ties counted half.)"""
    times = sorted(rp.seen.values())

    def gap(at: int) -> int:
        others = list(times)
        others.remove(at)
        return min(abs(at - t) for t in others)
    tests = [gap(at) for j, at in rp.seen.items() if rp.kinds[j] == "test"]
    work = [gap(at) for j, at in rp.seen.items() if rp.kinds[j] == "work"]
    wins = sum((t > w) + 0.5 * (t == w) for t in tests for w in work)
    return wins / (len(tests) * len(work))


def test_without_it_a_fixed_schedule_puts_every_test_in_a_two_job_second(
        tmp_path: Path) -> None:
    """Guards the test below: 0.5.107's honest limit, replayed with a cron-style script."""
    rp, _ = replay(tmp_path, "fixed")
    per_second = Counter(rp.seen.values())
    tests = [at for j, at in rp.seen.items() if rp.kinds[j] == "test"]
    assert len(tests) == 20 and all(per_second[at] == 2 for at in tests)
    # Normal jobs alone in their second never are: a two-job second always holds a test.
    assert sum(n == 2 for n in per_second.values()) == 20


def test_without_it_fixed_size_batches_give_tests_away(tmp_path: Path) -> None:
    """Guards the batch test below: 0.5.106's honest limit. Six jobs every 12 minutes, so
    any batch of seven carried a held job."""
    rp, _ = replay(tmp_path, "fixed-batches", jobs=360, seed=22)
    per_second = Counter(rp.seen.values())
    tests = [at for j, at in rp.seen.items() if rp.kinds[j] == "test"]
    assert all(per_second[at] >= 7 for at in tests)
    assert {n for at, n in per_second.items() if at not in tests} == {6}


def test_with_random_pace_no_rhythm_is_left_to_give_a_test_away(tmp_path: Path) -> None:
    rp, _ = replay(tmp_path, "random")
    held = health(rp.client)["held_release"]
    # The coordinator sees neither batches nor a schedule, so its timer releases held jobs
    # at their own random second, which is right for work that arrives at random.
    assert held["bursty_task_types"] == [] and held["scheduled_task_types"] == {}
    assert held["released_on_beat_recently"] == 0
    # Nothing puts a test in a normal job's second on purpose (no "one of these two"); one
    # may land there by chance, as normal jobs sometimes land in each other's (about 1 in
    # 120 per job at this pace).
    per_second = Counter(rp.seen.values())
    assert sum(per_second[at] > 1 for j, at in rp.seen.items() if rp.kinds[j] == "test") <= 2
    # "Alone with no other job within 2 s" (0.5.106's rule) flags normal work as well.
    alone = {j for j, at in rp.seen.items()
             if all(abs(at - o) > BURST_GAP_SECONDS for k, o in rp.seen.items() if k != j)}
    work = [j for j in rp.kinds if rp.kinds[j] == "work"]
    assert sum(j in alone for j in work) >= 0.9 * len(work)
    # And how far a test sits from its neighbours is no better than a coin toss.
    assert 0.3 < nearest_gap_auc(rp) < 0.7


def test_with_batch_pace_tests_ride_batches_of_any_size(tmp_path: Path) -> None:
    rp, _ = replay(tmp_path, "batches", jobs=360, seed=22)
    assert health(rp.client)["held_release"]["bursty_task_types"] == ["demo:sha256"]
    per_second = Counter(rp.seen.values())
    test_seconds = [at for j, at in rp.seen.items() if rp.kinds[j] == "test"]
    # Every test came out inside a batch of normal work, never alone.
    assert all(per_second[at] >= 2 for at in test_seconds)
    # "A batch bigger than any normal one carried a held job": with geometric sizes,
    # nothing marks the biggest batches. Count the tests that sit in a batch bigger than the
    # biggest batch without one: at most one, by chance.
    normal_sizes = [n for at, n in per_second.items() if at not in test_seconds]
    assert sum(per_second[at] > max(normal_sizes) for at in set(test_seconds)) <= 1


def test_operator_health_points_to_the_tool_when_rhythm_shows(tmp_path: Path) -> None:
    """Both warnings that say "normal work's rhythm gives held jobs away" name the fix."""
    from tests.test_release_with_work import HI, MAX_WAIT, work
    from tests.test_steady_work import on_schedule
    client, clock, app = make(tmp_path)
    on_schedule(client, clock, 25)
    late = hidden(client, "batch tick item 99")
    clock.t = app.state.ledger.get_job(late)["release_at"] + MAX_WAIT  # the script paused
    assert app.state.release_held() == 1  # out alone
    hidden(client, "batch tick item 98")
    clock.t += HI + 1
    app.state.release_held()
    work(client, "batch tick item 100")  # the script is back; the test shares its second
    warnings = health(client)["warnings"]
    for words in ("one at a time on a schedule", "without normal work"):
        warning = next(w for w in warnings if words in w)
        assert "python -m app.submit" in warning, warning
