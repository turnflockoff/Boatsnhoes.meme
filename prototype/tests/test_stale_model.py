"""`stale-model-v1` (0.5.97, code audit forty-third pass): after a re-pin, jobs made for the
old model file are held back instead of handed to rigs that can't run them.

Shown before, in-process with the real coordinator and the real worker check: an AI job
was made and checked by a re-check, then the operator re-pinned the model (`model_registry
pin --replace`: a re-download, another quantization). The coordinator still handed the
re-check, signed with the *old* file's hash, to the rig it had picked. That honest rig,
already on the new file, refused it (`model pin mismatch`, demo_worker.check_manifest), so
its lease ran out, and audit follow-through counted it as a **dropped** re-check: the same
count operator health uses to warn about rigs that skip checks they don't like. The next
pick got the same job and the same mark. Normal work made before the re-pin did the same
thing to the queue: every rig took the oldest job first, refused it, and waited out the
lease before newer work could move.

Now the coordinator compares each open job's signed model hash with the file pinned on its
own machine (the same comparison operator health already made, `answer-model-v1`) and
doesn't hand out or assign a job made for another file. It stays queued, nobody is marked,
newer work goes out first, and pinning the old file back releases it. Applies to normal
work, re-checks, tie-breakers and hidden tests alike, so being held back tells a rig nothing
about what kind of job it was.
"""
from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import pytest

from app import model_registry
from demo_worker import ManifestError, check_manifest
from tests.test_aimed_tests import aim, health
from tests.test_aimed_tests import make as make_aimed
from tests.test_answer_model import current_pin, repin
from tests.test_audits import (
    T0,
    audit_status,
    claim,
    llm_payload,
    make,
    pinned,  # noqa: F401  (pytest fixture)
    run_llm_job,
    submit,
)

pytestmark = pytest.mark.usefixtures("pinned")


@pytest.fixture(autouse=True)
def llama_cli_present(monkeypatch: pytest.MonkeyPatch) -> None:
    """The worker check only looks at whether this machine could run the task at all;
    these tests are about the model pin, so pretend llama-cli is installed."""
    import demo_worker
    monkeypatch.setattr(demo_worker, "supported_tasks", lambda: {"demo:sha256",
                                                                  "llm:generate"})


def coordinator_key(client) -> str:
    return client.get("/v1/coordinator/key").json()["public_key"]


def follow(client, worker: str) -> dict:
    from tests.test_aimed_tests import OP
    return client.get(f"/v1/workers/{worker}/trust", headers=OP).json()["audit_follow_through"]


def events(ledger, job_id: str) -> list[tuple[str, str | None]]:
    return [(e["event"], e["worker_id"]) for e in ledger.events(job_id)]


def recheck_of(ledger, original: str) -> dict:
    with closing(ledger._connect()) as db:
        row = db.execute("SELECT * FROM jobs WHERE audit_of=?", (original,)).fetchone()
    assert row is not None
    return dict(row)


# -- the bug: an honest rig marked for a re-check it could not run ----------------------------

def test_a_recheck_made_for_the_old_file_is_not_handed_out(tmp_path: Path) -> None:
    client, _clock, ledger = make(tmp_path)
    original = run_llm_job(client, "wk-a", "The Salty Hoe")
    recheck = recheck_of(ledger, original)
    assert recheck["assigned_worker"] == "wk-b"
    new_pin = repin(tmp_path)
    assert recheck["model_sha256"] != new_pin
    # Before 0.5.97 wk-b got it here, and its worker refused it: "model pin mismatch".
    response = claim(client, "wk-b")
    assert response.status_code == 404, response.json()
    assert claim(client, "wk-c").status_code == 404


def test_what_the_honest_rig_would_have_done_with_it(tmp_path: Path) -> None:
    """Why handing it out was wrong: a worker on the new file can't run the old job."""
    client, _clock, ledger = make(tmp_path)
    original = run_llm_job(client, "wk-a", "The Salty Hoe")
    old_bytes = (tmp_path / "tiny.gguf").read_bytes()
    repin(tmp_path)
    assert claim(client, "wk-b").status_code == 404
    repin(tmp_path, old_bytes)  # pin the old file back: it goes out again
    job = claim(client, "wk-b").json()
    assert job["job_id"] == recheck_of(ledger, original)["job_id"]
    check_manifest(job, coordinator_key(client), now=T0)  # runnable on the old file
    repin(tmp_path)
    with pytest.raises(ManifestError, match="model pin mismatch"):
        check_manifest(job, coordinator_key(client), now=T0)


def test_no_rig_gets_a_dropped_recheck_after_a_repin(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    original = run_llm_job(client, "wk-a", "The Salty Hoe")
    repin(tmp_path)
    for _ in range(4):  # rigs keep asking while picks run out
        for w in ("wk-b", "wk-c"):
            claim(client, w)
        clock.t += 121
    for w in ("wk-a", "wk-b", "wk-c"):
        counts = follow(client, w)
        assert counts["dropped"] == 0 and counts["lease_expired"] == 0, (w, counts)
    names = [e for e, _ in events(ledger, recheck_of(ledger, original)["job_id"])]
    assert "audit_assignment_expired" not in names and "job_leased" not in names
    assert "audit_assignment_withdrawn" in names


def test_a_withdrawn_pick_is_private(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    original = run_llm_job(client, "wk-a", "The Salty Hoe")
    recheck_id = recheck_of(ledger, original)["job_id"]
    repin(tmp_path)
    clock.t += 121
    claim(client, "wk-c")
    assert ("audit_assignment_withdrawn", "wk-b") in events(ledger, recheck_id)
    public = client.get(f"/v1/jobs/{recheck_id}").json()
    assert all("withdrawn" not in e["event"] for e in public["events"])


def test_the_original_ends_unchecked_when_the_recheck_runs_out(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    original = run_llm_job(client, "wk-a", "The Salty Hoe")
    repin(tmp_path)
    clock.t += 301  # past the re-check's own window
    ledger.sweep(int(clock()))
    assert audit_status(ledger, original) == "unaudited"
    assert ledger.check_consistency() == []


def test_pinning_the_old_file_back_lets_the_recheck_run(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path)
    original = run_llm_job(client, "wk-a", "The Salty Hoe")
    old_bytes = (tmp_path / "tiny.gguf").read_bytes()
    repin(tmp_path)
    clock.t += 121
    assert claim(client, "wk-b").status_code == 404  # withdrawn from wk-b, held
    repin(tmp_path, old_bytes)
    job_id = recheck_of(ledger, original)["job_id"]
    taker = next(w for w in ("wk-b", "wk-c")
                 if (r := claim(client, w)).status_code == 200 and r.json()["job_id"] == job_id)
    assert submit(client, job_id, taker, "The Salty Hoe").status_code == 200
    assert audit_status(ledger, original) == "confirmed"


# -- normal work: no queue jam ----------------------------------------------------------------

def test_old_normal_work_does_not_block_newer_work(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path, audit_rate=0.0)
    old = client.post("/v1/jobs", json={"task_type": "llm:generate",
                                         "payload": llm_payload("Old boat?")}).json()["job_id"]
    repin(tmp_path)
    clock.t += 1
    new = client.post("/v1/jobs", json={"task_type": "llm:generate",
                                         "payload": llm_payload("New boat?")}).json()["job_id"]
    # Before 0.5.97 the oldest job (old file) went out first and every rig refused it.
    job = claim(client, "wk-a").json()
    assert job["job_id"] == new
    check_manifest(job, coordinator_key(client), now=clock.t)
    assert claim(client, "wk-b").status_code == 404
    assert ledger.get_job(old)["status"] == "queued" and ledger.get_job(old)["attempts"] == 0


def test_old_normal_work_expires_unrun_without_burning_attempts(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path, audit_rate=0.0)
    old = client.post("/v1/jobs", json={"task_type": "llm:generate",
                                         "payload": llm_payload()}).json()["job_id"]
    repin(tmp_path)
    for _ in range(3):
        assert claim(client, "wk-a").status_code == 404
        clock.t += 60
    clock.t = T0 + 301
    ledger.sweep(int(clock()))
    job = ledger.get_job(old)
    assert job["status"] == "expired" and job["attempts"] == 0
    assert "lease_timeout_requeued" not in [e for e, _ in events(ledger, old)]


def test_a_job_leased_before_the_repin_can_still_be_sent_back(tmp_path: Path) -> None:
    """Held back means not handed out again; a result already being worked on still lands."""
    client, _clock, ledger = make(tmp_path, audit_rate=0.0)
    job_id = client.post("/v1/jobs", json={"task_type": "llm:generate",
                                            "payload": llm_payload()}).json()["job_id"]
    assert claim(client, "wk-a").json()["job_id"] == job_id
    repin(tmp_path)
    assert submit(client, job_id, "wk-a", "The Salty Hoe").status_code == 200
    assert ledger.get_job(job_id)["status"] == "accepted"


def test_tasks_without_a_model_are_untouched(tmp_path: Path) -> None:
    client, _clock, _ledger = make(tmp_path)
    job_id = client.post("/v1/jobs", json={"payload": "hello"}).json()["job_id"]
    repin(tmp_path)
    assert claim(client, "wk-a").json()["job_id"] == job_id


def test_an_unpinned_model_holds_its_jobs(tmp_path: Path) -> None:
    client, _clock, _ledger = make(tmp_path, audit_rate=0.0)
    client.post("/v1/jobs", json={"task_type": "llm:generate", "payload": llm_payload()})
    reg = Path(model_registry.registry_path())
    data = json.loads(reg.read_text())
    data["models"][0]["sha256"] = data["models"][0]["size_bytes"] = None
    reg.write_text(json.dumps(data))
    assert claim(client, "wk-a").status_code == 404


# -- hidden tests: held the same way, so nothing tells them apart -----------------------------

def test_an_aimed_hidden_test_for_the_old_file_is_held(tmp_path: Path) -> None:
    client, clock, ledger = make_aimed(tmp_path, workers=("wk-a", "wk-b"))
    test = aim(client, target_tier="new")
    assert test.status_code == 200, test.text
    test_id = test.json()["job_id"]
    old_bytes = (tmp_path / "tiny.gguf").read_bytes()
    repin(tmp_path)
    for _ in range(3):
        for w in ("wk-a", "wk-b"):
            assert claim(client, w).status_code == 404
        clock.t += 121
    names = [e for e, _ in events(ledger, test_id)]
    assert "test_assignment_expired" not in names
    repin(tmp_path, old_bytes)
    taken = [w for w in ("wk-a", "wk-b") if claim(client, w).status_code == 200]
    assert len(taken) == 1


def test_health_says_old_jobs_are_held_back(tmp_path: Path) -> None:
    client, _clock, _ledger = make_aimed(tmp_path, workers=("wk-a",))
    client.post("/v1/jobs", json={"task_type": "llm:generate", "payload": llm_payload()})
    repin(tmp_path)
    body = health(client)
    other = body["open_jobs_other_model"]
    assert other["work"] == 1 and other["held_back_by"] == "stale-model-v1"
    warning = next(w for w in body["warnings"] if "model file hash" in w)
    assert "held back" in warning and "refuse them" not in warning
    assert current_pin() not in json.dumps(body)  # hashes aren't listed, only counts


def test_the_owners_other_card_does_not_take_a_held_recheck(tmp_path: Path) -> None:
    """`sibling-share-v1` hands a waiting re-check to the same owner's other card; a held
    one is held for that card too."""
    from tests.test_assignment import assigned
    from tests.test_assignment import make as make_owned
    from tests.test_sibling_share import PAT, sibling_of
    client, _clock, ledger = make_owned(tmp_path, ("wk-a", "wk-b", "wk-c"), owners=PAT)
    original = run_llm_job(client, "wk-c", "The Salty Hoe")
    first = assigned(ledger, original)
    repin(tmp_path)
    assert claim(client, sibling_of(first)).status_code == 404
    assert claim(client, first).status_code == 404
