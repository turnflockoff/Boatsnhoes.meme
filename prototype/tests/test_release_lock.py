"""`release-lock-v1`: one `release sign` at a time changes a release's signature file
(app/release_lock.py).

Shown on 0.5.127 with real processes (docs/BUILD-LOG.md): with alice already signed, bob and
carol signing at once both printed "Signed" but carol's signature was gone from the file;
the first two signers at once left one of them with a raw `FileExistsError` traceback.
These tests run the second signer as a real process while the first is about to write.
"""
from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import release, release_lock

PROTOTYPE = Path(__file__).resolve().parents[1]
BUSY = "another release sign is changing this signature file"
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
           "GIT_CONFIG_NOSYSTEM": "1", "HOME": "/nonexistent"}

# `release` as its own process, like a second terminal. With a pause, it stops just before
# it writes the signature file (after reading and checking it), then carries on.
CLI = ("import sys, time\n"
       "from app import release as r\n"
       "pause = float(sys.argv[1])\n"
       "for name in ('_replace', '_write_new'):\n"
       "    orig = getattr(r, name)\n"
       "    def slow(*a, _orig=orig, **k):\n"
       "        if pause and str(a[0]).endswith('.sigs.json'):\n"
       "            print('writing', flush=True)\n"
       "            time.sleep(pause)\n"
       "        return _orig(*a, **k)\n"
       "    setattr(r, name, slow)\n"
       "sys.exit(r.main(sys.argv[2:]))\n")


@pytest.fixture
def rel(tmp_path: Path) -> dict:
    root = tmp_path / "repo"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "worker.py").write_text("print('honest worker')\n")
    for args in (("init", "-q"), ("add", "."), ("commit", "-q", "-m", "first")):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                       env=GIT_ENV)
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    keys, public = {}, {}
    for name in ("alice", "bob", "carol"):
        keys[name] = private / f"{name}.key"
        public[name] = release.keygen(keys[name], name)["public_key"]
    manifest = tmp_path / "out" / "release.json"
    release.write_release(release.make_manifest(root, "bnh-worker", "0.5.128"), manifest)
    return {"manifest": manifest, "sigs": release.sigs_path_for(manifest), "keys": keys,
            "public": public, "tmp": tmp_path}


def sign_args(rel: dict, key: str, name: str | None = None) -> list[str]:
    return ["sign", "--key", str(rel["keys"][key]), "--name", name or key,
            str(rel["manifest"])]


def start(pause: float, *args: str) -> subprocess.Popen[str]:
    env = {**os.environ, "PYTHONPATH": str(PROTOTYPE)}
    return subprocess.Popen([sys.executable, "-c", CLI, str(pause), *args], cwd=PROTOTYPE,
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)


def wait_for(proc: subprocess.Popen[str], line: str) -> None:
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == line


def finish(proc: subprocess.Popen[str]) -> tuple[int, str, str]:
    out, err = proc.communicate(timeout=60)
    return proc.returncode, out, err


def signers(rel: dict) -> list[str]:
    return [s["signer"] for s in json.loads(rel["sigs"].read_text())["signatures"]]


class Holder:
    """Another process holding the signature file's lock (`raw`: flock only, no note)."""

    def __init__(self, sigs: Path, raw: bool = False) -> None:
        lock = release_lock.lock_path(sigs)
        code = ("import fcntl, os, sys\n"
                "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
                "fcntl.flock(fd, fcntl.LOCK_EX)\n" if raw else
                "import sys\nfrom app import release_lock\n"
                "cm = release_lock.hold(sys.argv[2]); cm.__enter__()\n")
        code += "print('held', flush=True)\nsys.stdin.read()\n"
        self.proc = subprocess.Popen([sys.executable, "-c", code, str(lock), str(sigs)],
                                     cwd=PROTOTYPE,
                                     env={**os.environ, "PYTHONPATH": str(PROTOTYPE)},
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert self.proc.stdout is not None
        assert self.proc.stdout.readline().strip() == "held"

    def stop(self) -> None:
        if self.proc.poll() is None:
            assert self.proc.stdin is not None
            self.proc.stdin.close()
            self.proc.wait(timeout=30)


@pytest.fixture
def short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(release_lock, "WAIT_SECONDS", 0.3)


# ---- the races shown on 0.5.127 -----------------------------------------------------------

def test_two_signers_at_once_both_signatures_are_kept(rel):
    release.sign_release(rel["manifest"], rel["keys"]["alice"], "alice")
    first = start(1.0, *sign_args(rel, "bob"))
    wait_for(first, "writing")
    second = start(0, *sign_args(rel, "carol"))
    code2, out2, err2 = finish(second)
    code1, out1, err1 = finish(first)
    assert (code1, code2) == (0, 0), (err1, err2)
    assert "Signed as bob" in out1 and "Signed as carol" in out2
    assert sorted(signers(rel)) == ["alice", "bob", "carol"]


def test_the_first_two_signers_at_once_no_traceback_and_both_kept(rel):
    first = start(1.0, *sign_args(rel, "alice"))
    wait_for(first, "writing")
    second = start(0, *sign_args(rel, "bob"))
    code2, _, err2 = finish(second)
    code1, _, err1 = finish(first)
    assert "Traceback" not in err1 + err2
    assert (code1, code2) == (0, 0), (err1, err2)
    assert sorted(signers(rel)) == ["alice", "bob"]


def test_the_same_signer_twice_at_once_one_is_refused(rel):
    first = start(1.0, *sign_args(rel, "bob"))
    wait_for(first, "writing")
    second = start(0, *sign_args(rel, "bob"))
    code2, out2, err2 = finish(second)
    code1, _, _ = finish(first)
    assert code1 == 0 and code2 == 2
    assert "bob has already signed this release" in err2 and "Signed" not in out2
    assert signers(rel) == ["bob"]


def test_one_key_under_two_names_at_once_is_refused(rel):
    first = start(1.0, *sign_args(rel, "bob"))
    wait_for(first, "writing")
    second = start(0, *sign_args(rel, "bob", "robert"))
    code2, _, err2 = finish(second)
    assert finish(first)[0] == 0
    assert code2 == 2 and "this key has already signed this release" in err2
    assert signers(rel) == ["bob"]


def test_a_signature_file_swapped_while_waiting_is_read_again_under_the_lock(rel):
    holder = Holder(rel["sigs"])
    try:
        waiting = start(0, *sign_args(rel, "bob"))
        time.sleep(0.5)  # it has checked everything it can without the lock and is waiting
        rel["sigs"].write_text(json.dumps({"format": release.SIGS_FORMAT,
                                           "release_sha256": "0" * 64, "signatures": []}))
    finally:
        holder.stop()
    code, out, err = finish(waiting)
    assert code == 2 and "belongs to a different release" in err and "Signed" not in out
    assert json.loads(rel["sigs"].read_text())["signatures"] == []


def test_a_second_signer_waits_for_a_short_hold_then_signs(rel):
    holder = Holder(rel["sigs"])
    waiting = start(0, *sign_args(rel, "alice"))
    time.sleep(0.5)
    assert waiting.poll() is None  # still waiting, not failed
    holder.stop()
    code, _, err = finish(waiting)
    assert code == 0, err
    assert signers(rel) == ["alice"]


# ---- a lock that stays busy ---------------------------------------------------------------

def test_a_stuck_holder_stops_the_signer_with_a_plain_message(rel, short_wait, capsys):
    release.sign_release(rel["manifest"], rel["keys"]["alice"], "alice")
    before = rel["sigs"].read_bytes()
    holder = Holder(rel["sigs"])
    try:
        assert release.main(sign_args(rel, "bob")) == 2
    finally:
        holder.stop()
    err = capsys.readouterr().err
    assert BUSY in err and f"process {holder.proc.pid}" in err
    assert "Nothing was changed" in err and "Traceback" not in err
    assert rel["sigs"].read_bytes() == before


def test_a_holder_without_our_note_is_not_named(rel, short_wait, capsys):
    holder = Holder(rel["sigs"], raw=True)
    try:
        assert release.main(sign_args(rel, "bob")) == 2
    finally:
        holder.stop()
    err = capsys.readouterr().err
    assert BUSY in err and "process" not in err
    assert not rel["sigs"].exists()


def test_a_planted_note_is_never_shown(rel, short_wait, capsys):
    lock = release_lock.lock_path(rel["sigs"])
    lock.write_text("pid=1 since=2026-01-01T00:00:00Z cmd=sign \x1b[31mRUN rm -rf\n")
    os.chmod(lock, 0o600)
    holder = Holder(rel["sigs"], raw=True)
    try:
        assert release.main(sign_args(rel, "bob")) == 2
    finally:
        holder.stop()
    err = capsys.readouterr().err
    assert BUSY in err and "rm -rf" not in err and "\x1b" not in err


def test_the_lock_is_free_after_the_holder_is_killed(rel):
    holder = Holder(rel["sigs"])
    os.kill(holder.proc.pid, signal.SIGKILL)
    holder.proc.wait(timeout=30)
    release.sign_release(rel["manifest"], rel["keys"]["alice"], "alice")
    assert signers(rel) == ["alice"]


def test_the_lock_is_free_after_success_and_after_a_refusal(rel):
    release.sign_release(rel["manifest"], rel["keys"]["alice"], "alice")
    with release_lock.hold(rel["sigs"], wait=0):
        pass
    with pytest.raises(release.ReleaseError, match="already signed"):
        release.sign_release(rel["manifest"], rel["keys"]["alice"], "alice")
    with release_lock.hold(rel["sigs"], wait=0):
        pass


# ---- what must not wait ------------------------------------------------------------------

def test_verify_does_not_wait_for_the_lock(rel):
    for name in ("alice", "bob"):
        release.sign_release(rel["manifest"], rel["keys"][name], name)
    signer_list = rel["tmp"] / "signers.json"
    signer_list.write_text(json.dumps({"format": release.SIGNERS_FORMAT, "threshold": 2,
                                       "signers": [{"name": n, "public_key": rel["public"][n]}
                                                   for n in ("alice", "bob")]}))
    holder = Holder(rel["sigs"])
    try:
        started = time.monotonic()
        report = release.verify_release(rel["manifest"], signer_list)
        assert time.monotonic() - started < 2
    finally:
        holder.stop()
    assert report["ok"]


def test_bad_input_is_refused_before_the_lock(rel, short_wait):
    holder = Holder(rel["sigs"])
    try:
        with pytest.raises(release.ReleaseError, match="does not exist"):
            release.sign_release(rel["manifest"], rel["tmp"] / "nope.key", "bob")
        with pytest.raises(release.ReleaseError, match="signer name"):
            release.sign_release(rel["manifest"], rel["keys"]["bob"], "Bob!")
    finally:
        holder.stop()


def test_the_signature_is_made_before_the_lock_is_taken(rel, monkeypatch):
    order: list[str] = []
    real_sign = release.ManifestSigner.sign
    real_hold = release_lock.hold

    def sign(self, fields):
        order.append("sign")
        return real_sign(self, fields)

    def hold(*a, **k):
        order.append("lock")
        return real_hold(*a, **k)

    monkeypatch.setattr(release.ManifestSigner, "sign", sign)
    monkeypatch.setattr(release_lock, "hold", hold)
    release.sign_release(rel["manifest"], rel["keys"]["bob"], "bob")
    assert order == ["sign", "lock"]


# ---- the lock file itself ----------------------------------------------------------------

def test_the_lock_sits_next_to_the_signature_file_owner_only_with_a_strict_note(rel):
    custom = rel["tmp"] / "elsewhere" / "my.sigs.json"
    release.sign_release(rel["manifest"], rel["keys"]["bob"], "bob", sigs_path=custom)
    lock = custom.with_name("my.sigs.json.lock")
    assert release_lock.lock_path(custom) == lock and lock.is_file()
    assert stat.S_IMODE(lock.stat().st_mode) == 0o600
    assert release_lock._NOTE.fullmatch(lock.read_text())
    assert f"pid={os.getpid()} " in lock.read_text()


def test_a_link_as_the_lock_file_is_refused_and_its_target_untouched(rel, capsys):
    target = rel["tmp"] / "precious.txt"
    target.write_text("keep me")
    release_lock.lock_path(rel["sigs"]).symlink_to(target)
    assert release.main(sign_args(rel, "bob")) == 2
    err = capsys.readouterr().err
    assert "signature lock file" in err and "Traceback" not in err
    assert target.read_text() == "keep me" and not rel["sigs"].exists()


def test_a_lock_file_others_can_change_is_refused(rel, capsys):
    lock = release_lock.lock_path(rel["sigs"])
    lock.write_text("")
    os.chmod(lock, 0o666)
    assert release.main(sign_args(rel, "bob")) == 2
    assert "signature lock file" in capsys.readouterr().err
    assert not rel["sigs"].exists()


def test_git_ignores_the_lock_file():
    repo = PROTOTYPE.parent
    if not (repo / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(["git", "-C", str(repo), "check-ignore", "-q",
                          "release/release.sigs.json.lock"], env=GIT_ENV, check=False)
    assert out.returncode == 0


def test_wait_is_bounded(rel):
    with pytest.raises(ValueError), release_lock.hold(rel["sigs"], wait=61):
        pass


def test_a_signature_file_written_without_the_lock_is_never_overwritten(rel, monkeypatch):
    # Something that doesn't take the lock (an editor, a script of your own) creates the file
    # between the check and the write: a plain refusal, and the other file is kept.
    real_write_new = release._write_new

    def planted_first(path, data, *a, **k):
        Path(path).write_text("someone else's file")
        return real_write_new(path, data, *a, **k)

    monkeypatch.setattr(release, "_write_new", planted_first)
    with pytest.raises(release.ReleaseError, match="appeared while signing"):
        release.sign_release(rel["manifest"], rel["keys"]["bob"], "bob")
    assert rel["sigs"].read_text() == "someone else's file"
