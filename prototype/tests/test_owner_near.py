"""Owner labels that are spelling variants of an existing one (`owner-near-v1`, 0.5.120).

Threat model #2 (Sybil) has said since 0.5.79: "spelling variants (`bob`/`bobby`) aren't
caught". `owner-name-v2` refuses labels that read the same (case, `. _ -`, `0`/`o`...), but
a person who asks the operator for a second code as `bobby`, `boby`, `bob2` or `bob-smith`
still got it without a word, and from then on counted as a second person: their rigs could
re-check each other (shown in-process on 0.5.119, below).

Found on the old tree: `POST /v1/enrollments` for `bobby` next to a rig of `bob` answered
200 with nothing about `bob`; `python -m app.workers enroll --owner bobby` printed the code
and `owner=bobby` only; there was no way to list such pairs in a ledger.

Now (a hint, never a refusal: `bob` and `bobby` may really be two people, and the README's
own test setup uses `owner-gpu0` / `owner-gpu1` for one person on purpose):
  * enrolling a label nobody has used yet lists existing labels it is close to, with why
    and how many rigs each has: in the API reply (`near_owners`) and on the CLI's stderr;
  * `python -m app.workers near` lists such pairs already in a ledger.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app import owners, workers
from app.ledger import Ledger
from tests.test_worker_auth import OP, claim, join, llm_job, make, pinned, submit  # noqa: F401

# --- the rule ---------------------------------------------------------------------------

@pytest.mark.parametrize("new, existing, why", [
    ("bobby", "bob", "starts-with"),
    ("bob", "bobby", "starts-with"),
    ("bob-smith", "bob", "starts-with"),
    ("Daniel", "dan", "starts-with"),
    ("boby", "bobby", "doubled-letters"),
    ("ana", "anna", "doubled-letters"),
    ("bob2", "bob1", "number-at-end"),
    ("bob-2", "bob", "number-at-end"),
    ("bob12", "bob", "number-at-end"),
    ("rig_owner_7", "rig-owner", "number-at-end"),
    ("alcie", "alice", "one-letter"),
    ("alise", "alice", "one-letter"),
    ("alicee", "alice", "doubled-letters"),
    ("owner-gpu0", "owner-gpu1", "number-at-end"),
    ("charlie", "charlee", "one-letter"),
    # Five letters, one apart: hinted on purpose, though these are two real names. A hint
    # costs the operator a glance; a missed variant costs a second "person".
    ("marta", "maria", "one-letter"),
])
def test_spelling_variants_are_near(new: str, existing: str, why: str) -> None:
    assert owners.near_reason(new, existing) == why
    # Symmetric: the order the two were enrolled in doesn't matter.
    assert owners.near_reason(existing, new) == why


@pytest.mark.parametrize("new, existing", [
    ("bob", "rob"),            # short names one letter apart are usually different people
    ("tom", "tim"),
    ("alice", "carol"),
    ("al", "alice"),           # two letters are too short to start anything
    ("bob", "bob"),            # the same label: nothing to warn about
    ("Bob", "bob"),
    ("b0b", "bob"),            # a look-alike: refused outright by owner-name-v2, not hinted
    ("bob_smith", "bob-smith"),
    ("123", "124"),            # nothing but digits: no stem to compare
])
def test_different_names_are_not_near(new: str, existing: str) -> None:
    assert owners.near_reason(new, existing) is None


def test_reasons_have_plain_words() -> None:
    for reason in ("starts-with", "doubled-letters", "number-at-end", "one-letter"):
        assert owners.NEAR_WORDS[reason]
        assert reason in owners.NEAR_WORDS
    assert owners.NEAR_RULE == "owner-near-v1"


def test_near_pairs_are_sorted_and_capped() -> None:
    names = ["bob", "bobby", "carol", "alice", "alcie", "zed"]
    pairs, total = owners.near_pairs(names, limit=10)
    assert pairs == [("alcie", "alice", "one-letter"), ("bob", "bobby", "starts-with")]
    assert total == 2
    pairs, total = owners.near_pairs(names, limit=1)
    assert pairs == [("alcie", "alice", "one-letter")] and total == 2


# --- the API ----------------------------------------------------------------------------

def test_api_names_the_existing_owner_when_a_variant_is_enrolled(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    first = client.post("/v1/enrollments", json={"owner": "bob"}, headers=OP).json()
    assert first["near_owners"] == []               # nobody to be close to yet
    join(client, "bob-1", "bob")
    join(client, "bob-2", "bob")
    r = client.post("/v1/enrollments", json={"owner": "bobby"}, headers=OP)
    assert r.status_code == 200, r.text             # a hint, never a refusal
    body = r.json()
    assert body["owner"] == "bobby"
    assert body["near_owners"] == [{"owner": "bob", "rigs": 2, "why": "starts-with"}]
    assert "bob" in body["near_notice"] and "same person" in body["near_notice"]
    assert body["near_rule"] == "owner-near-v1"
    # The code still works: the operator decides.
    r = client.post("/v1/workers/register",
                    json={"worker_id": "bobby-1", "enrollment_code": body["enrollment_code"],
                          "capabilities": ["demo:reverse_text"]})
    assert r.status_code == 200, r.text


def test_api_stays_quiet_for_a_label_already_in_use(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    join(client, "bob-1", "bob")
    join(client, "bobby-1", "bobby")                # the operator already said: two people
    body = client.post("/v1/enrollments", json={"owner": "Bobby"}, headers=OP).json()
    assert body["near_owners"] == [] and "near_notice" not in body


def test_api_counts_unused_codes_too(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    client.post("/v1/enrollments", json={"owner": "alice"}, headers=OP)   # code not used yet
    body = client.post("/v1/enrollments", json={"owner": "alcie"}, headers=OP).json()
    assert body["near_owners"] == [{"owner": "alice", "rigs": 0, "why": "one-letter"}]


def test_api_lists_at_most_five(tmp_path: Path) -> None:
    client, _, _ = make(tmp_path)
    for n in range(7):
        client.post("/v1/enrollments", json={"owner": f"bob{n}"}, headers=OP)
    body = client.post("/v1/enrollments", json={"owner": "bob"}, headers=OP).json()
    assert [n["owner"] for n in body["near_owners"]] == [f"bob{n}" for n in range(5)]
    assert body["near_owners_total"] == 7


def test_a_variant_enrolled_anyway_is_still_a_second_person(pinned, tmp_path: Path) -> None:
    """What the hint is for: without it, `bobby`'s rig re-checks `bob`'s AI answer."""
    client, _, ledger = make(tmp_path, audit_rate=1.0)
    b1 = join(client, "bob-1", "bob")
    b2 = join(client, "bobby-1", "bobby")
    original = llm_job(client)
    assert claim(client, b1).json()["job_id"] == original
    assert submit(client, b1, original, "The Salty Hoe").status_code == 200
    audit = claim(client, b2).json()["job_id"]       # two labels, so two "people"
    assert submit(client, b2, audit, "The Salty Hoe").status_code == 200
    assert ledger.submission(original)["audit_status"] == "confirmed"
    # ...which is why the operator is told, and can list such pairs afterwards.
    assert ledger.near_owner_names()["pairs"] == [
        {"owners": ["bob", "bobby"], "why": "starts-with"}]


# --- the CLI ----------------------------------------------------------------------------

def _ledger(tmp_path: Path) -> Path:
    db = tmp_path / "prototype.sqlite3"
    Ledger(db)
    return db


def test_cli_enroll_warns_on_stderr_and_keeps_stdout_the_code(tmp_path: Path, capsys,
                                                               monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)                       # no stray .env from the repo
    db = _ledger(tmp_path)
    assert workers.main(["--db", str(db), "enroll", "--owner", "bob"]) == 0
    out, err = capsys.readouterr()
    assert "close to" not in err
    assert workers.main(["--db", str(db), "enroll", "--owner", "bob2"]) == 0
    out, err = capsys.readouterr()
    assert out.strip().startswith("bnhe_") and len(out.strip().splitlines()) == 1
    assert "close to an existing owner label" in err
    assert "'bob' (0 rigs): only a number at the end differs" in err
    assert "make one for 'bob' instead" in err


def test_cli_near_lists_pairs_in_a_ledger(tmp_path: Path, capsys) -> None:
    db = _ledger(tmp_path)
    for owner in ("bob", "bobby", "carol", "alice", "alcie"):
        assert workers.main(["--db", str(db), "enroll", "--owner", owner]) == 0
    capsys.readouterr()
    assert workers.main(["--db", str(db), "near"]) == 0
    out, _ = capsys.readouterr()
    lines = out.strip().splitlines()
    assert lines[0] == "alcie\talice\tone letter added, dropped, changed or swapped"
    assert lines[1] == "bob\tbobby\tone starts with the other"
    assert len(lines) == 3 and "owner-near-v1" in lines[2]


def test_cli_near_says_so_when_there_are_none(tmp_path: Path, capsys) -> None:
    db = _ledger(tmp_path)
    assert workers.main(["--db", str(db), "enroll", "--owner", "bob"]) == 0
    capsys.readouterr()
    assert workers.main(["--db", str(db), "near"]) == 0
    out, _ = capsys.readouterr()
    assert out.startswith("no owner labels close to each other")


def test_cli_near_prints_names_from_an_older_ledger_safely(tmp_path: Path, capsys) -> None:
    db = _ledger(tmp_path)
    con = sqlite3.connect(db)
    con.execute("INSERT INTO enrollments(code_hash, owner, created_at, expires_at) "
                "VALUES(?,?,?,?)", ("a" * 64, "bob", 1, 2))
    con.execute("INSERT INTO enrollments(code_hash, owner, created_at, expires_at) "
                "VALUES(?,?,?,?)", ("b" * 64, "bob\x1b[2Jx", 1, 2))
    con.commit()
    con.close()
    assert workers.main(["--db", str(db), "near"]) == 0
    out, _ = capsys.readouterr()
    assert "\x1b" not in out and "bob?[2jx" in out  # SQL lower() lowers the J


def test_cli_near_reads_without_writing(tmp_path: Path, capsys) -> None:
    db = _ledger(tmp_path)
    assert workers.main(["--db", str(db), "enroll", "--owner", "bob"]) == 0
    before = db.read_bytes()
    assert workers.main(["--db", str(db), "near"]) == 0
    assert db.read_bytes() == before


def test_health_is_unchanged_by_near_names(tmp_path: Path) -> None:
    """Near names are a hint for the moment a code is handed out, not a health warning:
    `bob` and `rob`, or `owner-gpu0` and `owner-gpu1`, are normal."""
    client, _, _ = make(tmp_path)
    join(client, "rig-1", "owner-gpu0")
    join(client, "rig-2", "owner-gpu1")
    body = client.get("/v1/operator/health", headers=OP).json()
    assert not [w for w in body["warnings"] if "close to" in w]
