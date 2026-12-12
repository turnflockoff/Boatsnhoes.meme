"""`registry-lock-v1`: one `model_registry pin` at a time changes the model registry
(app/registry_lock.py).

Shown on 0.5.125 with real processes (docs/BUILD-LOG.md): two pins of two models at once both
printed "pinned" but one model ended unpinned; two pins of the same model with different
files, neither with `--replace`, both printed "pinned" and the later one silently replaced
the earlier one. These tests run the second pin as a real process while the first is
hashing, the way it happens with a big model file on a real machine.
"""
from __future__ import annotations

import hashlib
import json
import os
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import model_registry as mr
from app import registry_lock, secret_file

PROTOTYPE = Path(__file__).resolve().parents[1]
BUSY = "another model_registry pin is changing this registry"

# `model_registry` as its own process, like a second terminal. The first one can pause after
# hashing (a big model file takes that long anyway) until the test says go, or for `pause`
# seconds right after it takes the lock. `test-overlap-v2`: "after hashing" used to be a
# fixed 1-1.5 s sleep, which assumed the second pin (a new Python) finished inside it; on
# a busy machine it started later, the first pin won, and the second exited 2.
CLI = ("import sys, time\n"
       "from app import model_registry as mr, registry_lock as rl\n"
       "where, pause = sys.argv[1], float(sys.argv[2])\n"
       "if where == 'hash':\n"
       "    orig = mr.hash_file\n"
       "    def slow(*a, **k):\n"
       "        r = orig(*a, **k)\n"
       "        print('hashed', flush=True)\n"
       "        sys.stdin.readline()\n"
       "        return r\n"
       "    mr.hash_file = slow\n"
       "elif where == 'write':\n"
       "    orig = mr._write_registry\n"
       "    def slow(*a, **k):\n"
       "        print('locked', flush=True)\n"
       "        time.sleep(pause)\n"
       "        return orig(*a, **k)\n"
       "    mr._write_registry = slow\n"
       "sys.exit(mr.main(sys.argv[3:]))\n")


def model(model_id: str) -> dict:
    return {"model_id": model_id, "file_name": f"{model_id}.gguf",
            "source_url": f"https://models.example/{model_id}.gguf", "license": "MIT",
            "sha256": None, "size_bytes": None}


@pytest.fixture
def reg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "registry.json"
    path.write_text(json.dumps({"_notice": "keep me", "models": [model("a"), model("b")]},
                               indent=2))
    for name in ("a1", "a2", "b1"):
        (tmp_path / f"{name}.gguf").write_bytes(b"GGUF " + name.encode() * 500)
    monkeypatch.setenv("MODEL_REGISTRY", str(path))
    return path


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pins(reg: Path) -> dict[str, str | None]:
    return {m["model_id"]: m["sha256"] for m in json.loads(reg.read_text())["models"]}


def start(reg: Path, where: str, pause: float, *args: str) -> subprocess.Popen[str]:
    env = {**os.environ, "PYTHONPATH": str(PROTOTYPE), "MODEL_REGISTRY": str(reg)}
    return subprocess.Popen([sys.executable, "-c", CLI, where, str(pause), *args],
                            cwd=PROTOTYPE, env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def go(proc: subprocess.Popen[str]) -> None:
    """Let a pin paused after hashing carry on (it waits for this, not for a clock)."""
    assert proc.stdin is not None
    proc.stdin.write("go\n")
    proc.stdin.flush()


def pin_args(model_id: str, file: Path, *extra: str) -> list[str]:
    return ["pin", model_id, str(file), "--no-expected-hash", *extra]


def wait_for(proc: subprocess.Popen[str], line: str) -> None:
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == line


def finish(proc: subprocess.Popen[str]) -> tuple[int, str, str]:
    out, err = proc.communicate(timeout=60)
    return proc.returncode, out, err


class Holder:
    """Another process holding the registry's lock (`raw`: flock only, writes no note)."""

    def __init__(self, reg: Path, raw: bool = False, note: bytes | None = None) -> None:
        lock = registry_lock.lock_path(reg)
        if note is not None:
            lock.write_bytes(note)
            os.chmod(lock, 0o600)
        code = ("import fcntl, os, sys\n"
                "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
                "fcntl.flock(fd, fcntl.LOCK_EX)\n" if raw else
                "import sys\nfrom app import registry_lock\n"
                "cm = registry_lock.hold(sys.argv[2]); cm.__enter__()\n")
        code += "print('held', flush=True)\nsys.stdin.read()\n"
        self.proc = subprocess.Popen([sys.executable, "-c", code, str(lock), str(reg)],
                                     cwd=PROTOTYPE,
                                     env={**os.environ, "PYTHONPATH": str(PROTOTYPE)},
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert self.proc.stdout is not None
        assert self.proc.stdout.readline().strip() == "held"

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)


# ------------------------------------------------------------------ the bugs from 0.5.125

def test_two_pins_of_different_models_at_once_both_stay_pinned(reg: Path) -> None:
    d = reg.parent
    first = start(reg, "hash", 0, *pin_args("a", d / "a1.gguf"))
    wait_for(first, "hashed")
    second = start(reg, "none", 0, *pin_args("b", d / "b1.gguf"))
    assert finish(second)[0] == 0
    go(first)
    assert finish(first)[0] == 0
    assert pins(reg) == {"a": sha(d / "a1.gguf"), "b": sha(d / "b1.gguf")}
    assert json.loads(reg.read_text())["_notice"] == "keep me"


def test_a_second_file_for_the_same_model_needs_replace_even_at_the_same_time(
        reg: Path) -> None:
    d = reg.parent
    first = start(reg, "hash", 0, *pin_args("a", d / "a1.gguf"))
    wait_for(first, "hashed")
    second = start(reg, "none", 0, *pin_args("a", d / "a2.gguf"))
    code2, out2, _ = finish(second)
    go(first)
    code1, out1, err1 = finish(first)
    assert code2 == 0 and sha(d / "a2.gguf") in out2
    assert code1 == 2 and out1 == ""
    assert "already pinned to a different file" in err1 and "--replace" in err1
    assert sha(d / "a2.gguf") in err1  # names the pin that is really there
    assert pins(reg)["a"] == sha(d / "a2.gguf")


def test_with_replace_the_later_pin_wins_and_says_so(reg: Path) -> None:
    d = reg.parent
    first = start(reg, "hash", 0, *pin_args("a", d / "a1.gguf", "--replace"))
    wait_for(first, "hashed")
    assert finish(start(reg, "none", 0, *pin_args("a", d / "a2.gguf")))[0] == 0
    go(first)
    code, out, _ = finish(first)
    assert code == 0 and sha(d / "a1.gguf") in out
    assert pins(reg)["a"] == sha(d / "a1.gguf")  # what the last terminal printed


def test_the_same_file_pinned_twice_at_once_is_fine(reg: Path) -> None:
    d = reg.parent
    first = start(reg, "hash", 0, *pin_args("a", d / "a1.gguf"))
    wait_for(first, "hashed")
    assert finish(start(reg, "none", 0, *pin_args("a", d / "a1.gguf")))[0] == 0
    go(first)
    assert finish(first)[0] == 0
    assert pins(reg)["a"] == sha(d / "a1.gguf")


def test_a_pin_waits_for_one_that_is_writing_instead_of_failing(reg: Path) -> None:
    d = reg.parent
    first = start(reg, "write", 1.0, *pin_args("a", d / "a1.gguf"))
    wait_for(first, "locked")
    began = time.monotonic()
    code, _out, err = finish(start(reg, "none", 0, *pin_args("b", d / "b1.gguf")))
    assert code == 0, err
    assert time.monotonic() - began >= 0.5  # it really waited for the lock
    assert finish(first)[0] == 0
    assert pins(reg) == {"a": sha(d / "a1.gguf"), "b": sha(d / "b1.gguf")}


# ------------------------------------------------------------------- a lock held too long

def test_a_stuck_holder_stops_the_pin_with_a_plain_message_and_changes_nothing(
        reg: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(registry_lock, "WAIT_SECONDS", 0.3)
    before = reg.read_bytes()
    holder = Holder(reg)
    try:
        assert mr.main(pin_args("a", reg.parent / "a1.gguf")) == 2
    finally:
        holder.stop()
    err = capsys.readouterr().err
    assert err.startswith("not pinned: " + BUSY)
    assert f"process {holder.proc.pid}" in err and "Nothing was changed" in err
    assert "Traceback" not in err and err.count("\n") == 1
    assert reg.read_bytes() == before


def test_a_lock_held_by_something_else_names_no_one(reg: Path) -> None:
    holder = Holder(reg, raw=True, note=b"pid=1 since=evil cmd=\x1b[2Jrm -rf /\n")
    try:
        with pytest.raises(registry_lock.RegistryBusy) as caught, \
                registry_lock.hold(reg, wait=0):
            pass  # pragma: no cover
    finally:
        holder.stop()
    msg = str(caught.value)
    assert msg.startswith(BUSY + " and hasn't") and "process" not in msg
    assert "\x1b" not in msg and "rm -rf" not in msg


def test_a_killed_pin_frees_the_lock(reg: Path) -> None:
    d = reg.parent
    first = start(reg, "write", 30, *pin_args("a", d / "a1.gguf"))
    wait_for(first, "locked")
    first.send_signal(signal.SIGKILL)
    first.wait(timeout=10)
    assert finish(start(reg, "none", 0, *pin_args("b", d / "b1.gguf")))[0] == 0
    assert pins(reg) == {"a": None, "b": sha(d / "b1.gguf")}


def test_the_lock_is_free_after_a_refusal_and_after_success(reg: Path) -> None:
    d = reg.parent
    with pytest.raises(ValueError, match="expected"):
        mr.pin("a", d / "a1.gguf", expect_sha256="0" * 64)
    mr.pin("a", d / "a1.gguf")
    with pytest.raises(ValueError, match="--replace"):
        mr.pin("a", d / "a2.gguf")
    with registry_lock.hold(reg, wait=0):
        pass


def test_readers_never_wait_for_the_lock(reg: Path, capsys: pytest.CaptureFixture[str]
                                         ) -> None:
    mr.pin("a", reg.parent / "a1.gguf")
    holder = Holder(reg)
    try:
        began = time.monotonic()
        assert mr.main(["list"]) == 0
        assert mr.main(["verify", "a", str(reg.parent / "a1.gguf")]) == 0
        assert mr.load()["a"].pinned
        assert time.monotonic() - began < 2
    finally:
        holder.stop()
    assert "PINNED" in capsys.readouterr().out


# ----------------------------------------------------------------- order and the lock file

def test_an_unknown_model_is_refused_before_the_file_is_hashed(
        reg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a, **_k):  # pragma: no cover - must not run
        raise AssertionError("hashed a file for a model that isn't in the registry")
    monkeypatch.setattr(mr, "hash_file", boom)
    with pytest.raises(KeyError, match="unknown model_id"):
        mr.pin("nope", reg.parent / "a1.gguf")


def test_the_file_is_hashed_without_holding_the_lock(
        reg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orig = mr.hash_file

    def check(*a, **k):
        with registry_lock.hold(reg, wait=0):  # free: nobody holds it while hashing
            pass
        return orig(*a, **k)
    monkeypatch.setattr(mr, "hash_file", check)
    mr.pin("a", reg.parent / "a1.gguf")
    assert pins(reg)["a"] == sha(reg.parent / "a1.gguf")


def test_the_registry_is_read_again_under_the_lock(
        reg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A pin that lands while this one hashes is kept, even in the same process."""
    orig = mr.hash_file

    def meanwhile(*a, **k):
        out = orig(*a, **k)
        data = json.loads(reg.read_text())
        data["models"][1]["sha256"] = sha(reg.parent / "b1.gguf")
        data["models"][1]["size_bytes"] = (reg.parent / "b1.gguf").stat().st_size
        reg.write_text(json.dumps(data))
        return out
    monkeypatch.setattr(mr, "hash_file", meanwhile)
    mr.pin("a", reg.parent / "a1.gguf")
    assert pins(reg) == {"a": sha(reg.parent / "a1.gguf"), "b": sha(reg.parent / "b1.gguf")}


def test_a_model_removed_while_hashing_is_refused_not_added_back(
        reg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orig = mr.hash_file

    def meanwhile(*a, **k):
        out = orig(*a, **k)
        reg.write_text(json.dumps({"models": [model("b")]}))
        return out
    monkeypatch.setattr(mr, "hash_file", meanwhile)
    with pytest.raises(KeyError, match="unknown model_id"):
        mr.pin("a", reg.parent / "a1.gguf")
    assert pins(reg) == {"b": None}


def test_lock_file_sits_next_to_the_registry_and_is_private(reg: Path) -> None:
    mr.pin("a", reg.parent / "a1.gguf")
    lock = registry_lock.lock_path(reg)
    assert lock == reg.parent / "registry.json.lock"
    assert stat.S_IMODE(lock.stat().st_mode) == 0o600
    assert registry_lock._NOTE.fullmatch(lock.read_text())


def test_a_planted_link_as_the_lock_file_is_refused(
        reg: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = reg.parent / "elsewhere.txt"
    target.write_text("keep")
    registry_lock.lock_path(reg).symlink_to(target)
    before = reg.read_bytes()
    assert mr.main(pin_args("a", reg.parent / "a1.gguf")) == 2
    err = capsys.readouterr().err
    assert "registry lock file" in err and "not a link" in err
    assert target.read_text() == "keep" and reg.read_bytes() == before


def test_a_lock_file_others_can_change_is_refused(reg: Path) -> None:
    lock = registry_lock.lock_path(reg)
    lock.write_text("")
    os.chmod(lock, 0o666)
    with pytest.raises(secret_file.UnsafeFileError):
        mr.pin("a", reg.parent / "a1.gguf")
    assert pins(reg)["a"] is None


def test_only_sane_waits_are_allowed(reg: Path) -> None:
    for bad in (-1, 61):
        with pytest.raises(ValueError, match="wait"), registry_lock.hold(reg, wait=bad):
            pass  # pragma: no cover


def test_the_shipped_lock_file_is_git_ignored() -> None:
    lines = (PROTOTYPE / ".gitignore").read_text().splitlines()
    assert "models/*.lock" in lines
    assert registry_lock.lock_path(mr.DEFAULT_REGISTRY).name == "registry.json.lock"
