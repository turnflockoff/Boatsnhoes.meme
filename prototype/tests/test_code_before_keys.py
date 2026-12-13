"""`code-before-keys-v1` (code audit hundred-and-fourteenth pass, 0.5.190): the code check
(`code-files-v1`, app/code_files.py) comes before any private key is opened or made, and
before the operator token leaves the machine, in every program, not only when the worker
and coordinator start.

Shown before the fix, on a copy of the prototype with `app/__pycache__` open to other
accounts (`python -m app.code_files` named it): `python -m app.signing` made a new
coordinator key and printed it; `create_app()` loaded (or made) the coordinator key and
only refused later, when serving began. Each test below replays one of those with a fake
problem list, so nothing depends on this machine's folders."""
from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import (challenge_pool, code_files, key_rotation, operator_client, rehearsal,
                 release, rewards, secret_file, signing, submit)
from app.config import Settings
from app.ledger import Ledger
from app.main import create_app
from app.signing import ManifestSigner, SigningKeyError

OPEN = ("other users can add files to /rig/app/__pycache__, which Python loads code from; "
        "run: chmod go-w /rig/app/__pycache__")


@pytest.fixture
def door_open(monkeypatch):
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: [OPEN])


@pytest.fixture
def door_shut(monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: calls.append(1) or [])
    return calls


@pytest.fixture
def no_key_reads(monkeypatch):
    """Records every secret file read, so a test can show the key was never opened."""
    reads: list[str] = []
    real = secret_file.read

    def spy(path, *a, **k):
        reads.append(str(path))
        return real(path, *a, **k)
    monkeypatch.setattr(secret_file, "read", spy)
    return reads


@pytest.fixture
def no_network(monkeypatch):
    sent: list[str] = []

    def refuse(self, request, *a, **k):
        sent.append(str(request.url))
        raise AssertionError("nothing may be sent")
    monkeypatch.setattr(httpx.Client, "send", refuse)
    return sent


def _key(tmp_path: Path, name: str = "coordinator-signing.key") -> Path:
    path = tmp_path / name
    code_files._ok_in_this_process = True  # make it while the door is shut
    ManifestSigner.load_or_create(path)
    code_files._ok_in_this_process = False
    return path


# --- the one place every key goes through ---------------------------------------------

def test_a_new_key_is_not_made(door_open, tmp_path) -> None:
    # Old code: made the key and returned a signer.
    path = tmp_path / "coordinator-signing.key"
    with pytest.raises(SigningKeyError) as exc:
        ManifestSigner.load_or_create(path)
    text = str(exc.value)
    assert "code the program runs (code-files-v1)" in text
    assert "stopped before opening the signing key coordinator-signing.key" in text
    assert "chmod go-w /rig/app/__pycache__" in text and "make new keys" in text
    assert not path.exists()


def test_an_existing_key_is_not_read(monkeypatch, tmp_path, no_key_reads) -> None:
    path = _key(tmp_path)
    no_key_reads.clear()
    monkeypatch.setattr(code_files, "problems", lambda: [OPEN])
    with pytest.raises(SigningKeyError, match="code-files-v1"):
        ManifestSigner.load_or_create(path)
    with pytest.raises(SigningKeyError, match="code-files-v1"):
        ManifestSigner.load(path)  # the handover key's way in
    assert no_key_reads == []


def test_a_missing_handover_key_still_says_plug_in_the_stick(door_shut, tmp_path) -> None:
    with pytest.raises(SigningKeyError, match="does not exist"):
        ManifestSigner.load(tmp_path / "usb.key")


def test_with_the_door_shut_keys_work_and_the_check_runs_once(door_shut, tmp_path) -> None:
    a = ManifestSigner.load_or_create(tmp_path / "a.key")
    b = ManifestSigner.load(tmp_path / "a.key")
    ManifestSigner.load_or_create(tmp_path / "b.key")
    assert a.public_key_hex == b.public_key_hex
    assert door_shut == [1]


def test_the_check_is_asked_again_after_a_refusal(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    answers = [[OPEN], []]
    monkeypatch.setattr(code_files, "problems", lambda: answers.pop(0))
    with pytest.raises(SigningKeyError):
        ManifestSigner.load_or_create(tmp_path / "k.key")
    ManifestSigner.load_or_create(tmp_path / "k.key")  # fixed: works without a restart
    assert (tmp_path / "k.key").exists()


# --- the coordinator ------------------------------------------------------------------

def test_the_coordinator_refuses_before_loading_or_making_its_key(door_open,
                                                                  tmp_path) -> None:
    # Old code: create_app() made and loaded the key; only serving refused.
    db = tmp_path / "ledger.sqlite3"
    with pytest.raises(code_files.CodeFilesError) as exc:
        create_app(Settings(database_path=db, operator_token="t" * 32,
                            recheck_release_tick_seconds=0))
    assert "code the coordinator runs (code-files-v1), so it stopped before loading or " \
           "making its signing key" in str(exc.value)
    assert not (tmp_path / "coordinator-signing.key").exists()
    assert not Path(str(db) + ".coordinator.lock").exists()


def test_the_coordinator_logs_why(door_open, tmp_path, caplog) -> None:
    with pytest.raises(code_files.CodeFilesError):
        create_app(Settings(database_path=tmp_path / "l.sqlite3", operator_token="t" * 32,
                            recheck_release_tick_seconds=0))
    assert any(r.getMessage() == "coordinator not started"
               and getattr(r, "rule", "") == "code-files-v1" for r in caplog.records)


def test_the_coordinator_still_starts_with_the_door_shut(door_shut, tmp_path) -> None:
    app = create_app(Settings(database_path=tmp_path / "ledger.sqlite3",
                              operator_token="t" * 32, recheck_release_tick_seconds=0))
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
    assert door_shut == [1]


# --- the key tools --------------------------------------------------------------------

def test_app_signing_prints_the_problem_and_makes_no_key(door_open, tmp_path,
                                                        capsys) -> None:
    # Old code: made a new key and printed its public half.
    path = tmp_path / "coordinator-signing.key"
    assert signing.main(["--key-file", str(path)]) == 2
    out = capsys.readouterr().out
    assert out.startswith("error: other users on this machine can change code")
    assert "public_key" not in out and not path.exists()


def test_make_handover_key_makes_nothing(door_open, tmp_path) -> None:
    # It generates its own key (not through load_or_create), so it checks on its own.
    out = tmp_path / "usb" / "handover.key"
    with pytest.raises(SigningKeyError, match="opening the signing key handover.key"):
        key_rotation.make_handover_key(out, tmp_path / "coordinator-signing.key")
    assert not out.exists() and not out.parent.exists()


def test_make_handover_key_cli_says_error(door_open, tmp_path, capsys) -> None:
    out = tmp_path / "usb" / "handover.key"
    code = key_rotation.main(["make-handover-key", "--out", str(out)])
    assert code == 2 and "code-files-v1" in capsys.readouterr().out
    assert not out.exists()


def test_a_rotation_leaves_the_key_alone(monkeypatch, tmp_path) -> None:
    path = _key(tmp_path)
    before = path.read_bytes()
    monkeypatch.setattr(code_files, "problems", lambda: [OPEN])
    with pytest.raises(SigningKeyError, match="code-files-v1"):
        key_rotation.rotate(path, 1_700_000_000)
    assert path.read_bytes() == before
    assert not key_rotation.pending_path(path).exists()
    assert not key_rotation.history_path(path).exists()


def test_release_keygen_makes_no_key(door_open, tmp_path) -> None:
    out = tmp_path / "usb" / "alice.key"
    with pytest.raises(release.ReleaseError, match="code-files-v1"):
        release.keygen(out, "alice")
    assert not out.exists()


def test_release_sign_signs_nothing(monkeypatch, tmp_path) -> None:
    key = _key(tmp_path, "alice.key")
    called = []
    monkeypatch.setattr(release, "_load_json", lambda *a, **k: {})
    monkeypatch.setattr(release, "check_manifest", lambda m: [])
    monkeypatch.setattr(release, "_add_signature", lambda *a, **k: called.append(1))
    monkeypatch.setattr(code_files, "problems", lambda: [OPEN])
    with pytest.raises(release.ReleaseError, match="code-files-v1"):
        release.sign_release(tmp_path / "release.json", key, "alice")
    assert called == []


def test_a_rewards_report_is_not_signed(monkeypatch, tmp_path, capsys) -> None:
    db = tmp_path / "ledger.sqlite3"
    Ledger(db).close()
    key = _key(tmp_path)
    monkeypatch.setattr(code_files, "problems", lambda: [OPEN])
    out = tmp_path / "report.json"
    code = rewards.main(["report", "--db", str(db), "--since", "0", "--sign",
                         "--key-file", str(key), "--out", str(out)])
    assert code == 2 and "code-files-v1" in capsys.readouterr().err
    assert not out.exists()


# --- the operator token ---------------------------------------------------------------

def test_check_operator_url_refuses_with_the_problems(door_open) -> None:
    with pytest.raises(ValueError) as exc:
        operator_client.check_operator_url("https://coordinator.example")
    text = str(exc.value)
    assert "code the operator tool runs (code-files-v1), so it stopped before sending the " \
           "operator token or hidden tests" in text
    assert "chmod go-w /rig/app/__pycache__" in text


def test_no_operator_client_is_made(door_open) -> None:
    with pytest.raises(ValueError, match="code-files-v1"):
        operator_client.OperatorClient("http://127.0.0.1:8000")


def test_the_url_rules_still_apply_with_the_door_shut(door_shut) -> None:
    assert operator_client.check_operator_url("http://127.0.0.1:8000") \
        == "http://127.0.0.1:8000"
    with pytest.raises(ValueError, match="https"):
        operator_client.check_operator_url("http://coordinator.example")


def test_challenge_pool_issue_sends_nothing(door_open, monkeypatch, tmp_path, no_network,
                                            capsys) -> None:
    monkeypatch.setenv("OPERATOR_TOKEN", "t" * 32)
    code = challenge_pool.main(["issue", "--pool", str(tmp_path / "pool.json"),
                                "--url", "http://127.0.0.1:8000", "--count", "1"])
    assert code == 2 and "code-files-v1" in capsys.readouterr().err
    assert no_network == []


def test_submit_send_sends_nothing(door_open, monkeypatch, tmp_path, no_network,
                                   capsys) -> None:
    monkeypatch.setenv("OPERATOR_TOKEN", "t" * 32)
    jobs = tmp_path / "jobs.jsonl"
    jobs.write_text('{"task_type": "demo:sha256", "payload": "a"}\n')
    code = submit.main(["send", "--file", str(jobs), "--url", "http://127.0.0.1:8000",
                        "--mean-gap", "1"])
    assert code == 2 and "code-files-v1" in capsys.readouterr().err
    assert no_network == []


def test_rehearsal_against_a_url_sends_nothing(door_open, monkeypatch, tmp_path,
                                               no_network, capsys) -> None:
    monkeypatch.setenv("OPERATOR_TOKEN", "t" * 32)
    code = rehearsal.main(["--url", "http://127.0.0.1:8000", "--allow-writes",
                           "--out", str(tmp_path / "r.json")])
    assert code == 2 and "code-files-v1" in capsys.readouterr().err
    assert no_network == []
