"""`worker-lock-v1`: one worker process per rig key on a machine (code audit seventy-sixth
pass, 0.5.148).

Shown on 0.5.147 with a real uvicorn coordinator, the real worker and a fake llama-cli that
logs each run: two runs of the same rig started together (cron firing while the last run is
still busy) both took AI jobs and put two llama-cli runs on card 0 at the same moment. The
last test here is that run, kept as a test.
"""
from __future__ import annotations

import itertools
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

import demo_worker
from app import secret_file, worker_lock
from app.signing import ManifestSigner
from tests.test_worker_guard import GOOD_KEY, SNEAKY, printable

PROTOTYPE = Path(__file__).resolve().parents[1]
posix_only = pytest.mark.skipif(worker_lock.fcntl is None, reason="no advisory locks here")


def hold_in_child(key_file: Path) -> subprocess.Popen[str]:
    """Another process that takes the lock the real way and keeps it until stopped."""
    child = subprocess.Popen(
        [sys.executable, "-c",
         ("import sys, time\nfrom app import worker_lock\n"
          f"worker_lock.take({str(key_file)!r})\nprint('held', flush=True)\ntime.sleep(60)\n")],
        cwd=PROTOTYPE, env={**os.environ, "PYTHONPATH": str(PROTOTYPE)},
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert child.stdout is not None
    line = child.stdout.readline()
    assert line == "held\n", (line, child.stderr.read() if child.poll() is not None else "")
    return child


def stop(child: subprocess.Popen[str], sig: int = signal.SIGTERM) -> None:
    if child.poll() is None:
        child.send_signal(sig)
    child.communicate(timeout=30)


# --- the lock itself ---------------------------------------------------------------------

@posix_only
def test_a_second_process_with_the_same_key_is_refused_and_named(tmp_path: Path) -> None:
    key_file = tmp_path / "data" / "worker-rig-a.key"
    child = hold_in_child(key_file)
    try:
        with pytest.raises(worker_lock.WorkerBusy) as err:
            worker_lock.take(key_file)
        message = str(err.value)
        assert f"(process {child.pid}, started " in message
        assert "Nothing was done" in message and "worker-lock-v1" in message
        assert printable(message)
    finally:
        stop(child)


@posix_only
def test_the_same_process_twice_is_refused_too(tmp_path: Path) -> None:
    # Two workers started from one Python (a test, a wrapper script) are still two workers.
    key_file = tmp_path / "worker.key"
    fd = worker_lock.take(key_file)
    try:
        with pytest.raises(worker_lock.WorkerBusy):
            worker_lock.take(key_file)
    finally:
        worker_lock.release(fd)
    worker_lock.release(worker_lock.take(key_file))  # free again afterwards


@posix_only
def test_different_keys_do_not_block_each_other(tmp_path: Path) -> None:
    # Two cards, two rigs, each with its own key: both run.
    a = worker_lock.take(tmp_path / "worker-rig-gpu0.key")
    b = worker_lock.take(tmp_path / "worker-rig-gpu1.key")
    worker_lock.release(a)
    worker_lock.release(b)


@posix_only
@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGKILL])
def test_the_lock_is_freed_when_the_holder_ends_even_by_kill_9(tmp_path: Path, sig: int) -> None:
    key_file = tmp_path / "worker.key"
    child = hold_in_child(key_file)
    stop(child, sig)
    worker_lock.release(worker_lock.take(key_file))


@posix_only
def test_lock_file_and_new_folder_are_owner_only(tmp_path: Path) -> None:
    key_file = tmp_path / "fresh" / "worker.key"
    with worker_lock.hold(key_file):
        assert stat.S_IMODE(os.stat(key_file.parent).st_mode) == 0o700
        lock = worker_lock.lock_path(key_file)
        assert lock.name == "worker.key.lock"
        assert stat.S_IMODE(os.stat(lock).st_mode) == 0o600
        assert lock.read_text().startswith(f"pid={os.getpid()} since=")
    assert not key_file.exists()  # the lock never makes or touches the key itself


@posix_only
def test_the_lock_is_not_passed_to_child_programs(tmp_path: Path) -> None:
    # llama-cli must never hold the rig's lock (a leftover one would lock the rig out).
    fd = worker_lock.take(tmp_path / "worker.key")
    try:
        import fcntl
        assert fcntl.fcntl(fd, fcntl.F_GETFD) & fcntl.FD_CLOEXEC
        fds = subprocess.run([sys.executable, "-c", "import os; print(os.listdir('/proc/self/fd'))"],
                             capture_output=True, text=True, check=True, close_fds=False).stdout
        assert f"'{fd}'" not in fds
    finally:
        worker_lock.release(fd)


@posix_only
def test_a_planted_link_is_refused_and_its_target_left_alone(tmp_path: Path) -> None:
    target = tmp_path / "precious.txt"
    target.write_text("keep me")
    key_file = tmp_path / "worker.key"
    worker_lock.lock_path(key_file).symlink_to(target)
    with pytest.raises(secret_file.UnsafeFileError, match="not a link"):
        worker_lock.take(key_file)
    assert target.read_text() == "keep me"


@posix_only
def test_a_lock_file_others_can_change_or_a_pipe_is_refused(tmp_path: Path) -> None:
    key_file = tmp_path / "worker.key"
    lock = worker_lock.lock_path(key_file)
    lock.write_text("")
    lock.chmod(0o666)
    with pytest.raises(secret_file.UnsafeFileError, match="changed by other users"):
        worker_lock.take(key_file)
    lock.unlink()
    os.mkfifo(lock, 0o600)
    with pytest.raises(secret_file.UnsafeFileError, match="not a regular file"):
        worker_lock.take(key_file)  # and it doesn't hang


@posix_only
def test_a_folder_others_can_change_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(0o777)
    with pytest.raises(secret_file.UnsafeFileError, match="chmod 700"):
        worker_lock.take(folder / "worker.key")
    assert not worker_lock.lock_path(folder / "worker.key").exists()


@posix_only
def test_a_strange_note_in_the_lock_file_is_never_printed(tmp_path: Path) -> None:
    key_file = tmp_path / "worker.key"
    lock = worker_lock.lock_path(key_file)
    child = hold_in_child(key_file)
    try:
        lock.write_text(SNEAKY + " pid=1 since=2026-01-01T00:00:00Z")
        with pytest.raises(worker_lock.WorkerBusy) as err:
            worker_lock.take(key_file)
        assert "(process" not in str(err.value) and printable(str(err.value))
    finally:
        stop(child)


def finished_pid() -> int:
    """The process id of a program that has already ended (and been waited for)."""
    done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"],
                          capture_output=True, text=True, check=True)
    return int(done.stdout)


def hold_without_note(lock: Path) -> int:
    """Take the lock on a second open of the file, the way a winner holds it in the gap
    between locking and writing its note. (`flock` locks belong to one open file, so this
    blocks `take` even from this process.)"""
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    worker_lock.fcntl.flock(fd, worker_lock.fcntl.LOCK_EX | worker_lock.fcntl.LOCK_NB)
    return fd


@posix_only
def test_a_note_left_by_a_finished_run_is_never_shown_as_the_holder(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """CI, 0.5.150: the last run's note stays in the file until the next winner rewrites it,
    so a refused run could name a process that had already ended (holder-note-v1)."""
    key_file = tmp_path / "worker.key"
    lock = worker_lock.lock_path(key_file)
    gone = finished_pid()
    lock.write_text(f"pid={gone} since=2026-01-01T00:00:00Z\n")
    lock.chmod(0o600)
    monkeypatch.setattr(worker_lock, "NOTE_WAIT", 0.2, raising=False)
    fd = hold_without_note(lock)
    try:
        with pytest.raises(worker_lock.WorkerBusy) as err:
            worker_lock.take(key_file)
        assert f"process {gone}" not in str(err.value)
        assert "already running on this machine. Nothing was done" in str(err.value)
    finally:
        os.close(fd)


@posix_only
def test_plain_text_around_a_real_note_is_never_shown(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only a note that is exactly `pid=N since=T` is shown, even when N is a live process.
    (The strange-note test above is stopped earlier, because its text isn't ASCII.)"""
    key_file = tmp_path / "worker.key"
    lock = worker_lock.lock_path(key_file)
    lock.write_text(f"run rm -rf ~ now\npid={os.getpid()} since=2026-01-01T00:00:00Z\n")
    lock.chmod(0o600)
    monkeypatch.setattr(worker_lock, "NOTE_WAIT", 0.2, raising=False)
    fd = hold_without_note(lock)
    try:
        with pytest.raises(worker_lock.WorkerBusy) as err:
            worker_lock.take(key_file)
        assert "(process" not in str(err.value) and "rm -rf" not in str(err.value)
    finally:
        os.close(fd)


@posix_only
def test_a_holder_that_writes_its_note_a_moment_late_is_still_named(tmp_path: Path) -> None:
    """CI, 0.5.150: a run refused in the gap between the winner locking and writing its note
    read an empty file and named nobody (holder-note-v1)."""
    import threading
    key_file = tmp_path / "worker.key"
    lock = worker_lock.lock_path(key_file)
    fd = hold_without_note(lock)
    writer = threading.Timer(0.2, worker_lock.write_note, args=(fd,))
    writer.start()
    try:
        with pytest.raises(worker_lock.WorkerBusy) as err:
            worker_lock.take(key_file)
        assert f"already running on this machine (process {os.getpid()}, started " \
            in str(err.value)
    finally:
        writer.join()
        os.close(fd)


# --- the worker --------------------------------------------------------------------------

def run_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
               capsys: pytest.CaptureFixture[str], on_claim: Any = None) -> tuple[Any, str, list[str]]:
    """demo_worker.main() against a fake coordinator with an empty queue. Returns the exit
    code (None for a normal return), all output and the paths it asked for."""
    key_file = tmp_path / "data" / "worker-rig-a.key"
    key_file.parent.mkdir(mode=0o700, exist_ok=True)
    if not key_file.exists():
        key_file.write_text(GOOD_KEY + "\n")
        key_file.chmod(0o600)
    signer = ManifestSigner.load_or_create(tmp_path / "coordinator.key")
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        if request.url.path == "/v1/workers/register":
            return httpx.Response(200, json={"worker_id": "rig-a"})
        if on_claim is not None:
            on_claim()
        return httpx.Response(404, json={"detail": "No queued jobs"})

    real_client = httpx.Client
    monkeypatch.setattr(demo_worker.httpx, "Client", lambda **kw: real_client(
        transport=httpx.MockTransport(handler), **kw))
    monkeypatch.chdir(tmp_path)
    code = None
    try:
        demo_worker.main(["--url", "https://coord.test", "--worker-id", "rig-a",
                          "--coordinator-key", signer.public_key_hex])
    except SystemExit as stopped:
        code = stopped.code
    out = capsys.readouterr()
    return code, out.out + out.err, asked


@posix_only
def test_a_second_worker_stops_before_contacting_the_coordinator(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    child = hold_in_child(tmp_path / "data" / "worker-rig-a.key")
    try:
        code, out, asked = run_worker(tmp_path, monkeypatch, capsys)
    finally:
        stop(child)
    assert code == worker_lock.BUSY_EXIT == 2
    assert f"another worker with this key is already running on this machine (process " \
           f"{child.pid}" in out
    assert asked == []  # no key sent, no job taken, nothing pinned
    assert not (tmp_path / "data" / "coordinator.pub").exists()


@posix_only
def test_the_worker_holds_the_lock_while_it_works_and_frees_it_after(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    key_file = tmp_path / "data" / "worker-rig-a.key"
    seen: list[bool] = []

    def while_claiming() -> None:
        try:
            worker_lock.release(worker_lock.take(key_file))
            seen.append(False)
        except worker_lock.WorkerBusy:
            seen.append(True)

    code, out, _asked = run_worker(tmp_path, monkeypatch, capsys, while_claiming)
    assert code is None and "No queued jobs." in out
    assert seen == [True]  # held while it asked for work
    worker_lock.release(worker_lock.take(key_file))  # and free once it stopped


@posix_only
def test_an_unsafe_lock_file_stops_the_worker_with_a_plain_message(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "data").mkdir(mode=0o700)
    (tmp_path / "data" / "worker-rig-a.key.lock").symlink_to(tmp_path / "elsewhere")
    code, _out, asked = run_worker(tmp_path, monkeypatch, capsys)
    assert isinstance(code, str) and code.startswith("Stopped: the worker lock file")
    assert asked == [] and not (tmp_path / "elsewhere").exists()


# --- the reproduction: two real runs of one rig, real coordinator, fake llama-cli ----------

@posix_only
def test_two_real_runs_of_one_rig_never_put_two_ai_jobs_on_the_card(tmp_path: Path) -> None:
    work = tmp_path
    (work / "data").mkdir(mode=0o700)
    log = work / "llama.log"
    fake = work / "llama-cli"
    fake.write_text(f"""#!{sys.executable}
import os, time
held = any(os.readlink(f"/proc/self/fd/{{n}}").endswith(".key.lock")
           for n in os.listdir("/proc/self/fd") if os.path.islink(f"/proc/self/fd/{{n}}"))
with open({str(log)!r}, "a") as f:
    f.write(f"start {{os.getpid()}} {{time.monotonic():.3f}} lock={{held}}\\n")
time.sleep(1.5)
with open({str(log)!r}, "a") as f:
    f.write(f"end {{os.getpid()}} {{time.monotonic():.3f}}\\n")
print("The Salty Gull", flush=True)
""")
    fake.chmod(0o700)
    model = work / "tiny.gguf"
    model.write_bytes(b"GGUF fake weights")
    registry = work / "registry.json"
    registry.write_text(json.dumps({"models": [{
        "model_id": "tiny", "file_name": "tiny.gguf", "source_url": "https://example.invalid/t",
        "license": "Apache-2.0", "sha256": None, "size_bytes": None, "min_vram_mb": 1}]}))
    token = "op-" + "x" * 40
    env = {k: v for k, v in os.environ.items()
           if k not in ("DATABASE_PATH", "OPERATOR_TOKEN", "WEB_CONCURRENCY")}
    env.update(DATABASE_PATH=str(work / "data" / "db.sqlite3"), OPERATOR_TOKEN=token,
               PYTHONPATH=str(PROTOTYPE), MODEL_REGISTRY=str(registry), MODEL_DIR=str(work),
               LLAMA_CLI=str(fake), LLM_VK_DEVICE="0")
    subprocess.run([sys.executable, "-c", ("from pathlib import Path; from app import "
                    f"model_registry; model_registry.pin('tiny', Path({str(model)!r}))")],
                   cwd=work, env=env, check=True, capture_output=True)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    url = f"http://127.0.0.1:{port}"
    coordinator = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port",
         str(port), "--no-access-log", "--no-proxy-headers"], cwd=work, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    workers: list[subprocess.Popen[str]] = []
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                if httpx.get(url + "/health", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            assert time.monotonic() < deadline, "coordinator never came up"
            time.sleep(0.2)
        for i in range(3):
            r = httpx.post(url + "/v1/jobs", headers={"X-Operator-Token": token}, json={
                "task_type": "llm:generate", "payload": json.dumps({
                    "model_id": "tiny", "prompt": f"Name boat {i}.", "max_tokens": 16,
                    "seed": 7, "timeout_s": 30})}, timeout=10)
            assert r.status_code == 200, r.text
        code = subprocess.run(
            [sys.executable, "-m", "app.workers", "--db", env["DATABASE_PATH"], "enroll",
             "--owner", "alice"], cwd=work, env=env, check=True, capture_output=True,
            text=True).stdout.strip()
        worker = [sys.executable, str(PROTOTYPE / "demo_worker.py"), "--url", url,
                  "--worker-id", "rig-a"]
        first = subprocess.run(worker + ["--once"], cwd=work,  # code in env: cmdline-secret-v1
                               env={**env, "BNH_ENROLLMENT_CODE": code}, capture_output=True,
                               text=True, timeout=60, check=False)
        assert first.returncode == 0, first.stdout + first.stderr
        # The same rig twice at once: cron fires while the last run is still busy.
        workers = [subprocess.Popen(worker, cwd=work, env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True) for _ in range(2)]
        results = [(w.pid, *w.communicate(timeout=120), w.returncode) for w in workers]
    finally:
        for w in workers:
            if w.poll() is None:
                w.kill()
                w.communicate()
        coordinator.send_signal(signal.SIGTERM)
        coordinator.wait(timeout=30)
    codes = sorted(rc for _, _, _, rc in results)
    assert codes == [0, 2], results
    refused = next(out for _, out, _, rc in results if rc == 2)
    winner = next(pid for pid, _, _, rc in results if rc == 0)
    assert f"already running on this machine (process {winner}, started " in refused
    runs: dict[str, list[float]] = {}
    for line in log.read_text().splitlines():
        kind, pid, at = line.split()[:3]
        runs.setdefault(pid, []).append(float(at))
        if kind == "start":
            assert line.endswith("lock=False"), line  # llama-cli never holds the rig's lock
    spans = sorted(runs.values())
    assert len(spans) == 3  # every job was done (one by the enrolment run, two by the winner)
    for (_, end), (start, _) in itertools.pairwise(spans):
        assert start >= end, spans  # never two llama-cli runs on the card at once
