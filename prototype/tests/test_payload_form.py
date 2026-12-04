"""`payload-form-v1` and `test-settings-v1` (code audit, thirty-fifth pass, threat model #11).

Every rig gets a job's payload exactly as the coordinator signed it. It used to be signed
exactly as the job's creator wrote it, so the creator's tool showed through: Python's
json.dumps writes `{"model_id": "m", "prompt": ...}` with spaces, `jq -c` writes it compact,
a hand-written file may leave a setting out or put the keys in another order. Hidden tests
come from the operator's private pool, normal work from submitters' scripts, so a rig that
sorted payloads by their form picked out every hidden test (shown before the fix: 40 of 40
guessed right, 10 of 10 tests spotted, no normal job wrongly flagged).

Now every new `llm:generate` payload, normal job or hidden test, is rewritten into one
standard form before it is signed. What the form can't hide (the settings themselves:
seed, max_tokens, timeout, model) operator health warns about.
"""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path

import pytest

from app import challenge_pool, tasks
from app.config import Settings
from app.ledger_copy import export_copy
from app.main import create_app
from app.models import MAX_PAYLOAD_CHARS
from app.schemas import SIGNED_FIELDS
from app.security import sha256_text
from app.signing import verify_manifest
from tests.auth_helpers import OP, OPERATOR, WorkerClient, enroll, receipt
from tests.test_audits import MODEL_ID, Clock, pinned  # noqa: F401  (pytest fixture)

pytestmark = pytest.mark.usefixtures("pinned")

LLM = tasks.EXECUTORS["llm:generate"]
STANDARD = ('{"model_id":"tiny-test-model","prompt":"Name a boat.","max_tokens":16,'
            '"seed":7,"timeout_s":30}')

# The same job, as different tools write it.
SAME_JOB = {
    "python json.dumps": json.dumps({"model_id": MODEL_ID, "prompt": "Name a boat.",
                                     "max_tokens": 16, "seed": 7, "timeout_s": 30}),
    "compact (jq -c, JavaScript)": STANDARD,
    "keys in another order": json.dumps({"seed": 7, "timeout_s": 30, "prompt": "Name a boat.",
                                         "max_tokens": 16, "model_id": MODEL_ID}),
    "pretty-printed": json.dumps({"model_id": MODEL_ID, "prompt": "Name a boat.",
                                  "max_tokens": 16, "seed": 7, "timeout_s": 30}, indent=2),
    "escaped letters": ('{"model_id":"tiny-test-model","prompt":"\\u004eame a boat.",'
                        '"max_tokens":16,"seed":7,"timeout_s":30}'),
    "spaces everywhere": (
        ' { "model_id" : "tiny-test-model" , "prompt" : "Name a boat." , "max_tokens" : 16 ,'
        ' "seed" : 7 , "timeout_s" : 30 } '),
}


def make(tmp_path: Path, seed: int = 1):
    clock = Clock()
    settings = Settings(database_path=tmp_path / "db" / "db.sqlite3", operator_token=OPERATOR,
                        rate_limit_per_minute=0, audit_rate=0.0, audit_rate_new=0.0,
                        audit_rate_suspect=0.0)
    app = create_app(settings, clock=clock, rng=random.Random(seed))
    client = WorkerClient(app)
    enroll(client, "wk-a", capabilities=["demo:sha256", "llm:generate"])
    return client, clock, app


def job(client: WorkerClient, payload: str, task_type: str = "llm:generate"):
    return client.post("/v1/jobs", json={"task_type": task_type, "payload": payload})


def hidden(client: WorkerClient, payload: str, expected: str = "The Salty Hoe",
           task_type: str = "llm:generate"):
    return client.post("/v1/challenges", headers=OP, json={
        "task_type": task_type, "payload": payload, "expected_result": expected})


def llm(prompt: str, **settings) -> dict:
    return {"model_id": MODEL_ID, "prompt": prompt, "max_tokens": 16, "seed": 7,
            "timeout_s": 30} | settings


def claim_and_finish(client: WorkerClient, clock: Clock) -> dict:
    out = client.post("/v1/jobs/next", params={"worker_id": "wk-a"}).json()
    assert "payload" in out, out
    result = "The Salty Hoe" if out["task_type"] == "llm:generate" else sha256_text(out["payload"])
    assert client.post(f"/v1/jobs/{out['job_id']}/submit", json={
        "worker_id": "wk-a", "result": result, "result_hash": sha256_text(result),
        "started_at": int(clock()), "completed_at": int(clock()),
        **receipt(client, out["job_id"])}).status_code == 200
    return out


def health(client: WorkerClient) -> dict:
    return client.get("/v1/operator/health", headers=OP).json()


def settings_warnings(client: WorkerClient) -> list[str]:
    return [w for w in health(client)["warnings"] if "normal work keeps to a few values" in w]


def form(payload: str) -> str:
    """A rig's guesser: the payload with its prompt cut out. Same tool, same form."""
    prompt = json.loads(payload)["prompt"]
    return payload.replace(json.dumps(prompt, ensure_ascii=False)[1:-1], "<P>").replace(
        json.dumps(prompt)[1:-1], "<P>")


# -- the leak, replayed ---------------------------------------------------------------------

def test_the_form_no_longer_picks_out_tests_from_the_pool(tmp_path: Path) -> None:
    """The old failure: 30 normal jobs from a submitter's Python script, 10 hidden tests from
    the operator's pool file written compact. The commonest form is normal work; everything
    else is a test. Old code: 40 of 40 right. Now there is one form, so the guess spots none."""
    client, clock, _ = make(tmp_path)
    pool = tmp_path / "pool.json"
    challenge_pool.init_pool(pool, clock())
    p = challenge_pool.load_pool(pool)
    added, skipped = challenge_pool.add_tests(p, [(f"t{i}", {
        "task_type": "llm:generate",
        # Worded like the normal work below (`test-frame-v1`); only the JSON form differs.
        "payload": json.dumps(llm(f"Write a boat name about {100 + i} gulls."),
                              separators=(",", ":")),
        "expected_result": "The Salty Hoe"}) for i in range(10)], "file", clock())
    assert (added, skipped) == (10, [])
    challenge_pool.save_pool(pool, p)
    kinds = {}
    for i in range(40):
        clock.t += 3
        if i % 4:
            r = job(client, json.dumps(llm(f"Write a boat name about {i} gulls.")))
            assert r.status_code == 200, r.text
            kinds[r.json()["job_id"]] = "work"
        else:
            out = challenge_pool.issue_tests(pool, client, OPERATOR, 1, now=clock,
                                             wait=lambda s: None)
            kinds[out["issued"][0]["job_id"]] = "hidden"
    seen = [claim_and_finish(client, clock) for _ in range(40)]
    forms = Counter(form(j["payload"]) for j in seen)
    assert len(forms) == 1  # one form for everyone
    common = forms.most_common(1)[0][0]
    spotted = sum(1 for j in seen if form(j["payload"]) != common
                  and kinds[j["job_id"]] == "hidden")
    assert spotted == 0
    assert all(j["payload"] == LLM.standard_form(j["payload"]) for j in seen)


@pytest.mark.parametrize("name", sorted(SAME_JOB))
def test_every_way_of_writing_a_job_is_signed_the_same(tmp_path: Path, name: str) -> None:
    client, clock, app = make(tmp_path)
    r = job(client, SAME_JOB[name])
    assert r.status_code == 200, r.text
    assert r.json()["payload"] == STANDARD  # the reply shows what was signed
    out = client.post("/v1/jobs/next", params={"worker_id": "wk-a"}).json()
    assert out["payload"] == STANDARD and out["payload_hash"] == sha256_text(STANDARD)
    fields = {k: out[k] for k in SIGNED_FIELDS}
    assert verify_manifest(fields, out["signature"], app.state.signer.public_key_hex)
    assert app.state.ledger.get_job(out["job_id"])["payload"] == STANDARD


def test_hidden_tests_go_through_the_same_rewrite(tmp_path: Path) -> None:
    client, _, app = make(tmp_path)
    work = job(client, SAME_JOB["python json.dumps"]).json()
    test = hidden(client, SAME_JOB["pretty-printed"])
    assert test.status_code == 200, test.text
    stored = app.state.ledger.get_job(test.json()["job_id"])
    assert stored["payload"] == work["payload"] == STANDARD
    assert stored["payload_hash"] == work["payload_hash"]


def test_settings_left_out_are_written_in(tmp_path: Path) -> None:
    client, *_ = make(tmp_path)
    r = job(client, json.dumps({"prompt": "Name a boat.", "model_id": MODEL_ID}))
    assert r.status_code == 200, r.text
    assert json.loads(r.json()["payload"]) == {
        "model_id": MODEL_ID, "prompt": "Name a boat.", "max_tokens": LLM.DEFAULT_MAX_TOKENS,
        "seed": LLM.DEFAULT_SEED, "timeout_s": LLM.DEFAULT_TIMEOUT_S}
    assert list(json.loads(r.json()["payload"])) == list(LLM.PAYLOAD_KEYS)
    # Written in or left out, the same job.
    explicit = job(client, json.dumps(llm("Name a boat.", max_tokens=64, seed=0, timeout_s=60)))
    assert explicit.json()["payload"] == r.json()["payload"]


@pytest.mark.parametrize("prompt", [
    "Name a boat.", "Café ⛵ naïve — ok", "two\nlines\tand a tab", 'say "hi" \\ back',
    "line separator", "🚢" * 50, "\x01\x1f control", "  spaces kept  ", "ＮＡＭＥ"])
def test_the_prompt_is_kept_character_for_character(prompt: str) -> None:
    raw = json.dumps(llm(prompt))
    standard = LLM.standard_form(raw)
    assert LLM.validate(standard) == LLM.validate(raw)
    assert json.loads(standard)["prompt"] == prompt
    assert LLM.standard_form(standard) == standard  # doing it twice changes nothing
    # Letters stay letters (no \\u escapes for them), so the form doesn't depend on the
    # submitter's ensure_ascii either.
    assert LLM.standard_form(json.dumps(llm(prompt), ensure_ascii=False)) == standard
    if prompt.isprintable():
        assert json.dumps(prompt, ensure_ascii=False) in standard  # written as themselves
    assert tasks.input_fingerprint("llm:generate", standard) == \
        tasks.input_fingerprint("llm:generate", raw)


def test_demo_payloads_are_not_touched(tmp_path: Path) -> None:
    """demo:sha256 hashes the payload byte for byte, so its text is the input itself."""
    client, *_ = make(tmp_path)
    for text in (" spaced  out ", '{"b": 1, "a": 2}', "x"):
        assert tasks.EXECUTORS["demo:sha256"].standard_form(text) == text
        r = job(client, text, task_type="demo:sha256")
        assert r.status_code == 200 and r.json()["payload"] == text


def test_bad_payloads_are_still_refused_with_the_same_reasons(tmp_path: Path) -> None:
    client, *_ = make(tmp_path)
    for bad, reason in ((json.dumps(llm("x", temperature=1)), "unknown key"),
                        ('{"model_id":"tiny-test-model","prompt":"a","prompt":"b"}', "twice"),
                        ("not json", "must be JSON"),
                        (json.dumps(llm("x", max_tokens=999)), "max_tokens")):
        for r in (job(client, bad), hidden(client, bad)):
            assert r.status_code == 422 and reason in r.json()["detail"], r.text


def test_a_payload_too_long_once_written_in_full_is_refused(tmp_path: Path) -> None:
    """The standard form adds the settings left out, so a payload just under the limit can
    end up just over it. It's refused with a reason, never stored over the limit."""
    client, _, app = make(tmp_path)
    base = json.dumps({"model_id": MODEL_ID, "prompt": ""}, separators=(",", ":"))
    n = (MAX_PAYLOAD_CHARS - len(base)) // 6  # \u0001 is 6 characters in JSON
    raw = json.dumps({"model_id": MODEL_ID, "prompt": "\x01" * n}, separators=(",", ":"))
    assert len(raw) <= MAX_PAYLOAD_CHARS < len(LLM.standard_form(raw))
    for r in (job(client, raw), hidden(client, raw)):
        assert r.status_code == 422, r.text
        assert "standard form" in r.json()["detail"] and str(MAX_PAYLOAD_CHARS) in r.text
    with_settings = json.dumps({"model_id": MODEL_ID, "prompt": "\x01" * (n - 10)},
                               separators=(",", ":"))
    ok = job(client, with_settings)
    assert ok.status_code == 200
    assert len(app.state.ledger.get_job(ok.json()["job_id"])["payload"]) <= MAX_PAYLOAD_CHARS


def test_a_test_made_by_an_older_coordinator_is_still_recognised(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Hidden tests stored before 0.5.87 kept the operator's own form. Once a ledger copy
    reveals one, the same question in the standard form is still refused (`test-reuse-v2`
    compares the prompt, not the bytes)."""
    with monkeypatch.context() as old:
        old.setattr(tasks.LlmGenerateTask, "standard_form", lambda self, p: p)
        client, clock, app = make(tmp_path)
        spaced = json.dumps(llm("SECRET-CHALLENGE-name-a-ship"), indent=1)
        r = hidden(client, spaced)
        assert r.status_code == 200
        assert app.state.ledger.get_job(r.json()["job_id"])["payload"] == spaced
        assert claim_and_finish(client, clock)["payload"] == spaced  # what the rig saw
    clock.t += 500
    export_copy(app.state.ledger.path, tmp_path / "copy.sqlite3", int(clock.t) - 100,
                int(clock.t))
    again = hidden(client, json.dumps(llm("SECRET-CHALLENGE-name-a-ship")))
    assert again.status_code == 409 and "already a hidden test" in again.json()["detail"]


# -- what the form can't hide: the settings (`test-settings-v1`) ---------------------------

def queue_work(client: WorkerClient, clock: Clock, n: int, **settings) -> None:
    for i in range(n):
        clock.t += 1
        assert job(client, json.dumps(llm(f"normal job {i} {clock.t}", **settings))).status_code \
            == 200


def test_a_setting_normal_work_never_uses_is_warned_about(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    queue_work(client, clock, 10, max_tokens=16)
    assert hidden(client, json.dumps(llm("hidden one", max_tokens=16))).status_code == 200
    assert settings_warnings(client) == []
    assert hidden(client, json.dumps(llm("hidden two", max_tokens=233))).status_code == 200
    warns = settings_warnings(client)
    assert len(warns) == 1 and warns[0].startswith("1 open hidden test(s)")
    assert "a value for max_tokens that" in warns[0] and "233" not in warns[0]
    assert "hidden two" not in json.dumps(health(client))
    shown = health(client)["hidden_test_settings"]
    assert shown == {"rule": tasks.TEST_SETTINGS_RULE, "open": 2, "unlike_work": 1,
                     "settings": ["max_tokens"], "work_jobs_compared": 200}


def test_left_out_and_written_in_defaults_count_as_the_same_value(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path)
    for i in range(6):
        clock.t += 1
        assert job(client, json.dumps({"model_id": MODEL_ID, "prompt": f"w{i}"})).status_code \
            == 200
    assert hidden(client, json.dumps(llm("t", max_tokens=64, seed=0, timeout_s=60))
                  ).status_code == 200
    assert settings_warnings(client) == []


def test_random_seeds_in_normal_work_flag_no_seed(tmp_path: Path) -> None:
    """When every normal job has its own seed, any seed looks normal."""
    client, clock, _ = make(tmp_path)
    for i in range(20):
        clock.t += 1
        assert job(client, json.dumps(llm(f"w{i}", seed=1000 + i))).status_code == 200
    assert hidden(client, json.dumps(llm("t", seed=7))).status_code == 200
    assert settings_warnings(client) == []
    # But if normal work always uses one seed, a test with another stands out.
    client2, clock2, _ = make(tmp_path / "b")
    queue_work(client2, clock2, 20, seed=1234)
    assert hidden(client2, json.dumps(llm("t", seed=7))).status_code == 200
    warns = settings_warnings(client2)
    assert len(warns) == 1 and "seed" in warns[0]


def test_only_open_tests_and_the_same_task_type_count(tmp_path: Path) -> None:
    client, clock, app = make(tmp_path)
    queue_work(client, clock, 4, timeout_s=30)
    odd = hidden(client, json.dumps(llm("t", timeout_s=90)))
    assert odd.status_code == 200
    assert len(settings_warnings(client)) == 1
    # Demo work and demo tests have no settings; they never count.
    assert job(client, "plain", task_type="demo:sha256").status_code == 200
    assert hidden(client, "x", expected=sha256_text("x"), task_type="demo:sha256").status_code \
        == 200
    assert health(client)["hidden_test_settings"]["unlike_work"] == 1
    # Once the odd test is done it no longer gives anything away.
    while app.state.ledger.get_job(odd.json()["job_id"])["status"] in ("queued", "leased"):
        claim_and_finish(client, clock)
    assert settings_warnings(client) == []


def test_one_normal_job_is_not_enough_to_compare(tmp_path: Path) -> None:
    """A single value isn't "a few values normal work keeps to"; nothing to warn about."""
    client, clock, _ = make(tmp_path)
    queue_work(client, clock, 1, max_tokens=16)
    assert hidden(client, json.dumps(llm("t", max_tokens=200))).status_code == 200
    assert settings_warnings(client) == []


def test_visible_settings_never_raises() -> None:
    assert LLM.visible_settings(STANDARD) == {"model_id": MODEL_ID, "max_tokens": 16, "seed": 7,
                                              "timeout_s": 30}
    assert LLM.visible_settings('{"prompt": "p"}') == {"max_tokens": 64, "seed": 0,
                                                       "timeout_s": 60}
    for junk in ("", "{", "[1]", "null", '{"seed": [1]}', '{"seed": true}', "[" * 5000,
                 '{"max_tokens": 1e999}'):
        out = LLM.visible_settings(junk)
        assert isinstance(out, dict)
        assert all(isinstance(v, (str, int)) and not isinstance(v, bool) for v in out.values())
    assert tasks.EXECUTORS["demo:sha256"].visible_settings("anything") == {}
