"""`unseen-not-revealed-v1` (0.5.101): a ledger copy doesn't retire a test no rig ever saw.

`test-reuse-v2` refuses, as a new hidden test, the input of any hidden test from a period a
ledger copy covers, because the copy shows *which* jobs were tests and "each rig remembers
the inputs it ran". A test that expired before any rig took it (attempts 0, never leased)
was run by nobody, and the copy blanks every payload (and masks its hash with a key that is
thrown away), so nothing about its input is revealed.

Shown before, in-process with the real pool tool, coordinator and ledger-copy export: a
test aimed at wk-a expired unseen after wk-a lost llama-cli; `challenge_pool reclaim` put it
back (`reclaim-unseen-v1`); then the period was shared as a ledger copy, as the 7-day
logbook routine does; the next `challenge_pool issue` got `409` ("revealed by a ledger
copy") and the pool retired the test for good. So 0.5.100's put-back was undone by the
ordinary publishing step, and the real model answer was lost after all. Operator health
also counted the unseen input among `retired_inputs`.

Now only hidden tests some rig could have seen count as revealed: a test that ended
`expired` with `attempts = 0` and no `job_leased` event is left out of the exact and the
near-copy check and the operator count. Everything else is unchanged.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app import challenge_pool
from app.ledger_copy import export_copy
from tests.test_aim_fit import fit
from tests.test_aimed_tests import EXPECTED, claim, submit
from tests.test_answer_model import new_pool
from tests.test_audits import OP, OPERATOR, pinned  # noqa: F401  (fixture)
from tests.test_reclaim_unseen import PAST_DEADLINE, expire, issue_one, pool
from tests.test_rig_fit import AI, DEMO, set_caps

pytestmark = pytest.mark.usefixtures("pinned")


def share_copy(ledger, clock, tmp_path: Path, name: str = "copy.sqlite3") -> int:
    """Publish the period so far as a ledger copy (what the logbook routine does)."""
    until = int(clock.t)
    clock.t += 10
    export_copy(ledger.path, tmp_path / name, until, int(clock.t))
    return until


def health_reuse(client) -> dict:
    r = client.get("/v1/operator/health", headers=OP)
    assert r.status_code == 200, r.text
    return r.json()["hidden_test_reuse"]


def unseen_then_shared(tmp_path: Path, n: int = 1):
    """One test aimed at wk-a expires unseen, is put back, then its period is shared."""
    path = new_pool(tmp_path, n=n)
    client, clock, ledger = fit({"wk-a": AI, "wk-b": AI}, tmp_path)
    first = issue_one(path, client, target_worker="wk-a")
    set_caps(client, "wk-a", DEMO)  # restarted without llama-cli
    expire(client, clock)
    page = client.get(f"/v1/jobs/{first}").json()
    assert page["status"] == "expired" and page["attempts"] == 0
    assert challenge_pool.reclaim_tests(path, client)["put_back"]
    share_copy(ledger, clock, tmp_path)
    return path, client, clock, ledger, first


# -- the bug, end to end ---------------------------------------------------------------------

def test_a_put_back_test_survives_the_period_being_shared(tmp_path: Path) -> None:
    path, client, _clock, _ledger, first = unseen_then_shared(tmp_path)
    out = challenge_pool.issue_tests(path, client, OPERATOR, 1, target_worker="wk-b")
    # Before 0.5.101: issued [], retired 1, and the pool was empty for good.
    assert out["retired"] == 0, out
    assert len(out["issued"]) == 1 and out["issued"][0]["job_id"] != first
    second = out["issued"][0]["job_id"]
    assert claim(client, "wk-b").json()["job_id"] == second
    assert submit(client, second, "wk-b", EXPECTED).status_code == 200
    assert [u["outcome"] for u in pool(path)["used"]] == ["reclaimed", "issued"]
    # Other jobs being leased and answered since doesn't make the unseen one "seen", and
    # the answered one, made after the shared period, isn't counted as retired yet.
    reuse = health_reuse(client)
    assert reuse["retired_inputs"] == 0 and reuse["unseen_not_retired"] == 1
    entry = pool(path)["used"][1][challenge_pool.KEPT_COPY]
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": entry["task_type"], "payload": entry["payload"],
        "expected_result": entry["expected_result"], "target_worker": "wk-b"})
    assert r.status_code == 200, r.text


def test_the_coordinator_accepts_the_unseen_input_directly(tmp_path: Path) -> None:
    path, client, _clock, _ledger, _first = unseen_then_shared(tmp_path)
    entry = pool(path)["entries"][0]
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": entry["task_type"], "payload": entry["payload"],
        "expected_result": entry["expected_result"], "target_worker": "wk-b",
        **({"answer_model_sha256": entry["model_sha256"]} if entry.get("model_sha256")
           else {})})
    assert r.status_code == 200, r.text


def test_operator_health_does_not_count_an_unseen_input_as_retired(tmp_path: Path) -> None:
    _path, client, _clock, _ledger, _first = unseen_then_shared(tmp_path)
    reuse = health_reuse(client)
    assert reuse["revealed_until"] is not None
    assert reuse["retired_inputs"] == 0
    assert reuse["unseen_not_retired"] == 1
    assert reuse["unseen_rule"] == "unseen-not-revealed-v1"


# -- what must stay refused ------------------------------------------------------------------

def test_a_test_a_rig_took_is_still_retired_by_a_copy(tmp_path: Path) -> None:
    """Taken, then let go: the rig saw the input, so it stays revealed."""
    path = new_pool(tmp_path, n=1)
    client, clock, ledger = fit({"wk-a": AI, "wk-b": AI}, tmp_path)
    job_id = issue_one(path, client, target_worker="wk-a")
    assert claim(client, "wk-a").json()["job_id"] == job_id
    expire(client, clock)
    page = client.get(f"/v1/jobs/{job_id}").json()
    assert page["status"] in ("expired", "failed") and page["attempts"] >= 1
    share_copy(ledger, clock, tmp_path)
    entry = pool(path)["used"][0][challenge_pool.KEPT_COPY]
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": entry["task_type"], "payload": entry["payload"],
        "expected_result": entry["expected_result"]})
    assert r.status_code == 409 and "ledger copy" in r.json()["detail"]
    assert health_reuse(client)["retired_inputs"] == 1


def test_an_answered_test_is_still_retired_by_a_copy(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)
    client, clock, ledger = fit({"wk-a": AI}, tmp_path)
    job_id = issue_one(path, client)
    assert claim(client, "wk-a").json()["job_id"] == job_id
    assert submit(client, job_id, "wk-a", EXPECTED).status_code == 200
    clock.t += PAST_DEADLINE
    share_copy(ledger, clock, tmp_path)
    entry = pool(path)["used"][0][challenge_pool.KEPT_COPY]
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": entry["task_type"], "payload": entry["payload"],
        "expected_result": entry["expected_result"]})
    assert r.status_code == 409


def test_one_seen_use_of_an_input_retires_it_even_if_another_use_was_unseen(
        tmp_path: Path) -> None:
    """The same input sent twice in the period: unseen once, answered once. Revealed."""
    path, client, clock, ledger, _first = unseen_then_shared(tmp_path)
    # Put back, sent again in a later period, answered, and that period shared too.
    out = challenge_pool.issue_tests(path, client, OPERATOR, 1, target_worker="wk-b")
    second = out["issued"][0]["job_id"]
    assert claim(client, "wk-b").json()["job_id"] == second
    assert submit(client, second, "wk-b", EXPECTED).status_code == 200
    clock.t += PAST_DEADLINE
    share_copy(ledger, clock, tmp_path, "copy2.sqlite3")
    entry = pool(path)["used"][1][challenge_pool.KEPT_COPY]
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": entry["task_type"], "payload": entry["payload"],
        "expected_result": entry["expected_result"]})
    assert r.status_code == 409
    reuse = health_reuse(client)
    assert reuse["retired_inputs"] == 1 and reuse["unseen_not_retired"] == 0


def test_a_near_copy_of_a_seen_test_is_still_refused(tmp_path: Path) -> None:
    path = new_pool(tmp_path, n=1)
    client, clock, ledger = fit({"wk-a": AI}, tmp_path)
    job_id = issue_one(path, client)
    assert claim(client, "wk-a").json()["job_id"] == job_id
    assert submit(client, job_id, "wk-a", EXPECTED).status_code == 200
    clock.t += PAST_DEADLINE
    share_copy(ledger, clock, tmp_path)
    entry = pool(path)["used"][0][challenge_pool.KEPT_COPY]
    louder = entry["payload"].replace('"prompt":"', '"prompt":"  ', 1)
    assert louder != entry["payload"]
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": entry["task_type"], "payload": louder,
        "expected_result": entry["expected_result"]})
    assert r.status_code == 409, r.text
    assert "differs only in case, spacing" in r.json()["detail"]


def test_an_expired_test_with_a_lease_event_counts_as_seen(tmp_path: Path) -> None:
    """Belt and braces: attempts 0 alone isn't enough if the trail shows a lease."""
    path, client, _clock, ledger, first = unseen_then_shared(tmp_path)
    with ledger._tx() as db:  # simulate an odd, older ledger
        ledger._event(db, 1, "job_leased", first, "wk-a")
    entry = pool(path)["entries"][0]
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": entry["task_type"], "payload": entry["payload"],
        "expected_result": entry["expected_result"]})
    assert r.status_code == 409


def test_a_failed_test_with_no_attempts_counts_as_seen(tmp_path: Path) -> None:
    """Only `expired` with attempts 0 is unseen; any other end keeps the old rule."""
    path, client, _clock, ledger, first = unseen_then_shared(tmp_path)
    with ledger._tx() as db:
        db.execute("UPDATE jobs SET status='failed' WHERE job_id=?", (first,))
    entry = pool(path)["entries"][0]
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": entry["task_type"], "payload": entry["payload"],
        "expected_result": entry["expected_result"]})
    assert r.status_code == 409


def test_an_expired_test_with_attempts_but_no_lease_event_counts_as_seen(
        tmp_path: Path) -> None:
    """A trail with no lease but attempts above 0 (an odd or older ledger): seen."""
    path, client, _clock, ledger, first = unseen_then_shared(tmp_path)
    with ledger._tx() as db:
        db.execute("UPDATE jobs SET attempts=1 WHERE job_id=?", (first,))
    entry = pool(path)["entries"][0]
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": entry["task_type"], "payload": entry["payload"],
        "expected_result": entry["expected_result"]})
    assert r.status_code == 409
    assert health_reuse(client)["retired_inputs"] == 1


def test_an_expired_test_with_a_rig_named_counts_as_seen(tmp_path: Path) -> None:
    path, client, _clock, ledger, first = unseen_then_shared(tmp_path)
    with ledger._tx() as db:
        db.execute("UPDATE jobs SET worker_id='wk-a' WHERE job_id=?", (first,))
    entry = pool(path)["entries"][0]
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": entry["task_type"], "payload": entry["payload"],
        "expected_result": entry["expected_result"]})
    assert r.status_code == 409
