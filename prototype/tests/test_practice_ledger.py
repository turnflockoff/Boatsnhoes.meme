"""`practice-ledger-v1` / `rehearsal-target-v3` (code audit, eightieth pass): the rehearsal
only runs on a ledger that was made as a practice ledger, and a practice ledger's points are
never signed or published.

0.5.153 left one gap under "Honest limits": a *real* coordinator that has never had a rig,
a result or an enrollment code looks exactly like a test coordinator from the outside. That
is the real coordinator on day one, before the first rig joins. Pointed there, the rehearsal
ran all 29 checks and left two made-up owners with simulated points in the real ledger, and
`rewards report --sign` (or `GET /v1/rewards/report?sign=true`) would sign those points
into the period's report, ready for the public logbook.

Now a ledger says what it is for. `python -m app.practice_ledger make --db <file>` marks a
new (or still empty) ledger as a practice ledger, once and for good. The rehearsal refuses
any coordinator whose health page doesn't say `practice_ledger: true`, and a report built
from a practice ledger carries `practice_ledger: true`, which signing and publishing refuse.
"""
from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import backup, ledger_role, practice_ledger, publish_report, rehearsal, rewards
from app.config import Settings
from app.ledger import PRACTICE_EVENT, REPORT_SIGNED_EVENT, Ledger, NotEmptyLedger
from app.main import create_app
from app.rehearsal import Rehearsal, local_coordinator
from app.signing import ManifestSigner
from tests.test_rehearsal_target import enroll, real_job_done

TOKEN = "practice-test-operator-token-0123456789abcdef"
OP = {"X-Operator-Token": TOKEN}


class Clock:
    def __init__(self) -> None:
        self.t = float(int(time.time()))

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def coordinator(db: Path, clock: Clock) -> TestClient:
    settings = Settings(database_path=db, operator_token=TOKEN, audit_rate=0.0,
                        audit_rate_new=0.0, audit_rate_suspect=0.0, rate_limit_per_minute=0,
                        public_settle_delay_seconds=0)
    return TestClient(create_app(settings, clock=clock), base_url="http://127.0.0.1")


def state(db: Path) -> dict[str, int]:
    with sqlite3.connect(db) as conn:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("workers", "enrollments", "jobs", "submissions")}


def signed_events(db: Path) -> int:
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT COUNT(*) FROM events WHERE event=?",
                            (REPORT_SIGNED_EVENT,)).fetchone()[0]


def made_practice(folder: Path) -> Path:
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = folder / "practice.sqlite3"
    assert practice_ledger.main(["make", "--db", str(db)]) == 0
    return db


# -- the rehearsal --------------------------------------------------------------------------
def test_refuses_a_brand_new_real_ledger(tmp_path: Path) -> None:
    """Day one of the real coordinator: no rig, no result, no code. 0.5.153 ran all 29
    checks here and left rehearsal points in the real ledger."""
    db = tmp_path / "prototype.sqlite3"
    clock = Clock()
    with coordinator(db, clock) as client:
        report = Rehearsal(client, TOKEN, now=clock, wait=clock.advance).run()
    assert report["aborted"] and "practice ledger" in report["aborted"]
    assert "python -m app.practice_ledger make" in report["aborted"]
    assert report["checks"] == []
    assert state(db) == {"workers": 0, "enrollments": 0, "jobs": 0, "submissions": 0}
    assert report["target_rule"] == "rehearsal-target-v3"


def test_runs_on_a_practice_ledger_again_and_again(tmp_path: Path) -> None:
    db = made_practice(tmp_path / "data")
    clock = Clock()
    for _ in range(2):
        with coordinator(db, clock) as client:
            report = Rehearsal(client, TOKEN, now=clock, wait=clock.advance).run()
        assert report["all_passed"], [c for c in report["checks"] if not c["passed"]]
        assert not report["aborted"]


def test_a_practice_ledger_with_a_real_rig_is_still_refused(tmp_path: Path) -> None:
    """The mark is one more check, not a replacement for the old ones."""
    db = made_practice(tmp_path / "data")
    clock = Clock()
    with coordinator(db, clock) as client:
        enroll(client, TOKEN)
        report = Rehearsal(client, TOKEN, now=clock, wait=clock.advance).run()
    assert report["aborted"] and "registered and not revoked" in report["aborted"]


def test_a_coordinator_that_does_not_say_is_refused(tmp_path: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """An older coordinator (no `practice_ledger` on its health page) can't show it's a
    practice ledger: "not known" means "careful"."""
    db = made_practice(tmp_path / "data")
    clock = Clock()
    with coordinator(db, clock) as client:
        real = client.app.state.ledger.health_snapshot

        def old(now: int, *args: Any, **kwargs: Any) -> dict[str, Any]:
            snap = real(now, *args, **kwargs)
            snap.pop("practice_ledger", None)
            return snap

        monkeypatch.setattr(client.app.state.ledger, "health_snapshot", old)
        report = Rehearsal(client, TOKEN, now=clock, wait=clock.advance).run()
    assert report["aborted"] and "practice ledger" in report["aborted"]
    assert state(db)["workers"] == 0


def test_the_local_rehearsal_uses_a_practice_ledger() -> None:
    with local_coordinator() as (client, token, clock):
        health = client.get("/v1/operator/health", headers={"X-Operator-Token": token})
        assert health.json()["practice_ledger"] is True
        report = Rehearsal(client, token, now=clock, wait=clock.advance).run()
    assert report["all_passed"]


def test_cli_url_refusal_says_how_to_make_a_practice_ledger(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "rehearsal.json"
    assert rehearsal.main(["--url", "http://127.0.0.1:8001", "--out", str(out)]) == 2
    assert "python -m app.practice_ledger make" in capsys.readouterr().err
    assert not out.exists()


# -- making and reading the mark ------------------------------------------------------------
def test_health_says_whether_the_ledger_is_a_practice_ledger(tmp_path: Path) -> None:
    clock = Clock()
    with coordinator(tmp_path / "real.sqlite3", clock) as client:
        assert client.get("/v1/operator/health", headers=OP).json()["practice_ledger"] is False
    with coordinator(made_practice(tmp_path / "p"), clock) as client:
        assert client.get("/v1/operator/health", headers=OP).json()["practice_ledger"] is True


def test_make_creates_a_new_practice_ledger_and_says_so_twice(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = made_practice(tmp_path / "data")
    assert "practice ledger" in capsys.readouterr().out
    assert Ledger(db).is_practice()
    assert practice_ledger.main(["make", "--db", str(db)]) == 0
    assert "already" in capsys.readouterr().out
    assert practice_ledger.main(["status", "--db", str(db)]) == 0
    assert "practice ledger" in capsys.readouterr().out


def test_status_of_a_real_ledger(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "real.sqlite3"
    Ledger(db)
    assert practice_ledger.main(["status", "--db", str(db)]) == 1
    assert "not a practice ledger" in capsys.readouterr().out
    assert practice_ledger.main(["status", "--db", str(tmp_path / "missing.sqlite3")]) == 2
    assert not (tmp_path / "missing.sqlite3").exists()  # status never creates a ledger


@pytest.mark.parametrize("history", ["a rig", "an enrollment code", "a job", "a result"])
def test_make_refuses_a_ledger_with_history(tmp_path: Path, history: str,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    """Marking the real ledger would stop its points from ever being signed; a ledger that
    has seen anything can't be turned into a practice ledger."""
    db = tmp_path / "real.sqlite3"
    clock = Clock()
    with coordinator(db, clock) as client:
        if history == "an enrollment code":
            assert client.post("/v1/enrollments", headers=OP,
                               json={"owner": "alice"}).status_code == 200
        elif history == "a job":
            assert client.post("/v1/jobs", headers=OP, json={"payload": "x"}).status_code == 200
        elif history in ("a rig", "a result"):
            key = enroll(client, TOKEN)
            if history == "a result":
                real_job_done(client, TOKEN, clock, key)
    before = state(db)
    assert practice_ledger.main(["make", "--db", str(db)]) == 2
    assert "can't be made a practice ledger" in capsys.readouterr().err
    assert not Ledger(db).is_practice()
    assert state(db) == before
    # The ledger's own rule too, beneath the tool's "new files only" (the tool can lose a
    # race with a coordinator creating the same file).
    with pytest.raises(NotEmptyLedger, match=history.split()[-1]):
        Ledger(db).mark_practice(int(time.time()))
    assert not Ledger(db).is_practice()


def test_marking_twice_says_already_and_writes_one_record(tmp_path: Path) -> None:
    db = tmp_path / "p.sqlite3"
    assert Ledger(db).mark_practice(int(time.time())) == "marked"
    assert Ledger(db).mark_practice(int(time.time())) == "already"
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM events WHERE event=?",
                            (PRACTICE_EVENT,)).fetchone()[0] == 1


def test_make_refuses_a_backup(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "real.sqlite3"
    Ledger(db)
    copy = tmp_path / "copy.sqlite3"
    backup.make_backup(db, copy)
    assert ledger_role.of_file(copy) == ledger_role.BACKUP
    assert practice_ledger.main(["make", "--db", str(copy)]) == 2
    assert "can't be made a practice ledger" in capsys.readouterr().err
    assert ledger_role.of_file(copy) == ledger_role.BACKUP
    assert not Ledger(copy, read_only=True).is_practice()


def test_make_refuses_an_empty_ledger_that_already_exists(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Found while checking this pass on a real `uvicorn`: the real coordinator makes its
    ledger the first time it starts, so on day one it is an existing *empty* file, and
    the first version of `make` marked it (while the coordinator was serving it)."""
    db = tmp_path / "prototype.sqlite3"
    with coordinator(db, Clock()) as client:
        assert client.get("/v1/operator/health", headers=OP).json()["practice_ledger"] is False
        assert state(db) == {"workers": 0, "enrollments": 0, "jobs": 0, "submissions": 0}
        assert practice_ledger.main(["make", "--db", str(db)]) == 2
        assert "already exists" in capsys.readouterr().err
        assert client.get("/v1/operator/health", headers=OP).json()["practice_ledger"] is False
    assert not Ledger(db).is_practice()


def test_make_refuses_the_real_coordinators_database_path(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    """Even before the real coordinator has ever started (no file yet)."""
    real = tmp_path / "data" / "prototype.sqlite3"
    real.parent.mkdir()
    monkeypatch.setenv("DATABASE_PATH", str(real))
    # The same file, written another way (Path keeps "..", so only resolving matches it).
    assert practice_ledger.main(["make", "--db", str(tmp_path / "data" / ".." / "data" /
                                                     "prototype.sqlite3")]) == 2
    assert "DATABASE_PATH" in capsys.readouterr().err
    assert not real.exists()
    assert practice_ledger.main(["make", "--db", str(tmp_path / "data" / "practice.sqlite3")]) == 0


def test_the_coordinator_warns_when_it_starts_on_a_practice_ledger(
        tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The other mix-up: the real coordinator started with the practice DATABASE_PATH."""
    db = made_practice(tmp_path / "data")
    with caplog.at_level(logging.WARNING, logger="bnh"), coordinator(db, Clock()):
        pass
    assert any("practice ledger" in r.getMessage() for r in caplog.records)


# -- reports from a practice ledger ---------------------------------------------------------
def test_a_practice_report_says_so_and_a_real_one_keeps_its_shape(tmp_path: Path) -> None:
    real = tmp_path / "real.sqlite3"
    Ledger(real)
    assert "practice_ledger" not in rewards.build_report(Ledger(real), 0, 10)
    practice = rewards.build_report(Ledger(made_practice(tmp_path / "p")), 0, 10)
    assert practice["practice_ledger"] is True
    assert practice["report_sha256"] == rewards.report_hash(practice)


def test_sign_report_refuses_a_practice_report(tmp_path: Path) -> None:
    report = rewards.build_report(Ledger(made_practice(tmp_path / "p")), 0, 10)
    signer = ManifestSigner.load_or_create(tmp_path / "p" / "key")
    with pytest.raises(rewards.ReportError, match="practice ledger"):
        rewards.sign_report(report, signer, 100)


def test_the_coordinator_never_signs_rehearsal_points(tmp_path: Path) -> None:
    db = made_practice(tmp_path / "data")
    clock = Clock()
    with coordinator(db, clock) as client:
        assert Rehearsal(client, TOKEN, now=clock, wait=clock.advance).run()["all_passed"]
        clock.advance(60)
        until = int(clock()) - 1
        plain = client.get("/v1/rewards/report", params={"until": until}, headers=OP)
        assert plain.status_code == 200 and plain.json()["practice_ledger"] is True
        assert plain.json()["totals"]["accepted_results"] > 0
        r = client.get("/v1/rewards/report", params={"until": until, "sign": "true"},
                       headers=OP)
        assert r.status_code == 422 and "practice ledger" in r.json()["detail"]
    assert signed_events(db) == 0


def test_the_cli_never_signs_a_practice_ledger(tmp_path: Path,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    folder = tmp_path / "data"
    db = made_practice(folder)
    key = folder / "coordinator-signing.key"
    ManifestSigner.load_or_create(key)
    out = folder / "report.json"
    assert rewards.main(["report", "--db", str(db), "--sign", "--since", "0", "--until", "10",
                         "--key-file", str(key), "--out", str(out)]) != 0
    assert "practice ledger" in capsys.readouterr().err
    assert not out.exists()
    assert signed_events(db) == 0


def test_publish_refuses_a_signed_practice_report(tmp_path: Path) -> None:
    """A practice report signed some other way (an older version, a hand-made signature)
    still never reaches the public logbook."""
    report = rewards.build_report(Ledger(made_practice(tmp_path / "p")), 0, 10)
    signer = ManifestSigner.load_or_create(tmp_path / "p" / "key")
    signed = {k: v for k, v in report.items() if k != "signature"}
    signed["signature"] = {"algorithm": "ed25519", "public_key": signer.public_key_hex,
                           "fingerprint": signer.fingerprint,
                           "value": signer.sign(rewards.signed_fields(signed))}
    assert rewards.check_signature(signed, signer.public_key_hex) == []
    path = tmp_path / "report.json"
    path.write_bytes(rewards._report_bytes(signed))
    with pytest.raises(publish_report.PublishError, match="practice ledger"):
        publish_report.plan(path, tmp_path / "copy.sqlite3", tmp_path / "reports",
                            signer.public_key_hex, 10**10)
