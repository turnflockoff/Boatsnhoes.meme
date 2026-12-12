"""`test-length-v1` (code audit, thirty-eighth pass, threat model #11): a hidden test's
question that is much longer (or shorter, or has more lines) than normal work's questions.

Since 0.5.87 every `llm:generate` job is written in one standard form, and since 0.5.89
operator health warns about tests whose seed, `max_tokens` or timeout stand out. Both
passes wrote down the same limit: the question itself still reaches the rig as typed, so
its *length* is on show. Normal work from submitters is often short ("Name a boat"); a
hand-written test pool easily runs to a paragraph. A rig that has seen enough normal jobs
splits the lengths it sees at the biggest gap and calls the smaller side "test" (shown
before the fix below: 40 of 40 right, no warning of any kind).

Now operator health also warns (`hidden_test_lengths`) when an open hidden test's question
length in characters, or its number of lines, lies more than RANGE_GAPS average gaps outside
the lengths the newest normal jobs use (the gap measured between the *different* lengths
seen, so a template that keeps every question at 64-65 characters, or every question on one
line, still counts as a narrow range). At least RANGE_MIN_WORK normal jobs are needed before
it compares. Names only (`prompt_chars`, `prompt_lines`), never the lengths or which tests.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from app import tasks
from app.security import sha256_text
from tests.auth_helpers import WorkerClient
from tests.test_audits import MODEL_ID, Clock, pinned  # noqa: F401  (pytest fixture)
from tests.test_payload_form import claim_and_finish, hidden, job, llm, settings_warnings
from tests.test_test_range import biggest_gap_guess, health, make, range_warnings

pytestmark = pytest.mark.usefixtures("pinned")

WORDS = ("boat", "harbour", "salty", "deck", "anchor", "wave", "sail", "crew", "tide", "rope",
         "captain", "island", "storm", "gull", "mast", "hull", "port", "knot", "buoy", "reef")


def question(rng: random.Random, tag: str, chars: int, lines: int = 1) -> str:
    """A question of exactly `chars` characters on `lines` lines, starting with `tag` (so
    no two are near copies of each other)."""
    words = [tag]
    while len(" ".join(words)) < chars:
        words.append(rng.choice(WORDS))
    text = list(" ".join(words)[:chars])
    gaps = [i for i, ch in enumerate(text) if ch == " "]
    for i in rng.sample(gaps, lines - 1):
        text[i] = "\n"
    return "".join(text)


def length_warnings(client: WorkerClient) -> list[str]:
    return [w for w in health(client)["warnings"] if "question length" in w]


def normal_questions(client: WorkerClient, clock: Clock, rng: random.Random, count: int,
                     low: int, high: int, lines: int = 1) -> None:
    for i in range(count):
        clock.t += 1
        q = question(rng, f"n{i}", rng.randint(low, high), lines)
        assert job(client, json.dumps(llm(q, seed=rng.randint(1, 10**6)))).status_code == 200


def hidden_question(client: WorkerClient, rng: random.Random, tag: str, chars: int,
                    lines: int = 1) -> str:
    out = hidden(client, json.dumps(llm(question(rng, tag, chars, lines),
                                        seed=rng.randint(1, 10**6))))
    assert out.status_code == 200, out.text
    return out.json()["job_id"]


# -- the leak, replayed ---------------------------------------------------------------------


def test_long_questions_gave_tests_away_with_no_warning_of_any_kind(tmp_path: Path) -> None:
    """Replay: 30 short normal questions (20-90 characters), 10 paragraph-long hidden tests
    (300-600), one rig doing everything. It guesses from lengths alone before running any."""
    client, clock, _ = make(tmp_path)
    rng = random.Random(38)
    normal_questions(client, clock, rng, 30, 20, 90)
    tests = {hidden_question(client, rng, f"t{i}", rng.randint(300, 600)) for i in range(10)}
    seen = {}
    while len(seen) < 40:
        got = claim_and_finish(client, clock)
        seen[got["job_id"]] = len(json.loads(got["payload"])["prompt"])
    assert biggest_gap_guess(seen) == tests  # 40 of 40 right
    # The older warnings are about settings, not the question: they stay quiet.
    assert settings_warnings(client) == [] and range_warnings(client) == []


def test_the_operator_is_warned_while_such_tests_are_open(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = random.Random(38)
    normal_questions(client, clock, rng, 30, 20, 90)
    lengths = [rng.randint(300, 600) for _ in range(10)]
    for i, n in enumerate(lengths):
        hidden_question(client, rng, f"t{i}", n)
    warns = length_warnings(client)
    assert len(warns) == 1
    assert warns[0].startswith("10 open hidden test(s) have a question length (prompt_chars)")
    assert "threat model #11" in warns[0] and "hidden_test_lengths" in warns[0]
    shown = health(client)["hidden_test_lengths"]
    assert shown == {"rule": tasks.TEST_LENGTH_RULE, "open": 10, "unlike_work": 10,
                     "measures": ["prompt_chars"], "work_jobs_compared": 200,
                     "min_work_jobs": tasks.RANGE_MIN_WORK}
    text = warns[0] + json.dumps(shown)
    assert not any(str(n) in text for n in lengths)  # never the lengths themselves


def test_tests_written_like_normal_work_raise_no_warning(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = random.Random(5)
    normal_questions(client, clock, rng, 60, 20, 300)
    for i in range(20):
        hidden_question(client, rng, f"t{i}", rng.randint(20, 300))
    assert length_warnings(client) == []
    assert health(client)["hidden_test_lengths"]["unlike_work"] == 0


def test_a_much_shorter_question_counts_too(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = random.Random(6)
    normal_questions(client, clock, rng, 30, 400, 500)
    hidden_question(client, rng, "t", 40)
    assert len(length_warnings(client)) == 1


def test_extra_lines_give_a_test_away_even_at_a_normal_length(tmp_path: Path) -> None:
    """Normal questions are one line each; a test of normal length written over four lines
    is still unlike all of them (`prompt_lines`)."""
    client, clock, _ = make(tmp_path)
    rng = random.Random(7)
    normal_questions(client, clock, rng, 30, 100, 200)
    hidden_question(client, rng, "t", 150, lines=4)
    shown = health(client)["hidden_test_lengths"]
    assert shown["unlike_work"] == 1 and shown["measures"] == ["prompt_lines"]
    assert "question length (prompt_lines)" in length_warnings(client)[0]


def test_a_template_length_is_a_narrow_range(tmp_path: Path) -> None:
    """Normal work from one template: every question 64 or 65 characters. A 70-character
    test is only 5 characters longer, but that is 5 gaps past the edge."""
    client, clock, _ = make(tmp_path)
    rng = random.Random(8)
    normal_questions(client, clock, rng, 30, 64, 65)
    hidden_question(client, rng, "ok", 65)
    assert length_warnings(client) == []
    hidden_question(client, rng, "odd", 70)
    assert health(client)["hidden_test_lengths"]["unlike_work"] == 1


def test_a_length_just_past_the_edge_is_not_flagged(tmp_path: Path) -> None:
    """Up to RANGE_GAPS average gaps past the longest normal question still looks normal."""
    client, clock, _ = make(tmp_path)
    rng = random.Random(9)
    for i, n in enumerate(range(100, 301, 10)):  # 21 questions, 100..300, gap 10
        clock.t += 1
        assert job(client, json.dumps(llm(question(rng, f"n{i}", n)))).status_code == 200
    hidden_question(client, rng, "near", 330)
    assert length_warnings(client) == []
    hidden_question(client, rng, "far", 331)
    assert health(client)["hidden_test_lengths"]["unlike_work"] == 1


def test_too_little_normal_work_is_not_compared(tmp_path: Path) -> None:
    """Below RANGE_MIN_WORK normal jobs neither case is checked: a handful of jobs that
    happen to share a length isn't "normal work keeps to a few values" yet."""
    client, clock, _ = make(tmp_path)
    rng = random.Random(10)
    normal_questions(client, clock, rng, tasks.RANGE_MIN_WORK - 1, 50, 50)
    hidden_question(client, rng, "t", 900, lines=3)
    assert length_warnings(client) == []
    normal_questions(client, clock, rng, 1, 50, 50)
    shown = health(client)["hidden_test_lengths"]
    assert shown["unlike_work"] == 1 and shown["measures"] == ["prompt_chars", "prompt_lines"]


def test_only_open_tests_count_and_held_ones_do(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path, test_delay_min_seconds=60, test_delay_max_seconds=60)
    rng = random.Random(11)
    normal_questions(client, clock, rng, 30, 20, 90)
    odd = hidden_question(client, rng, "t", 500)
    assert len(length_warnings(client)) == 1  # held, but it will come out that long
    # SHA-256 practice tests have no question length: not counted, never flagged.
    assert job(client, "plain", task_type="demo:sha256").status_code == 200
    assert hidden(client, "x" * 900, expected=sha256_text("x" * 900),
                  task_type="demo:sha256").status_code == 200
    assert health(client)["hidden_test_lengths"]["unlike_work"] == 1
    clock.t += 61
    assert app.state.release_held() == 2
    while app.state.ledger.get_job(odd)["status"] in ("queued", "leased"):
        claim_and_finish(client, clock)
    assert length_warnings(client) == []


def test_only_the_newest_normal_work_sets_the_lengths(tmp_path: Path) -> None:
    """Long normal questions long ago don't make a long test look normal forever."""
    client, clock, _ = make(tmp_path)
    rng = random.Random(12)
    normal_questions(client, clock, rng, 30, 400, 600)
    normal_questions(client, clock, rng, 200, 20, 90)
    hidden_question(client, rng, "t", 500)
    assert len(length_warnings(client)) == 1


def test_one_cause_one_warning(tmp_path: Path) -> None:
    """A long test with normal settings warns once, here; a short test with an odd seed
    range warns once, in `hidden_test_ranges`, and not here."""
    client, clock, _ = make(tmp_path)
    rng = random.Random(13)
    normal_questions(client, clock, rng, 30, 20, 90)
    hidden_question(client, rng, "long", 800)
    assert hidden(client, json.dumps(llm(question(rng, "s", 50), seed=10**9))).status_code \
        == 200
    assert len(length_warnings(client)) == 1 and len(range_warnings(client)) == 1
    assert health(client)["hidden_test_lengths"]["unlike_work"] == 1


# -- the measures and the rule --------------------------------------------------------------


def test_visible_measures() -> None:
    llm_task = tasks.EXECUTORS["llm:generate"]
    payload = json.dumps(llm("Name a boat\nfor a gull"))
    assert llm_task.visible_measures(payload) == {"prompt_chars": 22, "prompt_lines": 2}
    # Counted in characters as a rig sees them, after the standard form.
    assert llm_task.visible_measures(llm_task.standard_form(json.dumps(llm("é\r\n⚓")))) == \
        {"prompt_chars": 4, "prompt_lines": 2}
    for junk in ("", "[]", "{", '{"prompt": 5}', '"x"', "null", "[" * 5000):
        assert llm_task.visible_measures(junk) == {}
    assert tasks.EXECUTORS["demo:sha256"].visible_measures("x" * 99) == {}
    assert MODEL_ID  # the fixture pinned a model, as for every test here


def test_unlike_work_edges() -> None:
    f = tasks.unlike_work_length
    spread = list(range(0, 200, 10))  # 20 values, gap 10
    assert not f(spread, 220) and f(spread, 221) and f(spread, -31)
    assert not f(spread[:-1], 10_000)  # 19 values: too few
    few = [64, 65] * 10  # two different lengths, gap 1
    assert not f(few, 64) and not f(few, 68) and f(few, 69) and f(few, 60)
    assert not f(few[:-1], 70)  # 19 values: too few
    assert not f([1] * 40, 1) and f([1] * 40, 2)  # one length only: anything else stands out
    # Many repeats of a dense range are still a spread, not "a few values": 91 is fine.
    dense = [20 + i % 71 for i in range(200)]
    assert not f(dense, 91) and not f(dense, 93) and f(dense, 94)
    assert not f([], 1)


def test_false_alarms_are_rare_for_skewed_lengths() -> None:
    """Real question lengths have a long tail (most short, a few long). Measured: a test
    drawn the same way as normal work is flagged rarely; a paragraph among one-liners is
    almost always caught."""
    rng = random.Random(2026)
    trials = 4000

    def draw() -> int:
        return max(1, int(rng.lognormvariate(4.0, 0.6)))  # median ~55 characters

    false = sum(tasks.unlike_work_length([draw() for _ in range(200)], draw())
                for _ in range(trials))
    caught = sum(tasks.unlike_work_length([draw() for _ in range(200)],
                                          rng.randint(600, 1200)) for _ in range(trials))
    assert false / trials < 0.01
    assert caught / trials > 0.95
