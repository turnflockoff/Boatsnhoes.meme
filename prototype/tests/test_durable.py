"""`durable-v1` (code audit seventy-first pass): a file a tool says it saved is still there
after a power cut.

Saving a file safely takes two flushes. The tools already flushed the file's bytes (or wrote
through `out_file`, which does both), but the tools that swap a file into place with
`os.replace`, give it its name with `os.link`/`rename`, or create it once and keep it, never
flushed the *folder*. The folder is where the name lives: until it reaches the disk, a power
cut can bring back the old file (a key rotated away, the old model pin, the old pool) or no
file at all (a worker's new key, a downloaded model). `publish_report add` flushed nothing.

These tests record, in order, every name change and every flush the code asks the system
for, and check that each name change is flushed before the next one and before the tool
returns. They can't cut the power; what they prove is that the code asks the disk to keep
what it said it saved, in the right order.
"""
from __future__ import annotations

import json
import os
import sqlite3
import stat
from pathlib import Path
from typing import Any

import pytest

from app import challenge_pool, durable, key_rotation, release, secret_file
from app import meme_gallery as mg
from app import model_registry as mr
from app import publish_report as pub
from app.ledger import Ledger
from app.signing import ManifestSigner
from tests.test_audits import pinned  # noqa: F401  (pytest fixture)
from tests.test_meme_gallery import make_png, site
from tests.test_model_fetch import BODY, MODEL_ID, entry, entry_dict, ok, server
from tests.test_publish_report import add, two_periods
from tests.test_release_lock import rel  # noqa: F401  (pytest fixture)

POSIX = os.name == "posix"
posix_only = pytest.mark.skipif(not POSIX, reason="folder flushes are POSIX-only")
pytestmark = posix_only


def _id(path: Any) -> tuple[int, int]:
    st = os.stat(path)
    return st.st_dev, st.st_ino


class Disk:
    """Records name changes (`name`, folder id, path), new files (`new`, folder id, path) and
    flushes (`flush`, id, is_folder), in the order the code asked for them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.events: list[tuple[Any, ...]] = []
        real = {n: getattr(os, n) for n in ("fsync", "replace", "rename", "link", "open")}

        def fsync(fd: int) -> None:
            st = os.fstat(fd)
            self.events.append(("flush", (st.st_dev, st.st_ino), stat.S_ISDIR(st.st_mode)))
            real["fsync"](fd)

        def named(kind: str):
            def change(src: Any, dst: Any, *a: Any, **kw: Any) -> None:
                real[kind](src, dst, *a, **kw)
                self.events.append(("name", _id(Path(dst).parent), str(dst)))
            return change

        def open_(path: Any, flags: int, *a: Any, **kw: Any) -> int:
            fd = real["open"](path, flags, *a, **kw)
            if flags & os.O_CREAT and kw.get("dir_fd") is None:
                self.events.append(("new", _id(Path(path).parent), str(path)))
            return fd

        monkeypatch.setattr(os, "fsync", fsync)
        for kind in ("replace", "rename", "link"):
            monkeypatch.setattr(os, kind, named(kind))
        monkeypatch.setattr(os, "open", open_)

    def flushed(self) -> set[tuple[int, int]]:
        return {e[1] for e in self.events if e[0] == "flush"}

    def unflushed(self) -> list[str]:
        """Name changes not followed by a flush of their folder before the next name change
        (or the end), and new files still there at the end whose folder was never flushed
        after they were made. Temporary files that were renamed or removed, and lock files,
        don't count."""
        bad = []
        for i, ev in enumerate(self.events):
            if ev[0] not in ("name", "new"):
                continue
            if ev[0] == "new" and not os.path.lexists(ev[2]):
                continue  # a temporary file, renamed or removed since
            if ev[0] == "new" and ev[2].endswith(".lock"):
                continue  # lock files hold nothing; a lost one is simply made again
            for later in self.events[i + 1:]:
                if later[0] == "flush" and later[2] and later[1] == ev[1]:
                    break
                if ev[0] == "name" and later[0] == "name":
                    bad.append(ev[2])
                    break
            else:
                bad.append(ev[2])
        return bad


@pytest.fixture
def disk(monkeypatch: pytest.MonkeyPatch) -> Disk:
    return Disk(monkeypatch)


# -- the helper ---------------------------------------------------------------------------
def test_flush_folder_flushes_that_folder(tmp_path: Path, disk: Disk) -> None:
    durable.flush_folder(tmp_path)
    assert disk.events == [("flush", _id(tmp_path), True)]


def test_replace_swaps_then_flushes_the_folder(tmp_path: Path, disk: Disk) -> None:
    (tmp_path / "new").write_text("new")
    (tmp_path / "file").write_text("old")
    durable.replace(tmp_path / "new", tmp_path / "file")
    assert (tmp_path / "file").read_text() == "new"
    assert disk.unflushed() == [] and disk.events[-1] == ("flush", _id(tmp_path), True)


def test_a_folder_the_system_cant_flush_is_not_an_error(tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch
                                                         ) -> None:
    """Some file systems refuse to flush a folder (EINVAL); the file is saved all the same,
    so that is not reported as a failure (the same rule `out_file` has kept since 0.5.129)."""
    def refuse(fd: int) -> None:
        raise OSError(22, "Invalid argument")
    monkeypatch.setattr(os, "fsync", refuse)
    durable.flush_folder(tmp_path)
    durable.flush_folder(tmp_path / "missing")


def test_out_file_and_durable_flush_the_same_way(tmp_path: Path, disk: Disk) -> None:
    from app import out_file
    out_file.write_new(tmp_path / "r.json", b"{}")
    assert disk.unflushed() == []


# -- secret files: worker keys, pinned keys, the first signing key --------------------------
def test_a_new_secret_file_is_flushed_with_its_folder(tmp_path: Path, disk: Disk) -> None:
    secret_file.write_new(tmp_path / "keys" / "worker.key", b"bnhw_x\n", "worker key")
    assert disk.unflushed() == []
    assert _id(tmp_path / "keys") in disk.flushed()


def test_a_replaced_secret_file_is_flushed_with_its_folder(tmp_path: Path) -> None:
    secret_file.write_new(tmp_path / "keys" / "pin.key", b"old\n", "pinned key")
    mp = pytest.MonkeyPatch()
    try:
        disk = Disk(mp)
        secret_file.replace(tmp_path / "keys" / "pin.key", b"new\n", "pinned key")
    finally:
        mp.undo()
    assert disk.unflushed() == []
    assert (tmp_path / "keys" / "pin.key").read_bytes() == b"new\n"


def test_the_first_signing_key_is_flushed_with_its_folder(tmp_path: Path, disk: Disk) -> None:
    ManifestSigner.load_or_create(tmp_path / "coordinator.key")
    assert disk.unflushed() == []


# -- key rotation ---------------------------------------------------------------------------
def test_rotation_flushes_the_history_before_the_key_swap_and_the_swap_before_returning(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The order matters: if the swap reached the disk without the history, the new key
    would sign with no handover saying where it came from."""
    key = tmp_path / "coordinator.key"
    ManifestSigner.load_or_create(key)
    disk = Disk(monkeypatch)
    key_rotation.rotate(key, now=1_700_000_000)
    names = [e[2] for e in disk.events if e[0] == "name"]
    assert names[-2:] == [str(key_rotation.history_path(key)), str(key)]
    assert disk.unflushed() == []


def test_finishing_a_half_done_rotation_flushes_the_swap(tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch
                                                         ) -> None:
    key = tmp_path / "coordinator.key"
    ManifestSigner.load_or_create(key)
    real_replace = os.replace

    def crash_on_key_swap(src: Any, dst: Any) -> None:
        if Path(dst) == key:
            raise KeyboardInterrupt  # stands in for a crash between the two steps
        real_replace(src, dst)
    monkeypatch.setattr(os, "replace", crash_on_key_swap)
    with pytest.raises(KeyboardInterrupt):
        key_rotation.rotate(key, now=1_700_000_000)
    monkeypatch.undo()
    assert key_rotation.pending_path(key).exists()
    disk = Disk(monkeypatch)
    key_rotation.rotate(key, now=1_700_000_100)
    assert not key_rotation.pending_path(key).exists()
    assert [e[2] for e in disk.events if e[0] == "name"] == [str(key)]
    assert disk.unflushed() == []


# -- model registry and downloads -----------------------------------------------------------
def test_a_new_pin_is_flushed_with_the_registry_folder(tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({"models": [entry_dict()]}))
    model = tmp_path / "tiny.gguf"
    model.write_bytes(BODY)
    disk = Disk(monkeypatch)
    mr.pin(MODEL_ID, model, reg)
    assert json.loads(reg.read_text())["models"][0]["sha256"]
    assert disk.unflushed() == []


def test_a_finished_download_is_flushed_with_its_folder(tmp_path: Path, disk: Disk) -> None:
    client, _ = server({entry().source_url: ok()})
    got = mr.download(entry(pinned=True), tmp_path / "m", client=client)
    assert got.path.read_bytes() == BODY
    assert disk.unflushed() == []
    assert _id(got.path) in disk.flushed()


# -- challenge pool, gallery, release signatures --------------------------------------------
def test_a_saved_challenge_pool_is_flushed_with_its_folder(tmp_path: Path, disk: Disk) -> None:
    challenge_pool.save_pool(tmp_path / "pool.json", {"format": "x", "challenges": []})
    assert disk.unflushed() == []


def test_a_gallery_add_flushes_the_picture_and_the_list(tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    root = site(tmp_path / "site")
    (tmp_path / "p1.png").write_bytes(make_png(4, 3))
    disk = Disk(monkeypatch)
    mg.add(tmp_path / "p1.png", "boat", "a boat", None, root)
    names = [Path(e[2]).name for e in disk.events if e[0] == "name"]
    assert "boat.png" in names and "gallery.json" in names
    assert disk.unflushed() == []


def test_a_second_release_signature_is_flushed_with_its_folder(rel: dict,  # noqa: F811
                                                               monkeypatch: pytest.MonkeyPatch
                                                               ) -> None:
    release.sign_release(rel["manifest"], rel["keys"]["alice"], "alice")
    disk = Disk(monkeypatch)
    release.sign_release(rel["manifest"], rel["keys"]["bob"], "bob")
    assert [e[2] for e in disk.events if e[0] == "name"] == [str(rel["sigs"])]
    assert disk.unflushed() == []


# -- publish_report -------------------------------------------------------------------------
@pytest.mark.usefixtures("pinned")
def test_a_published_period_is_on_disk_before_the_index_points_at_it(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Before: no flush at all. A power cut after "published" could leave an index naming a
    period whose files were empty or missing, which `publish_report check` (and CI) refuse."""
    s = two_periods(tmp_path)
    disk = Disk(monkeypatch)
    entry_ = add(s, 1)
    period = s["dir"] / entry_["id"]
    flushed = disk.flushed()
    for name in ("report.json", "ledger-copy.sqlite3", "SHA256SUMS"):
        assert _id(period / name) in flushed, name
    assert _id(period) in flushed and _id(s["dir"] / pub.INDEX_NAME) in flushed
    assert disk.unflushed() == []
    # The period's folder is flushed (and renamed into place) before the index changes.
    names = [e[2] for e in disk.events if e[0] == "name"]
    assert names == [str(period), str(s["dir"] / pub.INDEX_NAME)]
    first_index_write = next(i for i, e in enumerate(disk.events)
                             if e[0] == "name" and e[2].endswith(pub.INDEX_NAME))
    before = disk.events[:first_index_write]
    assert ("flush", _id(s["dir"]), True) in before
    assert ("flush", _id(period), True) in before


# -- the ledger -----------------------------------------------------------------------------
def test_the_ledger_commits_with_full_sync_even_where_sqlite_defaults_lower(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """In WAL mode with `synchronous=NORMAL` (the default some SQLite builds ship) the last
    commits before a power cut can be lost: a rig told "accepted" could lose the result.
    The ledger asks for FULL on every connection that can write."""
    real_connect = sqlite3.connect

    def lower_default(*a: Any, **kw: Any) -> sqlite3.Connection:
        db = real_connect(*a, **kw)
        db.execute("PRAGMA synchronous=NORMAL")
        return db
    monkeypatch.setattr(sqlite3, "connect", lower_default)
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    db = ledger._connect()
    try:
        assert db.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
    finally:
        db.close()
