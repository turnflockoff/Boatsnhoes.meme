"""`gpu_run` and programs reached through a link (`run-link-v1`, code audit eighty-eighth pass).

Before 0.5.162 `gpu_run` followed every link to the real file and started *that* file by its
real name. Two things went wrong:

* A Python venv's `bin/python` is a link to the system interpreter. Started by its real name,
  Python can't find the venv's `pyvenv.cfg`, so a Python test script on a rig set up with a
  venv ran without the rig's packages (shown with a real venv: `sys.prefix` was `/usr/local`
  and `import fastapi` failed).
* The sudo/su/doas/pkexec/runuser refusal looked only at the name typed, so a link with
  another name that leads to one of them was started anyway.

Now the real file (the one hashed into `program_sha256`) is still what runs, but it is given
the path as written for its own name, and the refusal looks at both names.

The cards here are a FAKE sysfs tree; nothing in this file says anything about an RX 470.
"""
from __future__ import annotations

import hashlib
import os
import sys
import sysconfig
from pathlib import Path

import pytest

from app import gpu_run as gr
from tests.test_gpu_sensors import make_card

FAST = 0.05
links_work = pytest.mark.skipif(not hasattr(os, "symlink") or os.name != "posix",
                                reason="needs POSIX symlinks")
REAL_PYTHON = Path(os.path.realpath(sys.executable))


@pytest.fixture
def rig(tmp_path):
    make_card(tmp_path, 0, slot="0000:01:00.0", busy=0)
    return make_card(tmp_path, 1, slot="0000:02:00.0", busy=0)


def fake_venv(root: Path) -> Path:
    """A minimal venv: `bin/python` linked to the real interpreter, a `pyvenv.cfg`, and one
    module that exists only in the venv's site-packages. Returns the venv's `bin/python`."""
    (root / "bin").mkdir(parents=True)
    (root / "pyvenv.cfg").write_text(f"home = {REAL_PYTHON.parent}\n"
                                     "include-system-site-packages = false\n"
                                     f"version = {sys.version.split()[0]}\n")
    purelib = Path(sysconfig.get_path("purelib", vars={"base": str(root),
                                                       "platbase": str(root)}))
    purelib.mkdir(parents=True)
    (purelib / "bnh_venv_marker.py").write_text("WHERE = 'venv'\n")
    py = root / "bin" / "python"
    py.symlink_to(REAL_PYTHON)
    return py


PROBE = ("import os, sys, bnh_venv_marker; print('prefix=' + sys.prefix); "
         "print('exe=' + os.path.realpath('/proc/self/exe'))")


@links_work
def test_a_venv_python_runs_inside_its_venv(rig, tmp_path):
    py = fake_venv(tmp_path / "venv")
    r = gr.run([str(py), "-c", PROBE], card="card1", sysfs_root=rig, interval=FAST)
    out = r["output"]["stdout_tail"]
    assert r["run"]["exit_code"] == 0, r["output"]["stderr_tail"]
    assert f"prefix={tmp_path / 'venv'}" in out


@links_work
def test_the_file_that_ran_is_the_file_that_was_hashed(rig, tmp_path):
    py = fake_venv(tmp_path / "venv")
    r = gr.run([str(py), "-c", PROBE], card="card1", sysfs_root=rig, interval=FAST)
    cmd = r["command"]
    assert cmd["program"] == str(REAL_PYTHON)
    assert cmd["program_sha256"] == hashlib.sha256(REAL_PYTHON.read_bytes()).hexdigest()
    if Path("/proc/self/exe").exists():  # Linux: what the kernel actually started
        assert f"exe={REAL_PYTHON}" in r["output"]["stdout_tail"]


@links_work
@pytest.mark.parametrize("when", ["before", "after"])
def test_a_link_repointed_around_the_hash_does_not_change_what_runs(rig, tmp_path, monkeypatch,
                                                                     when):
    """The link is followed once. If someone points it at another program just before the
    hash (hashing through the link would hash the new one) or between the hash and the start
    (starting the link itself would run the new one under the old hash), the file that was
    followed is still the one hashed and run."""
    good = tmp_path / "good"
    good.write_text("#!/bin/sh\necho good\n")
    evil = tmp_path / "evil"
    evil.write_text("#!/bin/sh\necho evil\n")
    for f in (good, evil):
        f.chmod(0o755)
    link = tmp_path / "tool"
    link.symlink_to(good)
    real_hash = gr._sha256_file

    def hash_then_repoint(path):
        if when == "before":
            link.unlink()
            link.symlink_to(evil)
        digest = real_hash(path)
        if when == "after":
            link.unlink()
            link.symlink_to(evil)
        return digest

    monkeypatch.setattr(gr, "_sha256_file", hash_then_repoint)
    r = gr.run([str(link)], card="card1", sysfs_root=rig, interval=FAST)
    assert r["output"]["stdout_tail"].strip() == "good"
    assert r["command"]["program"] == str(good)
    assert r["command"]["program_sha256"] == hashlib.sha256(good.read_bytes()).hexdigest()


@links_work
def test_the_report_keeps_the_path_as_written(rig, tmp_path):
    py = fake_venv(tmp_path / "venv")
    r = gr.run([str(py), "-c", "pass"], card="card1", sysfs_root=rig, interval=FAST)
    assert r["command"]["argv"][0] == str(py)  # not the real file's path
    assert r["command"]["argv"][1:] == ["-c", "pass"]


@links_work
def test_a_relative_link_is_written_down_as_a_full_path_without_following_it(
        rig, tmp_path, monkeypatch):
    py = fake_venv(tmp_path / "venv")
    monkeypatch.chdir(tmp_path)
    r = gr.run(["./venv/bin/python", "-c", PROBE], card="card1", sysfs_root=rig,
               interval=FAST)
    assert r["run"]["exit_code"] == 0, r["output"]["stderr_tail"]
    assert r["command"]["argv"][0] == str(py)
    assert r["command"]["program"] == str(REAL_PYTHON)


def test_a_plain_file_is_unchanged(rig):
    """No link: the written path, the real file and the hash all name the same file."""
    r = gr.run([str(REAL_PYTHON), "-c", "print('ok')"], card="card1", sysfs_root=rig,
               interval=FAST)
    assert r["run"]["exit_code"] == 0
    assert r["command"]["argv"][0] == r["command"]["program"] == str(REAL_PYTHON)


def _fake_privileged(folder: Path, name: str, marker: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    prog = folder / name
    prog.write_text(f"#!/bin/sh\necho ran > {marker}\n")
    prog.chmod(0o755)
    return prog


@links_work
@pytest.mark.parametrize("name", sorted(gr.REFUSED_PROGRAMS))
def test_a_link_with_another_name_to_a_privilege_tool_is_refused(rig, tmp_path, name):
    marker = tmp_path / "ran"
    real = _fake_privileged(tmp_path / "sbin", name, marker)
    link = tmp_path / "my-test"
    link.symlink_to(real)
    with pytest.raises(gr.RunRefused, match="never uses elevated privileges") as err:
        gr.run([str(link), "true"], card="card1", sysfs_root=rig, interval=FAST)
    assert name in str(err.value) and "my-test" in str(err.value)
    assert not marker.exists()


@links_work
def test_a_chain_of_links_is_followed_to_the_end_for_the_refusal(rig, tmp_path):
    marker = tmp_path / "ran"
    real = _fake_privileged(tmp_path / "sbin", "sudo", marker)
    (tmp_path / "step1").symlink_to(real)
    (tmp_path / "step2").symlink_to(tmp_path / "step1")
    with pytest.raises(gr.RunRefused, match="never uses elevated privileges"):
        gr.run([str(tmp_path / "step2"), "true"], card="card1", sysfs_root=rig,
               interval=FAST)
    assert not marker.exists()


@links_work
def test_the_cli_refuses_the_link_and_writes_nothing(rig, tmp_path, capsys):
    marker = tmp_path / "ran"
    real = _fake_privileged(tmp_path / "sbin", "pkexec", marker)
    link = tmp_path / "harmless"
    link.symlink_to(real)
    out = tmp_path / "report.json"
    assert gr.main(["--card", "card1", "--out", str(out), "--", str(link)],
                   sysfs_root=rig) == 2
    assert not out.exists() and not marker.exists()
    assert "pkexec" in capsys.readouterr().err
