"""`test-frame-v1` (code audit, fifty-first pass, threat model #11): a hidden test's question
that isn't wrapped the way every normal question is.

The question reaches the rig as typed, and a submitter's script wraps every question the
same way: the same opening ("Answer in one short line: "), the same ending ("?"), plain
ASCII only. The older warnings look at the settings (`test-settings-v1`, `test-range-v1`,
`test-grid-v1`) and at the question's length (`test-length-v1`), not at its words, so a test
written by hand without the wrapper, as long as normal questions, stood out to a rig that has
seen enough normal jobs: "no opening = test" (shown before the fix below: 10 of 10 tests
spotted, no normal job flagged, no warning).

Now operator health also warns (`hidden_test_frames`) when every one of at least
RANGE_MIN_WORK newest normal questions shares an opening or an ending and an open test
doesn't, or when they all agree on a yes/no trait (letters outside plain ASCII, digits,
spaces or line breaks at either end) and the test doesn't. The blend check
(`blend-check-v1`) refuses such a test before it is queued. Names only, never the text.
"""
from __future__ import annotations

import json
import math
import random
from pathlib import Path

import pytest

from app import challenge_pool, tasks
from app.ledger import Ledger
from tests.auth_helpers import OP, OPERATOR, WorkerClient
from tests.test_audits import MODEL_ID, Clock, pinned  # noqa: F401  (pytest fixture)
from tests.test_payload_form import claim_and_finish, hidden, job, llm, settings_warnings
from tests.test_test_grid import grid_warnings
from tests.test_test_length import WORDS, length_warnings, question
from tests.test_test_range import health, make, range_warnings

pytestmark = pytest.mark.usefixtures("pinned")
OPENING = "Answer in one short line: "
ANSWER = "The Salty Hoe"


def frame_warnings(client: WorkerClient) -> list[str]:
    return [w for w in health(client)["warnings"] if "hidden_test_frames" in w]


def framed(rng: random.Random, tag: str) -> str:
    """How the submitter's script writes every question: opening, 30-80 characters, '?'."""
    return f"{OPENING}{question(rng, tag, rng.randint(30, 80))}?"


def unframed(rng: random.Random, tag: str) -> str:
    """A test written by hand: no opening, but as long as normal questions (56-106)."""
    return f"{question(rng, tag, rng.randint(56, 106))}?"


def templated_work(client: WorkerClient, clock: Clock, count: int = 30,
                   rng_seed: int = 51) -> random.Random:
    rng = random.Random(rng_seed)
    for i in range(count):
        clock.t += 1
        tag = f"{rng.choice(WORDS)}{i}"  # questions start with all sorts of words
        out = job(client, json.dumps(llm(framed(rng, tag), seed=rng.randint(1, 1000))))
        assert out.status_code == 200
    return rng


def checked(client: WorkerClient, prompt: str, seed: int = 500):
    return client.post("/v1/challenges", headers=OP, json={
        "task_type": "llm:generate", "payload": json.dumps(llm(prompt, seed=seed)),
        "expected_result": ANSWER, "blend_check": True})


# -- the leak, replayed ---------------------------------------------------------------------


def test_a_question_without_the_usual_opening_gave_tests_away_and_is_now_warned_about(
        tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = templated_work(client, clock)
    tests = set()
    for i in range(10):
        out = hidden(client, json.dumps(llm(unframed(rng, f"h{i}"),
                                            seed=rng.randint(1, 1000))))
        assert out.status_code == 200
        tests.add(out.json()["job_id"])
    # None of the older warnings can see it: settings, numbers and lengths all fit.
    assert settings_warnings(client) == [] and range_warnings(client) == []
    assert grid_warnings(client) == [] and length_warnings(client) == []
    assert len(frame_warnings(client)) == 1
    # One rig takes every job and guesses before running any: the odd ones out are tests.
    seen = {}
    while len(seen) < 40:
        got = claim_and_finish(client, clock)
        seen[got["job_id"]] = json.loads(got["payload"])["prompt"]
    assert {j for j, p in seen.items() if not p.startswith(OPENING)} == tests  # 10 of 10


def test_the_operator_is_warned_while_such_tests_are_open(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = templated_work(client, clock)
    for i in range(10):
        assert hidden(client, json.dumps(llm(unframed(rng, f"h{i}")))).status_code == 200
    warns = frame_warnings(client)
    assert len(warns) == 1 and warns[0].startswith("10 open hidden test(s) differ by text_start")
    assert "threat model #11" in warns[0]
    assert health(client)["hidden_test_frames"] == {
        "rule": tasks.TEST_FRAME_RULE, "open": 10, "unlike_work": 10, "traits": ["text_start"],
        "work_jobs_compared": 200, "min_work_jobs": tasks.RANGE_MIN_WORK}


def test_the_warning_gives_no_text_or_test_away(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    templated_work(client, clock)
    assert hidden(client, json.dumps(llm("Quick: which knot holds a boat?"))).status_code == 200
    text = frame_warnings(client)[0] + json.dumps(health(client)["hidden_test_frames"])
    assert "Answer in" not in text and "Quick" not in text and "knot" not in text
    assert "job_id" not in text


def test_tests_written_like_normal_work_raise_no_warning(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = templated_work(client, clock, count=60)
    for i in range(20):
        assert hidden(client, json.dumps(llm(framed(rng, f"h{i}")))).status_code == 200
    assert frame_warnings(client) == []
    assert health(client)["hidden_test_frames"]["unlike_work"] == 0


def test_a_missing_ending_counts_too(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = random.Random(4)
    for i in range(30):
        clock.t += 1
        tag = f"{rng.choice(WORDS)}{i}"
        assert job(client, json.dumps(llm(f"{question(rng, tag, 50)}\nAnswer:"))
                   ).status_code == 200
    assert hidden(client, json.dumps(llm(f"{question(rng, 'h1', 50)}\nAnswer:"))
                  ).status_code == 200
    assert frame_warnings(client) == []
    assert hidden(client, json.dumps(llm(f"{question(rng, 'h2', 57)}?"))).status_code == 200
    assert health(client)["hidden_test_frames"]["traits"] == ["text_end"]


@pytest.mark.parametrize("trait, normal, odd", [
    # Plain-ASCII normal work; a test with an accent (or a Cyrillic letter) stands out.
    ("text_non_ascii", lambda i: f"Name boat number {i} in the harbour",
     "Name the café boat in the harbour"),
    # Normal work in Russian; a test in plain English stands out the other way.
    ("text_non_ascii", lambda i: f"Назови лодку номер {i} в гавани",
     "Name boat number 9 in the harbour"),
    # No normal question has a digit; a test with one does.
    ("text_digits", lambda i: f"Name a boat for {WORDS[i % len(WORDS)]} {WORDS[i // 3 % 9]}",
     "Name a boat for 3 crews"),
    # A stray line break at the end, where no normal question has one.
    ("text_outer_space", lambda i: f"Name boat number {i} in the harbour",
     "Name boat number 99 in the harbour\n"),
])
def test_traits_every_normal_question_shares(tmp_path: Path, trait, normal, odd) -> None:
    client, clock, _ = make(tmp_path)
    for i in range(30):
        clock.t += 1
        assert job(client, json.dumps(llm(normal(i)))).status_code == 200
    assert hidden(client, json.dumps(llm(odd))).status_code == 200
    assert trait in health(client)["hidden_test_frames"]["traits"]


def test_normal_work_that_varies_gives_no_frame(tmp_path: Path) -> None:
    """Hand-typed normal questions: different openings and endings, some with digits or
    accents. Nothing is shared, so nothing is compared and no test is flagged."""
    client, clock, _ = make(tmp_path)
    starts = ["Name", "Pick", "Give me", "What is", "Suggest", "Invent"]
    ends = ["?", ".", "!", " please.", ""]
    rng = random.Random(9)
    for i in range(30):
        clock.t += 1
        extra = rng.choice(["", f" for {i} crew", " for the café crew"])
        q = f"{starts[i % 6]} a boat name{extra}{ends[i % 5]}"
        assert job(client, json.dumps(llm(q))).status_code == 200
    for q in ["Name a ship for 4 sailors.", "Invent a café boat!", "What is a good hull name?"]:
        assert hidden(client, json.dumps(llm(q))).status_code == 200
    assert frame_warnings(client) == []


def test_too_little_normal_work_is_not_compared(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = templated_work(client, clock, count=tasks.RANGE_MIN_WORK - 1)
    assert hidden(client, json.dumps(llm(unframed(rng, "h")))).status_code == 200
    assert frame_warnings(client) == []
    clock.t += 1
    assert job(client, json.dumps(llm(framed(rng, "n99")))).status_code == 200
    assert len(frame_warnings(client)) == 1


def test_only_open_tests_count(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    rng = templated_work(client, clock)
    odd = hidden(client, json.dumps(llm(unframed(rng, "h")))).json()["job_id"]
    assert len(frame_warnings(client)) == 1
    while app.state.ledger.get_job(odd)["status"] in ("queued", "leased"):
        claim_and_finish(client, clock)
    assert frame_warnings(client) == []


def test_only_the_newest_normal_work_sets_the_frame(tmp_path: Path) -> None:
    """Old normal work with another wrapper doesn't make an unwrapped test look normal."""
    client, clock, _ = make(tmp_path)
    rng = random.Random(6)
    for i in range(30):  # old: no opening
        clock.t += 1
        assert job(client, json.dumps(llm(unframed(rng, f"o{i}")))).status_code == 200
    templated_work(client, clock, count=200, rng_seed=7)  # newest 200: with the opening
    assert hidden(client, json.dumps(llm(unframed(rng, "h")))).status_code == 200
    assert len(frame_warnings(client)) == 1


def test_demo_tasks_are_compared_on_their_whole_input(tmp_path: Path) -> None:
    """For `demo:sha256` the payload *is* the input a rig sees."""
    client, clock, _ = make(tmp_path)
    for i in range(30):
        clock.t += 1
        assert client.post("/v1/jobs", json={"task_type": "demo:sha256",
                                             "payload": f"boat-{i}"}).status_code == 200
    out = client.post("/v1/challenges", headers=OP, json={
        "task_type": "demo:sha256", "payload": "ship-77",
        "expected_result": tasks.EXECUTORS["demo:sha256"].execute("ship-77")})
    assert out.status_code == 200
    assert health(client)["hidden_test_frames"]["traits"] == ["text_start"]


# -- the blend check refuses such a test before it is queued -------------------------------


def test_the_blend_check_refuses_an_unwrapped_test(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = templated_work(client, clock)
    out = checked(client, unframed(rng, "h1"))
    assert out.status_code == 409
    detail = out.json()["detail"]
    assert tasks.BLEND_CHECK_STANDS_OUT in detail
    assert detail.endswith("by: text_start; nothing was queued (blend-check-v1)")
    assert OPENING.strip() not in detail
    assert health(client)["hidden_test_frames"]["open"] == 0  # nothing queued
    assert checked(client, framed(rng, "h1")).status_code == 200


def test_issue_keeps_unwrapped_tests_in_the_pool(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    rng = templated_work(client, clock)
    path = tmp_path / "pool.json"
    challenge_pool.init_pool(path, clock())
    pool = challenge_pool.load_pool(path)
    prompts = [unframed(rng, f"u{i}") for i in range(3)] + [framed(rng, f"f{i}") for i in range(3)]
    added, skipped = challenge_pool.add_tests(pool, [(f"t{i}", {
        "task_type": "llm:generate", "payload": json.dumps(llm(p, seed=500)),
        "expected_result": ANSWER}) for i, p in enumerate(prompts)], "test", clock())
    assert (added, skipped) == (6, [])
    challenge_pool.save_pool(path, pool)
    out = challenge_pool.issue_tests(path, client, OPERATOR, 3, now=clock,
                                     wait=lambda s: None)
    assert len(out["issued"]) == 3 and out["stopped"] is None
    assert all(item["by"] == "text_start" for item in out["stood_out"])
    left = [json.loads(e["payload"])["prompt"] for e in challenge_pool.load_pool(path)["entries"]]
    assert sorted(left) == sorted(prompts[:3])  # every unwrapped test is still ready
    assert frame_warnings(client) == []


def test_the_check_and_the_warning_always_agree(tmp_path: Path) -> None:
    """Property: for random tests, the blend check names a frame trait exactly when the
    frame warning would flag the test once queued (one rule, two places)."""
    client, clock, _ = make(tmp_path)
    rng = templated_work(client, clock)
    ledger = Ledger(tmp_path / "db" / "db.sqlite3")
    makers = [framed, unframed, lambda r, t: framed(r, t)[:-1],
              lambda r, t: framed(r, t) + " ", lambda r, t: framed(r, t).replace("e", "é", 1)]
    for i in range(40):
        out = hidden(client, json.dumps(llm(rng.choice(makers)(rng, f"p{i}"))))
        assert out.status_code == 200
        warned = bool(frame_warnings(client))
        with ledger._connect() as db:
            stored = db.execute("SELECT payload FROM jobs WHERE job_id=?",
                                (out.json()["job_id"],)).fetchone()[0]
            db.execute("UPDATE jobs SET status='expired' WHERE job_kind='challenge'")
        named = set(ledger.blend_check("llm:generate", stored)) & (
            {"text_start", "text_end"} | set(tasks.TEXT_TRAITS))
        assert bool(named) == warned


# -- the rule itself ------------------------------------------------------------------------


def test_work_frame() -> None:
    texts = [f"Q: boat {i}?" for i in range(20)]
    frame = tasks.work_frame(texts)
    assert frame == {"start": "Q: boat ", "end": "?",
                     "traits": {"text_non_ascii": False, "text_digits": True,
                                "text_outer_space": False}}
    assert tasks.work_frame(texts[:-1]) == {}  # 19: too few
    assert tasks.work_frame([]) == {}
    mixed = tasks.work_frame([f"{'ab'[i % 2]} {i if i % 3 else ''}." for i in range(20)])
    assert mixed["start"] == "" and mixed["end"] == "." and "text_digits" not in mixed["traits"]


def test_unlike_work_frame() -> None:
    frame = tasks.work_frame([f"Q: boat {i}?" for i in range(20)])
    f = tasks.unlike_work_frame
    assert f(frame, "Q: boat 77?") == set()
    assert f(frame, "boat 77?") == {"text_start"}
    assert f(frame, "Q: boat 77") == {"text_end"}
    assert f(frame, "Q: boat seven?") == {"text_digits"}
    assert f(frame, "Q: boat 7é?") == {"text_non_ascii"}
    assert f(frame, " Q: boat 7?") == {"text_start", "text_outer_space"}
    assert f({}, "anything") == set()
    same = tasks.work_frame(["one question"] * 20)  # every normal question identical
    assert f(same, "one question") == set() and "text_start" in f(same, "another question")


def test_false_alarms_stay_small_and_unwrapped_tests_are_caught() -> None:
    """Tests drawn the way normal work is drawn are rarely flagged. Openings and endings
    shared by chance practically never happen; a yes/no trait that only some questions
    have (a digit in 10% of them, a non-ASCII letter in 3%) can be missing from all 20
    newest by chance, and then a test that has it is the odd one out. That is a real, weak
    tell, and the worst case for one trait is about 1/(e*(n+1)) of tests: 1.8% with 20
    normal questions, 0.2% with the 200 the coordinator compares once it has them."""
    rng = random.Random(2026)

    def natural() -> str:
        q = f"{rng.choice(['Name', 'Pick', 'What is', 'Suggest'])} " + " ".join(
            rng.choice(WORDS) for _ in range(rng.randint(3, 9)))
        if rng.random() < 0.10:
            q += f" {rng.randint(2, 99)}"
        if rng.random() < 0.03:
            q += " café"
        return q + rng.choice(["?", ".", ""])

    trials = 2000
    for n, bound in ((20, 0.04), (200, 0.004)):
        false = sum(bool(tasks.unlike_work_frame(tasks.work_frame(
            [natural() for _ in range(n)]), natural())) for _ in range(trials))
        assert false / trials < bound
    assert 1 / (math.e * 21) < 0.018 and 1 / (math.e * 201) < 0.002
    caught = sum(bool(tasks.unlike_work_frame(tasks.work_frame(
        [OPENING + natural() for _ in range(20)]), natural())) for _ in range(trials))
    assert caught == trials
