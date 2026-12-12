"""`blend-check-v1` (code audit, thirty-ninth pass, threat model #11): check a hidden test
*before* it reaches a rig, not after.

Operator health has three warnings for hidden tests that stand out from normal work: a
setting value normal work never uses (`test-settings-v1`), a number far outside normal
work's spread (`test-range-v1`) and a question much longer, shorter or on more lines than
normal work's (`test-length-v1`). All three look at tests that are *already queued*, so by
the time the warning shows, rigs can already see the test. And `challenge_pool issue` sent
whatever it drew from the pool without asking (shown before the fix below: a paragraph-long
test among one-line normal work was queued, then health warned).

Now `POST /v1/challenges` takes `blend_check: true`: the same three checks run first, and a
test that would stand out is refused (`409`, nothing queued, names only). `challenge_pool
issue` (and `issue-leads`) ask for it by default, keep refused tests in the pool, and try the
next one instead.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import httpx
import pytest

from app import challenge_pool, tasks
from app.ledger import Ledger
from tests.auth_helpers import OP, OPERATOR, WorkerClient
from tests.test_audits import MODEL_ID, Clock, pinned  # noqa: F401  (pytest fixture)
from tests.test_challenge_pool import mock_client
from tests.test_lead_tests import coordinator, pool_with
from tests.test_payload_form import job, llm
from tests.test_test_length import WORDS, length_warnings, normal_questions, question
from tests.test_test_range import health, make, range_warnings

pytestmark = pytest.mark.usefixtures("pinned")
ANSWER = "The Salty Hoe"


def checked(client: WorkerClient, payload: dict, blend_check: bool = True):
    return client.post("/v1/challenges", headers=OP, json={
        "task_type": "llm:generate", "payload": json.dumps(payload),
        "expected_result": ANSWER, "blend_check": blend_check})


def open_tests(client: WorkerClient) -> int:
    return health(client)["hidden_test_lengths"]["open"]


def one_liners(tmp_path: Path, count: int = 30, rng_seed: int = 39):
    """A coordinator with `count` one-line normal questions of 20-90 characters, random
    seeds 1-1000 and max_tokens always 16. Each starts with a word and a number
    (`test-frame-v1`: no opening shared by all, and every one has a digit), so the tests
    below are written the same way: a tag with a digit in it."""
    client, clock, app = make(tmp_path)
    rng = random.Random(rng_seed)
    for i in range(count):
        clock.t += 1
        q = question(rng, f"{WORDS[i % len(WORDS)]}{i}", rng.randint(20, 90))
        assert job(client, json.dumps(llm(q, seed=rng.randint(1, 1000)))).status_code == 200
    return client, clock, rng


def pool_of(tmp_path: Path, prompts: list[str]) -> Path:
    path = tmp_path / "pool.json"
    challenge_pool.init_pool(path, 1_800_000_000.0)
    pool = challenge_pool.load_pool(path)
    added, skipped = challenge_pool.add_tests(pool, [(f"t{i}", {
        "task_type": "llm:generate", "payload": json.dumps(llm(p, seed=500)),
        "expected_result": ANSWER}) for i, p in enumerate(prompts)], "test", 1_800_000_000.0)
    assert (added, skipped) == (len(prompts), [])
    challenge_pool.save_pool(path, pool)
    return path


def ready_ids(path: Path) -> set[str]:
    return {e["id"] for e in challenge_pool.load_pool(path)["entries"]}


# -- the gap, replayed ----------------------------------------------------------------------


def test_without_the_check_a_test_that_stands_out_is_queued_and_only_then_warned(
        tmp_path: Path) -> None:
    """The old behaviour (still what `--no-blend-check` does): the pool tool sends a long
    test among one-liners; it is queued, rigs can take it, and health warns afterwards."""
    client, clock, rng = one_liners(tmp_path)
    path = pool_of(tmp_path, [question(rng, "long1", 450)])
    out = challenge_pool.issue_tests(path, client, OPERATOR, 1, blend_check=False,
                                     now=clock, wait=lambda s: None)
    assert len(out["issued"]) == 1 and out["stood_out"] == []
    assert open_tests(client) == 1
    assert len(length_warnings(client)) == 1  # too late: it's already on offer


# -- the coordinator's check ----------------------------------------------------------------


def test_a_long_test_is_refused_before_it_is_queued(tmp_path: Path) -> None:
    client, clock, rng = one_liners(tmp_path)
    out = checked(client, llm(question(rng, "long1", 450), seed=500))
    assert out.status_code == 409
    detail = out.json()["detail"]
    assert tasks.BLEND_CHECK_STANDS_OUT in detail and "by: prompt_chars;" in detail
    assert tasks.BLEND_CHECK_RULE in detail and "nothing was queued" in detail
    assert "450" not in detail and "long" not in detail  # names only, no values or text
    assert open_tests(client) == 0 and length_warnings(client) == []


def test_a_test_that_blends_in_is_queued_and_the_reply_says_it_was_checked(
        tmp_path: Path) -> None:
    client, clock, rng = one_liners(tmp_path)
    out = checked(client, llm(question(rng, "ok1", 55), seed=500))
    assert out.status_code == 200, out.text
    assert out.json()["blend_check"] == {"rule": "blend-check-v1", "checked": True}
    assert open_tests(client) == 1 and length_warnings(client) == []


def test_off_by_default_on_the_api_so_older_scripts_still_work(tmp_path: Path) -> None:
    client, clock, rng = one_liners(tmp_path)
    out = client.post("/v1/challenges", headers=OP, json={
        "task_type": "llm:generate", "expected_result": ANSWER,
        "payload": json.dumps(llm(question(rng, "long1", 450), seed=500))})
    assert out.status_code == 200
    assert out.json()["blend_check"] == {"rule": "blend-check-v1", "checked": False}


@pytest.mark.parametrize("settings, name", [
    ({"seed": 90_000}, "seed"),            # far outside the 1-1000 normal work uses
    ({"max_tokens": 64}, "max_tokens"),    # normal work always uses 16
])
def test_settings_and_numbers_are_checked_too(tmp_path: Path, settings, name) -> None:
    client, clock, rng = one_liners(tmp_path)
    out = checked(client, llm(question(rng, "x1", 55)) | {"seed": 500} | settings)
    assert out.status_code == 409
    assert out.json()["detail"].split(" by: ")[1].split(";")[0] == name


def test_several_things_are_all_named(tmp_path: Path) -> None:
    client, clock, rng = one_liners(tmp_path)
    out = checked(client, llm(question(rng, "x1", 450, lines=3), seed=90_000, max_tokens=64))
    assert out.status_code == 409
    assert out.json()["detail"].split(" by: ")[1].split(";")[0] == (
        "max_tokens, prompt_chars, prompt_lines, seed")


def test_too_little_normal_work_to_tell_lets_the_test_through(tmp_path: Path) -> None:
    """Same as the warnings: under RANGE_MIN_WORK normal jobs they say nothing, so neither
    does the check (operator health still warns when every job of a type is a test)."""
    client, clock, rng = one_liners(tmp_path, count=tasks.RANGE_MIN_WORK - 1)
    assert checked(client, llm(question(rng, "long1", 450), seed=500)).status_code == 200


def test_the_wrong_answer_is_still_refused_first(tmp_path: Path) -> None:
    client, clock, rng = one_liners(tmp_path)
    out = client.post("/v1/challenges", headers=OP, json={
        "task_type": "demo:sha256", "payload": "boat", "expected_result": "not the hash",
        "blend_check": True})
    assert out.status_code == 422


def test_needs_the_operator(tmp_path: Path) -> None:
    client, clock, rng = one_liners(tmp_path)
    out = client.post("/v1/challenges", json={
        "task_type": "llm:generate", "expected_result": ANSWER, "blend_check": True,
        "payload": json.dumps(llm(question(rng, "long1", 450)))})
    assert out.status_code in (401, 403)


def test_the_check_and_the_warnings_always_agree(tmp_path: Path) -> None:
    """Property: for random tests, the check refuses exactly the ones the health warnings
    would flag once queued (one rule, two places)."""
    client, clock, rng = one_liners(tmp_path, count=40)
    ledger = Ledger(tmp_path / "db" / "db.sqlite3")
    for i in range(60):
        payload = llm(question(rng, f"p{i}", rng.choice([25, 60, 89, 140, 400]),
                               lines=rng.choice([1, 1, 1, 2])),
                      seed=rng.choice([3, 700, 1200, 50_000]),
                      max_tokens=rng.choice([16, 16, 16, 32]))
        out = checked(client, payload, blend_check=False)
        assert out.status_code == 200
        warned = bool(length_warnings(client) or range_warnings(client)
                      or [w for w in health(client)["warnings"]
                          if "normal work keeps to a few values" in w
                          or "hidden_test_frames" in w])
        with ledger._connect() as db:
            stored = db.execute("SELECT payload FROM jobs WHERE job_id=?",
                                (out.json()["job_id"],)).fetchone()[0]
        assert bool(ledger.blend_check("llm:generate", stored)) == warned, payload
        # Take it out of the way so the next round starts with no open tests.
        with ledger._connect() as db:
            db.execute("UPDATE jobs SET status='expired' WHERE job_kind='challenge'")


# -- the pool tool --------------------------------------------------------------------------


def test_issue_sends_only_tests_that_blend_in_and_keeps_the_rest(tmp_path: Path) -> None:
    client, clock, rng = one_liners(tmp_path)
    prompts = [question(rng, f"long{i}", 400 + 10 * i) for i in range(3)] + [
        question(rng, f"ok{i}", 40 + 10 * i) for i in range(3)]
    path = pool_of(tmp_path, prompts)
    long_ids = {e["id"] for e in challenge_pool.load_pool(path)["entries"]
                if len(json.loads(e["payload"])["prompt"]) >= 400}
    assert len(long_ids) == 3
    out = challenge_pool.issue_tests(path, client, OPERATOR, 2, now=clock, wait=lambda s: None)
    assert len(out["issued"]) == 2 and out["stopped"] is None and out["not_confirmed"] == 0
    assert all(item["by"] == "prompt_chars" for item in out["stood_out"])
    left = ready_ids(path)
    assert long_ids <= left  # the long ones are all still ready
    assert {item["id"] for item in out["stood_out"]} <= long_ids
    assert len(left) == 4 and out["ready_left"] == 4
    used = challenge_pool.load_pool(path)["used"]
    assert [u["outcome"] for u in used] == ["issued", "issued"]  # stood-out ones not used up
    assert open_tests(client) == 2 and length_warnings(client) == []
    text = challenge_pool.issue_text(out)
    assert "Issued 2 of 2" in text
    if out["stood_out"]:
        assert "would stand out from recent normal work" in text and "by: prompt_chars" in text


def test_when_nothing_blends_in_nothing_is_sent_and_the_pool_is_unchanged(
        tmp_path: Path) -> None:
    client, clock, rng = one_liners(tmp_path)
    path = pool_of(tmp_path, [question(rng, f"long{i}", 400 + 10 * i) for i in range(3)])
    before = ready_ids(path)
    out = challenge_pool.issue_tests(path, client, OPERATOR, 2, now=clock, wait=lambda s: None)
    assert out["issued"] == [] and len(out["stood_out"]) == 3 and out["stopped"] is None
    assert ready_ids(path) == before and challenge_pool.load_pool(path)["used"] == []
    assert open_tests(client) == 0
    text = challenge_pool.issue_text(out)
    assert "No other ready test blends in" in text and "The pool ran out" not in text
    # Ids and names only, never a prompt or its length. The ids are random hex, so one can
    # contain "450" by chance (CI run 47536083385: id 450fa6c9ef33); look past them.
    shown = text
    for item in out["stood_out"]:
        shown = shown.replace(item["id"], "<id>")
    assert "450" not in shown and "long0" not in shown


def test_a_run_gives_up_after_max_stood_out(tmp_path: Path) -> None:
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(409, json={"detail": (
            f"{tasks.BLEND_CHECK_STANDS_OUT} from recent normal work of this type by: "
            f"prompt_chars; nothing was queued ({tasks.BLEND_CHECK_RULE})")})
    path = pool_of(tmp_path, [f"Name boat number {i} please." for i in
                              range(challenge_pool.MAX_STOOD_OUT + 5)])
    out = challenge_pool.issue_tests(path, mock_client(handler), OPERATOR, 3,
                                     now=lambda: 1.0, wait=lambda s: None)
    assert len(sent) == challenge_pool.MAX_STOOD_OUT
    assert all(body["blend_check"] is True for body in sent)
    assert out["issued"] == [] and out["ready_left"] == challenge_pool.MAX_STOOD_OUT + 5


def test_an_older_coordinator_that_ignores_the_check_is_reported(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"job_id": "a" * 32, "status": "queued"})
    path = pool_of(tmp_path, ["Name a boat."])
    out = challenge_pool.issue_tests(path, mock_client(handler), OPERATOR, 1,
                                     now=lambda: 1.0, wait=lambda s: None)
    assert len(out["issued"]) == 1 and out["not_confirmed"] == 1
    assert "didn't say it checked them" in challenge_pool.issue_text(out)


def test_no_blend_check_sends_no_field(tmp_path: Path) -> None:
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"job_id": "b" * 32})
    path = pool_of(tmp_path, ["Name a boat."])
    out = challenge_pool.issue_tests(path, mock_client(handler), OPERATOR, 1,
                                     blend_check=False, now=lambda: 1.0, wait=lambda s: None)
    assert "blend_check" not in sent[0] and out["not_confirmed"] == 0


def test_issue_leads_skips_a_lead_when_no_test_blends_in(tmp_path: Path) -> None:
    stands_out = httpx.Response(409, json={"detail": (
        f"{tasks.BLEND_CHECK_STANDS_OUT} from recent normal work of this type by: seed; "
        f"nothing was queued ({tasks.BLEND_CHECK_RULE})")})
    path = pool_with(tmp_path, [{"task_type": "llm:generate", "expected_result": ANSWER,
                                 "payload": json.dumps(llm("Name a ship.", seed=90_000))}])
    sent: list[dict] = []
    result = challenge_pool.issue_to_leads(path, coordinator([stands_out, stands_out],
                                                             sent=sent), OPERATOR)
    assert result["aimed"] == [] and result["stood_out"] == 2 and result["stopped"] is None
    assert [s["reason"] for s in result["skipped"]] == [
        "no ready llm:generate test blends in with recent normal work (blend-check-v1)"] * 2
    assert all(body["blend_check"] is True for body in sent)
    assert len(ready_ids(path)) == 1 and challenge_pool.load_pool(path)["used"] == []
    assert "Kept 2 test(s) in the pool" in challenge_pool.leads_text(result)


def test_the_command_line_flag(tmp_path: Path, monkeypatch, capsys) -> None:
    """`--no-blend-check` reaches issue_tests; the default asks for the check."""
    seen: list[bool] = []

    def fake(*args, blend_check=True, **kwargs):
        seen.append(blend_check)
        return {"policy": "test-pool-v1", "asked": 1, "target": None, "issued": [],
                "retired": 0, "unknown": 0, "stopped": None, "stood_out": [],
                "not_confirmed": 0, "ready_left": 0}
    monkeypatch.setattr(challenge_pool, "issue_tests", fake)
    monkeypatch.setenv("OPERATOR_TOKEN", OPERATOR)
    path = pool_of(tmp_path, ["Name a boat."])
    base = ["issue", "--pool", str(path), "--url", "http://127.0.0.1:8000", "--count", "1"]
    assert challenge_pool.main(base) == 0
    assert challenge_pool.main(base + ["--no-blend-check"]) == 0
    assert seen == [True, False]


def test_issue_leads_passes_no_blend_check_through(tmp_path: Path) -> None:
    path = pool_with(tmp_path, [{"task_type": "llm:generate", "expected_result": ANSWER,
                                 "payload": json.dumps(llm(f"Name ship {i}.", seed=5))}
                                for i in range(2)])
    sent: list[dict] = []
    posts = [httpx.Response(200, json={"job_id": c * 32}) for c in "cd"]
    result = challenge_pool.issue_to_leads(path, coordinator(posts, sent=sent), OPERATOR,
                                           blend_check=False)
    assert len(result["aimed"]) == 2 and all("blend_check" not in body for body in sent)
