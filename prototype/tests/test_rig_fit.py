"""`rig-fit-v1` (0.5.98): work only goes to rigs that said they can run it.

Shown before, in-process with the real coordinator and the real worker check:

1. **Task type.** Every rig tells the coordinator which task types it can run when it starts
   (`/v1/workers/register`, from `demo_worker.supported_tasks()`: no llama-cli, no
   `llm:generate`). The coordinator stored that list and never read it. A rig without
   llama-cli was handed AI jobs first-come, and was picked at random to re-check other rigs'
   AI results. Its worker refused them ("unsupported task type"), the lease ran out, and
   audit follow-through counted a **dropped** re-check against an honest rig, the count
   operator health uses to warn about rigs that skip checks they don't like.
2. **Model file.** Last hour's limit (`stale-model-v1`): the coordinator only knows its own
   pin. A rig still on the old file after a re-pin was handed new-file jobs and re-checks it
   must refuse ("model pin mismatch"), with the same mark.

Now a worker sends the sha256 of every model file pinned on it each time it asks for work
(`pins=`, comma-separated; empty = none). The coordinator remembers the latest list per rig
(memory only) and, like the task types, uses it everywhere a job is matched to a rig: first-
come work, the random pick for re-checks and tie-breakers, aimed hidden tests and the
same-owner share. A pick made before the rig said it can't run the job is withdrawn without
counting as a drop. A rig that never sends `pins` (older worker) is treated as before.
Every kind of job is matched the same way, so what a rig is handed still says nothing about
what kind of job it is.
"""
from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from app import ledger as ledger_module
from tests.auth_helpers import enroll, let_lease_run_out
from tests.test_answer_model import current_pin, repin
from tests.test_audits import (
    OP,
    llm_payload,
    make,
    pinned,  # noqa: F401  (pytest fixture)
    submit,
)
from tests.test_stale_model import events, follow, recheck_of

pytestmark = pytest.mark.usefixtures("pinned")

AI = ["demo:sha256", "llm:generate"]
DEMO = ["demo:sha256"]
OTHER = "ab" * 32  # a model file nobody pinned here


def set_caps(client, worker: str, caps: list[str]) -> None:
    """What a worker does on every start: register again with its key and its task types."""
    r = client.post("/v1/workers/register", json={"worker_id": worker, "capabilities": caps},
                    headers={"Authorization": f"Bearer {client.worker_keys[worker]}"})
    assert r.status_code == 200, r.text


def ask(client, worker: str, pins: list[str] | None = None):
    params = {"worker_id": worker}
    if pins is not None:
        params["pins"] = ",".join(pins)
    return client.post("/v1/jobs/next", params=params)


def new_ai_job(client, prompt: str = "Name a boat.") -> str:
    r = client.post("/v1/jobs", json={"task_type": "llm:generate", "payload": llm_payload(prompt)})
    assert r.status_code == 200, r.text
    return r.json()["job_id"]


def new_demo_job(client, text: str = "hello") -> str:
    r = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": text})
    assert r.status_code == 200, r.text
    return r.json()["job_id"]


def ai_result_by(client, worker: str, output: str = "The Salty Hoe") -> str:
    job_id = new_ai_job(client)
    got = ask(client, worker, [current_pin()])
    assert got.status_code == 200 and got.json()["job_id"] == job_id, got.text
    assert submit(client, job_id, worker, output).status_code == 200
    return job_id


def make_fit(tmp_path: Path, caps: dict[str, list[str]] | None = None):
    client, clock, ledger = make(tmp_path)
    for w, c in (caps or {"wk-a": AI, "wk-b": AI, "wk-c": AI}).items():
        set_caps(client, w, c)
    return client, clock, ledger


# -- task types ---------------------------------------------------------------------------

def test_a_rig_without_llama_cli_is_not_handed_an_ai_job(tmp_path: Path) -> None:
    client, _clock, _ledger = make_fit(tmp_path, {"wk-a": AI, "wk-b": DEMO})
    job_id = new_ai_job(client)
    # Before 0.5.98 wk-b got it here, and its worker refused it ("unsupported task type").
    assert ask(client, "wk-b").status_code == 404
    assert ask(client, "wk-a").json()["job_id"] == job_id


def test_it_still_gets_the_work_it_can_run(tmp_path: Path) -> None:
    client, _clock, _ledger = make_fit(tmp_path, {"wk-b": DEMO})
    new_ai_job(client)  # older, but wk-b can't run it
    demo = new_demo_job(client)
    assert ask(client, "wk-b").json()["job_id"] == demo


def test_a_rig_without_llama_cli_is_not_picked_to_recheck_ai_work(tmp_path: Path) -> None:
    # The test rng picks the alphabetically first eligible rig: wk-b, unless it is skipped.
    client, _clock, ledger = make_fit(tmp_path, {"wk-a": AI, "wk-b": DEMO, "wk-c": AI})
    original = ai_result_by(client, "wk-a")
    assert recheck_of(ledger, original)["assigned_worker"] == "wk-c"


def test_no_dropped_recheck_for_a_rig_that_said_it_cant_run_it(tmp_path: Path) -> None:
    client, clock, _ledger = make_fit(tmp_path, {"wk-a": AI, "wk-b": DEMO, "wk-c": AI})
    ai_result_by(client, "wk-a")
    for _ in range(4):  # wk-b keeps asking; picks run out and are made again
        ask(client, "wk-b")
        clock.t += 121
    counts = follow(client, "wk-b")
    assert counts["assigned"] == 0 and counts["dropped"] == 0, counts


def test_a_pick_is_withdrawn_when_the_rig_drops_the_task_type(tmp_path: Path) -> None:
    """Picked while it could run AI jobs, then restarted without llama-cli."""
    client, _clock, ledger = make_fit(tmp_path)
    original = ai_result_by(client, "wk-a")
    recheck = recheck_of(ledger, original)
    assert recheck["assigned_worker"] == "wk-b"
    set_caps(client, "wk-b", DEMO)
    assert ask(client, "wk-b").status_code == 404
    names = events(ledger, recheck["job_id"])
    assert ("audit_assignment_withdrawn", "wk-b") in names
    assert recheck_of(ledger, original)["assigned_worker"] == "wk-c"
    assert follow(client, "wk-b")["dropped"] == 0


def test_restarting_without_llama_cli_withdraws_the_pick_at_once(tmp_path: Path) -> None:
    """The worker re-registers on every start; if it then sits idle (no jobs it can run), the
    pick must not wait to run out and count as a silent drop."""
    client, clock, ledger = make_fit(tmp_path)
    original = ai_result_by(client, "wk-a")
    assert recheck_of(ledger, original)["assigned_worker"] == "wk-b"
    set_caps(client, "wk-b", DEMO)
    assert ("audit_assignment_withdrawn", "wk-b") in events(ledger,
                                                            recheck_of(ledger, original)["job_id"])
    clock.t += 121
    ask(client, "wk-c", [current_pin()])
    counts = follow(client, "wk-b")
    assert counts["not_claimed"] == 0 and counts["dropped"] == 0, counts


def test_the_withdrawal_names_the_rule_and_stays_private(tmp_path: Path) -> None:
    client, _clock, ledger = make_fit(tmp_path)
    original = ai_result_by(client, "wk-a")
    recheck_id = recheck_of(ledger, original)["job_id"]
    set_caps(client, "wk-b", DEMO)
    ask(client, "wk-b")
    withdrawn = [e for e in ledger.events(recheck_id) if e["event"] == "audit_assignment_withdrawn"]
    assert withdrawn and withdrawn[0]["detail"] == ledger_module.RIG_FIT_RULE
    public = client.get(f"/v1/jobs/{recheck_id}").json()
    assert all("withdrawn" not in e["event"] and "assign" not in e["event"]
               for e in public["events"])


# -- model files --------------------------------------------------------------------------

def test_a_rig_on_another_model_file_is_not_handed_the_job(tmp_path: Path) -> None:
    client, _clock, _ledger = make_fit(tmp_path)
    job_id = new_ai_job(client)
    assert ask(client, "wk-b", [OTHER]).status_code == 404
    assert ask(client, "wk-a", [OTHER, current_pin()]).json()["job_id"] == job_id


def test_a_rig_with_no_model_file_gets_only_jobs_without_one(tmp_path: Path) -> None:
    client, _clock, _ledger = make_fit(tmp_path)
    new_ai_job(client)
    demo = new_demo_job(client)
    assert ask(client, "wk-b", []).json()["job_id"] == demo
    assert ask(client, "wk-b", []).status_code == 404


def test_an_older_worker_that_sends_no_pins_is_treated_as_before(tmp_path: Path) -> None:
    client, _clock, _ledger = make_fit(tmp_path)
    job_id = new_ai_job(client)
    assert ask(client, "wk-b").json()["job_id"] == job_id


def test_the_recheck_pick_skips_a_rig_on_the_old_file(tmp_path: Path) -> None:
    """The case 0.5.97 left open: the coordinator re-pinned, wk-b hasn't yet."""
    client, _clock, ledger = make_fit(tmp_path)
    old = current_pin()
    ask(client, "wk-b", [old])
    ask(client, "wk-c", [old])
    new = repin(tmp_path)
    ask(client, "wk-c", [new])  # wk-c moved to the new file; wk-b still says old
    original = ai_result_by(client, "wk-a")
    assert recheck_of(ledger, original)["assigned_worker"] == "wk-c"
    assert ask(client, "wk-b", [old]).status_code == 404


def test_a_pick_is_withdrawn_when_the_rig_reports_another_file(tmp_path: Path) -> None:
    client, clock, ledger = make_fit(tmp_path)
    original = ai_result_by(client, "wk-a")
    recheck = recheck_of(ledger, original)
    assert recheck["assigned_worker"] == "wk-b"
    # Before 0.5.98: wk-b was handed it, refused it ("model pin mismatch"), lease ran out.
    assert ask(client, "wk-b", [OTHER]).status_code == 404
    assert ("audit_assignment_withdrawn", "wk-b") in events(ledger, recheck["job_id"])
    assert recheck_of(ledger, original)["assigned_worker"] == "wk-c"
    for _ in range(3):
        ask(client, "wk-b", [OTHER])
        clock.t += 121
    assert follow(client, "wk-b")["dropped"] == 0


def test_moving_to_the_file_makes_the_rig_eligible_again(tmp_path: Path) -> None:
    client, _clock, ledger = make_fit(tmp_path, {"wk-a": AI, "wk-b": AI})
    # wk-c is the only other rig and can't run it: nobody is picked yet.
    set_caps(client, "wk-c", DEMO)
    ask(client, "wk-b", [OTHER])
    original = ai_result_by(client, "wk-a")
    assert recheck_of(ledger, original)["assigned_worker"] is None
    got = ask(client, "wk-b", [current_pin()])
    assert got.status_code == 200
    assert got.json()["job_id"] == recheck_of(ledger, original)["job_id"]


def test_an_honest_recheck_still_completes(tmp_path: Path) -> None:
    client, _clock, ledger = make_fit(tmp_path)
    original = ai_result_by(client, "wk-a")
    ask(client, "wk-b", [OTHER])  # withdrawn, goes to wk-c
    got = ask(client, "wk-c", [current_pin()]).json()
    assert submit(client, got["job_id"], "wk-c", "The Salty Hoe").status_code == 200
    assert ledger.submission(original)["audit_status"] == "confirmed"


# -- every kind of job the same -----------------------------------------------------------

def test_a_hidden_test_is_matched_the_same_way(tmp_path: Path) -> None:
    client, _clock, _ledger = make_fit(tmp_path, {"wk-a": AI, "wk-b": DEMO})
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": "llm:generate", "payload": llm_payload("Name a ship."),
        "expected_result": "The Salty Hoe", "ttl_seconds": 600})
    assert r.status_code == 200, r.text
    assert ask(client, "wk-b").status_code == 404
    assert ask(client, "wk-a", [OTHER]).status_code == 404
    assert ask(client, "wk-a", [current_pin()]).status_code == 200


def test_a_test_aimed_by_name_waits_until_the_rig_can_run_it(tmp_path: Path) -> None:
    client, _clock, ledger = make_fit(tmp_path)
    # Queued while wk-b could run it: since 0.5.99 (`aim-fit-v1`, tests/test_aim_fit.py) a
    # test aimed at a rig already on another file is refused before it is queued.
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": "llm:generate", "payload": llm_payload("Name a ship."),
        "expected_result": "The Salty Hoe", "ttl_seconds": 600, "target_worker": "wk-b"})
    assert r.status_code == 200, r.text
    test_id = r.json()["job_id"]
    ask(client, "wk-b", [OTHER])  # then it moved to another file
    assert ask(client, "wk-b", [OTHER]).status_code == 404
    assert ask(client, "wk-b", [current_pin()]).json()["job_id"] == test_id
    assert all(e != "test_assignment_expired" for e, _ in events(ledger, test_id))


def test_a_same_owner_card_on_another_file_does_not_take_the_shared_job(tmp_path: Path) -> None:
    client, _clock, ledger = make(tmp_path)
    enroll(client, "wk-b2", owner="owner-wk-b")
    for w in ("wk-a", "wk-b", "wk-b2", "wk-c"):
        set_caps(client, w, AI)
    ask(client, "wk-b2", [OTHER])
    original = ai_result_by(client, "wk-a")
    assert recheck_of(ledger, original)["assigned_worker"] == "wk-b"
    assert ask(client, "wk-b2", [OTHER]).status_code == 404
    assert recheck_of(ledger, original)["assigned_worker"] == "wk-b"


def test_a_leased_job_is_not_taken_back(tmp_path: Path) -> None:
    """Only waiting picks are withdrawn; a job a rig already holds can still be finished."""
    client, _clock, _ledger = make_fit(tmp_path)
    job_id = new_ai_job(client)
    assert ask(client, "wk-b", [current_pin()]).json()["job_id"] == job_id
    ask(client, "wk-b", [OTHER])
    assert submit(client, job_id, "wk-b", "The Salty Hoe").status_code == 200


# -- the pins parameter -------------------------------------------------------------------

@pytest.mark.parametrize("pins", ["xyz", "AB" * 32, "ab" * 31, ",".join(["ab" * 32] * 17),
                                  "ab" * 32 + ",", " " + "ab" * 32])
def test_bad_pins_are_refused(tmp_path: Path, pins: str) -> None:
    client, _clock, _ledger = make_fit(tmp_path)
    r = client.post("/v1/jobs/next", params={"worker_id": "wk-a", "pins": pins})
    # `plain-query-v1` (0.5.261): the leading space (sent as `+`) is refused with 400 first.
    assert r.status_code in (400, 422), r.text
    assert pins.strip() not in r.text or len(pins) < 8


def test_a_refused_pins_list_changes_nothing(tmp_path: Path) -> None:
    client, _clock, _ledger = make_fit(tmp_path)
    ask(client, "wk-b", [current_pin()])
    client.post("/v1/jobs/next", params={"worker_id": "wk-b", "pins": "xyz"})
    job_id = new_ai_job(client)
    assert ask(client, "wk-b").json()["job_id"] == job_id  # still the earlier list


def test_pins_are_kept_in_memory_only(tmp_path: Path) -> None:
    """Nothing about pins goes into the ledger file (no layout change, no format bump)."""
    client, _clock, ledger = make_fit(tmp_path)
    ask(client, "wk-b", [OTHER])
    with closing(ledger._connect()) as db:
        for (sql,) in db.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL"):
            assert "pins" not in sql.lower()
        assert not db.execute("SELECT 1 FROM events WHERE detail LIKE ?",
                              (f"%{OTHER}%",)).fetchall()


# -- operator health ----------------------------------------------------------------------

def test_health_names_rigs_that_cant_take_current_ai_work(tmp_path: Path) -> None:
    client, _clock, _ledger = make_fit(tmp_path, {"wk-a": AI, "wk-b": AI, "wk-c": DEMO})
    ask(client, "wk-a", [current_pin()])
    ask(client, "wk-b", [OTHER])
    ask(client, "wk-c")
    body = client.get("/v1/operator/health", headers=OP).json()
    fit = body["rig_fit"]
    assert fit["rule"] == ledger_module.RIG_FIT_RULE
    assert fit["on_other_model_file"] == ["wk-b"]
    assert fit["without_ai_task"] == ["wk-c"]
    assert any("another model file" in w for w in body["warnings"])


def test_health_is_quiet_when_every_rig_fits(tmp_path: Path) -> None:
    client, _clock, _ledger = make_fit(tmp_path)
    for w in ("wk-a", "wk-b", "wk-c"):
        ask(client, w, [current_pin()])
    body = client.get("/v1/operator/health", headers=OP).json()
    assert body["rig_fit"]["on_other_model_file"] == []
    assert not any("another model file" in w for w in body["warnings"])


# -- the worker ---------------------------------------------------------------------------

def test_the_worker_sends_its_pinned_files(tmp_path: Path) -> None:
    import demo_worker
    params = demo_worker.next_job_params("wk-a")
    assert params == {"worker_id": "wk-a", "pins": current_pin()}


def test_the_worker_sends_an_empty_list_without_a_readable_registry(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import demo_worker
    (tmp_path / "registry.json").write_text("{not json")
    assert demo_worker.next_job_params("wk-a") == {"worker_id": "wk-a", "pins": ""}
    monkeypatch.setenv("MODEL_REGISTRY", str(tmp_path / "missing.json"))
    assert demo_worker.next_job_params("wk-a") == {"worker_id": "wk-a", "pins": ""}


def test_the_lease_of_a_withdrawn_job_was_never_started(tmp_path: Path) -> None:
    client, clock, ledger = make_fit(tmp_path)
    original = ai_result_by(client, "wk-a")
    set_caps(client, "wk-b", DEMO)
    ask(client, "wk-b")
    got = ask(client, "wk-c", [current_pin()]).json()
    let_lease_run_out(ledger, clock, "wk-c")
    ask(client, "wk-c", [current_pin()])
    assert follow(client, "wk-b")["lease_expired"] == 0
    assert got["job_id"] == recheck_of(ledger, original)["job_id"]


def test_a_rig_that_fits_keeps_its_pick(tmp_path: Path) -> None:
    client, _clock, ledger = make_fit(tmp_path)
    original = ai_result_by(client, "wk-a")
    recheck_id = recheck_of(ledger, original)["job_id"]
    got = ask(client, "wk-b", [OTHER, current_pin()])
    assert got.json()["job_id"] == recheck_id
    assert all("withdrawn" not in e for e, _ in events(ledger, recheck_id))


def test_at_most_sixteen_pins() -> None:
    sixteen = ",".join(f"{i:064x}" for i in range(16))
    assert len(ledger_module.parse_pins(sixteen)) == 16
    with pytest.raises(ValueError):
        ledger_module.parse_pins(sixteen + "," + "ab" * 32)
    with pytest.raises(ValueError) as exc:
        ledger_module.parse_pins("NOT-A-HASH")
    assert "NOT-A-HASH" not in str(exc.value)


def test_a_rig_missing_one_of_the_coordinators_files_is_listed(tmp_path: Path) -> None:
    client, clock, ledger = make_fit(tmp_path)
    ask(client, "wk-a", [current_pin()])
    ask(client, "wk-b", [current_pin(), OTHER])
    fit = ledger.rig_fit(int(clock.t), frozenset({current_pin(), OTHER}))
    assert fit["on_other_model_file"] == ["wk-a"]
    assert "wk-c" in fit["pins_not_reported"]
