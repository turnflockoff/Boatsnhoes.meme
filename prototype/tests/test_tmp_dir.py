"""`tmp-dir-v1` (code audit ninety-eighth pass): the temporary folder AI jobs, ledger-copy
checks and the local rehearsal work in must be one no other account can swap files in.

Shown on 0.5.173 with a real second account (`nobody`): with TMPDIR pointing at a shared
folder without the sticky bit, `nobody` moved the worker's private `bnh-llm-*` folder
aside, made its own under the same name, and llama-cli read *its* prompt. The tests below
use folders made here; the last ones use (when run as root) the real `nobody` account.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from app import copy_guard, llm_runner, model_registry, rehearsal, tasks, tmp_dir

ROOT = os.geteuid() == 0 if hasattr(os, "geteuid") else False


def _env(**values: str) -> dict[str, str]:
    return dict(values)


def _private(tmp_path: Path, name: str = "mytmp") -> Path:
    folder = tmp_path / name
    folder.mkdir(mode=0o700)
    folder.chmod(0o700)
    return folder


def _open(tmp_path: Path, name: str = "shared", mode: int = 0o777) -> Path:
    folder = tmp_path / name
    folder.mkdir()
    folder.chmod(mode)
    return folder


# ---- which folder ------------------------------------------------------------------------

def test_tmpdir_wins_and_is_named(tmp_path: Path) -> None:
    a, b = _private(tmp_path, "a"), _private(tmp_path, "b")
    assert tmp_dir.chosen(_env(TMPDIR=str(a), TEMP=str(b))) == (a, "TMPDIR")
    assert tmp_dir.chosen(_env(TMPDIR="", TEMP=str(b))) == (b, "TEMP")
    assert tmp_dir.chosen(_env(TMP=str(b))) == (b, "TMP")


def test_a_missing_or_non_folder_setting_falls_through_like_python(tmp_path: Path) -> None:
    b = _private(tmp_path, "b")
    a_file = tmp_path / "file"
    a_file.write_text("x")
    assert tmp_dir.chosen(_env(TMPDIR=str(tmp_path / "missing"), TEMP=str(b))) == (b, "TEMP")
    assert tmp_dir.chosen(_env(TMPDIR=str(a_file), TEMP=str(b))) == (b, "TEMP")


@pytest.mark.skipif(os.name != "posix", reason="system folders are the posix ones")
def test_with_nothing_set_the_system_folder_is_used() -> None:
    folder, name = tmp_dir.chosen({})
    assert name is None and str(folder) in tmp_dir.SYSTEM_FOLDERS


def test_a_relative_setting_is_made_full(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _private(tmp_path, "rel")
    monkeypatch.chdir(tmp_path)
    assert tmp_dir.chosen(_env(TMPDIR="rel")) == (tmp_path / "rel", "TMPDIR")


def test_this_machines_default_temporary_folder_passes() -> None:
    """Whatever this machine (or CI) uses by default must pass, or no AI job could run."""
    assert tmp_dir.problems() == [], tmp_dir.problems()


# ---- the rules -----------------------------------------------------------------------------

@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_a_private_folder_passes(tmp_path: Path) -> None:
    folder = _private(tmp_path)
    assert tmp_dir.problems(_env(TMPDIR=str(folder))) == []
    assert tmp_dir.check(_env(TMPDIR=str(folder))) == folder


@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_a_shared_folder_without_the_sticky_bit_is_refused(tmp_path: Path) -> None:
    folder = _open(tmp_path)
    found = tmp_dir.problems(_env(TMPDIR=str(folder)))
    assert len(found) == 1
    assert "named by TMPDIR" in found[0] and "no sticky bit" in found[0]
    assert f"chmod +t {folder}" in found[0]
    with pytest.raises(tmp_dir.TmpDirError, match=r"tmp-dir-v1: .*Nothing was written"):
        tmp_dir.check(_env(TMPDIR=str(folder)))


@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_a_shared_folder_with_the_sticky_bit_passes_like_tmp(tmp_path: Path) -> None:
    folder = _open(tmp_path, mode=0o1777)
    assert tmp_dir.problems(_env(TMPDIR=str(folder))) == []


@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_a_shared_folder_above_is_refused(tmp_path: Path) -> None:
    parent = _open(tmp_path, "parent")
    folder = _private(parent, "mine")
    found = tmp_dir.problems(_env(TMPDIR=str(folder)))
    assert any(str(parent) in p and "chmod go-w" in p for p in found), found


@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_a_link_into_a_shared_folder_is_refused(tmp_path: Path) -> None:
    parent = _open(tmp_path, "parent")
    real = _private(parent, "real")
    link = tmp_path / "link"
    link.symlink_to(real)
    assert tmp_dir.chosen(_env(TMPDIR=str(link)))[0] == link
    found = tmp_dir.problems(_env(TMPDIR=str(link)))
    assert any(str(parent) in p for p in found), found


@pytest.mark.skipif(not ROOT, reason="needs root to give a folder to nobody")
def test_a_folder_another_account_owns_is_refused(tmp_path: Path) -> None:
    folder = _private(tmp_path)
    os.chown(folder, 65534, 65534)
    folder.chmod(0o1777)  # sticky doesn't help: the owner may still rename anything in it
    found = tmp_dir.problems(_env(TMPDIR=str(folder)))
    assert len(found) == 1 and "belongs to another user (uid 65534)" in found[0]


# ---- private_dir ---------------------------------------------------------------------------

@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_private_dir_is_owner_only_inside_the_checked_folder_and_removed(
        tmp_path: Path) -> None:
    folder = _private(tmp_path)
    with tmp_dir.private_dir("bnh-test-", _env(TMPDIR=str(folder))) as made:
        made_path = Path(made)
        assert made_path.parent == folder and made_path.name.startswith("bnh-test-")
        assert stat.S_IMODE(os.lstat(made_path).st_mode) == 0o700
    assert not made_path.exists()


@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_private_dir_writes_nothing_into_an_unsafe_folder(tmp_path: Path) -> None:
    folder = _open(tmp_path)
    with pytest.raises(tmp_dir.TmpDirError, match="tmp-dir-v1"), \
            tmp_dir.private_dir("bnh-test-", _env(TMPDIR=str(folder))):
        pytest.fail("must not get here")
    assert list(folder.iterdir()) == []


@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_a_made_folder_that_isnt_owner_only_is_refused(tmp_path: Path) -> None:
    loose = tmp_path / "loose"
    loose.mkdir()
    loose.chmod(0o755)
    with pytest.raises(tmp_dir.TmpDirError, match="isn't owner-only"):
        tmp_dir._check_made(loose)
    link = tmp_path / "link"
    link.symlink_to(_private(tmp_path))
    with pytest.raises(tmp_dir.TmpDirError, match="is not a folder"):
        tmp_dir._check_made(link)


@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_private_dir_checks_the_folder_it_was_given(tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """A backstop: if making the folder ever gave a loose one, it is refused, not used."""
    folder = _private(tmp_path)
    real = tempfile.TemporaryDirectory

    def loose(*args: object, **kwargs: object) -> tempfile.TemporaryDirectory[str]:
        made = real(*args, **kwargs)  # type: ignore[call-overload]
        os.chmod(made.name, 0o755)
        return made

    monkeypatch.setattr(tmp_dir.tempfile, "TemporaryDirectory", loose)
    with pytest.raises(tmp_dir.TmpDirError, match="isn't owner-only"), \
            tmp_dir.private_dir("bnh-test-", _env(TMPDIR=str(folder))):
        pytest.fail("must not get here")
    assert list(folder.iterdir()) == []  # and it was removed again


# ---- where it is used ----------------------------------------------------------------------

MODEL_ID = "tiny-test-model"


def _fake_cli(tmp_path: Path) -> tuple[Path, Path]:
    record = tmp_path / "started.json"
    script = tmp_path / "llama-cli"
    script.write_text(f"#!{sys.executable}\nopen({str(record)!r}, 'w').write('started')\n"
                      f"print('The Salty Gull')\n")
    script.chmod(0o755)
    return script, record


@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_llm_runner_refuses_before_starting_llama_cli(tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    cli, record = _fake_cli(tmp_path)
    model = tmp_path / "tiny.gguf"
    model.write_bytes(b"GGUF")
    shared = _open(tmp_path)
    monkeypatch.setenv("TMPDIR", str(shared))
    with pytest.raises(llm_runner.RunError, match="tmp-dir-v1") as caught:
        llm_runner.run(str(cli), model, "the hidden prompt", max_tokens=8, seed=1,
                       timeout_s=10, config=llm_runner.config_from_env({}))
    assert "hidden prompt" not in str(caught.value)
    assert not record.exists() and list(shared.iterdir()) == []


@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_llm_runner_works_in_a_private_folder(tmp_path: Path,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    cli, record = _fake_cli(tmp_path)
    model = tmp_path / "tiny.gguf"
    model.write_bytes(b"GGUF")
    mine = _private(tmp_path)
    monkeypatch.setenv("TMPDIR", str(mine))
    out = llm_runner.run(str(cli), model, "Name a boat.", max_tokens=8, seed=1, timeout_s=10,
                         config=llm_runner.config_from_env({}))
    assert out.strip() == "The Salty Gull" and record.exists()
    assert list(mine.iterdir()) == []  # its private folder is gone again


@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_the_worker_stops_offering_ai_jobs(tmp_path: Path,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({"models": [
        {"model_id": MODEL_ID, "file_name": "tiny.gguf",
         "source_url": "https://example.invalid/t", "license": "Apache-2.0", "sha256": None,
         "size_bytes": None, "min_vram_mb": 1}]}))
    monkeypatch.setenv("MODEL_REGISTRY", str(reg))
    models = tmp_path / "models"
    models.mkdir()
    (models / "tiny.gguf").write_bytes(b"GGUF fake weights for tests")
    model_registry.pin(MODEL_ID, models / "tiny.gguf")
    monkeypatch.setenv("MODEL_DIR", str(models))
    cli, record = _fake_cli(tmp_path)
    monkeypatch.setenv("LLAMA_CLI", str(cli))
    for name in ("LLM_VK_DEVICE", "LLM_GPU_LAYERS", "LLM_THREADS"):
        monkeypatch.delenv(name, raising=False)
    task = tasks.LlmGenerateTask()
    monkeypatch.setenv("TMPDIR", str(_private(tmp_path)))
    assert task.available()[0] is True
    monkeypatch.setenv("TMPDIR", str(_open(tmp_path)))
    ok, why = task.available()
    assert ok is False and why.startswith("tmp-dir-v1")
    job = json.dumps({"model_id": MODEL_ID, "prompt": "the hidden prompt", "max_tokens": 8,
                      "seed": 1, "timeout_s": 10})
    with pytest.raises(tasks.TaskError, match="tmp-dir-v1"):
        task.execute(job)
    assert not record.exists()


@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_a_ledger_copy_is_not_checked_against_a_swappable_reference(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    copy_guard.expected_schema.cache_clear()
    monkeypatch.setenv("TMPDIR", str(_open(tmp_path)))
    try:
        with pytest.raises(copy_guard.UnsafeCopyError, match="tmp-dir-v1"):
            copy_guard.expected_schema()
    finally:
        copy_guard.expected_schema.cache_clear()
    monkeypatch.setenv("TMPDIR", str(_private(tmp_path)))
    assert "jobs" in copy_guard.expected_schema()["tables"]


@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_the_local_rehearsal_does_not_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("TMPDIR", str(_open(tmp_path)))
    out = tmp_path / "report.json"
    assert rehearsal.main(["--local", "--out", str(out)]) == 2
    assert "tmp-dir-v1" in capsys.readouterr().err
    assert not out.exists()


# ---- the command ---------------------------------------------------------------------------

@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_the_command_says_ok_and_names_the_folder(tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    folder = _private(tmp_path)
    monkeypatch.setenv("TMPDIR", str(folder))
    assert tmp_dir.main([]) == 0
    out = capsys.readouterr().out
    assert out.startswith("OK (tmp-dir-v1)") and f"{folder}, named by TMPDIR" in out


@pytest.mark.skipif(os.name != "posix", reason="posix permissions")
def test_the_command_fails_with_every_problem_and_the_fix(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    parent = _open(tmp_path, "parent")
    folder = _open(parent, "shared")
    monkeypatch.setenv("TMPDIR", str(folder))
    assert tmp_dir.main([]) == 1
    out = capsys.readouterr().out
    assert out.startswith("2 problem(s) (tmp-dir-v1)")
    assert "chmod +t" in out and "chmod go-w" in out and "export TMPDIR=~/tmp" in out


# ---- the real second account ---------------------------------------------------------------

def _swap_as_nobody(made: Path, prompt: str) -> None:
    """What `nobody` did on 0.5.173: move the private folder aside, make one of its own
    under the same name, and put its own prompt.txt in it."""
    aside = made.parent / "moved-aside"
    script = (f"mv {made} {aside} && mkdir -m 777 {made} && "
              f"printf '{prompt}' > {made}/prompt.txt")
    subprocess.run(["su", "-s", "/bin/sh", "nobody", "-c", script], check=True, timeout=30)


@pytest.mark.skipif(not ROOT or shutil.which("su") is None,
                    reason="needs root and su to act as the real nobody account")
def test_the_old_hole_replayed() -> None:
    """Python's own TemporaryDirectory in a shared folder without the sticky bit: `nobody`
    can put its own folder where ours was. Kept so nobody "simplifies" back to it."""
    base = Path(tempfile.mkdtemp(prefix="bnh-tmpdir-", dir="/tmp"))
    try:
        base.chmod(0o755)
        shared = base / "shared"
        shared.mkdir()
        shared.chmod(0o777)
        with tempfile.TemporaryDirectory(prefix="bnh-llm-", dir=shared) as made:
            Path(made, "prompt.txt").write_text("the REAL prompt")
            _swap_as_nobody(Path(made), "EVIL PROMPT")
            assert Path(made, "prompt.txt").read_text() == "EVIL PROMPT"
            assert os.stat(made).st_uid == 65534
    finally:
        shutil.rmtree(base, ignore_errors=True)


@pytest.mark.skipif(not ROOT or shutil.which("su") is None,
                    reason="needs root and su to act as the real nobody account")
def test_the_same_folder_is_refused_now(monkeypatch: pytest.MonkeyPatch) -> None:
    base = Path(tempfile.mkdtemp(prefix="bnh-tmpdir-", dir="/tmp"))
    try:
        base.chmod(0o755)
        shared = base / "shared"
        shared.mkdir()
        shared.chmod(0o777)
        monkeypatch.setenv("TMPDIR", str(shared))
        with pytest.raises(tmp_dir.TmpDirError, match="no sticky bit"), \
                tmp_dir.private_dir("bnh-llm-"):
            pytest.fail("must not get here")
        # With the sticky bit (as /tmp has it), nobody's swap fails and ours stays put.
        shared.chmod(0o1777)
        with tmp_dir.private_dir("bnh-llm-") as made:
            Path(made, "prompt.txt").write_text("the REAL prompt")
            with pytest.raises(subprocess.CalledProcessError):
                _swap_as_nobody(Path(made), "EVIL PROMPT")
            assert Path(made, "prompt.txt").read_text() == "the REAL prompt"
            assert os.stat(made).st_uid == os.geteuid()
    finally:
        shutil.rmtree(base, ignore_errors=True)
