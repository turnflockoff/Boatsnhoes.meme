"""`tool-path-v1` (code audit ninetieth pass): which `lspci`, `vulkaninfo` and `uname` the
rig tools run.

`app.hw_inventory` (the rig inventory) and `app.gpu_probe_cli` (the volunteer probe linked
from /contribute) start three read-only system programs by name. Before 0.5.164 the name was
looked up on the caller's PATH as-is, and three ordinary PATH set-ups made them run a planted
file instead, as the person running the tool (shown on 0.5.163 on the cloud machine):

  * a `.` in PATH, or an empty entry (`PATH=/usr/bin:/bin:`, an easy slip with
    `PATH=$PATH:$EXTRA` when EXTRA is empty), both mean "the folder you're standing in":
    a `vulkaninfo` file in that folder ran;
  * a folder on PATH that other accounts can write (`chmod 777` on a shared tools folder):
    another account's `lspci` there ran.

The rule: only absolute PATH entries are searched, and a copy is used only when it passes
`run-files-v1` (a regular file, owned by you or root, that nobody else can change, in folders
nobody else can change). Copies passed over are named in the report, and the program that
ran is recorded.

Each fake program prints a marker, so a test sees whether it ran (not just what was found).
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from app import gpu_probe, phase3_check
from app import hw_inventory as hw

PROTO = Path(__file__).resolve().parents[1]
POSIX = os.name == "posix"
pytestmark = pytest.mark.skipif(not POSIX, reason="PATH and permission rules are POSIX")


def _tool(folder: Path, name: str, marker: str, *, mode: int = 0o755) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(f"#!/bin/sh\necho {marker} \"PATH=$PATH\"\n")
    path.chmod(mode)
    return path


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """A private folder for the test (pytest's tmp_path parents are the user's own)."""
    tmp_path.chmod(0o700)
    return tmp_path


def _ran(result: hw.CommandResult, marker: str) -> bool:
    return marker in result.stdout


# --- the folder you're standing in -----------------------------------------------------------

# `{other}` is a second private folder, not /bin: a machine with vulkan-tools installed (a rig,
# or this cloud machine once it had Mesa for the GPU-file tests) has a real /bin/vulkaninfo,
# and finding it is right, not the failure this test looks for (0.5.181).
@pytest.mark.parametrize("path_value", [".:{safe}", "{safe}:", "{safe}::{other}", ":{safe}",
                                        "here:{safe}"])
def test_relative_or_empty_path_entries_never_run_a_planted_tool(home, monkeypatch, path_value):
    cwd = home / "downloads"
    _tool(cwd, "vulkaninfo", "PLANTED")
    _tool(cwd / "here", "vulkaninfo", "PLANTED")
    safe = home / "safe"
    safe.mkdir()
    other = home / "other"
    other.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("PATH", path_value.format(safe=safe, other=other))
    result = hw.run_command(["vulkaninfo", "--summary"])
    assert not _ran(result, "PLANTED")
    assert result.available is False
    assert any("relative" in s and "vulkaninfo" in s for s in result.skipped)


def test_a_safe_copy_after_a_relative_entry_is_the_one_that_runs(home, monkeypatch):
    cwd = home / "downloads"
    _tool(cwd, "vulkaninfo", "PLANTED")
    safe = _tool(home / "safe", "vulkaninfo", "REAL")
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("PATH", f".:{safe.parent}")
    result = hw.run_command(["vulkaninfo", "--summary"])
    assert _ran(result, "REAL") and not _ran(result, "PLANTED")
    assert result.program == str(safe)
    assert result.skipped and "relative" in result.skipped[0]


def test_the_child_gets_only_the_absolute_path_entries(home, monkeypatch):
    safe = _tool(home / "safe", "uname", "REAL")
    monkeypatch.chdir(home)
    monkeypatch.setenv("PATH", f".:{safe.parent}::bin:/bin:")
    result = hw.run_command(["uname", "-r"])
    assert _ran(result, "REAL")
    assert f"PATH={safe.parent}:/bin" in result.stdout


# --- folders and files other accounts can change ---------------------------------------------

def test_a_folder_others_can_write_is_passed_over(home, monkeypatch):
    shared = home / "shared"
    _tool(shared, "lspci", "PLANTED", mode=0o777)
    shared.chmod(0o777)
    safe = _tool(home / "safe", "lspci", "REAL")
    monkeypatch.setenv("PATH", f"{shared}:{safe.parent}")
    result = hw.run_command(["lspci", "-nnk"])
    assert _ran(result, "REAL") and not _ran(result, "PLANTED")
    assert any("other users can" in s and str(shared) in s for s in result.skipped)


def test_only_unsafe_copies_means_nothing_runs(home, monkeypatch):
    shared = home / "shared"
    _tool(shared, "lspci", "PLANTED")
    shared.chmod(0o777)
    monkeypatch.setenv("PATH", str(shared))
    result = hw.run_command(["lspci", "-nnk"])
    assert not _ran(result, "PLANTED")
    assert result.available is False and result.returncode is None
    assert result.program is None
    assert "tool-path-v1" in (result.error or "")


def test_a_program_others_can_change_is_passed_over(home, monkeypatch):
    folder = home / "safe"
    _tool(folder, "vulkaninfo", "PLANTED", mode=0o777)
    monkeypatch.setenv("PATH", str(folder))
    result = hw.run_command(["vulkaninfo", "--summary"])
    assert not _ran(result, "PLANTED") and result.available is False
    assert any("other users can change" in s for s in result.skipped)


def test_a_sticky_shared_folder_is_fine_for_your_own_file(home, monkeypatch):
    """Like /tmp: others can add files but can't swap yours (`run-files-v1` rule 4)."""
    sticky = home / "sticky"
    tool = _tool(sticky, "uname", "REAL")
    sticky.chmod(0o1777)
    monkeypatch.setenv("PATH", str(sticky))
    result = hw.run_command(["uname", "-r"])
    assert _ran(result, "REAL") and result.program == str(tool)


@pytest.mark.skipif(not POSIX or os.geteuid() != 0, reason="needs root to hand a file over")
def test_a_program_another_account_owns_is_passed_over(home, monkeypatch):
    import pwd
    nobody = pwd.getpwnam("nobody").pw_uid
    folder = home / "safe"
    tool = _tool(folder, "vulkaninfo", "PLANTED")
    os.chown(tool, nobody, -1)
    monkeypatch.setenv("PATH", str(folder))
    result = hw.run_command(["vulkaninfo", "--summary"])
    assert not _ran(result, "PLANTED")
    assert any("belongs to another user" in s for s in result.skipped)


def test_a_link_to_a_system_program_is_fine(home, monkeypatch):
    real = shutil.which("uname", path="/usr/bin:/bin")
    assert real
    folder = home / "links"
    folder.mkdir()
    (folder / "uname").symlink_to(real)
    monkeypatch.setenv("PATH", str(folder))
    result = hw.run_command(["uname", "-r"])
    assert result.available and result.returncode == 0 and result.stdout.strip()
    assert result.program == str(folder / "uname")
    assert result.skipped == []


def test_the_ordinary_system_folders_still_work(monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    result = hw.run_command(["uname", "-r"])
    assert result.available and result.returncode == 0 and result.skipped == []
    assert result.program in ("/usr/bin/uname", "/bin/uname")


# --- what the reports say --------------------------------------------------------------------

def test_inventory_names_what_was_passed_over_and_what_ran(home, monkeypatch):
    shared = home / "shared"
    _tool(shared, "lspci", "PLANTED")
    shared.chmod(0o777)
    # Hermetic PATH: the shared folder plus a private folder holding only a link to the real
    # `uname`. Using /usr/bin here made the test depend on the machine: GitHub's runners ship a
    # real `lspci` there, so a safe copy ran and the "nothing safe was found" case never happened.
    sysbin = home / "sysbin"
    sysbin.mkdir()
    real_uname = shutil.which("uname", path="/usr/bin:/bin")
    assert real_uname
    (sysbin / "uname").symlink_to(real_uname)
    monkeypatch.chdir(home)
    monkeypatch.setenv("PATH", f"{shared}:{sysbin}")
    report = hw.collect_inventory(dri_dir=home / "no-dri", hostname="h", username="u")
    entry = report["commands"]["lspci -nnk"]
    assert entry["available"] is False and entry["program"] is None
    assert entry["skipped"] and str(shared) in entry["skipped"][0]
    msgs = [f["msg"] for f in report["findings"]]
    assert any("lspci" in m and "passed over" in m and str(shared) in m for m in msgs)
    assert not any("`lspci` isn't installed" in m for m in msgs)
    assert report["commands"]["uname -r"]["program"] == str(sysbin / "uname")
    phase3_check.vet_inventory(report)  # the Phase 3 checker still accepts the report


def test_volunteer_probe_never_runs_a_planted_vulkaninfo(home):
    cwd = home / "downloads"
    _tool(cwd, "vulkaninfo", "PLANTED")
    env = {"PATH": "/usr/bin:/bin:", "PYTHONPATH": str(PROTO), "HOME": str(home)}
    done = subprocess.run([sys.executable, "-m", "app.gpu_probe_cli"], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=60, check=False)
    assert "PLANTED" not in done.stdout
    report = json.loads(done.stdout)
    if not report["available"]:
        assert "passed over" in report["reason"]


def test_probe_reason_says_why_a_copy_was_passed_over():
    def runner(argv):
        return hw.CommandResult(argv, False, None, "", "", "tool-path-v1: no safe copy",
                                skipped=["./vulkaninfo: PATH entry '.' is relative"])
    report = gpu_probe.probe_vulkan(runner=runner, hostname="h", usernames=[])
    assert report["available"] is False
    assert "passed over" in report["reason"] and "relative" in report["reason"]


def test_guard_a_fake_in_a_safe_folder_really_runs(home, monkeypatch):
    """Guard: the 'PLANTED never ran' checks above mean something only if a fake can run."""
    tool = _tool(home / "safe", "vulkaninfo", "REAL")
    assert stat.S_IMODE(tool.stat().st_mode) == 0o755
    monkeypatch.setenv("PATH", str(tool.parent))
    assert _ran(hw.run_command(["vulkaninfo", "--summary"]), "REAL")


def test_inventory_warns_about_a_passed_over_copy_even_when_a_safe_one_ran(home, monkeypatch):
    shared = home / "shared"
    _tool(shared, "uname", "PLANTED")
    shared.chmod(0o777)
    monkeypatch.setenv("PATH", f"{shared}:/usr/bin:/bin")
    report = hw.collect_inventory(dri_dir=home / "no-dri", hostname="h", username="u")
    assert report["commands"]["uname -r"]["available"] is True
    assert "PLANTED" not in report["commands"]["uname -r"]["stdout"]
    msgs = [f["msg"] for f in report["findings"] if f["level"] == "warn"]
    assert any("`uname`: passed over" in m and str(shared) in m for m in msgs)
