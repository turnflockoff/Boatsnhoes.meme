"""`card-lock-v1`: one AI-job worker per GPU card on a machine (code audit seventy-seventh
pass, 0.5.149).

`worker-lock-v1` (0.5.148) stopped the same rig key running twice. Shown on 0.5.148 with a
real uvicorn coordinator, two real workers with *different* keys and a fake llama-cli that
logs each run: both set to `LLM_VK_DEVICE=0` (or both unset) took AI jobs and two llama-cli
runs were on the card at the same moment. The last tests here are that run, kept as tests.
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
from app import card_lock, secret_file
from tests.test_worker_guard import SNEAKY, printable
from tests.test_worker_lock import run_worker

PROTOTYPE = Path(__file__).resolve().parents[1]
posix_only = pytest.mark.skipif(card_lock.fcntl is None, reason="no advisory locks here")


def hold_in_child(where: Path, card: int | None) -> subprocess.Popen[str]:
    """Another process that takes a card lock the real way and keeps it until stopped."""
    child = subprocess.Popen(
        [sys.executable, "-c",
         ("import sys, time\nfrom pathlib import Path\nfrom app import card_lock\n"
          f"card_lock.take({card!r}, where=Path({str(where)!r}))\n"
          "print('held', flush=True)\ntime.sleep(60)\n")],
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


def free(where: Path, card: int | None) -> None:
    card_lock.release(card_lock.take(card, where=where))


# --- the lock itself ---------------------------------------------------------------------

@posix_only
def test_a_second_rig_on_the_same_card_is_refused_and_named(tmp_path: Path) -> None:
    child = hold_in_child(tmp_path, 0)
    try:
        with pytest.raises(card_lock.CardBusy) as err:
            card_lock.take(0, where=tmp_path)
        message = str(err.value)
        assert f"already using card 0 (process {child.pid}, started " in message
        assert "Nothing was done" in message and "LLM_VK_DEVICE=1" in message
        assert card_lock.RULE in message and printable(message)
    finally:
        stop(child)
    free(tmp_path, 0)  # and free once it ended


@posix_only
def test_rigs_on_different_cards_do_not_block_each_other(tmp_path: Path) -> None:
    child = hold_in_child(tmp_path, 0)
    try:
        free(tmp_path, 1)
        a = card_lock.take(1, where=tmp_path)
        b = card_lock.take(2, where=tmp_path)
        card_lock.release(a)
        card_lock.release(b)
    finally:
        stop(child)


@posix_only
def test_the_same_process_twice_on_one_card_is_refused_too(tmp_path: Path) -> None:
    fds = card_lock.take(3, where=tmp_path)
    try:
        with pytest.raises(card_lock.CardBusy, match="card 3"):
            card_lock.take(3, where=tmp_path)
    finally:
        card_lock.release(fds)
    free(tmp_path, 3)


@posix_only
@pytest.mark.parametrize("card", [0, 1])
def test_a_rig_with_no_card_set_blocks_every_card_rig(tmp_path: Path, card: int) -> None:
    # Unset LLM_VK_DEVICE: llama.cpp may use any card, so no card rig may start beside it.
    child = hold_in_child(tmp_path, None)
    try:
        with pytest.raises(card_lock.CardBusy) as err:
            card_lock.take(card, where=tmp_path)
        assert f"every card (process {child.pid}, started " \
               in str(err.value)
        with pytest.raises(card_lock.CardBusy):
            card_lock.take(None, where=tmp_path)  # nor a second one with no card set
    finally:
        stop(child)
    free(tmp_path, card)
    free(tmp_path, None)


@posix_only
def test_a_rig_with_no_card_set_waits_for_any_card_rig_and_names_it(tmp_path: Path) -> None:
    child = hold_in_child(tmp_path, 1)
    try:
        with pytest.raises(card_lock.CardBusy) as err:
            card_lock.take(None, where=tmp_path)
        assert f"already using card 1 (process {child.pid}, started " in str(err.value)
        # Looking didn't disturb the holder: card 1 is still busy, card 0 still free.
        with pytest.raises(card_lock.CardBusy):
            card_lock.take(1, where=tmp_path)
        free(tmp_path, 0)
    finally:
        stop(child)
    free(tmp_path, None)


@posix_only
@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGKILL])
@pytest.mark.parametrize("card", [0, None])
def test_the_lock_is_freed_when_the_holder_ends_even_by_kill_9(tmp_path: Path, sig: int,
                                                                card: int | None) -> None:
    stop(hold_in_child(tmp_path, card), sig)
    free(tmp_path, card)
    free(tmp_path, None if card is not None else 0)


@posix_only
def test_folder_and_files_are_owner_only_and_only_the_holder_writes_a_note(
        tmp_path: Path) -> None:
    where = tmp_path / "state" / "cards"
    with card_lock.hold(0, where=where):
        assert stat.S_IMODE(os.stat(where).st_mode) == 0o700
        for name in ("card-0.lock", card_lock.ALL_CARDS):
            assert stat.S_IMODE(os.stat(where / name).st_mode) == 0o600
        assert (where / "card-0.lock").read_text().startswith(f"pid={os.getpid()} since=")
        assert (where / card_lock.ALL_CARDS).read_text() == ""  # held shared: no note
    with card_lock.hold(None, where=where):
        assert (where / card_lock.ALL_CARDS).read_text().startswith(f"pid={os.getpid()} ")


@posix_only
def test_the_locks_are_not_passed_to_child_programs(tmp_path: Path) -> None:
    # llama-cli must never hold the card (a leftover one would keep the card locked).
    import fcntl
    fds = card_lock.take(0, where=tmp_path)
    assert fds is not None and len(fds) == 2
    try:
        for fd in fds:
            assert fcntl.fcntl(fd, fcntl.F_GETFD) & fcntl.FD_CLOEXEC
        seen = subprocess.run([sys.executable, "-c",
                               "import os; print(os.listdir('/proc/self/fd'))"],
                              capture_output=True, text=True, check=True,
                              close_fds=False).stdout
        for fd in fds:
            assert f"'{fd}'" not in seen
    finally:
        card_lock.release(fds)


@posix_only
@pytest.mark.parametrize("name", ["card-0.lock", card_lock.ALL_CARDS])
def test_a_planted_link_is_refused_and_its_target_left_alone(tmp_path: Path, name: str) -> None:
    target = tmp_path / "precious.txt"
    target.write_text("keep me")
    where = tmp_path / "cards"
    where.mkdir(mode=0o700)
    (where / name).symlink_to(target)
    with pytest.raises(secret_file.UnsafeFileError, match="not a link"):
        card_lock.take(0, where=where)
    assert target.read_text() == "keep me"


@posix_only
def test_a_lock_file_others_can_change_or_a_pipe_is_refused(tmp_path: Path) -> None:
    lock = tmp_path / "card-0.lock"
    lock.write_text("")
    lock.chmod(0o666)
    with pytest.raises(secret_file.UnsafeFileError, match="changed by other users"):
        card_lock.take(0, where=tmp_path)
    lock.unlink()
    os.mkfifo(lock, 0o600)
    with pytest.raises(secret_file.UnsafeFileError, match="not a regular file"):
        card_lock.take(0, where=tmp_path)  # and it doesn't hang
    free(tmp_path, 1)  # a failed take left nothing held


@posix_only
def test_a_folder_others_can_change_is_refused(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    with pytest.raises(secret_file.UnsafeFileError, match="chmod 700"):
        card_lock.take(0, where=shared)
    assert list(shared.iterdir()) == []


@posix_only
def test_a_strange_note_in_the_lock_file_is_never_printed(tmp_path: Path) -> None:
    child = hold_in_child(tmp_path, 0)
    try:
        (tmp_path / "card-0.lock").write_text(SNEAKY + " pid=1 since=2026-01-01T00:00:00Z")
        with pytest.raises(card_lock.CardBusy) as err:
            card_lock.take(0, where=tmp_path)
        assert "(process" not in str(err.value) and printable(str(err.value))
    finally:
        stop(child)


def test_the_folder_is_one_per_account_or_the_absolute_setting(tmp_path: Path) -> None:
    home = Path.home()
    assert card_lock.folder({}) == home / ".local" / "state" / "bnh" / "cards"
    assert card_lock.folder({"BNH_CARD_LOCK_DIR": str(tmp_path)}) == tmp_path
    with pytest.raises(ValueError, match="absolute path"):
        card_lock.folder({"BNH_CARD_LOCK_DIR": "data/cards"})  # differs per rig folder


def test_the_test_run_never_uses_the_real_folder() -> None:
    # conftest points every worker the tests start at a folder of this test run.
    assert os.environ["BNH_CARD_LOCK_DIR"] != str(card_lock.folder({}))
    assert Path(os.environ["BNH_CARD_LOCK_DIR"]).is_dir()


def test_a_card_number_out_of_range_is_refused(tmp_path: Path) -> None:
    for bad in (-1, 16):
        with pytest.raises(ValueError, match="from 0 to 15"):
            card_lock.take(bad, where=tmp_path)


# --- the worker (in this process, fake coordinator) --------------------------------------

def offers(monkeypatch: pytest.MonkeyPatch, names: set[str]) -> None:
    monkeypatch.setattr(demo_worker, "supported_tasks", lambda: set(names))


@posix_only
def test_a_worker_for_a_busy_card_stops_before_contacting_the_coordinator(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    where = tmp_path / "cards"
    monkeypatch.setenv("BNH_CARD_LOCK_DIR", str(where))
    monkeypatch.setenv("LLM_VK_DEVICE", "0")
    offers(monkeypatch, {"demo:sha256", "llm:generate"})
    child = hold_in_child(where, 0)
    try:
        code, out, asked = run_worker(tmp_path, monkeypatch, capsys)
    finally:
        stop(child)
    assert code == card_lock.BUSY_EXIT == 2
    assert f"on this machine is already using card 0 (process {child.pid}" in out
    assert asked == []  # no key sent, no job taken, nothing pinned
    assert not (tmp_path / "data" / "coordinator.pub").exists()
    # and its own key lock was given back
    from app import worker_lock
    worker_lock.release(worker_lock.take(tmp_path / "data" / "worker-rig-a.key"))


@posix_only
def test_the_worker_holds_its_card_while_it_works_and_frees_it_after(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    where = tmp_path / "cards"
    monkeypatch.setenv("BNH_CARD_LOCK_DIR", str(where))
    monkeypatch.setenv("LLM_VK_DEVICE", "1")
    offers(monkeypatch, {"llm:generate"})
    seen: list[str] = []

    def while_claiming() -> None:
        for card in (1, 0):
            try:
                free(where, card)
                seen.append(f"{card} free")
            except card_lock.CardBusy:
                seen.append(f"{card} busy")

    code, out, _asked = run_worker(tmp_path, monkeypatch, capsys, while_claiming)
    assert code is None and "No queued jobs." in out
    assert seen == ["1 busy", "0 free"]  # its own card only
    free(where, None)  # and every card free once it stopped


@posix_only
@pytest.mark.parametrize("why", ["no AI jobs", "CPU only"])
def test_a_worker_that_does_not_use_a_card_takes_no_card_lock(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], why: str) -> None:
    where = tmp_path / "cards"
    monkeypatch.setenv("BNH_CARD_LOCK_DIR", str(where))
    monkeypatch.setenv("LLM_VK_DEVICE", "0")
    if why == "CPU only":
        monkeypatch.setenv("LLM_GPU_LAYERS", "0")
        offers(monkeypatch, {"llm:generate"})
    else:
        offers(monkeypatch, {"demo:sha256"})
    child = hold_in_child(where, 0)  # card 0 busy; this worker doesn't need it
    try:
        code, out, asked = run_worker(tmp_path, monkeypatch, capsys)
    finally:
        stop(child)
    assert code is None and "No queued jobs." in out and asked


@posix_only
def test_the_worker_offers_exactly_what_it_locked_for(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    # A model pinned between the card check and registration must not add llm:generate
    # to a run that holds no card: what it offers is decided once.
    monkeypatch.setenv("BNH_CARD_LOCK_DIR", str(tmp_path / "cards"))
    calls: list[int] = []

    def changing() -> set[str]:
        calls.append(1)
        return {"demo:sha256"} if len(calls) == 1 else {"demo:sha256", "llm:generate"}

    monkeypatch.setattr(demo_worker, "supported_tasks", changing)
    registered: list[Any] = []
    real = demo_worker.load_or_enroll

    def spy(client: Any, worker_id: str, key_file: Path, code: Any, caps: list[str]) -> str:
        registered.append(caps)
        return real(client, worker_id, key_file, code, caps)

    monkeypatch.setattr(demo_worker, "load_or_enroll", spy)
    code, _out, _asked = run_worker(tmp_path, monkeypatch, capsys)
    assert code is None and registered == [["demo:sha256"]] and len(calls) == 1


@posix_only
@pytest.mark.parametrize("setup", ["relative folder", "planted link"])
def test_an_unsafe_card_lock_stops_the_worker_with_a_plain_message(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], setup: str) -> None:
    where = tmp_path / "cards"
    if setup == "relative folder":
        monkeypatch.setenv("BNH_CARD_LOCK_DIR", "cards")
    else:
        monkeypatch.setenv("BNH_CARD_LOCK_DIR", str(where))
        where.mkdir(mode=0o700)
        (where / "card-0.lock").symlink_to(tmp_path / "elsewhere")
    monkeypatch.setenv("LLM_VK_DEVICE", "0")
    offers(monkeypatch, {"llm:generate"})
    code, _out, asked = run_worker(tmp_path, monkeypatch, capsys)
    assert isinstance(code, str) and code.startswith("Stopped: ")
    assert ("absolute path" in code) if setup == "relative folder" else ("not a link" in code)
    assert asked == [] and not (tmp_path / "elsewhere").exists()


# --- the reproduction: two real rigs with their own keys, real coordinator, fake llama-cli --

def two_rigs(tmp_path: Path, cards: tuple[str | None, str | None],
             jobs: int = 4) -> tuple[list[tuple[int, str, int]], list[tuple[str, float, float]]]:
    """Enroll rig-a and rig-b (each its own key), queue `jobs` AI jobs, start both workers at
    once with the given LLM_VK_DEVICE each. Returns (pid, output, exit code) per worker and
    (card, start, end) per llama-cli run."""
    work = tmp_path
    (work / "data").mkdir(mode=0o700)
    log = work / "llama.log"
    fake = work / "llama-cli"
    fake.write_text(f"""#!{sys.executable}
import os, time
held = any(os.readlink(f"/proc/self/fd/{{n}}").endswith(".lock")
           for n in os.listdir("/proc/self/fd") if os.path.islink(f"/proc/self/fd/{{n}}"))
card = os.environ.get("GGML_VK_VISIBLE_DEVICES", "any")
with open({str(log)!r}, "a") as f:
    f.write(f"start {{os.getpid()}} {{time.monotonic():.3f}} {{card}} lock={{held}}\\n")
time.sleep(1.5)
with open({str(log)!r}, "a") as f:
    f.write(f"end {{os.getpid()}} {{time.monotonic():.3f}} {{card}}\\n")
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
           if k not in ("DATABASE_PATH", "OPERATOR_TOKEN", "WEB_CONCURRENCY", "LLM_VK_DEVICE")}
    env.update(DATABASE_PATH=str(work / "data" / "db.sqlite3"), OPERATOR_TOKEN=token,
               PYTHONPATH=str(PROTOTYPE), MODEL_REGISTRY=str(registry), MODEL_DIR=str(work),
               LLAMA_CLI=str(fake), BNH_CARD_LOCK_DIR=str(work / "cards"))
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
        rigs = []
        for rig, owner, card in (("rig-a", "alice", cards[0]), ("rig-b", "bob", cards[1])):
            code = subprocess.run(
                [sys.executable, "-m", "app.workers", "--db", env["DATABASE_PATH"], "enroll",
                 "--owner", owner], cwd=work, env=env, check=True, capture_output=True,
                text=True).stdout.strip()
            rig_env = dict(env) if card is None else {**env, "LLM_VK_DEVICE": card}
            command = [sys.executable, str(PROTOTYPE / "demo_worker.py"), "--url", url,
                       "--worker-id", rig]
            first = subprocess.run(command + ["--once"], cwd=work,  # code in env: cmdline-secret-v1
                                   env={**rig_env, "BNH_ENROLLMENT_CODE": code},
                                   capture_output=True, text=True, timeout=60,
                                   check=False)  # empty queue: enrolls and stops
            assert first.returncode == 0 and "No queued jobs." in first.stdout, \
                first.stdout + first.stderr
            rigs.append((command, rig_env))
        for i in range(jobs):
            r = httpx.post(url + "/v1/jobs", headers={"X-Operator-Token": token}, json={
                "task_type": "llm:generate", "payload": json.dumps({
                    "model_id": "tiny", "prompt": f"Name boat {i}.", "max_tokens": 16,
                    "seed": 7, "timeout_s": 30})}, timeout=10)
            assert r.status_code == 200, r.text
        # Two rigs, each with its own key, started together.
        workers = [subprocess.Popen(command, cwd=work, env=rig_env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True)
                   for command, rig_env in rigs]
        results = [(w.pid, w.communicate(timeout=120)[0], w.returncode) for w in workers]
    finally:
        for w in workers:
            if w.poll() is None:
                w.kill()
                w.communicate()
        coordinator.send_signal(signal.SIGTERM)
        coordinator.wait(timeout=30)
    runs: dict[str, list[Any]] = {}
    for line in log.read_text().splitlines():
        kind, pid, at, card = line.split()[:4]
        runs.setdefault(pid, [card]).append(float(at))
        if kind == "start":
            assert line.endswith("lock=False"), line  # llama-cli never holds a lock
    return results, sorted((card, start, end) for card, start, end in runs.values())


def never_together(spans: list[tuple[str, float, float]]) -> bool:
    by_time = sorted(spans, key=lambda s: s[1])
    return all(b[1] >= a[2] for a, b in itertools.pairwise(by_time))


@posix_only
@pytest.mark.parametrize("cards", [("0", "0"), (None, None), ("0", None)],
                         ids=["both-card-0", "both-unset", "card-0-and-unset"])
def test_two_real_rigs_sharing_a_card_never_run_ai_jobs_on_it_together(
        tmp_path: Path, cards: tuple[str | None, str | None]) -> None:
    results, spans = two_rigs(tmp_path, cards)
    assert sorted(rc for _, _, rc in results) == [0, 2], results
    refused = next(out for _, out, rc in results if rc == 2)
    winner = next(pid for pid, _, rc in results if rc == 0)
    assert "on this machine is already using " in refused
    assert f"(process {winner}, started " in refused and "this run is skipped" in refused
    assert len(spans) == 4  # every job was done, by the rig that held the card
    assert never_together(spans), spans


@posix_only
def test_two_real_rigs_on_different_cards_both_run(tmp_path: Path) -> None:
    results, spans = two_rigs(tmp_path, ("0", "1"))
    assert [rc for _, _, rc in results] == [0, 0], results
    assert len(spans) == 4 and {card for card, _, _ in spans} == {"0", "1"}, spans
    for card in ("0", "1"):  # each card still one job at a time
        assert never_together([s for s in spans if s[0] == card]), spans
