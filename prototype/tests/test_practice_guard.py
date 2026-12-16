"""`practice-guard-v1` (code audit, eighty-first pass): real rigs on a practice ledger.

0.5.154 made practice ledgers (app/practice_ledger.py): the only kind the rehearsal runs on,
and one whose points are never signed or published. It left the opposite mix-up to a single
log line: the *real* coordinator started with the practice ledger's DATABASE_PATH. Then:

  * `python -m app.workers enroll --owner friend` made a code on the practice ledger with
    no word about it, and
  * the friend's rig registered, ran real jobs for days and earned points that can never be
    signed or published, while nothing the rig printed said so.

Now inviting a rig to a practice ledger needs `--practice` (and `--practice` on a real
ledger is refused, so the flag can't be used out of habit), the operator API's enrollment
reply says `practice_ledger: true`, and every registration reply from a practice ledger
says so too, which the worker prints in plain words each time it starts. Real ledgers keep
their exact replies.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import demo_worker
from app import practice_ledger, workers
from tests.test_practice_ledger import Clock, coordinator, made_practice

TOKEN = "practice-test-operator-token-0123456789abcdef"
OP = {"X-Operator-Token": TOKEN}

REAL_ENROLL_KEYS = {"enrollment_code", "owner", "expires_at", "notice", "near_rule",
                    "near_owners"}
REAL_REGISTER_KEYS = {"worker_id", "status", "owner", "worker_key", "notice"}


def codes(db: Path) -> int:
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT COUNT(*) FROM enrollments").fetchone()[0]


def real_ledger(folder: Path) -> Path:
    """A real ledger: what the coordinator makes the first time it starts."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = folder / "prototype.sqlite3"
    coordinator(db, Clock()).close()
    assert db.exists()
    return db


@pytest.fixture(autouse=True)
def no_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`workers enroll` reads the coordinator's .env for the key handout; keep it local."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_PATH", raising=False)


# -- the operator's CLI ----------------------------------------------------------------------
def test_cli_refuses_to_invite_a_rig_to_a_practice_ledger(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = made_practice(tmp_path / "p")
    capsys.readouterr()
    assert workers.main(["--db", str(db), "enroll", "--owner", "friend"]) == 2
    out = capsys.readouterr()
    assert out.out == ""  # no code printed
    assert "practice ledger" in out.err
    assert "never signed or published" in out.err
    assert "DATABASE_PATH" in out.err and "--practice" in out.err
    assert codes(db) == 0


def test_cli_invites_to_a_practice_ledger_only_when_asked(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = made_practice(tmp_path / "p")
    capsys.readouterr()
    assert workers.main(["--db", str(db), "enroll", "--owner", "tester", "--practice"]) == 0
    out = capsys.readouterr()
    assert out.out.strip().startswith("bnhe_")
    assert "practice ledger" in out.err
    assert codes(db) == 1


def test_cli_refuses_practice_flag_on_a_real_ledger(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """`--practice` out of habit on the real ledger would hide the opposite slip (a test rig
    invited into the real books), so it is refused and nothing is made."""
    db = real_ledger(tmp_path / "r")
    capsys.readouterr()
    assert workers.main(["--db", str(db), "enroll", "--owner", "tester", "--practice"]) == 2
    out = capsys.readouterr()
    assert out.out == ""
    assert "isn't a practice ledger" in out.err
    assert codes(db) == 0


def test_cli_on_a_real_ledger_is_unchanged(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = real_ledger(tmp_path / "r")
    capsys.readouterr()
    assert workers.main(["--db", str(db), "enroll", "--owner", "friend"]) == 0
    out = capsys.readouterr()
    assert out.out.strip().startswith("bnhe_")
    assert "practice" not in out.err
    assert codes(db) == 1


def test_cli_list_and_revoke_still_work_on_a_practice_ledger(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Only inviting a new rig is guarded; looking and revoking never need the flag."""
    db = made_practice(tmp_path / "p")
    assert workers.main(["--db", str(db), "list"]) == 0
    assert workers.main(["--db", str(db), "revoke", "nobody"]) == 1  # unknown, not refused


# -- the operator API ----------------------------------------------------------------------
def test_api_enrollment_on_a_practice_ledger_says_so(tmp_path: Path) -> None:
    db = made_practice(tmp_path / "p")
    with coordinator(db, Clock()) as client:
        reply = client.post("/v1/enrollments", headers=OP,
                            json={"owner": "tester", "practice": True})
    assert reply.status_code == 200
    body = reply.json()
    assert body["practice_ledger"] is True
    assert "never signed or published" in body["practice_notice"]


# `practice-guard-v2` (0.5.156, code audit eighty-second pass): the API follows the CLI's rule.
def test_api_refuses_to_invite_a_rig_to_a_practice_ledger(tmp_path: Path) -> None:
    """Shown on 0.5.155: the same slip through the API (a script, curl) made a code with
    only a note in the reply, so a friend's rig could still join the practice ledger."""
    db = made_practice(tmp_path / "p")
    with coordinator(db, Clock()) as client:
        reply = client.post("/v1/enrollments", headers=OP, json={"owner": "friend"})
    assert reply.status_code == 409
    detail = reply.json()["detail"]
    assert "practice ledger" in detail and "never signed or published" in detail
    assert "DATABASE_PATH" in detail and '"practice": true' in detail
    assert "Nothing was made" in detail
    assert detail.startswith("refused: this coordinator's ledger is a practice ledger")
    assert str(tmp_path) not in detail and "sqlite3" not in detail  # never a file path
    assert "--practice" not in detail  # the API's own words, not the CLI's
    assert "enrollment_code" not in reply.json()
    assert codes(db) == 0


def test_api_refuses_practice_flag_on_a_real_ledger(tmp_path: Path) -> None:
    db = real_ledger(tmp_path / "r")
    with coordinator(db, Clock()) as client:
        reply = client.post("/v1/enrollments", headers=OP,
                            json={"owner": "tester", "practice": True})
    assert reply.status_code == 409
    detail = reply.json()["detail"]
    assert "isn't a practice ledger" in detail and "Nothing was made" in detail
    assert str(tmp_path) not in detail and '"practice": true' in detail
    assert "but this coordinator's ledger isn't" in detail
    assert codes(db) == 0


def test_api_explicit_false_on_a_real_ledger_is_the_old_request(tmp_path: Path) -> None:
    db = real_ledger(tmp_path / "r")
    with coordinator(db, Clock()) as client:
        reply = client.post("/v1/enrollments", headers=OP,
                            json={"owner": "friend", "practice": False})
    assert reply.status_code == 200
    assert set(reply.json()) == REAL_ENROLL_KEYS
    assert codes(db) == 1


def test_api_explicit_false_on_a_practice_ledger_is_refused(tmp_path: Path) -> None:
    db = made_practice(tmp_path / "p")
    with coordinator(db, Clock()) as client:
        reply = client.post("/v1/enrollments", headers=OP,
                            json={"owner": "friend", "practice": False})
    assert reply.status_code == 409
    assert codes(db) == 0


@pytest.mark.parametrize("value", ["true", 1, "yes", "1", None, [True], {"x": True}])
@pytest.mark.parametrize("kind", ["practice", "real"])
def test_api_only_takes_an_exact_true_or_false(tmp_path: Path, value: object,
                                               kind: str) -> None:
    """`"true"` or `1` from a sloppy script is a malformed request, not a yes: nothing is
    made on either kind of ledger."""
    db = made_practice(tmp_path / "p") if kind == "practice" else real_ledger(tmp_path / "r")
    with coordinator(db, Clock()) as client:
        reply = client.post("/v1/enrollments", headers=OP,
                            json={"owner": "friend", "practice": value})
    assert reply.status_code == 422
    assert codes(db) == 0


def test_api_refusal_needs_the_operator_token_first(tmp_path: Path) -> None:
    """A stranger can't learn whether the ledger is a practice one from the refusal."""
    db = made_practice(tmp_path / "p")
    with coordinator(db, Clock()) as client:
        for body in ({"owner": "friend"}, {"owner": "friend", "practice": True}):
            reply = client.post("/v1/enrollments", json=body,
                                headers={"X-Operator-Token": "wrong-" + TOKEN})
            assert reply.status_code in (401, 403)
            assert "practice" not in reply.text
    assert codes(db) == 0


def test_api_enrollment_on_a_real_ledger_keeps_its_shape(tmp_path: Path) -> None:
    db = real_ledger(tmp_path / "r")
    with coordinator(db, Clock()) as client:
        reply = client.post("/v1/enrollments", headers=OP, json={"owner": "friend"})
    assert reply.status_code == 200
    assert set(reply.json()) == REAL_ENROLL_KEYS


# -- registration replies --------------------------------------------------------------------
def register(client: TestClient, worker: str = "friend-rig0", practice: bool = False) -> dict:
    body: dict = {"owner": "friend"}
    if practice:
        body["practice"] = True
    code = client.post("/v1/enrollments", headers=OP, json=body)
    reply = client.post("/v1/workers/register", json={
        "worker_id": worker, "capabilities": ["demo:sha256"],
        "enrollment_code": code.json()["enrollment_code"]})
    assert reply.status_code == 200
    return reply.json()


def test_registration_on_a_practice_ledger_says_so(tmp_path: Path) -> None:
    db = made_practice(tmp_path / "p")
    with coordinator(db, Clock()) as client:
        body = register(client, practice=True)
        update = client.post("/v1/workers/register", json={
            "worker_id": "friend-rig0", "capabilities": ["demo:sha256"]},
            headers={"Authorization": f"Bearer {body['worker_key']}"})
    assert body["practice_ledger"] is True
    assert update.status_code == 200
    assert update.json()["practice_ledger"] is True


def test_registration_on_a_real_ledger_keeps_its_shape(tmp_path: Path) -> None:
    db = real_ledger(tmp_path / "r")
    with coordinator(db, Clock()) as client:
        body = register(client)
        update = client.post("/v1/workers/register", json={
            "worker_id": "friend-rig0", "capabilities": ["demo:sha256"]},
            headers={"Authorization": f"Bearer {body['worker_key']}"})
    assert set(body) == REAL_REGISTER_KEYS
    assert update.json() == {"worker_id": "friend-rig0", "status": "updated"}


# -- what the rig owner sees -----------------------------------------------------------------
def test_worker_says_so_when_it_registers_on_a_practice_ledger(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = made_practice(tmp_path / "p")
    key_file = tmp_path / "worker.key"
    with coordinator(db, Clock()) as client:
        code = client.post("/v1/enrollments", headers=OP,
                           json={"owner": "friend", "practice": True})
        capsys.readouterr()
        demo_worker.load_or_enroll(client, "friend-rig0", key_file,
                                   code.json()["enrollment_code"], ["demo:sha256"])
        first = capsys.readouterr().out
        # Every later start (saved key) says it again.
        demo_worker.load_or_enroll(client, "friend-rig0", key_file, None, ["demo:sha256"])
        again = capsys.readouterr().out
    for text in (first, again):
        assert "PRACTICE coordinator" in text
        assert "never signed or published" in text


def test_worker_says_nothing_on_a_real_ledger(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = real_ledger(tmp_path / "r")
    key_file = tmp_path / "worker.key"
    with coordinator(db, Clock()) as client:
        code = client.post("/v1/enrollments", headers=OP, json={"owner": "friend"})
        capsys.readouterr()
        demo_worker.load_or_enroll(client, "friend-rig0", key_file,
                                   code.json()["enrollment_code"], ["demo:sha256"])
        demo_worker.load_or_enroll(client, "friend-rig0", key_file, None, ["demo:sha256"])
        assert "PRACTICE" not in capsys.readouterr().out


@pytest.mark.parametrize("value", ["true", 1, "yes", None, False, {"x": 1}])
def test_worker_only_trusts_an_exact_true(value: object,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    """Anything but JSON `true` is ignored, and the coordinator's own words are never
    printed: the notice is the worker's fixed text."""
    demo_worker.note_practice({"practice_ledger": value, "practice_notice": "\x1b[2Jplanted-words"})
    assert capsys.readouterr().out == ""
    demo_worker.note_practice({"practice_ledger": True, "practice_notice": "\x1b[2Jplanted-words"})
    out = capsys.readouterr().out
    assert "PRACTICE coordinator" in out and "\x1b" not in out and "planted-words" not in out


def test_rehearsal_still_runs_on_a_practice_ledger(tmp_path: Path) -> None:
    """The rehearsal invites its own two workers through the API, saying `practice: true`
    (it has already checked the health page says practice ledger)."""
    from app.rehearsal import Rehearsal
    db = made_practice(tmp_path / "p")
    clock = Clock()
    with coordinator(db, clock) as client:
        report = Rehearsal(client, TOKEN, now=clock, wait=clock.advance).run()
    assert report["all_passed"], [c for c in report["checks"] if not c["passed"]]
    assert not report["aborted"]


def test_rule_name_is_shared() -> None:
    assert workers.PRACTICE_GUARD_RULE == "practice-guard-v2"
    assert demo_worker.PRACTICE_GUARD_RULE == "practice-guard-v1"  # the rig's side is unchanged
    assert practice_ledger.RULE == "practice-ledger-v1"
