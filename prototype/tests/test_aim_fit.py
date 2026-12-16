"""`aim-fit-v1` (0.5.99): an aimed hidden test is refused when no rig it is aimed at can run it.

Shown before, in-process with the real pool tool and coordinator: since `rig-fit-v1`
(0.5.98) a rig is only handed work it said it can run. An AI test aimed at a rig without
llama-cli (`challenge_pool issue --worker wk-a`) was still queued: the tool printed "Issued
1", the rig asked five times and got nothing, the test expired at its deadline with no
event naming anyone, and the pool had crossed it off. One real model answer (which needs the
rig and the pinned file to make) was gone, and the operator believed that rig had been
tested. The same happened for a person or a tier whose rigs were all demo-only, and for
rigs on another model file.

Now `POST /v1/challenges` works out, before queuing an aimed test, how many of the rigs it
could go to can run it (task type registered, and the model file among the files they last
reported; a rig that hasn't reported files yet counts as able). If none can, it refuses
(409, nothing queued, no event) and says how many failed which way. `challenge_pool issue`
puts the test back and tries another task type; `issue-leads` tries the lead's next task
type. First-come tests are unchanged. The refusal goes to the operator only.
"""
from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import httpx
import pytest

from app import challenge_pool, tasks
from tests.auth_helpers import enroll
from tests.test_aimed_tests import EXPECTED, health, make
from tests.test_answer_model import challenges, current_pin, new_pool
from tests.test_audits import OP, OPERATOR, llm_payload, pinned  # noqa: F401  (fixture)
from tests.test_rig_fit import AI, DEMO, OTHER, ask, set_caps

pytestmark = pytest.mark.usefixtures("pinned")
SECRET = "Secret aim-fit prompt"


def aim(client, task_type: str = "llm:generate", **target):
    if task_type == "llm:generate":
        payload, expected = llm_payload(SECRET), EXPECTED
    else:
        payload, expected = "aim-fit demo", challenge_pool.sha256_text("aim-fit demo")
    return client.post("/v1/challenges", headers=OP, json={
        "task_type": task_type, "payload": payload, "expected_result": expected, **target})


def event_count(ledger) -> int:
    with closing(ledger._connect()) as db:
        return db.execute("SELECT COUNT(*) FROM events").fetchone()[0]


def fit(caps: dict[str, list[str]], tmp_path: Path, workers=None):
    client, clock, ledger = make(tmp_path, workers=workers or tuple(caps))
    for w, c in caps.items():
        set_caps(client, w, c)
    return client, clock, ledger


# -- the bug, end to end with the real pool tool ------------------------------------------

def test_an_ai_test_aimed_at_a_rig_without_llama_cli_stays_in_the_pool(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=2)
    client, _clock, ledger = fit({"wk-a": DEMO, "wk-b": AI}, tmp_path)
    result = challenge_pool.issue_tests(path, client, OPERATOR, 1, target_worker="wk-a")
    # Before 0.5.99: issued 1, queued for wk-a, never handed out, expired at its deadline.
    assert result["issued"] == [] and result["no_fit"] == ["llm:generate"]
    assert challenges(ledger) == []
    pool = challenge_pool.load_pool(path)
    assert len(pool["entries"]) == 2 and pool["used"] == []  # nothing lost
    text = challenge_pool.issue_text(result)
    assert "aim-fit-v1" in text and "Kept the llm:generate test(s) in the pool" in text
    assert "No other ready test is of a task type those rigs can run." in text
    assert SECRET not in text and EXPECTED not in text
    assert result["stopped"] is None


def test_once_the_rig_can_run_it_the_same_test_goes_out_and_is_taken(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)
    client, _clock, _ledger = fit({"wk-a": DEMO, "wk-b": AI}, tmp_path)
    assert challenge_pool.issue_tests(path, client, OPERATOR, 1,
                                      target_worker="wk-a")["issued"] == []
    set_caps(client, "wk-a", AI)  # llama-cli installed, worker restarted
    result = challenge_pool.issue_tests(path, client, OPERATOR, 1, target_worker="wk-a")
    assert len(result["issued"]) == 1 and result["no_fit"] == []
    got = ask(client, "wk-a", [current_pin()])
    assert got.status_code == 200 and got.json()["job_id"] == result["issued"][0]["job_id"]


def test_the_pool_sends_a_task_type_the_rig_can_run_instead(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=2, demo=2)
    client, _clock, ledger = fit({"wk-a": DEMO, "wk-b": AI}, tmp_path)
    result = challenge_pool.issue_tests(path, client, OPERATOR, 2, target_worker="wk-a")
    assert [i["task_type"] for i in result["issued"]] == ["demo:sha256", "demo:sha256"]
    assert result["no_fit"] in ([], ["llm:generate"])  # depends on the random order
    assert sorted(j["task_type"] for j in challenges(ledger)) == ["demo:sha256"] * 2
    ready = challenge_pool.pool_status(challenge_pool.load_pool(path))["ready"]
    assert ready == {"llm:generate": 2}


def test_only_one_refusal_per_task_type_per_run(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=5)
    client, _clock, _ledger = fit({"wk-a": DEMO, "wk-b": AI}, tmp_path)
    sent: list[str] = []
    real_post = client.post

    def counting_post(url, *a, **kw):
        if url == "/v1/challenges":
            sent.append(kw["json"]["task_type"])
        return real_post(url, *a, **kw)

    client.post = counting_post  # type: ignore[method-assign]
    challenge_pool.issue_tests(path, client, OPERATOR, 5, target_worker="wk-a")
    assert sent == ["llm:generate"]


# -- the coordinator's check ----------------------------------------------------------------

def test_refused_with_counts_and_no_event(tmp_path: Path) -> None:
    client, _clock, ledger = fit({"wk-a": DEMO, "wk-b": AI}, tmp_path)
    before = event_count(ledger)
    r = aim(client, target_worker="wk-a")
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert tasks.AIM_FIT_NONE in detail and "aim-fit-v1" in detail
    assert "of 1 rig(s), 1 didn't list llm:generate" in detail
    assert SECRET not in detail and "wk-a" not in detail
    assert event_count(ledger) == before and challenges(ledger) == []


def test_a_rig_that_can_run_it_gets_it_and_the_reply_says_so(tmp_path: Path) -> None:
    client, _clock, _ledger = fit({"wk-a": AI, "wk-b": DEMO}, tmp_path)
    r = aim(client, target_worker="wk-a")
    assert r.status_code == 200, r.text
    assert r.json()["aim_fit"] == {"rule": "aim-fit-v1", "aimed": 1, "can_run": 1,
                                   "no_task_type": 0, "other_model_file": 0}


def test_a_demo_test_for_a_demo_only_rig_is_fine(tmp_path: Path) -> None:
    client, _clock, _ledger = fit({"wk-a": DEMO}, tmp_path)
    r = aim(client, "demo:sha256", target_worker="wk-a")
    assert r.status_code == 200, r.text
    assert r.json()["aim_fit"]["can_run"] == 1


def test_first_come_tests_are_not_checked(tmp_path: Path) -> None:
    # Like normal work, a first-come test waits for any rig that can run it.
    client, _clock, _ledger = fit({"wk-a": DEMO}, tmp_path)
    r = aim(client)
    assert r.status_code == 200, r.text
    assert r.json()["aim_fit"] is None


def test_a_rig_on_another_model_file_is_refused(tmp_path: Path) -> None:
    client, _clock, _ledger = fit({"wk-a": AI, "wk-b": AI}, tmp_path)
    assert ask(client, "wk-a", [OTHER]).status_code == 404
    r = aim(client, target_worker="wk-a")
    assert r.status_code == 409
    assert "1 last reported other model files" in r.json()["detail"]
    assert OTHER not in r.json()["detail"] and current_pin() not in r.json()["detail"]


def test_a_rig_whose_files_arent_known_yet_counts_as_able(tmp_path: Path) -> None:
    # An older worker, or none asked since the coordinator restarted: unknown isn't "none".
    client, _clock, _ledger = fit({"wk-a": AI}, tmp_path)
    r = aim(client, target_worker="wk-a")
    assert r.status_code == 200, r.text


def test_a_rig_that_reports_no_files_at_all_is_refused(tmp_path: Path) -> None:
    client, _clock, _ledger = fit({"wk-a": AI}, tmp_path)
    ask(client, "wk-a", [])  # pins= empty: nothing pinned there
    assert aim(client, target_worker="wk-a").status_code == 409


def test_a_tier_with_only_demo_rigs_is_refused(tmp_path: Path) -> None:
    client, _clock, _ledger = fit({"wk-a": DEMO, "wk-b": DEMO}, tmp_path)
    for w in ("wk-a", "wk-b"):
        ask(client, w)  # active now
    r = aim(client, target_tier="new")
    assert r.status_code == 409
    assert "of 2 rig(s), 2 didn't list llm:generate" in r.json()["detail"]


def test_a_tier_with_one_rig_that_can_run_it_is_fine(tmp_path: Path) -> None:
    client, _clock, _ledger = fit({"wk-a": DEMO, "wk-b": AI}, tmp_path)
    for w in ("wk-a", "wk-b"):
        ask(client, w)
    r = aim(client, target_tier="new")
    assert r.status_code == 200, r.text
    assert r.json()["aim_fit"]["aimed"] == 2 and r.json()["aim_fit"]["can_run"] == 1


def test_a_tier_with_nobody_active_is_queued_as_before(tmp_path: Path) -> None:
    # Nobody to judge yet: the test waits (health already warns about that).
    client, clock, _ledger = fit({"wk-a": DEMO}, tmp_path)
    clock.t += 10_000  # wk-a long quiet
    r = aim(client, target_tier="new")
    assert r.status_code == 200, r.text
    assert r.json()["aim_fit"]["aimed"] == 0


def test_a_person_whose_rigs_are_all_demo_only_is_refused(tmp_path: Path) -> None:
    client, _clock, _ledger = make(tmp_path, workers=())
    enroll(client, "pat-1", owner="pat", capabilities=DEMO)
    enroll(client, "pat-2", owner="pat", capabilities=DEMO)
    r = aim(client, target_owner="pat")
    assert r.status_code == 409
    assert "of 2 rig(s), 2 didn't list" in r.json()["detail"]


def test_a_persons_quiet_ai_rig_still_counts(tmp_path: Path) -> None:
    # One of their rigs may come back; the owner aim waits for it, as before.
    client, clock, _ledger = make(tmp_path, workers=())
    enroll(client, "pat-1", owner="pat", capabilities=AI)
    clock.t += 10_000
    enroll(client, "pat-2", owner="pat", capabilities=DEMO)
    r = aim(client, target_owner="Pat")
    assert r.status_code == 200, r.text
    assert r.json()["aim_fit"]["aimed"] == 2 and r.json()["aim_fit"]["can_run"] == 1


def test_a_persons_revoked_ai_rig_does_not_count(tmp_path: Path) -> None:
    client, _clock, _ledger = make(tmp_path, workers=())
    enroll(client, "pat-1", owner="pat", capabilities=AI)
    enroll(client, "pat-2", owner="pat", capabilities=DEMO)
    assert client.post("/v1/workers/pat-1/revoke", headers=OP).status_code == 200
    r = aim(client, target_owner="pat")
    assert r.status_code == 409
    assert "of 1 rig(s)" in r.json()["detail"]


# -- issue-leads ----------------------------------------------------------------------------

def test_issue_leads_tries_the_leads_next_task_type(tmp_path: Path) -> None:
    body = {"leads": [{"worker_id": "wk-b", "task_types": ["demo:sha256", "llm:generate"]}],
            "unchecked_leads": ["wk-b"], "leads_to_test": ["wk-b"]}
    path = new_pool(tmp_path, n=1, demo=1)
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=body)
        task_type = json.loads(request.content)["task_type"]
        sent.append(task_type)
        if task_type == "demo:sha256":
            return httpx.Response(409, json={"detail": f"{tasks.AIM_FIT_NONE}: of 1 rig(s)"})
        return httpx.Response(200, json={"job_id": "11111111-2222-3333-4444-555555555555",
                                         "target": "worker:wk-b"})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://c")
    result = challenge_pool.issue_to_leads(path, client, OPERATOR, by_name=True)
    assert sent == ["demo:sha256", "llm:generate"]
    assert [a["task_type"] for a in result["aimed"]] == ["llm:generate"]
    assert result["stopped"] is None and result["skipped"] == []
    assert challenge_pool.pool_status(challenge_pool.load_pool(path))["ready"] == {
        "demo:sha256": 1}


def test_issue_leads_skips_a_lead_none_of_whose_rigs_can_run_anything(tmp_path: Path) -> None:
    body = {"leads": [{"worker_id": "wk-b", "task_types": ["llm:generate"]},
                      {"worker_id": "wk-c", "task_types": ["llm:generate"]}],
            "unchecked_leads": ["wk-b", "wk-c"], "leads_to_test": ["wk-b", "wk-c"]}
    path = new_pool(tmp_path, n=2)
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=body)
        target = json.loads(request.content)["target_worker"]
        sent.append(target)
        if target == "wk-b":
            return httpx.Response(409, json={"detail": f"{tasks.AIM_FIT_NONE}: of 1 rig(s)"})
        return httpx.Response(200, json={"job_id": "11111111-2222-3333-4444-555555555555",
                                         "target": "worker:wk-c"})

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://c")
    result = challenge_pool.issue_to_leads(path, client, OPERATOR, by_name=True)
    assert sent == ["wk-b", "wk-c"]  # one try for wk-b, then on to the next lead
    assert [a["worker_id"] for a in result["aimed"]] == ["wk-c"]
    assert result["skipped"][0]["worker_id"] == "wk-b"
    assert "aim-fit-v1" in result["skipped"][0]["reason"]
    assert challenge_pool.pool_status(challenge_pool.load_pool(path))["ready"] == {
        "llm:generate": 1}


# -- health ---------------------------------------------------------------------------------

def test_health_names_the_new_reason_a_test_can_wait(tmp_path: Path) -> None:
    # A test queued while the rig could run it, then the rig restarted without llama-cli.
    client, _clock, _ledger = fit({"wk-a": AI}, tmp_path)
    assert aim(client, target_worker="wk-a").status_code == 200
    set_caps(client, "wk-a", DEMO)
    ask(client, "wk-a", [current_pin()])  # the rig asks; its pick is withdrawn
    h = health(client)
    assert h["aimed_tests"]["waiting_for_rig"] == 1
    assert any("no rig it is aimed at can run it now" in w for w in h["warnings"])
