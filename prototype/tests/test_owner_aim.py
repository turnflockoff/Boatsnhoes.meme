"""`owner-aim-v1` (ledger format 3): aim a hidden test at a person instead of one rig.

0.5.93 (`sibling-share-v1`) let one person's cards share a re-check or a tier-aimed test, so
neither card sees itself passed over. A test aimed at one rig *by name* couldn't be shared:
the operator chose that rig. So when its owner runs a second card, that card asks, gets
nothing (or newer work), and can later see on the public page that the test already
existed: replayed on the 0.5.93 code, two cards of one person flagged 14 of 39 tests aimed
at one of them by name, never a false alarm.

Now the operator can aim at the person: `target_owner` on `POST /v1/challenges` (or
`challenge_pool issue --owner`). It goes to a random active, unrevoked rig of that owner and
any of their other eligible cards may take it in the pick's place, exactly like a re-check.
Old code can't read the new kind of target (it raised on `owner:...` inside every rig's
"next job" request), so the ledger format goes to 3 and older code refuses the ledger.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app import challenge_pool, ledger_format
from app.ledger import Ledger, parse_target
from app.security import sha256_text
from tests.auth_helpers import OP, OPERATOR
from tests.test_assignment import make
from tests.test_audits import claim, submit  # noqa: F401
from tests.test_sibling_share import PAT, aimed, private_assignments, replay, sibling_of


def post_test(client, payload: str, **target):
    return client.post("/v1/challenges", headers=OP, json={
        "task_type": "demo:sha256", "payload": payload,
        "expected_result": sha256_text(payload), **target})


# -- the target itself ----------------------------------------------------------------------

def test_parse_target_knows_owner_targets() -> None:
    assert parse_target("owner:pat") == ("owner", "pat")
    with pytest.raises(ValueError):
        parse_target("owner:")


def test_an_owner_aimed_test_goes_to_one_of_that_owners_rigs(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path, ("wk-a", "wk-b", "wk-c", "wk-d"), owners=PAT)
    test = aimed(client, "owner test", target_owner="pat")
    assert test["target"] == "owner:pat"
    assert ledger.get_job(test["job_id"])["assigned_worker"] in ("wk-a", "wk-b")
    assert test["siblings"] is None  # shared with the owner's other cards, nothing to warn
    for stranger in ("wk-c", "wk-d"):
        assert claim(client, stranger).status_code == 404  # racing still wins nothing


def test_the_owner_label_is_matched_without_letter_case(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path, ("wk-a", "wk-b"), owners=PAT)
    test = aimed(client, "owner test", target_owner="PAT")
    assert test["target"] == "owner:pat"  # saved the way owner labels are saved
    assert ledger.get_job(test["job_id"])["target"] == "owner:pat"


def test_both_of_the_owners_cards_can_take_it_and_neither_is_passed_over(
        tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path, ("wk-a", "wk-b", "wk-c"), owners=PAT)
    test = aimed(client, "owner test", target_owner="pat")
    first = ledger.get_job(test["job_id"])["assigned_worker"]
    got = claim(client, sibling_of(first))
    assert got.status_code == 200, got.text
    assert got.json()["job_id"] == test["job_id"]
    assert private_assignments(ledger, test["job_id"])[-1] == (
        sibling_of(first), f"sibling-share-v1 from={first}")
    answer = sha256_text("owner test")
    assert submit(client, test["job_id"], sibling_of(first), answer).status_code == 200
    assert client.get("/v1/ledger", headers=OP).json()["consistency_problems"] == []


def test_a_revoked_card_of_the_owner_is_never_picked(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path, ("wk-a", "wk-b"), owners=PAT)
    assert client.post("/v1/workers/wk-b/revoke", headers=OP).status_code == 200
    for i in range(10):
        test = aimed(client, f"owner test {i}", target_owner="pat")
        assert ledger.get_job(test["job_id"])["assigned_worker"] == "wk-a"


def test_a_quiet_owner_waits_and_their_card_gets_it_when_it_comes_back(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path, ("wk-a", "wk-b", "wk-c"), owners=PAT, active=60)
    clock.t += 61
    assert claim(client, "wk-c").status_code == 404  # only sam's rig is active now
    test = aimed(client, "owner test", target_owner="pat")
    assert ledger.get_job(test["job_id"])["assigned_worker"] is None  # nobody to hand it to
    assert claim(client, "wk-c").status_code == 404
    got = claim(client, "wk-b")  # pat's card comes back and asks
    assert got.status_code == 200, got.text
    assert got.json()["job_id"] == test["job_id"]


def test_a_label_written_in_capitals_by_older_code_still_matches(tmp_path: Path) -> None:
    """Labels are saved in lower case since 0.5.79; a ledger from before may hold `Pat`."""
    client, _, ledger = make(tmp_path, ("wk-a", "wk-c"), owners=PAT)
    with sqlite3.connect(ledger.path) as db:
        db.execute("UPDATE workers SET owner='Pat' WHERE worker_id='wk-a'")
    test = aimed(client, "owner test", target_owner="pat")
    assert ledger.get_job(test["job_id"])["assigned_worker"] == "wk-a"
    assert claim(client, "wk-a").json()["job_id"] == test["job_id"]


def test_a_silent_pick_hands_over_to_the_owners_other_card_after_its_turn(
        tmp_path: Path) -> None:
    """Like a tier aim (and unlike a named aim, which waits to the deadline), the pick's
    turn lasts AUDIT_ASSIGN_SECONDS; then another of the person's active cards is picked."""
    client, clock, ledger = make(tmp_path, ("wk-a", "wk-b", "wk-c"), owners=PAT, assign=120)
    test = aimed(client, "owner test", target_owner="pat")
    first = ledger.get_job(test["job_id"])["assigned_worker"]
    assert ledger.get_job(test["job_id"])["assigned_until"] == int(clock()) + 120
    clock.t += 121
    assert claim(client, "wk-c").status_code == 404  # sam's request runs the hand-out
    assert ledger.get_job(test["job_id"])["assigned_worker"] == sibling_of(first)
    with sqlite3.connect(ledger.path) as db:
        expired = db.execute("SELECT worker_id FROM events WHERE job_id=? AND "
                             "event='test_assignment_expired'", (test["job_id"],)).fetchall()
    assert expired == [(first,)]


# -- refusals -------------------------------------------------------------------------------

def test_an_unknown_owner_is_refused_and_a_lookalike_is_named(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path, ("wk-a", "wk-b"), owners={"wk-a": "bob-smith",
                                                            "wk-b": "bob-smith"})
    r = post_test(client, "t", target_owner="nobody")
    assert r.status_code == 404
    assert "no rig" in r.json()["detail"]
    r = post_test(client, "t", target_owner="bob_smith")
    assert r.status_code == 404
    assert "bob-smith" in r.json()["detail"]


def test_an_owner_whose_rigs_are_all_revoked_is_refused(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path, ("wk-a", "wk-b"), owners=PAT)
    for w in ("wk-a", "wk-b"):
        assert client.post(f"/v1/workers/{w}/revoke", headers=OP).status_code == 200
    r = post_test(client, "t", target_owner="pat")
    assert r.status_code == 409
    assert "revoked" in r.json()["detail"]


@pytest.mark.parametrize("other", [{"target_worker": "wk-a"}, {"target_tier": "new"}])
def test_only_one_kind_of_aim_at_a_time(tmp_path: Path, other: dict) -> None:
    client, _, _ = make(tmp_path, ("wk-a", "wk-b"), owners=PAT)
    assert post_test(client, "t", target_owner="pat", **other).status_code == 422


@pytest.mark.parametrize("bad", ["", "pat smith", "p" * 65, "pat\n", "pät"])
def test_owner_labels_keep_the_enrollment_shape(tmp_path: Path, bad: str) -> None:
    client, _, _ = make(tmp_path, ("wk-a",), owners=PAT)
    assert post_test(client, "t", target_owner=bad).status_code == 422


# -- the ledger's own checks --------------------------------------------------------------

def test_consistency_check_flags_an_owner_aimed_test_taken_by_someone_else(
        tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path, ("wk-a", "wk-b", "wk-c"), owners=PAT)
    test = aimed(client, "owner test", target_owner="pat")
    first = ledger.get_job(test["job_id"])["assigned_worker"]
    assert claim(client, first).status_code == 200
    with sqlite3.connect(ledger.path) as db:  # as if older code had handed it to sam
        db.execute("UPDATE jobs SET worker_id='wk-c', assigned_worker='wk-c' WHERE job_id=?",
                   (test["job_id"],))
    problems = ledger.check_consistency()
    assert any("aimed at one owner taken by another owner's rig" in p for p in problems)


def test_aimed_test_health_counts_owner_aims(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path, ("wk-a", "wk-b"), owners=PAT)
    aimed(client, "owner test", target_owner="pat")
    health = client.get("/v1/operator/health", headers=OP).json()
    assert json.dumps(health).count("aimed_tests") >= 1
    snap = ledger.health_snapshot(int(client.app.state.now()))
    assert snap["aimed_tests"]["open"] == 1


# -- ledger format --------------------------------------------------------------------------

def test_owner_targets_raise_the_ledger_format_to_3(tmp_path: Path) -> None:
    assert ledger_format.FORMAT >= 3  # 4 since 0.5.158 (`rhythm-index-v1`, an index only)
    # The tables didn't change; a stored value means something new.
    assert ledger_format.FINGERPRINTS[3] == ledger_format.FINGERPRINTS[2]


def test_a_format_2_ledger_is_upgraded_and_the_step_written_down(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite3"
    Ledger(path).close()
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA user_version = 2")
    lg = Ledger(path)
    lg.close()
    with closing(sqlite3.connect(path)) as db:
        assert ledger_format.read(db) == ledger_format.FORMAT
    ups = [json.loads(e["detail"]) for e in lg.events()
           if e["event"] == ledger_format.UPGRADE_EVENT]
    assert [(u["from"], u["to"]) for u in ups] == [(2, ledger_format.FORMAT)]


def test_format_2_code_would_refuse_a_format_3_ledger(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "new.sqlite3"
    Ledger(path).close()
    monkeypatch.setattr(ledger_format, "FORMAT", 2)
    with pytest.raises(ledger_format.LedgerTooNew):
        Ledger(path)


# -- the pool tool ----------------------------------------------------------------------------

def make_pool(tmp_path: Path, now) -> Path:
    pool = tmp_path / "pool.json"
    challenge_pool.init_pool(pool, now())
    p = challenge_pool.load_pool(pool)
    challenge_pool.add_tests(p, challenge_pool.make_demo_tests(3), "make-demo", now())
    challenge_pool.save_pool(pool, p)
    return pool


def test_pool_tool_aims_at_an_owner(tmp_path: Path) -> None:
    client, clock, ledger = make(tmp_path, ("wk-a", "wk-b", "wk-c"), owners=PAT)
    pool = make_pool(tmp_path, clock)
    out = challenge_pool.issue_tests(pool, client, OPERATOR, 1, now=clock,
                                     wait=lambda s: None, target_owner="Pat",
                                     blend_check=False)
    assert out["target"] == "owner:pat"
    assert len(out["issued"]) == 1
    assert not out.get("spottable")
    job = ledger.get_job(out["issued"][0]["job_id"])
    assert job["target"] == "owner:pat"
    assert "owner:pat" in challenge_pool.issue_text(out)
    used = challenge_pool.load_pool(pool)["used"]
    assert used[-1]["target"] == "owner:pat"


def test_pool_tool_refuses_two_aims_and_suggests_owner_for_named_ones(tmp_path: Path) -> None:
    client, clock, _ = make(tmp_path, ("wk-a", "wk-b"), owners=PAT)
    pool = make_pool(tmp_path, clock)
    with pytest.raises(challenge_pool.PoolError):
        challenge_pool.issue_tests(pool, client, OPERATOR, 1, now=clock, wait=lambda s: None,
                                   target_owner="pat", target_worker="wk-a")
    out = challenge_pool.issue_tests(pool, client, OPERATOR, 1, now=clock,
                                     wait=lambda s: None, target_worker="wk-a",
                                     blend_check=False)
    assert "--owner" in challenge_pool.issue_text(out)


def test_pool_cli_has_an_owner_option(tmp_path: Path, capsys) -> None:
    with pytest.raises(SystemExit):
        challenge_pool.main(["issue", "--help"])
    assert "--owner" in capsys.readouterr().out


# -- the leak, replayed ---------------------------------------------------------------------

@pytest.mark.parametrize("seed", [3, 7])
def test_one_persons_cards_cannot_spot_tests_aimed_at_that_person(tmp_path: Path,
                                                                  seed: int) -> None:
    stats = replay(tmp_path, seed, target={"target_owner": "pat"})
    assert stats["challenge"][1] >= 5  # pat's cards did get tests
    assert stats["challenge"][0] == 0  # and never once saw themselves passed over
    assert stats["work"][0] == 0


@pytest.mark.parametrize("seed", [3])
def test_the_same_replay_aimed_by_name_still_shows_the_leak(tmp_path: Path, seed: int) -> None:
    """Why the owner aim exists: a named aim can't be shared, so the other card still sees
    itself passed over. This is the 0.5.93 limit, kept as a test so it stays known."""
    stats = replay(tmp_path, seed, target={"target_worker": "wk-a"})
    assert stats["challenge"][0] > 0
    assert stats["work"][0] == 0


def test_pool_tool_says_when_an_older_coordinator_ignored_the_aim(tmp_path: Path) -> None:
    """A coordinator from before 0.5.94 doesn't know `target_owner` and queues the test
    first-come without a word; the tool notices the reply's target is missing."""
    import httpx
    clock = lambda: 1_800_000_000.0  # noqa: E731
    pool = make_pool(tmp_path, clock)

    def old_coordinator(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"job_id": "job-" + "a" * 32, "status": "queued",
                                         "job_kind": "challenge", "target": None,
                                         "blend_check": {"checked": True}})

    with httpx.Client(transport=httpx.MockTransport(old_coordinator),
                      base_url="http://127.0.0.1:8000") as client:
        out = challenge_pool.issue_tests(pool, client, OPERATOR, 1, now=clock,
                                         wait=lambda s: None, target_owner="pat")
    assert out["aim_not_confirmed"] == 1
    assert "didn't confirm the aim owner:pat" in challenge_pool.issue_text(out)
