"""`gallery-lock-v1`: one `meme_gallery add` at a time changes the Meme Lab gallery
(app/gallery_lock.py).

Shown on 0.5.126 with real processes (docs/BUILD-LOG.md): two adds with different names both
printed "added" but one picture ended up in `assets/memes/` unlisted (CI refused the push);
two adds with the same name both printed "added" and "gallery check: ok", and the second
picture was silently replaced by the first. These tests run the second add as a real
process while the first is between reading the list and writing it.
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

from app import gallery_lock, secret_file
from app import meme_gallery as mg
from tests.test_meme_gallery import make_png, site

PROTOTYPE = Path(__file__).resolve().parents[1]
BUSY = "another meme_gallery add is changing this gallery"

# `meme_gallery` as its own process, like a second terminal. The first one can pause just
# before its first write (after it has checked the gallery and read the list), or while it
# reads and cleans the picture.
CLI = ("import sys, time\n"
       "from app import meme_gallery as mg\n"
       "where, pause = sys.argv[1], float(sys.argv[2])\n"
       "if where == 'write':\n"
       "    orig, state = mg._write_atomic, {'n': 0}\n"
       "    def slow(*a, **k):\n"
       "        if state['n'] == 0:\n"
       "            print('writing', flush=True)\n"
       "            time.sleep(pause)\n"
       "        state['n'] += 1\n"
       "        return orig(*a, **k)\n"
       "    mg._write_atomic = slow\n"
       "sys.exit(mg.main(sys.argv[3:]))\n")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    r = site(tmp_path / "site")
    (tmp_path / "p1.png").write_bytes(make_png(4, 3))
    (tmp_path / "p2.png").write_bytes(make_png(5, 6))
    return r


def start(where: str, pause: float, *args: str) -> subprocess.Popen[str]:
    env = {**os.environ, "PYTHONPATH": str(PROTOTYPE)}
    return subprocess.Popen([sys.executable, "-c", CLI, where, str(pause), *args],
                            cwd=PROTOTYPE, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


def add_args(root: Path, pic: str, name: str, alt: str) -> list[str]:
    return ["add", str(root.parent / pic), "--name", name, "--alt", alt, "--root", str(root)]


def wait_for(proc: subprocess.Popen[str], line: str) -> None:
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == line


def finish(proc: subprocess.Popen[str]) -> tuple[int, str, str]:
    out, err = proc.communicate(timeout=60)
    return proc.returncode, out, err


def listed(root: Path) -> list[dict]:
    return json.loads((root / "assets" / "memes" / "gallery.json").read_text())["memes"]


def folder(root: Path) -> list[str]:
    return sorted(p.name for p in (root / "assets" / "memes").iterdir())


class Holder:
    """Another process holding the gallery's lock (`raw`: flock only, writes no note)."""

    def __init__(self, root: Path, raw: bool = False, note: bytes | None = None) -> None:
        lock = gallery_lock.lock_path(root)
        if note is not None:
            lock.write_bytes(note)
            os.chmod(lock, 0o600)
        code = ("import fcntl, os, sys\n"
                "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
                "fcntl.flock(fd, fcntl.LOCK_EX)\n" if raw else
                "import sys\nfrom app import gallery_lock\n"
                "cm = gallery_lock.hold(sys.argv[2]); cm.__enter__()\n")
        code += "print('held', flush=True)\nsys.stdin.read()\n"
        self.proc = subprocess.Popen([sys.executable, "-c", code, str(lock), str(root)],
                                     cwd=PROTOTYPE,
                                     env={**os.environ, "PYTHONPATH": str(PROTOTYPE)},
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert self.proc.stdout is not None
        assert self.proc.stdout.readline().strip() == "held"

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)


# ------------------------------------------------------------------ the bugs from 0.5.126

def test_two_adds_with_different_names_at_once_both_stay_listed(root: Path) -> None:
    first = start("write", 1.5, *add_args(root, "p1.png", "boat-a", "first"))
    wait_for(first, "writing")
    code2, _, err2 = finish(start("none", 0, *add_args(root, "p2.png", "boat-b", "second")))
    code1, out1, err1 = finish(first)
    assert (code1, code2) == (0, 0), (err1, err2)
    assert "gallery check: ok" in out1
    assert sorted(m["file"] for m in listed(root)) == ["/assets/memes/boat-a.png",
                                                       "/assets/memes/boat-b.png"]
    assert folder(root) == ["boat-a.png", "boat-b.png", "gallery.json"]
    assert mg.check(root)["ok"]


def test_two_adds_with_the_same_name_at_once_never_replace_a_picture(root: Path) -> None:
    first = start("write", 1.5, *add_args(root, "p1.png", "boat", "first"))
    wait_for(first, "writing")
    code2, out2, err2 = finish(start("none", 0, *add_args(root, "p2.png", "boat", "second")))
    code1, _, _ = finish(first)
    assert code1 == 0
    assert code2 == 2 and out2 == ""
    assert "boat.png is already in the gallery folder" in err2
    assert listed(root) == [{"file": "/assets/memes/boat.png", "alt": "first"}]
    saved = root / "assets" / "memes" / "boat.png"
    assert saved.read_bytes() == mg.scan((root.parent / "p1.png").read_bytes()).clean
    assert mg.check(root)["ok"]


def test_two_adds_at_once_never_list_more_than_the_page_shows(tmp_path: Path) -> None:
    memes = [{"file": f"/assets/memes/m{i}.png", "alt": "x"} for i in range(mg.MAX_SHOWN - 1)]
    root = site(tmp_path / "site", memes, {f"m{i}.png": make_png() for i in range(len(memes))})
    (tmp_path / "p1.png").write_bytes(make_png(4, 3))
    (tmp_path / "p2.png").write_bytes(make_png(5, 6))
    first = start("write", 1.5, *add_args(root, "p1.png", "last-a", "first"))
    wait_for(first, "writing")
    code2, _, err2 = finish(start("none", 0, *add_args(root, "p2.png", "last-b", "second")))
    assert finish(first)[0] == 0
    assert code2 == 2 and f"already has {mg.MAX_SHOWN} memes" in err2
    assert len(listed(root)) == mg.MAX_SHOWN
    assert mg.check(root)["ok"]


def test_an_add_waits_for_one_that_is_writing_instead_of_failing(root: Path) -> None:
    first = start("write", 1.0, *add_args(root, "p1.png", "boat-a", "first"))
    wait_for(first, "writing")
    began = time.monotonic()
    code, _, err = finish(start("none", 0, *add_args(root, "p2.png", "boat-b", "second")))
    assert code == 0, err
    assert time.monotonic() - began >= 0.5  # it really waited for the lock
    assert finish(first)[0] == 0
    assert len(listed(root)) == 2


# ------------------------------------------------------------------- a lock held too long

def test_a_stuck_holder_stops_the_add_with_a_plain_message_and_changes_nothing(
        root: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(gallery_lock, "WAIT_SECONDS", 0.3)
    before = (root / "assets" / "memes" / "gallery.json").read_bytes()
    holder = Holder(root)
    try:
        assert mg.main(add_args(root, "p1.png", "boat", "alt")) == 2
    finally:
        holder.stop()
    err = capsys.readouterr().err
    assert err.startswith("not added: " + BUSY)
    assert f"process {holder.proc.pid}" in err and "Nothing was changed" in err
    assert "Traceback" not in err and err.count("\n") == 1
    assert (root / "assets" / "memes" / "gallery.json").read_bytes() == before
    assert folder(root) == ["gallery.json"]


def test_a_lock_held_by_something_else_names_no_one(root: Path) -> None:
    holder = Holder(root, raw=True, note=b"pid=1 since=evil cmd=\x1b[2Jrm -rf /\n")
    try:
        with pytest.raises(gallery_lock.GalleryBusy) as caught, gallery_lock.hold(root, wait=0):
            pass  # pragma: no cover
    finally:
        holder.stop()
    msg = str(caught.value)
    assert msg.startswith(BUSY + " and hasn't") and "process" not in msg
    assert "\x1b" not in msg and "rm -rf" not in msg


def test_a_killed_add_frees_the_lock(root: Path) -> None:
    first = start("write", 30, *add_args(root, "p1.png", "boat-a", "first"))
    wait_for(first, "writing")
    first.send_signal(signal.SIGKILL)
    first.wait(timeout=10)
    assert finish(start("none", 0, *add_args(root, "p2.png", "boat-b", "second")))[0] == 0
    assert [m["file"] for m in listed(root)] == ["/assets/memes/boat-b.png"]


def test_the_lock_is_free_after_a_refusal_and_after_success(root: Path) -> None:
    src = root.parent / "p1.png"
    mg.add(src, "one", "alt", None, root)
    with pytest.raises(mg.BadMeme, match="already"):
        mg.add(src, "one", "alt", None, root)
    (root / "assets" / "memes" / "stray.png").write_bytes(make_png())
    with pytest.raises(mg.BadMeme, match="fix the gallery first"):
        mg.add(src, "two", "alt", None, root)
    with gallery_lock.hold(root, wait=0):
        pass


def test_a_failed_list_write_removes_the_picture_and_frees_the_lock(
        root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orig, calls = mg._write_atomic, []

    def second_fails(path, data):
        calls.append(path)
        if len(calls) == 2:
            raise OSError(28, "No space left on device")
        return orig(path, data)
    monkeypatch.setattr(mg, "_write_atomic", second_fails)
    with pytest.raises(OSError):
        mg.add(root.parent / "p1.png", "boat", "alt", None, root)
    assert folder(root) == ["gallery.json"] and listed(root) == []
    with gallery_lock.hold(root, wait=0):
        pass


def test_check_and_inspect_never_wait_for_the_lock(
        root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mg.add(root.parent / "p1.png", "boat", "alt", None, root)
    holder = Holder(root)
    try:
        began = time.monotonic()
        assert mg.check(root)["ok"]
        assert mg.main(["check", "--root", str(root)]) == 0
        assert mg.main(["inspect", str(root.parent / "p2.png")]) == 0
        assert time.monotonic() - began < 2
    finally:
        holder.stop()
    assert "1 picture(s), ok" in capsys.readouterr().out


# ----------------------------------------------------------------- order and the lock file

def test_the_picture_is_read_and_cleaned_without_holding_the_lock(
        root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orig, calls = mg.scan, []

    def check_free(data):
        calls.append(data)
        if len(calls) <= 2:  # the new picture and its cleaned copy (the gallery check
            # scans the folder's pictures later, under the lock, on purpose)
            with gallery_lock.hold(root, wait=0):  # free: nobody holds it while cleaning
                pass
        return orig(data)
    monkeypatch.setattr(mg, "scan", check_free)
    mg.add(root.parent / "p1.png", "boat", "alt", None, root)
    assert calls[0] == (root.parent / "p1.png").read_bytes()
    assert len(listed(root)) == 1


@pytest.mark.parametrize("stem,alt,pic", [("../x", "a", "p1.png"), ("ok", "", "p1.png"),
                                          ("ok", "a", "missing.png"), ("ok", "a", "bad.png")])
def test_bad_input_is_refused_before_the_lock_is_touched(root: Path, stem: str, alt: str,
                                                         pic: str) -> None:
    (root.parent / "bad.png").write_bytes(make_png()[:50])
    with pytest.raises((mg.BadMeme, FileNotFoundError)):
        mg.add(root.parent / pic, stem, alt, None, root)
    assert not gallery_lock.lock_path(root).exists()


def test_the_gallery_is_checked_again_under_the_lock(
        root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A picture added while this one was being cleaned is seen, even in the same process."""
    orig = mg.scan
    state = {"done": False}

    def meanwhile(data):
        out = orig(data)
        if not state["done"]:
            state["done"] = True
            mg.add(root.parent / "p2.png", "boat", "other", None, root)
        return out
    monkeypatch.setattr(mg, "scan", meanwhile)
    with pytest.raises(mg.BadMeme, match="already in the gallery folder"):
        mg.add(root.parent / "p1.png", "boat", "alt", None, root)
    assert listed(root) == [{"file": "/assets/memes/boat.png", "alt": "other"}]


def test_lock_file_sits_at_the_top_of_the_site_and_is_private(root: Path) -> None:
    mg.add(root.parent / "p1.png", "boat", "alt", None, root)
    lock = gallery_lock.lock_path(root)
    assert lock == root / ".meme-gallery.lock"
    assert stat.S_IMODE(lock.stat().st_mode) == 0o600
    assert gallery_lock._NOTE.fullmatch(lock.read_text())
    assert folder(root) == ["boat.png", "gallery.json"]  # never inside the gallery folder
    assert mg.check(root)["ok"]


def test_a_planted_link_as_the_lock_file_is_refused(
        root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = root.parent / "elsewhere.txt"
    target.write_text("keep")
    gallery_lock.lock_path(root).symlink_to(target)
    assert mg.main(add_args(root, "p1.png", "boat", "alt")) == 2
    err = capsys.readouterr().err
    assert "gallery lock file" in err and "not a link" in err
    assert target.read_text() == "keep" and folder(root) == ["gallery.json"]


def test_a_lock_file_others_can_change_is_refused(root: Path) -> None:
    lock = gallery_lock.lock_path(root)
    lock.write_text("")
    os.chmod(lock, 0o666)
    with pytest.raises(mg.BadMeme, match="gallery lock file"):
        mg.add(root.parent / "p1.png", "boat", "alt", None, root)
    assert folder(root) == ["gallery.json"]


def test_a_pipe_as_the_lock_file_is_refused_without_hanging(root: Path) -> None:
    os.mkfifo(gallery_lock.lock_path(root), 0o600)
    with pytest.raises(secret_file.UnsafeFileError), gallery_lock.hold(root, wait=0):
        pass  # pragma: no cover


def test_only_sane_waits_are_allowed(root: Path) -> None:
    for bad in (-1, 61):
        with pytest.raises(ValueError, match="wait"), gallery_lock.hold(root, wait=bad):
            pass  # pragma: no cover


def test_the_shipped_lock_file_is_git_ignored_and_outside_the_site_assets() -> None:
    lines = (PROTOTYPE.parent / ".gitignore").read_text().splitlines()
    assert "/.meme-gallery.lock" in lines
    lock = gallery_lock.lock_path(mg.SITE_ROOT)
    assert lock.parent == mg.SITE_ROOT and "assets" not in lock.parts
