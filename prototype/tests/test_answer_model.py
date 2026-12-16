"""`answer-model-v1` (0.5.96): a hidden test's known answer belongs to one model file.

Shown before, in-process with the real pool tool and coordinator: a pool test's answer was
made with the model file pinned at the time. After `model_registry pin --replace` (a new
file under the same model id: a re-download, another quantization), `challenge_pool issue`
still sent that old answer, the coordinator signed the test with the *new* file's hash, an
honest rig ran the new file, its (different) answer failed the test, and the rig got a
strike: re-checked on every result from then on and, under `sim-points-v2-forfeit`, losing
its unchecked points for the period. Nothing warned anyone.

Now the pool records which model file each answer came from, `issue` keeps tests made for
another file in the pool instead of sending them, the coordinator refuses (409, nothing
queued) a test whose answer came from another file than the one pinned now, and operator
health counts open jobs that carry a model hash other than the current pin.
"""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app import challenge_pool, model_registry, tasks
from app.challenge_pool import PoolError
from tests.test_aimed_tests import EXPECTED, claim, health, make, submit, tier
from tests.test_audits import MODEL_ID, OP, OPERATOR, llm_payload, pinned  # noqa: F401

pytestmark = pytest.mark.usefixtures("pinned")
NOW = 1_800_000_000.0
NEW_FILE_ANSWER = "The Flagship II"  # what the re-pinned file says to the same prompt


def llm_test(prompt: str, answer: str = EXPECTED, **extra: str) -> dict[str, str]:
    return {"task_type": "llm:generate", "payload": llm_payload(prompt),
            "expected_result": answer, **extra}


def current_pin() -> str:
    return tasks.get("llm:generate").model_sha256(llm_payload())


def repin(tmp_path: Path, content: bytes = b"GGUF other weights, same model id") -> str:
    """What `python -m app.model_registry pin <id> <file> --replace` does with a new file."""
    model = tmp_path / "tiny.gguf"
    model.write_bytes(content)
    return model_registry.pin(MODEL_ID, model, replace=True)["sha256"]


def new_pool(tmp_path: Path, n: int = 2, demo: int = 0) -> Path:
    path = tmp_path / "pool.json"
    challenge_pool.init_pool(path, NOW)
    pool = challenge_pool.load_pool(path)
    items = [(f"t{i}", llm_test(f"Secret prompt {i}")) for i in range(n)]
    items += challenge_pool.make_demo_tests(demo)
    added, skipped = challenge_pool.add_tests(pool, items, "test", NOW)
    assert (added, skipped) == (n + demo, [])
    challenge_pool.save_pool(path, pool)
    return path


def challenges(ledger) -> list[dict]:
    with ledger._connect() as db:
        return [dict(r) for r in db.execute("SELECT * FROM jobs WHERE job_kind='challenge'")]


def mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://coordinator")


# -- the pool records which file made each answer --------------------------------------------

def test_add_records_the_model_file_each_answer_came_from(tmp_path: Path) -> None:
    pin = current_pin()
    path = new_pool(tmp_path, n=1, demo=1)
    entries = {e["task_type"]: e for e in challenge_pool.load_pool(path)["entries"]}
    assert entries["llm:generate"]["answer_model_sha256"] == pin
    assert entries["demo:sha256"]["answer_model_sha256"] is None  # runs no model


def test_add_takes_an_explicit_answer_model_only_if_it_is_the_pinned_file(
        tmp_path: Path) -> None:
    pin = current_pin()
    path = new_pool(tmp_path, n=0)
    pool = challenge_pool.load_pool(path)
    added, skipped = challenge_pool.add_tests(pool, [
        ("same file", llm_test("Prompt A", answer_model_sha256=pin)),
        ("same file, capitals", llm_test("Prompt B", answer_model_sha256=pin.upper())),
        ("other file", llm_test("Prompt C", answer_model_sha256="ab" * 32)),
        ("not a hash", llm_test("Prompt D", answer_model_sha256="latest")),
        ("not text", {**llm_test("Prompt E"), "answer_model_sha256": 7}),
        ("no model", {"task_type": "demo:sha256", "payload": "abc",
                      "expected_result": challenge_pool.sha256_text("abc"),
                      "answer_model_sha256": pin}),
    ], "test", NOW)
    assert added == 2
    reasons = dict(line.split(": ", 1) for line in skipped)
    assert "another model file" in reasons["other file"]
    assert "64 hex" in reasons["not a hash"] and "64 hex" in reasons["not text"]
    assert "runs no model" in reasons["no model"]
    assert all(e["answer_model_sha256"] == pin for e in pool["entries"])
    assert all("Prompt" not in line for line in skipped)  # never the input itself


def test_status_counts_tests_made_for_another_file(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=2, demo=1)
    status = challenge_pool.pool_status(challenge_pool.load_pool(path))
    assert status["answer_model"] == {"rule": "answer-model-v1", "matches_pin": 2,
                                      "other_model": 0, "no_record": 0}
    repin(tmp_path)
    status = challenge_pool.pool_status(challenge_pool.load_pool(path))
    assert status["answer_model"]["other_model"] == 2
    text = challenge_pool.status_text(status)
    assert "2 test(s) were answered with another model file" in text
    assert "Secret prompt" not in text and EXPECTED not in text


# -- the bug: an old answer sent for the new file ---------------------------------------------

def test_after_a_repin_old_answers_stay_in_the_pool_and_no_rig_gets_a_strike(
        tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=2)
    client, _clock, ledger = make(tmp_path, workers=("wk-a",))
    repin(tmp_path)
    # Before 0.5.96: both sent, signed with the new file's hash, and the honest rig's
    # answer from the new file failed them (strike, tier "suspect").
    with pytest.raises(PoolError, match="2 answered with another model file"):
        challenge_pool.issue_tests(path, client, OPERATOR, 2, target_tier="new")
    assert challenges(ledger) == []  # nothing queued
    pool = challenge_pool.load_pool(path)
    assert len(pool["entries"]) == 2 and pool["used"] == []  # kept, not used up
    # The honest rig running the new file has nothing to fail.
    assert claim(client, "wk-a").status_code == 404
    assert tier(client, "wk-a") == "new"


def test_answers_for_the_current_file_still_go_out_and_pass(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)
    client, _clock, ledger = make(tmp_path, workers=("wk-a",))
    result = challenge_pool.issue_tests(path, client, OPERATOR, 1, target_tier="new")
    assert len(result["issued"]) == 1 and result["other_model"] == 0
    job = ledger.get_job(result["issued"][0]["job_id"])
    assert job["model_sha256"] == current_pin()
    job_id = claim(client, "wk-a").json()["job_id"]
    assert submit(client, job_id, "wk-a", EXPECTED).status_code == 200
    assert "model_not_confirmed" not in challenge_pool.issue_text(result)


def test_repinning_back_to_the_old_file_makes_the_tests_usable_again(tmp_path: Path) -> None:
    old_bytes = (tmp_path / "tiny.gguf").read_bytes()
    path = new_pool(tmp_path, n=1)
    client, _clock, _ledger = make(tmp_path, workers=("wk-a",))
    repin(tmp_path)
    with pytest.raises(PoolError, match="another model file"):
        challenge_pool.issue_tests(path, client, OPERATOR, 1)
    repin(tmp_path, old_bytes)
    assert len(challenge_pool.issue_tests(path, client, OPERATOR, 1)["issued"]) == 1


def test_mixed_pool_sends_the_good_ones(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=2, demo=2)
    client, _clock, _ledger = make(tmp_path, workers=("wk-a",))
    repin(tmp_path)
    result = challenge_pool.issue_tests(path, client, OPERATOR, 4)
    assert {i["task_type"] for i in result["issued"]} == {"demo:sha256"}
    assert len(result["issued"]) == 2 and result["other_model"] == 2
    assert len(challenge_pool.load_pool(path)["entries"]) == 2
    text = challenge_pool.issue_text(result)
    assert "Kept 2 test(s) in the pool: their answer was made with another model file" in text
    assert "ran out" not in text and "Secret prompt" not in text


def test_only_unusable_tests_left_is_a_clear_refusal(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=2)
    client, _clock, _ledger = make(tmp_path, workers=("wk-a",))
    repin(tmp_path)
    with pytest.raises(PoolError, match="another model file"):
        challenge_pool.issue_tests(path, client, OPERATOR, 1, task_type="llm:generate")


def test_an_unpinned_model_makes_its_tests_unusable(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)
    reg = Path(model_registry.registry_path())
    data = json.loads(reg.read_text())
    data["models"][0]["sha256"] = data["models"][0]["size_bytes"] = None
    reg.write_text(json.dumps(data))
    status = challenge_pool.pool_status(challenge_pool.load_pool(path))
    assert status["answer_model"]["other_model"] == 1


def test_tests_added_before_this_rule_are_held_back(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1, demo=1)
    pool = challenge_pool.load_pool(path)
    for e in pool["entries"]:
        del e["answer_model_sha256"]  # what a 0.5.95 pool file holds
    challenge_pool.save_pool(path, pool)
    status = challenge_pool.pool_status(challenge_pool.load_pool(path))
    assert status["answer_model"]["no_record"] == 1  # the demo test needs no record
    assert "no record of which model file" in challenge_pool.status_text(status)
    client, _clock, _ledger = make(tmp_path, workers=("wk-a",))
    result = challenge_pool.issue_tests(path, client, OPERATOR, 2)
    assert [i["task_type"] for i in result["issued"]] == ["demo:sha256"]
    assert result["no_model_record"] == 1
    assert "no record of which model file" in challenge_pool.issue_text(result)
    assert len(challenge_pool.load_pool(path)["entries"]) == 1


def test_ready_count_for_issue_leads_skips_unusable_tests(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=2, demo=1)
    assert challenge_pool._ready_by_type(path) == {"llm:generate": 2, "demo:sha256": 1}
    repin(tmp_path)
    assert challenge_pool._ready_by_type(path) == {"demo:sha256": 1}


# -- the coordinator checks too ---------------------------------------------------------------

def post_challenge(client, **extra):
    body = {"task_type": "llm:generate", "payload": llm_payload("Coordinator prompt"),
            "expected_result": EXPECTED, **extra}
    return client.post("/v1/challenges", json=body, headers=OP)


def test_coordinator_refuses_an_answer_from_another_model_file(tmp_path: Path) -> None:
    client, _clock, ledger = make(tmp_path)
    old = current_pin()
    repin(tmp_path)
    r = post_challenge(client, answer_model_sha256=old)
    assert r.status_code == 409
    assert tasks.ANSWER_MODEL_STALE in r.json()["detail"]
    assert "nothing was queued" in r.json()["detail"]
    assert challenges(ledger) == []


def test_coordinator_confirms_a_matching_answer_model(tmp_path: Path) -> None:
    client, _clock, ledger = make(tmp_path)
    r = post_challenge(client, answer_model_sha256=current_pin())
    assert r.status_code == 200, r.text
    assert r.json()["answer_model"] == {"rule": "answer-model-v1", "checked": True}
    assert len(challenges(ledger)) == 1
    # Left out: older scripts keep working, and the reply says it wasn't checked.
    r = post_challenge(client, payload=llm_payload("Another prompt"))
    assert r.status_code == 200 and r.json()["answer_model"]["checked"] is False


@pytest.mark.parametrize("value", ["latest", "ab" * 31, "zz" * 32, 7])
def test_coordinator_refuses_a_malformed_answer_model(tmp_path: Path, value) -> None:
    client, _clock, ledger = make(tmp_path)
    assert post_challenge(client, answer_model_sha256=value).status_code == 422
    assert challenges(ledger) == []


def test_coordinator_refuses_an_answer_model_for_a_task_with_no_model(tmp_path: Path) -> None:
    client, _clock, ledger = make(tmp_path)
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": "demo:sha256", "payload": "abc",
        "expected_result": challenge_pool.sha256_text("abc"), "answer_model_sha256": "ab" * 32})
    assert r.status_code == 422 and "runs no model" in r.json()["detail"]
    assert challenges(ledger) == []


def test_pool_sends_the_answer_model_and_stops_when_the_coordinator_pin_differs(
        tmp_path: Path) -> None:
    """The pool's machine and the coordinator can have different registries: the pool's
    check passes, the coordinator's doesn't. Put the test back and stop (every other test
    for that model would be refused the same way)."""
    path = new_pool(tmp_path, n=3)
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(409, json={"detail": f"{tasks.ANSWER_MODEL_STALE} than the one "
                                                   "pinned here; nothing was queued"})

    result = challenge_pool.issue_tests(path, mock_client(handler), OPERATOR, 3)
    assert len(sent) == 1 and sent[0]["answer_model_sha256"] == current_pin()
    assert result["issued"] == [] and "pinned on the coordinator" in result["stopped"]
    pool = challenge_pool.load_pool(path)
    assert len(pool["entries"]) == 3 and pool["used"] == []


def test_pool_notices_an_older_coordinator_that_ignored_the_check(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"job_id": "0" * 8 + "-0000-4000-8000-" + "0" * 12,
                                         "blend_check": {"checked": True}})

    result = challenge_pool.issue_tests(path, mock_client(handler), OPERATOR, 1)
    assert len(result["issued"]) == 1 and result["model_not_confirmed"] == 1
    assert "didn't confirm the model file" in challenge_pool.issue_text(result)


def test_pool_sends_no_answer_model_for_tasks_without_one(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=0, demo=1)
    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"job_id": "0" * 8 + "-0000-4000-8000-" + "0" * 12,
                                         "blend_check": {"checked": True}})

    result = challenge_pool.issue_tests(path, mock_client(handler), OPERATOR, 1)
    assert "answer_model_sha256" not in sent[0] and result["model_not_confirmed"] == 0


# -- operator health ---------------------------------------------------------------------------

def other_model(client) -> dict:
    return health(client)["open_jobs_other_model"]


def test_health_counts_open_jobs_made_for_the_old_file(tmp_path: Path) -> None:
    client, _clock, _ledger = make(tmp_path)
    assert client.post("/v1/jobs", json={"task_type": "llm:generate",
                                         "payload": llm_payload("Normal work")}).status_code == 200
    assert post_challenge(client).status_code == 200
    before = health(client)
    assert before["open_jobs_other_model"]["total"] == 0
    assert not any("model file hash" in w for w in before["warnings"])
    repin(tmp_path)
    after = health(client)
    counts = after["open_jobs_other_model"]
    assert counts == {"rule": "answer-model-v1", "held_back_by": "stale-model-v1",
                      "total": 2, "work": 1, "re_check": 0, "hidden_test": 1}
    warning = next(w for w in after["warnings"] if "model file hash" in w)
    assert "1 hidden test" in warning and "Normal work" not in warning


def test_health_counts_a_recheck_of_work_done_on_the_old_file(tmp_path: Path) -> None:
    from tests.test_audits import make as make_audited
    from tests.test_audits import run_llm_job
    client, _clock, _ledger = make_audited(tmp_path, audit_rate=1.0)
    run_llm_job(client, "wk-a", "The Salty Hoe")  # re-check made, held for its release
    repin(tmp_path)
    counts = health(client)["open_jobs_other_model"]
    assert counts["re_check"] == 1 and counts["work"] == 0


def test_stamp_model_records_the_pinned_file_for_old_tests(tmp_path: Path, capsys) -> None:
    path = new_pool(tmp_path, n=2, demo=1)
    pool = challenge_pool.load_pool(path)
    for e in pool["entries"]:
        del e["answer_model_sha256"]
    challenge_pool.save_pool(path, pool)
    assert challenge_pool.main(["stamp-model", "--pool", str(path)]) == 0
    assert "for 2 test(s)" in capsys.readouterr().out
    status = challenge_pool.pool_status(challenge_pool.load_pool(path))
    assert status["answer_model"] == {"rule": "answer-model-v1", "matches_pin": 2,
                                      "other_model": 0, "no_record": 0}
    # Stamping never touches a test that already has a record, even a stale one.
    repin(tmp_path)
    assert challenge_pool.main(["stamp-model", "--pool", str(path)]) == 0
    assert "for 0 test(s)" in capsys.readouterr().out
    assert challenge_pool.pool_status(
        challenge_pool.load_pool(path))["answer_model"]["other_model"] == 2


def test_cli_add_reads_the_answer_model_from_each_line(tmp_path: Path, capsys) -> None:
    path = new_pool(tmp_path, n=0)
    lines = tmp_path / "new.jsonl"
    lines.write_text(json.dumps(llm_test("Line one", answer_model_sha256=current_pin())) + "\n"
                     + json.dumps(llm_test("Line two", answer_model_sha256="cd" * 32)) + "\n")
    assert challenge_pool.main(["add", "--pool", str(path), "--file", str(lines)]) == 1
    out = capsys.readouterr().out
    assert "Added 1 test(s)" in out and "line 2: its answer was made with another" in out
    assert "Line two" not in out
