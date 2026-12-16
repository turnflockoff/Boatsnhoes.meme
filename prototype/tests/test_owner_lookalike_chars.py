"""Owner labels and worker ids with look-alike characters (`owner-name-v2`).

Code audit, forty-eighth pass (0.5.102). `owner-name-v1` (0.5.79) made `Alice`/`alice` and
`bob-smith`/`bob_smith` one person, but said plainly what it left open (threat model #2):
look-alike letters and digits. Found on the old tree, with an in-process coordinator:
  * Codes made for owner `bob` and owner `b0b` (zero for o, which the operator can type by
    accident or be handed on purpose) gave two rigs the coordinator treated as different
    people: the second rig was handed the hidden re-run of the first rig's AI result (200)
    and its agreeing answer marked it "confirmed". The same with `alice`/`a1ice`/`aiice`,
    `mike`/`rnike`, `will`/`vvill`.
  * A new rig could register as `rig-0` next to `rig-o`, or `RIG-I` / `rig-l` next to
    `rig-1`: names that read as the same rig on the operator's screens.
  * Aiming a hidden test at owner `b0b` when the rigs belong to `bob` said only "no rig has
    that owner label", with no "did you mean".

Now `owner_key` and `worker_key` also fold `0`->`o`, `1`/`i`->`l`, `rn`->`m` and `vv`->`w`, so such a new label or id is refused with the existing name (the
same refusal as v1), and operator health lists look-alike owners and rig ids already in a
ledger (written before this rule) under `lookalike_names`, with a warning.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app import owners
from tests.test_worker_auth import (  # noqa: F401
    OP,
    claim,
    code_for,
    join,
    llm_job,
    make,
    pinned,
    register,
    submit,
)


def test_same_person_with_a_zero_for_an_o_never_audits_itself(pinned, tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path, audit_rate=1.0)
    b1 = join(client, "bob-1", "bob")
    r = client.post("/v1/enrollments", json={"owner": "b0b"}, headers=OP)
    assert r.status_code == 422, r.text        # old tree: 200, a second "person"
    assert "looks like the existing owner 'bob'" in r.json()["detail"]
    # The operator uses the exact name instead: one person, so no self-audit.
    b2 = join(client, "bob-2", "bob")
    c1 = join(client, "carol-1", "carol")
    original = llm_job(client)
    assert claim(client, b1).json()["job_id"] == original
    assert submit(client, b1, original, "The Salty Hoe").status_code == 200
    assert claim(client, b2).status_code == 404
    audit = claim(client, c1).json()["job_id"]
    assert submit(client, c1, audit, "The Salty Hoe").status_code == 200
    assert ledger.submission(original)["audit_status"] == "confirmed"
    assert ledger.check_consistency() == []


@pytest.mark.parametrize("first, second", [
    ("bob", "b0b"), ("b0b", "bob"), ("alice", "a1ice"), ("alice", "aiice"), ("Alice", "AIice"),
    ("mike", "rnike"), ("will", "vvill"),
    ("bob-smith", "B0B_Smith"), ("oli", "01i"),
])
def test_owner_with_lookalike_characters_is_refused(tmp_path: Path, first: str,
                                                    second: str) -> None:
    client, _, _ = make(tmp_path)
    code_for(client, first)
    r = client.post("/v1/enrollments", json={"owner": second}, headers=OP)
    assert r.status_code == 422, r.text
    assert f"looks like the existing owner '{first.lower()}'" in r.json()["detail"]
    assert "look-alike" in r.json()["detail"]
    # The exact existing name, in any letter case, is still fine.
    assert client.post("/v1/enrollments", json={"owner": first.upper()},
                       headers=OP).status_code == 200


@pytest.mark.parametrize("first, second", [
    ("bob", "rob"), ("alice", "alicia"), ("sam", "pam"), ("rig-10", "rig-01"),
    ("owner-1", "owner-2"), ("mo", "mm"),
])
def test_clearly_different_owners_are_still_fine(tmp_path: Path, first: str,
                                                 second: str) -> None:
    client, _, _ = make(tmp_path)
    code_for(client, first)
    assert client.post("/v1/enrollments", json={"owner": second},
                       headers=OP).status_code == 200


@pytest.mark.parametrize("first, twin", [
    ("rig-o", "rig-0"), ("rig-1", "rig-l"), ("rig-1", "RIG-I"), ("rig-1", "rig_i"),
    ("card-m", "card-rn"), ("wk-w", "wk-vv"), ("rig-01", "RIG-OL"),
])
def test_worker_id_with_lookalike_characters_is_refused(tmp_path: Path, first: str,
                                                        twin: str) -> None:
    client, _, ledger = make(tmp_path)
    join(client, first)
    code = code_for(client, "someone-else")
    r = register(client, twin, code)
    assert r.status_code == 409, r.text
    assert f"looks like the existing worker '{first}'" in r.json()["detail"]
    assert ledger.get_worker(twin) is None
    # The code wasn't used up: a clearly different id registers with it.
    assert register(client, "rig-two", code).status_code == 200


def test_numbered_rigs_stay_apart(tmp_path: Path) -> None:
    """The usual way to name rigs must keep working. `5`/`s` and `8`/`b` are left apart on
    purpose: they only look alike in upper case, and `rig-8` beside `rig-b` is normal."""
    client, _, _ = make(tmp_path)
    for n in range(1, 13):
        join(client, f"rig-{n}", "dana")
    for letter in "abcdefs":
        join(client, f"rig-{letter}", "dana")


def test_aiming_at_a_lookalike_owner_suggests_the_real_one(pinned, tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    join(client, "bob-1", "bob")
    r = client.post("/v1/challenges", headers=OP,
                    json={"task_type": "demo:sha256", "payload": "hi",
                          "expected_result": "x", "target_owner": "b0b"})
    assert r.status_code == 404, r.text
    assert "did you mean 'bob'?" in r.json()["detail"]


def _older_ledger_with_lookalikes(tmp_path: Path):
    """Rows as code before this rule could write them: `bob` and `b0b` as two owners,
    `rig-1` and `rig-l` as two rigs."""
    client, _, ledger = make(tmp_path)
    join(client, "rig-1", "bob")
    join(client, "rig-x", "someone")
    join(client, "rig-y", "carol")
    db = sqlite3.connect(ledger.path)
    db.execute("UPDATE workers SET owner='b0b', worker_id='rig-l' WHERE worker_id='rig-x'")
    db.commit()
    db.close()
    return client, ledger


def test_health_lists_lookalikes_an_older_ledger_already_holds(tmp_path: Path) -> None:
    client, ledger = _older_ledger_with_lookalikes(tmp_path)
    body = client.get("/v1/operator/health", headers=OP).json()
    names = body["lookalike_names"]
    assert names["rule"] == "owner-name-v2"
    assert names["owners"] == [["b0b", "bob"]]
    assert names["workers"] == [["rig-1", "rig-l"]]
    warning = [w for w in body["warnings"] if "look-alike" in w]
    assert len(warning) == 1, body["warnings"]
    assert "1 group(s) of owner labels and 1 group(s) of rig ids" in warning[0]
    assert body["status"] == "attention"
    assert ledger.lookalike_names() == names


def test_health_is_quiet_without_lookalikes(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    join(client, "rig-1", "bob")
    join(client, "rig-2", "rob")
    body = client.get("/v1/operator/health", headers=OP).json()
    assert body["lookalike_names"] == {"rule": "owner-name-v2", "owners": [], "workers": [],
                                       "shown_at_most": 20}
    assert not [w for w in body["warnings"] if "look-alike" in w]


def test_health_list_is_capped(tmp_path: Path) -> None:
    client, _, ledger = make(tmp_path)
    db = sqlite3.connect(ledger.path)
    for n in range(30):
        name = "x" * (n + 1)
        db.execute("INSERT INTO enrollments(code_hash, owner, created_at, expires_at) "
                   "VALUES(?,?,?,?)", (f"{n:064x}", f"{name}o", 1, 2))
        db.execute("INSERT INTO enrollments(code_hash, owner, created_at, expires_at) "
                   "VALUES(?,?,?,?)", (f"{n + 100:064x}", f"{name}0", 1, 2))
    db.commit()
    db.close()
    names = ledger.lookalike_names()
    assert len(names["owners"]) == 20 and names["owners_total"] == 30
    body = client.get("/v1/operator/health", headers=OP).json()
    assert any("30 group(s) of owner labels" in w for w in body["warnings"])


def test_keys() -> None:
    assert owners.owner_key("B0B_Smith") == owners.owner_key("bob-smith") == "bobsmlth"
    assert owners.owner_key("rnike") == owners.owner_key("mike")
    assert owners.owner_key("vvill") == owners.owner_key("will") == "wlll"
    assert owners.worker_key("RIG-I") == owners.worker_key("rig:1") == owners.worker_key("rig_l")
    assert owners.worker_key("rig-10") != owners.worker_key("rig-01")
    assert owners.owner_key("mo") != owners.owner_key("mm")
    assert owners.OWNER_RULE == "owner-name-v2"


def test_message_names_lookalike_characters_and_stays_plain() -> None:
    for kind in ("owner", "worker"):
        message = owners.lookalike_message(kind, "\x1b[2J" + "y" * 300)
        assert "look-alike" in message
        assert all(32 <= ord(ch) < 127 for ch in message), message
        assert len(message) < 260
