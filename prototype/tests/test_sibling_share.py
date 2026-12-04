"""`sibling-share-v1` (code audit, forty-first pass): one person's own cards could spot
re-checks and aimed hidden tests by seeing themselves passed over.

Normal work goes to whoever asks first. A re-check or an aimed hidden test is handed to one
rig and waits for it; any other rig asking meanwhile gets nothing (or a newer job). Every
job's public page shows the second it was made (`job_created`). So a person running two
cards (the owner's own set-up has two RX 470s) could compare notes: "my other card asked
after this job was made and got nothing" can only happen to a job reserved for one rig.

Replayed on the old code (four rigs, two of them one person's, normal work arriving every
5-40 s, rigs busy 5-50 s per job, polling every 5 s when idle, six simulated hours): the
two cards flagged 14 of 39 and 14 of 35 hidden tests aimed at one of them (two seeds), and
0 of about 550 normal jobs. When it fires it is never wrong.

Now another rig of the same owner that is itself eligible for the waiting job (same
exclusions, same trusted-first pool, same aimed tier) takes it in the pick's place when it
is next in line for it, the way it would take normal work. The owner's chance of getting
the job is unchanged (the random pick already chose that owner), so racing still wins
nothing. A test aimed at one rig by name can't be shared; the reply says so when that rig's
owner runs other active rigs, and `challenge_pool issue` prints it.
"""
from __future__ import annotations

import random
import sqlite3
from pathlib import Path

import pytest

from app import challenge_pool
from app.config import Settings
from app.main import create_app
from app.security import sha256_text
from tests.auth_helpers import OP, OPERATOR, WorkerClient, enroll, receipt
from tests.test_assignment import assigned, make
from tests.test_audits import Clock, claim, pinned, run_llm_job, submit  # noqa: F401

PAT = {"wk-a": "pat", "wk-b": "pat", "wk-c": "sam", "wk-d": "lee"}


def follow(client, worker: str) -> dict[str, int]:
    r = client.get(f"/v1/workers/{worker}/trust", headers=OP)
    assert r.status_code == 200, r.text
    return r.json()["audit_follow_through"]


def aimed(client, payload: str, **target) -> dict:
    r = client.post("/v1/challenges", headers=OP, json={
        "task_type": "demo:sha256", "payload": payload,
        "expected_result": sha256_text(payload), **target})
    assert r.status_code == 200, r.text
    return r.json()


def sibling_of(worker: str) -> str:
    return {"wk-a": "wk-b", "wk-b": "wk-a"}[worker]


def private_assignments(ledger, job_id: str) -> list[tuple[str, str]]:
    with sqlite3.connect(ledger.path) as db:
        return [(w, d or "") for w, d in db.execute(
            "SELECT worker_id, detail FROM events WHERE job_id=? AND event IN "
            "('auditor_assigned','test_assigned') ORDER BY id", (job_id,))]


# -- re-checks --------------------------------------------------------------------------------

@pytest.mark.usefixtures("pinned")
def test_a_recheck_waiting_for_one_card_goes_to_the_owners_other_card(tmp_path: Path) -> None:
    ws = ("wk-a", "wk-b", "wk-c")
    client, _, ledger = make(tmp_path, ws, owners=PAT)
    original = run_llm_job(client, "wk-c", "The Salty Hoe")
    first = assigned(ledger, original)
    assert first in ("wk-a", "wk-b")  # sam's own work never goes to sam's rigs
    second = sibling_of(first)
    got = claim(client, second)
    # Before: 404 while the re-check waited for `first`, which is what gave it away.
    assert got.status_code == 200, got.text
    audit = got.json()
    assert ledger.get_job(audit["job_id"])["audit_of"] == original
    assert submit(client, audit["job_id"], second, "The Salty Hoe").status_code == 200
    assert ledger.get_job(audit["job_id"])["assigned_worker"] == second
    assert private_assignments(ledger, audit["job_id"])[-1] == (
        second, f"sibling-share-v1 from={first}")
    # The first pick isn't blamed for a job its owner did; the taker did the work.
    assert follow(client, first)["shared"] == 1
    assert follow(client, first)["dropped"] == 0
    assert follow(client, first)["not_claimed"] == 0
    assert follow(client, second)["completed"] == 1
    assert client.get("/v1/ledger", headers=OP).json()["consistency_problems"] == []


@pytest.mark.usefixtures("pinned")
def test_a_recheck_is_never_shared_with_another_owners_rig(tmp_path: Path) -> None:
    ws = ("wk-a", "wk-b", "wk-c", "wk-d")
    client, _, ledger = make(tmp_path, ws, owners=PAT)
    original = run_llm_job(client, "wk-c", "The Salty Hoe")
    first = assigned(ledger, original)
    for stranger in (w for w in ("wk-a", "wk-b", "wk-d") if PAT[w] != PAT[first]):
        assert claim(client, stranger).status_code == 404  # racing still wins nothing
    assert ledger.audits()[0]["assigned_worker"] == first


@pytest.mark.usefixtures("pinned")
def test_a_recheck_of_the_owners_own_work_still_never_reaches_the_owner(tmp_path: Path) -> None:
    ws = ("wk-a", "wk-b", "wk-c")
    client, _, ledger = make(tmp_path, ws, owners=PAT)
    original = run_llm_job(client, "wk-a", "The Salty Hoe")
    assert assigned(ledger, original) == "wk-c"
    assert claim(client, "wk-b").status_code == 404


@pytest.mark.usefixtures("pinned")
def test_the_owners_other_card_takes_older_work_first(tmp_path: Path) -> None:
    """Shared only when the waiting job is next in line: a card with older work to do gets
    that work, as any rig would, and the re-check keeps waiting for its pick."""
    from tests.test_audits import llm_payload
    ws = ("wk-a", "wk-b", "wk-c")
    client, clock, ledger = make(tmp_path, ws, owners=PAT)
    llm = client.post("/v1/jobs", json={"task_type": "llm:generate", "payload": llm_payload()})
    clock.t += 1
    older = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": "old"})
    clock.t += 1
    assert claim(client, "wk-c").json()["job_id"] == llm.json()["job_id"]
    assert submit(client, llm.json()["job_id"], "wk-c", "The Salty Hoe").status_code == 200
    first = assigned(ledger, llm.json()["job_id"])
    assert claim(client, sibling_of(first)).json()["job_id"] == older.json()["job_id"]
    assert ledger.audits()[0]["assigned_worker"] == first
    assert claim(client, first).json()["job_id"] == ledger.audits()[0]["job_id"]


@pytest.mark.usefixtures("pinned")
def test_newer_work_does_not_jump_ahead_of_a_shared_recheck(tmp_path: Path) -> None:
    ws = ("wk-a", "wk-b", "wk-c")
    client, clock, ledger = make(tmp_path, ws, owners=PAT)
    original = run_llm_job(client, "wk-c", "The Salty Hoe")
    first = assigned(ledger, original)
    clock.t += 1
    assert client.post("/v1/jobs", json={"task_type": "demo:sha256",
                                         "payload": "new"}).status_code == 200
    got = claim(client, sibling_of(first)).json()
    assert got["job_id"] == ledger.audits()[0]["job_id"]


@pytest.mark.usefixtures("pinned")
def test_trusted_first_never_shares_with_a_less_trusted_card(tmp_path: Path) -> None:
    ws = ("wk-a", "wk-b", "wk-c")
    client, _, ledger = make(tmp_path, ws, owners=PAT, auditor_pick="trusted-first")
    # wk-b has a strike: a failed hidden test on record.
    with sqlite3.connect(ledger.path) as db:
        db.execute("INSERT INTO jobs(job_id, task_type, payload, payload_hash, reward_points, "
                   "expires_at, signature, status, max_attempts, created_at, updated_at, "
                   "job_kind) VALUES('x','demo:sha256','p','h',1,1,'s','accepted',1,1,1,"
                   "'challenge')")
        db.execute("INSERT INTO submissions(job_id, worker_id, result_hash, reward_points, "
                   "accepted_at, audit_status) VALUES('x','wk-b','h',1,1,'failed-challenge')")
    original = run_llm_job(client, "wk-c", "The Salty Hoe")
    assert assigned(ledger, original) == "wk-a"  # the clean card is the only pool member
    assert claim(client, "wk-b").status_code == 404  # its struck sibling can't stand in
    assert assigned(ledger, original) == "wk-a"


# -- aimed hidden tests -------------------------------------------------------------------------

def test_a_tier_aimed_test_is_shared_with_the_owners_other_card(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path, ("wk-a", "wk-b"), owners=PAT)
    test = aimed(client, "tier test", target_tier="new")
    first = ledger.get_job(test["job_id"])["assigned_worker"]
    assert test["siblings"] is None  # only a named aim can't be shared
    got = claim(client, sibling_of(first))
    assert got.status_code == 200, got.text
    assert got.json()["job_id"] == test["job_id"]
    assert private_assignments(ledger, test["job_id"])[-1] == (
        sibling_of(first), f"sibling-share-v1 from={first}")
    # Test assignments never count towards audit follow-through.
    assert follow(client, first)["shared"] == 0


def test_a_tier_aimed_test_is_not_shared_with_a_card_outside_the_tier(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path, ("wk-a", "wk-b"), owners=PAT)
    with sqlite3.connect(ledger.path) as db:  # wk-b: suspect (a strike), wk-a: new
        db.execute("INSERT INTO jobs(job_id, task_type, payload, payload_hash, reward_points, "
                   "expires_at, signature, status, max_attempts, created_at, updated_at, "
                   "job_kind) VALUES('x','demo:sha256','p','h',1,1,'s','accepted',1,1,1,"
                   "'challenge')")
        db.execute("INSERT INTO submissions(job_id, worker_id, result_hash, reward_points, "
                   "accepted_at, audit_status) VALUES('x','wk-b','h',1,1,'failed-challenge')")
    test = aimed(client, "tier test", target_tier="new")
    assert ledger.get_job(test["job_id"])["assigned_worker"] == "wk-a"
    assert claim(client, "wk-b").status_code == 404


def test_a_test_aimed_by_name_stays_with_that_card_and_says_why(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path, ("wk-a", "wk-b", "wk-c"), owners=PAT)
    test = aimed(client, "named test", target_worker="wk-a")
    assert test["siblings"]["rule"] == "sibling-share-v1"
    assert test["siblings"]["other_active_rigs_of_owner"] == 1
    assert "passed over" in test["siblings"]["note"]
    assert claim(client, "wk-b").status_code == 404
    assert claim(client, "wk-a").json()["job_id"] == test["job_id"]
    lone = aimed(client, "named test 2", target_worker="wk-c")  # sam has one rig
    assert lone["siblings"] == {"rule": "sibling-share-v1", "other_active_rigs_of_owner": 0,
                                "note": None}


def test_revoked_or_quiet_cards_are_not_counted_as_able_to_spot(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path, ("wk-a", "wk-b"), owners=PAT, active=60)
    clock.t += 61
    assert claim(client, "wk-a").status_code == 404  # wk-a is active again, wk-b isn't
    assert aimed(client, "t1", target_worker="wk-a")["siblings"][
        "other_active_rigs_of_owner"] == 0
    assert client.post("/v1/jobs/next", params={"worker_id": "wk-b"}).status_code in (200, 404)
    assert client.post("/v1/workers/wk-b/revoke", headers=OP).status_code == 200
    assert aimed(client, "t2", target_worker="wk-a")["siblings"][
        "other_active_rigs_of_owner"] == 0


def test_pool_tool_says_when_a_named_aim_can_be_spotted(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path, ("wk-a", "wk-b"), owners=PAT)
    pool = tmp_path / "pool.json"
    challenge_pool.init_pool(pool, clock())
    p = challenge_pool.load_pool(pool)
    challenge_pool.add_tests(p, challenge_pool.make_demo_tests(2), "make-demo", clock())
    challenge_pool.save_pool(pool, p)
    out = challenge_pool.issue_tests(pool, client, OPERATOR, 1, now=clock,
                                     wait=lambda s: None, target_worker="wk-a",
                                     blend_check=False)
    assert out.get("spottable") == 1
    assert "can see themselves passed over" in challenge_pool.issue_text(out)
    tier = challenge_pool.issue_tests(pool, client, OPERATOR, 1, now=clock,
                                      wait=lambda s: None, target_tier="new",
                                      blend_check=False)
    assert not tier.get("spottable")
    assert "passed over" not in challenge_pool.issue_text(tier)


# -- the leak, replayed ------------------------------------------------------------------------

def replay(tmp_path: Path, seed: int, minutes: int = 90,
           target: dict | None = None) -> dict[str, list[int]]:
    """Four rigs, wk-a and wk-b both pat's. Normal work every 5-40 s, a hidden test aimed at
    the `new` tier (or `target`) every 2-6 minutes. Rigs poll every 5 s when idle and are busy 5-50 s per
    job. Afterwards pat's two cards compare notes: a job one of them got is flagged when the
    other asked after its public `job_created` and before it was taken, and got nothing or
    a newer job. Returns [flagged, total] per kind of job pat's cards got."""
    clock = Clock()
    app = create_app(Settings(database_path=tmp_path / f"r{seed}.sqlite3",
                              operator_token=OPERATOR, rate_limit_per_minute=0,
                              audit_rate=0.0, audit_rate_new=0.0, audit_rate_suspect=0.0,
                              public_settle_delay_seconds=0,
                              public_counts_interval_seconds=0,
                              # Everyone stays `new`, so both of pat's cards stay eligible
                              # for tests aimed at that tier (the other case is above).
                              audit_new_until=100000),
                     clock=clock, rng=random.Random(seed))
    c = WorkerClient(app)
    for w, owner in PAT.items():
        enroll(c, w, owner=owner)
    r = random.Random(seed + 1)
    rigs = {w: {"busy_until": 0, "job": None, "next_poll": r.randint(0, 5)} for w in PAT}
    polls: list[tuple[int, str, str | None]] = []
    got: dict[str, tuple[str, int]] = {}
    t0 = int(clock())
    next_work, next_test = t0 + r.randint(5, 40), t0 + r.randint(120, 360)
    for t in range(t0, t0 + minutes * 60):
        clock.t = t
        if t == next_work:
            c.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": f"w{t}"})
            next_work = t + r.randint(5, 40)
        if t == next_test:
            aimed(c, f"t{t}", **(target or {"target_tier": "new"}))
            next_test = t + r.randint(120, 360)
        for w, s in rigs.items():
            if s["job"] and t >= s["busy_until"]:
                job, out = s["job"], sha256_text(s["job"]["payload"])
                c.post(f"/v1/jobs/{job['job_id']}/submit", json={
                    "worker_id": w, "result": out, "result_hash": sha256_text(out),
                    "started_at": t, "completed_at": t, **receipt(c, job["job_id"])})
                s["job"], s["next_poll"] = None, t
            if s["job"] is None and t >= s["next_poll"]:
                res = c.post("/v1/jobs/next", params={"worker_id": w})
                if res.status_code == 200:
                    s["job"], s["busy_until"] = res.json(), t + r.randint(5, 50)
                    polls.append((t, w, s["job"]["job_id"]))
                    got[s["job"]["job_id"]] = (w, t)
                else:
                    polls.append((t, w, None))
                    s["next_poll"] = t + 5
    created = {}
    for jid in got:
        page = c.get(f"/v1/jobs/{jid}").json()
        created[jid] = next(e["at"] for e in page["events"] if e["event"] == "job_created")
    ring = {"wk-a", "wk-b"}
    stats: dict[str, list[int]] = {}
    for jid, (w, leased) in got.items():
        if w not in ring:
            continue
        kind = app.state.ledger.get_job(jid)["job_kind"]
        flagged = any(rig in ring and created[jid] <= p < leased
                      and (j is None or created.get(j, 1 << 62) > created[jid])
                      for p, rig, j in polls)
        stats.setdefault(kind, [0, 0])
        stats[kind][0] += flagged
        stats[kind][1] += 1
    return stats


@pytest.mark.parametrize("seed", [3, 7])
def test_one_persons_cards_no_longer_spot_tests_aimed_at_a_tier(tmp_path: Path,
                                                                seed: int) -> None:
    stats = replay(tmp_path, seed)
    assert stats["challenge"][1] >= 5  # pat's cards did get tests
    assert stats["challenge"][0] == 0  # and never once saw themselves passed over
    assert stats["work"][0] == 0
