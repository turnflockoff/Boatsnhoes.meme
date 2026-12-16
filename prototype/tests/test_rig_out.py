"""The rig tools' --out: checked before anything runs, written whole, never lost
(`rig-out-v1`, code audit sixty-ninth pass, 0.5.133).

Before, `gpu_run`, `gpu_sensors`, `hw_inventory`, `phase3_check`, `rehearsal` and
`repeat_check compare` checked only `os.path.exists` (or nothing) before their work and
wrote with `open(path, "x")` at the end. Shown with real runs on 0.5.132: a `gpu_run`
recording or a `gpu_sensors` watch ran in full and then crashed with a traceback on a
missing folder, or refused a link to nothing, and the run's report was lost; a file saved
at the name meanwhile threw the report away too. Now the name is refused before anything
runs, the file is written whole or not at all, and if it still can't be saved at the end
the report is printed instead.

The "GPU" here is a fake amdgpu sysfs tree; nothing in this file touches a real card.
"""
from __future__ import annotations

import errno
import json
import os
import stat
from pathlib import Path

import pytest

from app import gpu_run as gr
from app import gpu_sensors as gs
from app import hw_inventory as hw
from app import out_file, rehearsal, repeat_check
from app import phase3_check as p3
from tests.test_gpu_run import child, work_on
from tests.test_gpu_sensors import make_card
from tests.test_repeat_check import fake_cli, payload, pinned  # noqa: F401 (fixture)

FAST = 0.05


@pytest.fixture
def rig(tmp_path):
    root = tmp_path / "sys"
    make_card(root, 0, slot="0000:01:00.0", busy=0)
    return make_card(root, 1, slot="0000:02:00.0", busy=0)


def gpu_run(rig, out, command):
    return gr.main(["--card", "card1", "--interval", "0.05", "--timeout", "30",
                    "--out", str(out), "--", *command], sysfs_root=rig, min_interval=FAST)


def leftovers(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.name.endswith(".partial"))


# ------------------------------------------------------------------ gpu_run


def test_gpu_run_missing_folder_refused_before_the_test(rig, tmp_path, capsys):
    marker = tmp_path / "ran"
    code = gpu_run(rig, tmp_path / "nope" / "run.json",
                   child(f"open({str(marker)!r}, 'w').write('x')"))
    assert code == 2
    assert not marker.exists()
    err = capsys.readouterr().err
    assert "does not exist" in err and "Nothing was run or written." in err


def test_gpu_run_link_to_nothing_refused_before_the_test(rig, tmp_path, capsys):
    out = tmp_path / "run.json"
    target = tmp_path / "elsewhere.json"
    out.symlink_to(target)
    marker = tmp_path / "ran"
    assert gpu_run(rig, out, child(f"open({str(marker)!r}, 'w').write('x')")) == 2
    assert not marker.exists() and not target.exists()
    assert "(a link)" in capsys.readouterr().err


def test_gpu_run_folder_removed_during_the_test_prints_the_report(rig, tmp_path, capsys):
    folder = tmp_path / "reports"
    folder.mkdir()
    # The "GPU work" removes the folder the report was going to: the run happened, so its
    # evidence must not be lost.
    command = child(f"import os, sys; os.rmdir({str(folder)!r}); sys.stdout.write('hi')")
    assert gpu_run(rig, folder / "run.json", command) == 2
    printed = capsys.readouterr()
    assert "not saved" in printed.err and "printed below" in printed.err
    report = json.loads(printed.out)
    assert report["schema_version"] == gr.SCHEMA_VERSION and report["evidence"]["exit_ok"]
    assert "Traceback" not in printed.err


def test_gpu_run_file_saved_meanwhile_is_kept_and_report_printed(rig, tmp_path, capsys):
    out = tmp_path / "run.json"
    command = child(f"open({str(out)!r}, 'w').write('keep me')")
    assert gpu_run(rig, out, command) == 2
    assert out.read_text() == "keep me"
    printed = capsys.readouterr()
    assert "kept as it is" in printed.err
    assert json.loads(printed.out)["evidence"]["exit_ok"] is True
    assert leftovers(tmp_path) == []


def test_gpu_run_write_error_leaves_no_short_file(rig, tmp_path, capsys, monkeypatch):
    def full(fd, data):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(out_file.os, "write", full)
    out = tmp_path / "run.json"
    assert gpu_run(rig, out, work_on(rig, "card1", seconds=0.2)) == 2
    assert not os.path.lexists(out) and leftovers(tmp_path) == []
    printed = capsys.readouterr()
    assert "No space left" in printed.err and json.loads(printed.out)["evidence"]


def test_gpu_run_saved_report_is_whole_and_readable(rig, tmp_path, capsys):
    out = tmp_path / "run.json"
    old = os.umask(0o077)
    try:
        assert gpu_run(rig, out, work_on(rig, "card1", seconds=0.2)) in (0, 1)
    finally:
        os.umask(old)
    assert json.loads(out.read_text())["evidence"]["exit_ok"]
    assert stat.S_IMODE(out.stat().st_mode) == 0o644  # rig reports are handed on
    assert leftovers(tmp_path) == []
    assert "saved" in capsys.readouterr().out


# ------------------------------------------------------------------ gpu_sensors


def test_gpu_sensors_missing_folder_refused_before_the_watch(rig, tmp_path, capsys):
    sleeps = []
    code = gs.main(["--samples", "5", "--interval", "1", "--out",
                    str(tmp_path / "nope" / "s.json")], sysfs_root=rig.parent.parent,
                   sleep=sleeps.append)
    assert code == 2 and sleeps == []
    assert "does not exist" in capsys.readouterr().err


def test_gpu_sensors_link_to_nothing_refused_before_the_watch(rig, tmp_path, capsys):
    out = tmp_path / "s.json"
    out.symlink_to(tmp_path / "elsewhere.json")
    sleeps = []
    assert gs.main(["--samples", "5", "--interval", "1", "--out", str(out)],
                   sysfs_root=rig.parent.parent, sleep=sleeps.append) == 2
    assert sleeps == [] and not (tmp_path / "elsewhere.json").exists()


def test_gpu_sensors_folder_removed_during_the_watch_prints_the_report(rig, tmp_path,
                                                                        capsys):
    folder = tmp_path / "reports"
    folder.mkdir()
    assert gs.main(["--samples", "2", "--interval", "1", "--out", str(folder / "s.json")],
                   sysfs_root=rig.parent.parent,
                   sleep=lambda _s: folder.exists() and folder.rmdir()) == 2
    printed = capsys.readouterr()
    assert "not saved" in printed.err
    assert json.loads(printed.out)["schema_version"] == gs.SCHEMA_VERSION


# ------------------------------------------------------------------ hw_inventory


def test_hw_inventory_missing_folder_refused_before_reading(tmp_path, monkeypatch, capsys):
    def boom():
        raise AssertionError("the inventory was collected")
    monkeypatch.setattr(hw, "collect_inventory", boom)
    assert hw.main(["--out", str(tmp_path / "nope" / "inv.json")]) == 2
    assert "Nothing was read or written." in capsys.readouterr().err


# ------------------------------------------------------------------ phase3_check


def test_phase3_check_out_refused_before_reading_reports(tmp_path, monkeypatch, capsys):
    def boom(*_a, **_k):
        raise AssertionError("a report was read")
    monkeypatch.setattr(p3, "load_report", boom)
    link = tmp_path / "check.json"
    link.symlink_to(tmp_path / "elsewhere.json")
    assert p3.main(["--inventory", "inv.json", "run.json", "--out", str(link)]) == 2
    assert p3.main(["--inventory", "inv.json", "--out",
                    str(tmp_path / "nope" / "check.json")]) == 2
    err = capsys.readouterr().err
    assert "(a link)" in err and "does not exist" in err and "Traceback" not in err


# ------------------------------------------------------------------ rehearsal


def test_rehearsal_out_refused_before_any_coordinator(tmp_path, monkeypatch, capsys):
    def boom(*_a, **_k):
        raise AssertionError("a coordinator was started")
    monkeypatch.setattr(rehearsal, "local_coordinator", boom)
    link = tmp_path / "r.json"
    link.symlink_to(tmp_path / "elsewhere.json")
    assert rehearsal.main(["--local", "--out", str(link)]) == 2
    assert rehearsal.main(["--local", "--out", str(tmp_path / "nope" / "r.json")]) == 2
    err = capsys.readouterr().err
    assert "(a link)" in err and "does not exist" in err
    assert "no coordinator was contacted" in err


def test_rehearsal_file_saved_meanwhile_is_kept_and_report_printed(tmp_path, monkeypatch,
                                                                   capsys):
    out = tmp_path / "r.json"
    real_run = rehearsal.Rehearsal.run

    def run_then_someone_saves(self):
        report = real_run(self)
        out.write_text("keep me")
        return report
    monkeypatch.setattr(rehearsal.Rehearsal, "run", run_then_someone_saves)
    assert rehearsal.main(["--local", "--out", str(out)]) == 2
    assert out.read_text() == "keep me"
    printed = capsys.readouterr()
    assert "kept as it is" in printed.err
    report = json.loads(printed.out[:printed.out.rindex("}") + 1])
    assert report["all_passed"] is True
    assert leftovers(tmp_path) == []


# ------------------------------------------------------------------ repeat_check


def test_repeat_check_compare_out_checked_first_and_stays_owner_only(
        pinned, tmp_path, monkeypatch, capsys):  # noqa: F811 (fixture)
    fake_cli(tmp_path, monkeypatch, ["Ahoy there", "Ahoy there"])
    job = tmp_path / "job.json"
    job.write_text(payload())
    folder = tmp_path / "card0"
    assert repeat_check.main(["collect", "--payload", str(job), "--runs", "2",
                              "--label", "card0", "--out-dir", str(folder)]) == 0
    capsys.readouterr()
    # an impossible name is refused before the folders are even read
    assert repeat_check.main(["compare", str(tmp_path / "no-such-folder"), "--out",
                              str(tmp_path / "nope" / "r.json")]) == 2
    assert "does not exist; make it first" in capsys.readouterr().err
    report = tmp_path / "r.json"
    assert repeat_check.main(["compare", str(folder), "--out", str(report)]) == 0
    assert stat.S_IMODE(report.stat().st_mode) == 0o600
    assert json.loads(report.read_text())["schema"] == "bnh-repeat-check/1"
    assert leftovers(tmp_path) == []


def test_repeat_check_collect_link_or_missing_parent_refused_first(tmp_path, capsys):
    link = tmp_path / "card0"
    link.symlink_to(tmp_path / "elsewhere")
    missing_payload = str(tmp_path / "no-payload.json")
    assert repeat_check.main(["collect", "--payload", missing_payload, "--label", "c",
                              "--out-dir", str(link)]) == 2
    assert repeat_check.main(["collect", "--payload", missing_payload, "--label", "c",
                              "--out-dir", str(tmp_path / "nope" / "card0")]) == 2
    err = capsys.readouterr().err
    assert "already exists" in err and "does not exist" in err
    assert "no payload file" not in err  # refused before reading anything


# ------------------------------------------------------------------ helper


def test_save_or_show_prints_strangers_text_as_ascii_only(tmp_path, capsys):
    data = json.dumps({"tail": "ok \x1b[2J\u009b31m \u202e done"}, ensure_ascii=False)
    assert out_file.save_or_show(tmp_path / "nope" / "x.json", data.encode()) is False
    out = capsys.readouterr().out
    assert out.isascii() and "\\u009b" in out and "\\u202e" in out
    assert json.loads(out)["tail"].endswith("done")


def test_save_or_show_saves_with_the_mode_asked(tmp_path):
    path = tmp_path / "x.json"
    assert out_file.save_or_show(path, b'{"a": 1}\n', mode=0o600) is True
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and path.read_bytes() == b'{"a": 1}\n'
