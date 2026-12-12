"""`rehearsal-target-v1` (code audit, seventy-eighth pass): the rehearsal only runs against
a test coordinator.

`python -m app.rehearsal --url ... --allow-writes` enrolls two workers and queues small
jobs that earn simulated points. Before this rule its only safety check was "no queued
jobs", so pointed at the real coordinator it:

* ran happily beside a real rig that was registered and polling (the rig could take a
  rehearsal job between "queue" and "claim");
* put two rehearsal "owners" and their confirmed points into the real ledger, so they sat in
  the next reward report beside real rigs, ready to be signed and published.

Now it refuses (nothing enrolled, nothing queued) while any rig is registered and not
revoked, or while the ledger holds a result from any worker that isn't a rehearsal worker.
A ledger that only ever saw rehearsals stays usable: run it as often as you like."""
from __future__ import annotations

from typing import Any

import pytest

from app import rehearsal
from app.rehearsal import Rehearsal, local_coordinator


def practice_flag(client: Any, op: dict[str, str]) -> dict[str, bool]:
    """`practice-guard-v2`: an invite to a practice ledger must say so, like the rehearsal
    does after reading operator health. Empty on a real ledger (the old request)."""
    health = client.get("/v1/operator/health", headers=op)
    assert health.status_code == 200, health.text
    return {"practice": True} if health.json().get("practice_ledger") is True else {}


def enroll(client: Any, token: str, worker: str = "alice-rig0", owner: str = "alice") -> str:
    op = {"X-Operator-Token": token}
    code = client.post("/v1/enrollments", headers=op,
                       json={"owner": owner, **practice_flag(client, op)})
    assert code.status_code == 200
    reg = client.post("/v1/workers/register", json={
        "worker_id": worker, "capabilities": ["demo:sha256"],
        "enrollment_code": code.json()["enrollment_code"]})
    assert reg.status_code == 200
    return str(reg.json()["worker_key"])


def real_job_done(client: Any, token: str, clock: Any, key: str,
                  worker: str = "alice-rig0") -> None:
    """The real rig takes a real job and its honest answer is accepted."""
    from app import schemas
    from app.security import sha256_text

    op = {"X-Operator-Token": token}
    assert client.post("/v1/jobs", headers=op, json={"payload": "real"}).status_code == 200
    job = client.post("/v1/jobs/next", params={"worker_id": worker},
                      headers={"Authorization": f"Bearer {key}"}).json()
    result = sha256_text(job["payload"])
    t = int(clock())
    r = client.post(f"/v1/jobs/{job['job_id']}/submit",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"worker_id": worker, "result": result,
                          "result_hash": sha256_text(result), "started_at": t,
                          "completed_at": t, **schemas.receipt_fields(job, job.get("model_sha256"))})
    assert r.status_code == 200, r.text


def counts(client: Any) -> dict[str, Any]:
    ledger = client.app.state.ledger
    return {"jobs": ledger.status_counts(),
            "workers": sorted(w["worker_id"] for w in ledger.list_workers()),
            "paid": sorted({e["worker_id"] for e in ledger.entries()})}


@pytest.mark.parametrize("rig", ["polling", "just registered", "offline for two days"])
def test_refuses_while_a_real_rig_is_registered(rig: str) -> None:
    """A rig polling for work, one that registered and hasn't asked yet, and one that went
    quiet long ago (not "active" on the health page, but it will come back)."""
    with local_coordinator() as (client, token, clock):
        key = enroll(client, token)
        if rig == "polling":
            r = client.post("/v1/jobs/next", params={"worker_id": "alice-rig0"},
                            headers={"Authorization": f"Bearer {key}"})
            assert r.status_code == 404  # nothing queued: the old safety check passed
        if rig == "offline for two days":
            clock.advance(2 * 86400)
            health = client.get("/v1/operator/health", headers={"X-Operator-Token": token})
            assert health.json()["workers"]["active"] == 0
        before = counts(client)
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        assert report["aborted"] and "registered and not revoked" in report["aborted"]
        assert "DATABASE_PATH" in report["aborted"]
        assert report["checks"] == [] and report["all_passed"] is False
        assert counts(client) == before  # nobody enrolled, nothing queued, nothing paid
        assert report["target_rule"] == "rehearsal-target-v3"


def test_refuses_a_ledger_with_real_results_even_after_the_rig_left() -> None:
    """The real rig did work and was revoked: its points are still in the next report."""
    with local_coordinator() as (client, token, clock):
        key = enroll(client, token)
        real_job_done(client, token, clock, key)
        client.post("/v1/workers/alice-rig0/revoke", headers={"X-Operator-Token": token})
        before = counts(client)
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        assert report["aborted"] and "1 result(s) from workers that aren't rehearsal" \
            in report["aborted"]
        assert counts(client) == before and report["checks"] == []


def test_runs_again_and_again_on_its_own_test_ledger() -> None:
    with local_coordinator() as (client, token, clock):
        first = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        second = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        third = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        assert first["all_passed"] and second["all_passed"], rehearsal.summary(second)
        assert third["all_passed"], rehearsal.summary(third)
        assert len(counts(client)["paid"]) == 6  # three runs, two workers each


def test_an_unrevoked_worker_from_an_interrupted_rehearsal_is_named_as_such() -> None:
    """Cleanup lost contact last time: those workers are still live, so it refuses (one of
    them could take a job) and says how to clear them."""
    with local_coordinator() as (client, token, clock):
        enroll(client, token, worker="rehearsal-abc123-gpu0", owner="rehearsal-abc123-owner0")
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        assert "registered and not revoked" in report["aborted"]
        assert "python -m app.workers revoke" in report["aborted"]
        client.post("/v1/workers/rehearsal-abc123-gpu0/revoke",
                    headers={"X-Operator-Token": token})
        assert Rehearsal(client, token, now=clock, wait=clock.advance).run()["all_passed"]


def test_looks_past_the_first_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """A real result after many rehearsal results is still found."""
    monkeypatch.setattr(rehearsal, "SCAN_PAGE", 2)
    with local_coordinator() as (client, token, clock):
        assert Rehearsal(client, token, now=clock, wait=clock.advance).run()["all_passed"]
        clock.advance(5)
        key = enroll(client, token)
        real_job_done(client, token, clock, key)
        client.post("/v1/workers/alice-rig0/revoke", headers={"X-Operator-Token": token})
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        assert report["aborted"] and "aren't rehearsal" in report["aborted"]


def test_a_ledger_too_big_to_be_a_test_ledger_is_refused(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rehearsal, "SCAN_PAGE", 1)
    monkeypatch.setattr(rehearsal, "SCAN_PAGES", 2)
    with local_coordinator() as (client, token, clock):
        assert Rehearsal(client, token, now=clock, wait=clock.advance).run()["all_passed"]
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
        assert report["aborted"] and "more than 2 results" in report["aborted"]


def test_a_reply_with_a_strange_worker_name_counts_as_not_rehearsal() -> None:
    """Only the exact shape the rehearsal itself uses counts as a rehearsal worker."""
    pattern = rehearsal.REHEARSAL_WORKER
    assert pattern.fullmatch("rehearsal-ab12cd-gpu0")
    assert pattern.fullmatch("rehearsal-test-gpu1")
    for name in ("rehearsal-ab12cd-gpu2", "rehearsal-ab12cd-gpu0\n", "alice-rehearsal-x-gpu0",
                 "rehearsal--gpu0", "rehearsal-ab_cd-gpu0", "Rehearsal-ab12cd-gpu0", 7, None):
        assert not (isinstance(name, str) and pattern.fullmatch(name)), name


def test_a_run_id_its_own_check_would_not_recognise_is_refused() -> None:
    with pytest.raises(ValueError, match="run_id"):
        Rehearsal(None, "t" * 40, run_id="my-test")  # type: ignore[arg-type]


def test_summary_after_a_url_run_says_the_ledger_is_now_a_test_ledger() -> None:
    with local_coordinator() as (client, token, clock):
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
    report["coordinator"] = "http://127.0.0.1:8000"
    assert "keep it for rehearsals" in rehearsal.summary(report)
    report["coordinator"] = "in-process (temporary database)"
    assert "keep it for rehearsals" not in rehearsal.summary(report)
