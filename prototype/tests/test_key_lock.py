"""`key-lock-v1`: one key rotation at a time, never while a coordinator serves with the key
(app/key_lock.py).

Shown on 0.5.122: `key_rotation rotate` succeeded while a real coordinator served, which
went on serving and signing jobs with the retired key; two overlapping `rotate` runs both
printed "rotated" and one wrote away the other's handover, leaving rigs pinned to the first
key with no signed chain to follow; in another overlap one run crashed on the shared
`<history>.tmp`. And two workers on one rig swapping the same pinned key at once crashed
on the shared `<pin>.tmp`.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import key_lock, key_rotation, secret_file
from app.config import Settings
from app.key_lock import KeyBusy
from app.key_rotation import follow_chain, history_path, pending_path, rotate
from app.main import create_app
from app.signing import ManifestSigner, SigningKeyError

PROTOTYPE = Path(__file__).resolve().parents[1]
OPERATOR = "the-real-operator-token-0123456789"
OP = {"X-Operator-Token": OPERATOR}
BASE = "http://127.0.0.1:8000"
T0 = 1_800_000_000
needs_posix = pytest.mark.skipif(os.name != "posix", reason="advisory locks are POSIX only")


def settings(folder: Path, key: Path | None = None) -> Settings:
    return Settings(database_path=folder / "db.sqlite3", operator_token=OPERATOR,
                    rate_limit_per_minute=10_000, recheck_release_tick_seconds=0,
                    signing_key_path=key)


def key_of(folder: Path) -> Path:
    return folder / "coordinator-signing.key"


def started(folder: Path, key: Path | None = None) -> TestClient:
    """A coordinator with its start-up step run (what uvicorn does)."""
    client = TestClient(create_app(settings(folder, key)), base_url=BASE)
    client.__enter__()
    return client


def snapshot(key: Path) -> tuple[bytes, bytes | None, bool]:
    hist = history_path(key)
    return (key.read_bytes(), hist.read_bytes() if hist.exists() else None,
            pending_path(key).exists())


def new_key(folder: Path) -> Path:
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    ManifestSigner.load_or_create(key_of(folder))
    return key_of(folder)


def hold_in_child(key: Path, how: str, note: bytes | None = None) -> subprocess.Popen[str]:
    """Another process holding the key's lock: `serving` (a coordinator) or `rotating`."""
    take = (f"held = key_lock.serving({str(key)!r}); fd = held._fd\n" if how == "serving" else
            f"cm = key_lock.rotating({str(key)!r}); cm.__enter__()\n"
            f"fd = int(sorted(os.listdir('/proc/self/fd'), key=int)[-1])\n")
    code = ("import os, sys, time\nfrom app import key_lock\n" + take
            + (f"os.ftruncate(fd, 0); os.pwrite(fd, {note!r}, 0)\n" if note is not None else "")
            + "print('held', flush=True)\ntime.sleep(120)\n")
    child = subprocess.Popen([sys.executable, "-c", code], cwd=PROTOTYPE, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert child.stdout is not None
    assert child.stdout.readline().strip() == "held", child.stderr.read() if child.stderr else ""
    return child


def stop(child: subprocess.Popen[str], sig: int = signal.SIGTERM) -> None:
    child.send_signal(sig)
    child.wait(timeout=30)


# -- rotate while a coordinator serves -----------------------------------------------------
@needs_posix
def test_rotate_refuses_while_a_coordinator_serves_and_changes_nothing(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    client = started(folder)
    key = key_of(folder)
    served = client.get("/v1/coordinator/key").json()["public_key"]
    before = snapshot(key)
    try:
        with pytest.raises(KeyBusy) as caught:
            rotate(key, T0)
        message = str(caught.value)
        assert f"a coordinator is running with this signing key (process {os.getpid()}, " \
               "started " in message
        assert "Stop it first, then rotate" in message
        assert "Nothing was changed." in message
        assert snapshot(key) == before  # no new key, no handover, no .next
        assert isinstance(caught.value, SigningKeyError)  # the CLI prints it as one line
        # The coordinator still serves (and signs with) the one key on disk.
        assert ManifestSigner.load(key).public_key_hex == served
    finally:
        client.__exit__(None, None, None)
    # Once it stops, the rotation goes through.
    entry = rotate(key, T0)
    assert entry["old_public_key"] == served


@needs_posix
def test_cli_rotate_while_a_coordinator_serves_is_one_line_and_exit_2(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    key = new_key(tmp_path / "data")
    child = hold_in_child(key, "serving")
    try:
        before = snapshot(key)
        assert key_rotation.main(["rotate", "--key-file", str(key)]) == 2
        out = capsys.readouterr().out
        assert out.startswith("error: a coordinator is running with this signing key "
                              f"(process {child.pid}, started ")
        assert "Traceback" not in out and len(out.strip().splitlines()) == 1
        assert snapshot(key) == before
    finally:
        stop(child)


@needs_posix
def test_coordinator_health_shows_the_key_lock(tmp_path: Path) -> None:
    client = started(tmp_path / "data")
    try:
        health = client.get("/v1/operator/health", headers=OP).json()
        assert health["signing_key_lock"]["rule"] == "key-lock-v1"
        assert health["signing_key_lock"]["held"] is True
        assert "refuses while this coordinator runs" in health["signing_key_lock"]["note"]
        assert "signing_key_lock" not in client.get("/health").json()
    finally:
        client.__exit__(None, None, None)
    # Without the start-up step nothing is held, and it says so.
    bare = TestClient(create_app(settings(tmp_path / "data")), base_url=BASE)
    health = bare.get("/v1/operator/health", headers=OP).json()
    assert health["signing_key_lock"]["held"] is False
    assert "start-up step didn't run" in health["signing_key_lock"]["note"]
    # A lock that was given back says so (health never claims a lock it doesn't hold).
    lock = key_lock.serving(key_of(tmp_path / "data"))
    assert lock.describe()["held"] is True
    lock.release()
    assert lock.describe() == {"rule": "key-lock-v1", "held": False, "note": "lock released"}
    rotate(key_of(tmp_path / "data"), T0)  # and really is free


@needs_posix
def test_two_coordinators_on_one_key_still_start(tmp_path: Path) -> None:
    key = new_key(tmp_path / "keys")
    first = started(tmp_path / "one", key)
    try:
        second = started(tmp_path / "two", key)  # shared lock: no refusal
        try:
            with pytest.raises(KeyBusy):
                rotate(key, T0)
        finally:
            second.__exit__(None, None, None)
        with pytest.raises(KeyBusy):  # still one serving
            rotate(key, T0)
    finally:
        first.__exit__(None, None, None)
    rotate(key, T0)


# -- two rotations at once -------------------------------------------------------------------
@needs_posix
def test_second_rotate_refuses_while_one_runs(tmp_path: Path) -> None:
    key = new_key(tmp_path / "data")
    child = hold_in_child(key, "rotating")
    try:
        before = snapshot(key)
        with pytest.raises(KeyBusy) as caught:
            rotate(key, T0)
        assert f"another key rotation is running on this signing key (process {child.pid}, " \
               in str(caught.value)
        assert "Nothing was changed." in str(caught.value)
        assert snapshot(key) == before
    finally:
        stop(child)


@needs_posix
def test_rotate_slipped_between_read_and_write_is_refused_and_no_handover_is_lost(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The 0.5.122 loss, made exact: a second `rotate` (a real process) starts after the first
    read the history and wrote its new key, before it saves the history. Before, the second
    deleted the first's pending key or wrote a history without handover #1."""
    key = new_key(tmp_path / "data")
    k0 = ManifestSigner.load(key).public_key_hex
    seen: list[subprocess.CompletedProcess[str]] = []
    real = key_rotation._write_history

    def write_with_a_second_rotate(path: Path, rotations: list) -> None:  # type: ignore[type-arg]
        seen.append(subprocess.run(
            [sys.executable, "-m", "app.key_rotation", "rotate", "--key-file", str(key)],
            cwd=PROTOTYPE, capture_output=True, text=True, timeout=60, check=False))
        real(path, rotations)

    monkeypatch.setattr(key_rotation, "_write_history", write_with_a_second_rotate)
    entry = rotate(key, T0)
    assert seen and seen[0].returncode == 2
    assert seen[0].stdout.startswith("error: another key rotation is running")
    history = key_rotation.load_history(history_path(key))
    assert [h["sequence"] for h in history] == [1]
    assert history[0]["old_public_key"] == k0
    assert history[0]["new_public_key"] == entry["new_public_key"]
    assert ManifestSigner.load(key).public_key_hex == entry["new_public_key"]
    assert not pending_path(key).exists()
    # A rig pinned to the first key can follow to the key now on disk.
    assert follow_chain(history, k0, entry["new_public_key"])[-1] == entry["new_public_key"]


@needs_posix
def test_real_overlapping_rotate_processes_one_wins_one_refuses(tmp_path: Path) -> None:
    """Two real CLI runs, the first slowed while writing its history (a slow disk)."""
    key = new_key(tmp_path / "data")
    k0 = ManifestSigner.load(key).public_key_hex
    slow = ("import sys, time\nfrom app import key_rotation as k\no = k._write_history\n"
            "def slow(*a):\n    print('writing', flush=True); time.sleep(1.5); o(*a)\n"
            "k._write_history = slow\n"
            f"raise SystemExit(k.main(['rotate', '--key-file', {str(key)!r}]))\n")
    first = subprocess.Popen([sys.executable, "-c", slow], cwd=PROTOTYPE, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert first.stdout is not None and first.stdout.readline().strip() == "writing"
    second = subprocess.run([sys.executable, "-m", "app.key_rotation", "rotate",
                             "--key-file", str(key)], cwd=PROTOTYPE, capture_output=True,
                            text=True, timeout=60, check=False)
    out_first, err_first = first.communicate(timeout=60)
    assert first.returncode == 0, err_first
    assert second.returncode == 2 and "another key rotation is running" in second.stdout
    assert "Traceback" not in second.stdout + second.stderr + err_first
    history = key_rotation.load_history(history_path(key))
    assert len(history) == 1 and history[0]["old_public_key"] == k0
    new = ManifestSigner.load(key)
    assert history[0]["new_public_key"] == new.public_key_hex
    assert f"public_key  {new.public_key_hex}" in out_first  # the key it printed is the real one
    assert sorted(p.name for p in key.parent.iterdir()) == sorted(
        [key.name, history_path(key).name, key_lock.lock_path(key).name])


# -- a coordinator starting during a rotation -----------------------------------------------
@needs_posix
def test_coordinator_refuses_to_start_during_a_rotation(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    key = new_key(folder)
    child = hold_in_child(key, "rotating")
    try:
        client = TestClient(create_app(settings(folder)), base_url=BASE)
        with pytest.raises(KeyBusy) as caught:
            client.__enter__()
        assert f"a key rotation is running on this signing key (process {child.pid}, " \
               in str(caught.value)
        assert "then start the coordinator again" in str(caught.value)
    finally:
        stop(child)
    # The ledger lock it took first was released: the next start works.
    again = started(folder)
    again.__exit__(None, None, None)


@needs_posix
def test_coordinator_whose_key_changed_while_starting_refuses(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    app = create_app(settings(folder))  # loads K0 (what `uvicorn` does at import)
    rotate(key_of(folder), T0)  # a rotation runs before the start-up step takes the lock
    client = TestClient(app, base_url=BASE)
    with pytest.raises(KeyBusy) as caught:
        client.__enter__()
    assert "the signing key changed while the coordinator was starting" in str(caught.value)
    # Nothing left held: rotating again and starting fresh both work.
    rotate(key_of(folder), T0 + 1)
    fresh = started(folder)
    try:
        info = fresh.get("/v1/coordinator/key").json()
        assert info["public_key"] == ManifestSigner.load(key_of(folder)).public_key_hex
        assert len(info["rotations"]) == 2
    finally:
        fresh.__exit__(None, None, None)


# -- the lock itself -------------------------------------------------------------------------
@needs_posix
def test_lock_is_freed_when_the_holder_is_killed(tmp_path: Path) -> None:
    key = new_key(tmp_path / "data")
    child = hold_in_child(key, "serving")
    stop(child, signal.SIGKILL)
    rotate(key, T0)  # no stale lock to clean up


@needs_posix
def test_lock_file_is_owner_only_and_never_a_planted_link(tmp_path: Path) -> None:
    key = new_key(tmp_path / "data")
    rotate(key, T0)
    lock = key_lock.lock_path(key)
    assert stat.S_IMODE(lock.stat().st_mode) == 0o600
    lock.unlink()
    target = tmp_path / "victim.txt"
    target.write_text("keep me")
    lock.symlink_to(target)
    with pytest.raises(secret_file.UnsafeFileError):
        rotate(key, T0 + 1)
    assert target.read_text() == "keep me"
    assert key_rotation.main(["rotate", "--key-file", str(key)]) == 2  # one line, no traceback
    lock.unlink()
    lock.write_text("")
    os.chmod(lock, 0o666)
    with pytest.raises(secret_file.UnsafeFileError):
        rotate(key, T0 + 1)
    assert len(key_rotation.load_history(history_path(key))) == 1


@needs_posix
def test_only_a_strict_note_is_ever_printed(tmp_path: Path) -> None:
    key = new_key(tmp_path / "data")
    child = hold_in_child(key, "serving", note=b"\x1b[2J\x1b]0;owned\x07 pid=1 role=rotate\n")
    try:
        with pytest.raises(KeyBusy) as caught:
            rotate(key, T0)
        message = str(caught.value)
        assert "\x1b" not in message and "owned" not in message and "(process" not in message
        assert message.startswith("a coordinator is running with this signing key.")
    finally:
        stop(child)


def test_note_pattern_is_strict() -> None:
    good = "pid=42 since=2026-12-05T10:00:00Z role=rotate\n"
    assert key_lock._NOTE.fullmatch(good)
    for bad in (good.replace("rotate", "admin"), good + "x", good.replace("42", "4a"),
                "pid=42 since=2026-12-05T10:00:00Z\n", good.replace("\n", "\n\n")):
        assert not key_lock._NOTE.fullmatch(bad), bad


# -- temporary files -------------------------------------------------------------------------
def test_history_write_cleans_up_its_temporary_file_on_failure(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = new_key(tmp_path / "data")
    rotate(key, T0)
    before = snapshot(key)

    def broken(*_a: object, **_k: object) -> None:
        raise OSError("disk full")
    monkeypatch.setattr(key_rotation.json, "dump", broken)
    with pytest.raises(OSError):
        key_rotation._write_history(history_path(key), [])
    assert snapshot(key) == before
    assert not [p for p in key.parent.iterdir() if p.name.endswith(".tmp")]


def test_history_temporary_files_have_names_of_their_own(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    names: list[str] = []
    real = os.replace

    def spy(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        names.append(Path(src).name)
        real(src, dst)
    monkeypatch.setattr(key_rotation.os, "replace", spy)
    path = tmp_path / "h.json"
    key_rotation._write_history(path, [])
    key_rotation._write_history(path, [])
    assert len(set(names)) == 2 and all(n != "h.json.tmp" for n in names)
    assert json.loads(path.read_text())["rotations"] == []


@needs_posix
def test_two_workers_swapping_one_pinned_key_at_once_never_crash(tmp_path: Path) -> None:
    """Two workers on one rig (one per card) following the same handover at the same moment.
    On 0.5.122, 260 of 600 such swaps crashed with FileNotFoundError / FileExistsError."""
    folder = tmp_path / "data"
    folder.mkdir(mode=0o700)
    pin = folder / "coordinator.pub"
    code = ("import sys\nfrom app import secret_file\nbad = 0\n"
            "for i in range(300):\n    try:\n"
            "        secret_file.replace(sys.argv[1], (sys.argv[2] * 64 + '\\n').encode(), "
            "'pinned key')\n"
            "    except Exception as e:\n        bad += 1\nprint(bad)\n")
    runs = [subprocess.Popen([sys.executable, "-c", code, str(pin), letter], cwd=PROTOTYPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for letter in "ab"]
    results = [r.communicate(timeout=120) for r in runs]
    assert [out.strip() for out, _ in results] == ["0", "0"], results
    assert pin.read_text() in ("a" * 64 + "\n", "b" * 64 + "\n")  # always whole
    assert sorted(p.name for p in folder.iterdir()) == ["coordinator.pub"]
    assert stat.S_IMODE(pin.stat().st_mode) == 0o600


def test_pinned_key_swap_cleans_up_when_the_swap_fails(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "data"
    folder.mkdir(mode=0o700)
    pin = folder / "coordinator.pub"
    secret_file.replace(pin, b"old\n", "pinned key")

    def broken(*_a: object) -> None:
        raise OSError("disk gone")
    monkeypatch.setattr(secret_file.os, "replace", broken)
    with pytest.raises(OSError):
        secret_file.replace(pin, b"new\n", "pinned key")
    assert pin.read_bytes() == b"old\n"
    assert sorted(p.name for p in folder.iterdir()) == ["coordinator.pub"]


# -- a real uvicorn ---------------------------------------------------------------------------
def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@needs_posix
def test_real_uvicorn_rotate_refused_while_serving_then_works_after_stop(
        tmp_path: Path) -> None:
    import httpx

    port = _free_port()
    env = {k: v for k, v in os.environ.items()
           if k not in ("DATABASE_PATH", "OPERATOR_TOKEN", "WEB_CONCURRENCY",
                        "COORDINATOR_SIGNING_KEY_FILE")}
    env.update(DATABASE_PATH=str(tmp_path / "data" / "db.sqlite3"), OPERATOR_TOKEN=OPERATOR,
               PYTHONPATH=str(PROTOTYPE))
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host",
                               "127.0.0.1", "--port", str(port), "--no-access-log"],
                              cwd=tmp_path, env=env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                if httpx.get(base + "/health", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            assert time.monotonic() < deadline, "coordinator never came up"
            time.sleep(0.2)
        served = httpx.get(base + "/v1/coordinator/key").json()["public_key"]
        run = subprocess.run([sys.executable, "-m", "app.key_rotation", "rotate"],
                             cwd=tmp_path, env=env, capture_output=True, text=True,
                             timeout=60, check=False)
        assert run.returncode == 2
        assert f"a coordinator is running with this signing key (process {server.pid}, " \
               in run.stdout
        # A job queued now is signed by the key on disk, which is still the served one.
        job = httpx.post(base + "/v1/jobs", headers=OP, json={
            "task_type": "demo:sha256", "payload": "hello", "ttl_seconds": 300}).json()
        assert job["signature"]
        key = key_of(tmp_path / "data")
        assert ManifestSigner.load(key).public_key_hex == served
        assert not history_path(key).exists()
    finally:
        server.send_signal(signal.SIGTERM)
        server.wait(timeout=30)
    run = subprocess.run([sys.executable, "-m", "app.key_rotation", "rotate"], cwd=tmp_path,
                         env=env, capture_output=True, text=True, timeout=60, check=False)
    assert run.returncode == 0, run.stdout + run.stderr
    assert run.stdout.startswith("rotated ")
