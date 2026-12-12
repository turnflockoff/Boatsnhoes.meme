"""`publish-lock-v1`: one `publish_report add`/`keys` at a time changes a reports folder
(app/publish_lock.py).

Shown on 0.5.124 with real processes (docs/BUILD-LOG.md): two `add` runs for overlapping
periods both checked against the same old index, both printed "published", and left a folder
that `publish_report check` (and CI) refuses; the same `add` twice ended in a traceback; and
every run wrote the index through one shared temporary name. These tests run the second
command as a real process while the first is between its checks and its writes, the way it
happens on a real machine.
"""
from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from app import publish_lock
from app import publish_report as pub
from app.ledger_copy import export_copy
from tests.test_audits import T0, pinned  # noqa: F401  (pytest fixture)
from tests.test_ledger_copy import UNTIL
from tests.test_publish_report import LATER, add, signed, snapshot, two_periods

PROTOTYPE = Path(__file__).resolve().parents[1]
BUSY = "another publish_report command is changing this reports folder"

# `publish_report` as its own process, like a second terminal. The clock is the tests'
# clock, and the first run can pause after its checks (a slow disk is enough for that).
CLI = ("import os, sys, time\n"
       "from app import publish_report as p\n"
       "pause = float(sys.argv[1])\n"
       "orig = p.plan\n"
       "def slow(*a, **k):\n"
       "    e = orig(*a, **k)\n"
       "    print('checked', flush=True)\n"
       "    time.sleep(pause)\n"
       "    return e\n"
       "p.plan = slow\n"
       "now = float(os.environ['FAKE_NOW'])\n"
       "p.time.time = lambda: now\n"
       "sys.exit(p.main(sys.argv[2:]))\n")


def start(pause: float, *args: str) -> subprocess.Popen[str]:
    env = {**os.environ, "PYTHONPATH": str(PROTOTYPE), "FAKE_NOW": str(LATER)}
    return subprocess.Popen([sys.executable, "-c", CLI, str(pause), *args], cwd=PROTOTYPE,
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)


def add_args(s: dict, report: Path, copy: Path) -> list[str]:
    return ["add", str(report), str(copy), "--dir", str(s["dir"]), "--public-key", s["key"]]


def wait_checked(proc: subprocess.Popen[str]) -> None:
    """Block until the first run has passed every check and is about to write."""
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == "checked"


def finish(proc: subprocess.Popen[str]) -> tuple[int, str, str]:
    out, err = proc.communicate(timeout=60)
    return proc.returncode, out, err


def overlapping(tmp_path: Path, s: dict) -> tuple[Path, Path]:
    """A second, different report and copy for [UNTIL, T0+500), which overlaps period 2."""
    export_copy(s["ledger"].path, tmp_path / "copy-3.sqlite3", T0 + 500, T0 + 600)
    report = tmp_path / "report-3.json"
    report.write_text(json.dumps(signed(s["client"], UNTIL, T0 + 500)))
    return report, tmp_path / "copy-3.sqlite3"


def index_ids(s: dict) -> list[str]:
    return [p["id"] for p in json.loads((s["dir"] / pub.INDEX_NAME).read_text())["periods"]]


class Holder:
    """Another process holding the folder's lock (`raw`: flock only, writes no note)."""

    def __init__(self, folder: Path, raw: bool = False, note: bytes | None = None) -> None:
        lock = publish_lock.lock_path(folder)
        if note is not None:
            lock.write_bytes(note)
            os.chmod(lock, 0o600)
        code = ("import fcntl, os, sys\n"
                "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
                "fcntl.flock(fd, fcntl.LOCK_EX)\n" if raw else
                "import sys\nfrom app import publish_lock\n"
                "cm = publish_lock.hold(sys.argv[2], 'add'); cm.__enter__()\n")
        code += "print('held', flush=True)\nsys.stdin.read()\n"
        self.proc = subprocess.Popen([sys.executable, "-c", code, str(lock), str(folder)],
                                     cwd=PROTOTYPE,
                                     env={**os.environ, "PYTHONPATH": str(PROTOTYPE)},
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert self.proc.stdout is not None
        assert self.proc.stdout.readline().strip() == "held"

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)


@pytest.fixture
def periods(tmp_path: Path, pinned) -> dict:  # noqa: F811
    return two_periods(tmp_path)


def test_two_adds_for_overlapping_periods_cant_both_publish(tmp_path: Path,
                                                            periods: dict) -> None:
    s = periods
    add(s, 1)
    report3, copy3 = overlapping(tmp_path, s)
    first = start(2.0, *add_args(s, s["r2"], s["c2"]))
    wait_checked(first)
    second = start(0.0, *add_args(s, report3, copy3))
    code2, out2, err2 = finish(second)
    code1, out1, _ = finish(first)
    assert code1 == 0 and "published" in out1
    assert code2 == 2 and BUSY in err2 and "Nothing was changed" in err2
    assert "published" not in out2 and "Traceback" not in err2
    assert len(index_ids(s)) == 2
    assert pub.check_folder(s["dir"], s["key"]) == []


def test_the_same_add_twice_publishes_once_without_a_traceback(periods: dict) -> None:
    s = periods
    first = start(2.0, *add_args(s, s["r1"], s["c1"]))
    wait_checked(first)
    second = start(0.0, *add_args(s, s["r1"], s["c1"]))
    code2, _, err2 = finish(second)
    code1, _, _ = finish(first)
    assert (code1, code2) == (0, 2)
    assert BUSY in err2 and "Traceback" not in err2
    assert len(index_ids(s)) == 1
    assert sorted(p.name for p in s["dir"].iterdir()) == [index_ids(s)[0], pub.INDEX_NAME]
    assert pub.check_folder(s["dir"], s["key"]) == []


def test_the_message_names_the_command_and_process_holding_it(periods: dict) -> None:
    s = periods
    first = start(2.0, *add_args(s, s["r1"], s["c1"]))
    wait_checked(first)
    second = start(0.0, *add_args(s, s["r2"], s["c2"]))
    _, _, err2 = finish(second)
    finish(first)
    assert f"(`publish_report add`, process {first.pid}, started " in err2


def test_library_add_is_refused_while_held_and_changes_nothing(periods: dict) -> None:
    s = periods
    add(s, 1)
    before = snapshot(s["dir"])
    holder = Holder(s["dir"])
    try:
        with pytest.raises(pub.PublishError, match=BUSY):
            add(s, 2)
    finally:
        holder.stop()
    assert snapshot(s["dir"]) == before
    add(s, 2)  # freed: works now
    assert len(index_ids(s)) == 2


def test_keys_is_refused_while_an_add_holds_the_folder(tmp_path: Path, periods: dict) -> None:
    s = periods
    add(s, 1)
    before = snapshot(s["dir"])
    holder = Holder(s["dir"])
    try:
        with pytest.raises(pub.PublishError, match=BUSY):
            pub.publish_keys(tmp_path / "any.history.json", s["dir"])
    finally:
        holder.stop()
    assert snapshot(s["dir"]) == before
    assert not (s["dir"] / pub.KEYS_NAME).exists()


def test_check_and_dry_run_still_read_while_held(periods: dict, capsys) -> None:
    s = periods
    add(s, 1)
    holder = Holder(s["dir"])
    try:
        assert pub.check_folder(s["dir"], s["key"]) == []
        entry = pub.plan(s["r2"], s["c2"], s["dir"], s["key"], LATER)
        assert entry["id"] not in index_ids(s)
        assert pub.main(["check", "--dir", str(s["dir"]), "--public-key", s["key"]]) == 0
    finally:
        holder.stop()
    assert "OK: 1 published period(s)" in capsys.readouterr().out


def test_freed_when_the_holder_ends_even_by_kill_9(periods: dict) -> None:
    s = periods
    holder = Holder(s["dir"])
    os.kill(holder.proc.pid, signal.SIGKILL)
    holder.proc.wait(timeout=10)
    add(s, 1)
    assert len(index_ids(s)) == 1


def test_freed_after_a_refusal_and_after_success(periods: dict) -> None:
    s = periods
    with pytest.raises(pub.PublishError):
        add(s, 2)  # period 2 can't come first: period 1's results would be in no period
    add(s, 1)
    add(s, 2)
    assert len(index_ids(s)) == 2
    # Nothing left open: the lock can be taken straight away by another process.
    Holder(s["dir"], raw=True).stop()


def test_the_lock_is_next_to_the_folder_and_never_published(periods: dict) -> None:
    s = periods
    add(s, 1)
    lock = publish_lock.lock_path(s["dir"])
    assert lock == s["dir"].with_name("reports.lock") and lock.exists()
    assert not any(p.name.endswith(".lock") for p in s["dir"].rglob("*"))
    assert pub.check_folder(s["dir"], s["key"]) == []
    gitignore = (PROTOTYPE.parent / ".gitignore").read_text().splitlines()
    assert "/reports.lock" in gitignore
    assert pub.DEFAULT_DIR.name == "reports"


def test_lock_file_is_owner_only_and_says_who_holds_it(periods: dict) -> None:
    s = periods
    with publish_lock.hold(s["dir"], "keys"):
        lock = publish_lock.lock_path(s["dir"])
        assert stat.S_IMODE(lock.stat().st_mode) == 0o600
        note = lock.read_text()
        assert note.startswith(f"pid={os.getpid()} since=") and note.endswith(" cmd=keys\n")


def test_a_planted_link_is_refused_and_its_target_untouched(tmp_path: Path,
                                                            periods: dict) -> None:
    s = periods
    target = tmp_path / "precious.txt"
    target.write_text("keep me")
    publish_lock.lock_path(s["dir"]).symlink_to(target)
    with pytest.raises(pub.PublishError, match="not a link"):
        add(s, 1)
    assert target.read_text() == "keep me"
    assert not s["dir"].exists()


def test_a_lock_file_others_can_change_is_refused(periods: dict) -> None:
    s = periods
    lock = publish_lock.lock_path(s["dir"])
    lock.write_text("")
    os.chmod(lock, 0o666)
    with pytest.raises(pub.PublishError):
        add(s, 1)
    assert not s["dir"].exists()


def test_a_strange_note_is_never_printed(periods: dict) -> None:
    s = periods
    holder = Holder(s["dir"], raw=True,
                    note=b"pid=1 since=2026-01-01T00:00:00Z cmd=add\x1b[2J run rm -rf ~\n")
    try:
        with pytest.raises(pub.PublishError) as info:
            add(s, 1)
    finally:
        holder.stop()
    msg = str(info.value)
    assert BUSY in msg and "rm -rf" not in msg and "\x1b" not in msg and "process 1" not in msg


def test_the_index_never_goes_through_a_shared_temporary_name(tmp_path: Path,
                                                              periods: dict) -> None:
    """The old code wrote `index.json.partial` by name: a link planted there sent the index
    into another file, and the link itself became `index.json`."""
    s = periods
    s["dir"].mkdir()
    target = tmp_path / "elsewhere.json"
    target.write_text("untouched")
    (s["dir"] / "index.json.partial").symlink_to(target)
    add(s, 1)
    assert target.read_text() == "untouched"
    index = s["dir"] / pub.INDEX_NAME
    assert not index.is_symlink() and index_ids(s)
    assert stat.S_IMODE(index.stat().st_mode) == 0o644
    assert not [p for p in s["dir"].iterdir() if p.name.startswith(".index.json.")]


def test_a_failed_index_write_leaves_no_temporary_file(periods: dict,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    s = periods
    s["dir"].mkdir()

    def broken(src, dst):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(pub.os, "replace", broken)
    with pytest.raises(OSError):
        pub._write_json(s["dir"] / pub.INDEX_NAME, {"x": 1})
    assert list(s["dir"].iterdir()) == []


def test_only_add_and_keys_take_it(periods: dict) -> None:
    with pytest.raises(ValueError), publish_lock.hold(periods["dir"], "check"):
        pass


def test_no_lock_where_the_system_has_none(periods: dict,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    s = periods
    monkeypatch.setattr(publish_lock, "fcntl", None)
    add(s, 1)
    assert len(index_ids(s)) == 1
    assert not publish_lock.lock_path(s["dir"]).exists()


def test_the_cli_says_refused_with_exit_2(periods: dict, capsys) -> None:
    s = periods
    holder = Holder(s["dir"])
    try:
        code = pub.main(["add", str(s["r1"]), str(s["c1"]), "--dir", str(s["dir"]),
                         "--public-key", s["key"], "--min-wait-hours", "0"])
    finally:
        holder.stop()
    err = capsys.readouterr().err
    assert code == 2 and err.startswith("refused: " + BUSY)
