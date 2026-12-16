"""`run-files-v1` (code audit, seventy-third pass): the llama-cli program and the model file
an AI job runs must not be changeable by other accounts on the rig.

Found on 0.5.136 with a real second account (`nobody`) on the machine: a `llama-cli` in a
folder others could write was replaced, and the next AI job ran the replacement as the
rig's owner; a model file in such a folder was swapped after the worker hashed it, and the
run used the stranger's file. These tests replay both with permission bits (and, as root,
with a real `nobody`-owned file)."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import demo_worker
from app import env_file, model_registry, run_files, tasks

pytestmark = pytest.mark.skipif(os.name != "posix", reason="permission bits are POSIX")

MODEL_ID = "tiny-test-model"
PAYLOAD = json.dumps({"model_id": MODEL_ID, "prompt": "Name a boat.", "max_tokens": 8,
                      "seed": 7, "timeout_s": 30})


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """A safe rig: program, model and registry in folders only this user can change. The
    fake llama-cli leaves a mark when it runs, so a test can tell it never started."""
    tmp_path.chmod(0o700)
    bin_dir, model_dir = tmp_path / "llama" / "bin", tmp_path / "models"
    bin_dir.mkdir(parents=True)
    model_dir.mkdir()
    for folder in (bin_dir.parent, bin_dir, model_dir):
        folder.chmod(0o755)
    mark = tmp_path / "ran.txt"
    cli = bin_dir / "llama-cli"
    cli.write_text(f"#!/bin/sh\necho ran > '{mark}'\necho 'The Salty Hoe'\n")
    cli.chmod(0o755)
    model = model_dir / "tiny.gguf"
    model.write_bytes(b"GGUF fake weights for tests")
    model.chmod(0o644)
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({"models": [
        {"model_id": MODEL_ID, "file_name": "tiny.gguf", "source_url": "https://example.invalid/t",
         "license": "Apache-2.0", "sha256": None, "size_bytes": None, "min_vram_mb": 1}]}))
    monkeypatch.setenv("MODEL_REGISTRY", str(reg))
    monkeypatch.setenv("LLAMA_CLI", str(cli))
    monkeypatch.setenv("MODEL_DIR", str(model_dir))
    for name in ("LLM_VK_DEVICE", "LLM_GPU_LAYERS", "LLM_THREADS", "GGML_VK_VISIBLE_DEVICES",
                 "XDG_RUNTIME_DIR"):
        monkeypatch.delenv(name, raising=False)
    model_registry.pin(MODEL_ID, model)
    return {"cli": cli, "bin": bin_dir, "model": model, "models": model_dir, "mark": mark,
            "root": tmp_path}


def executor() -> tasks.LlmGenerateTask:
    return tasks.get("llm:generate")


def refused(rig: dict[str, Path]) -> str:
    """Run one AI job: it must be refused before llama-cli starts. Returns the reason."""
    with pytest.raises(tasks.TaskError) as caught:
        executor().execute(PAYLOAD)
    assert not rig["mark"].exists(), "llama-cli ran"
    reason = str(caught.value)
    assert reason.startswith("run-files-v1: ")
    return reason


# -- the safe rig still works -----------------------------------------------------------------

def test_a_rig_only_its_owner_can_change_runs_ai_jobs(rig: dict[str, Path]) -> None:
    assert run_files.check(rig["cli"], rig["model"]) == []
    assert executor().available() == (True, "1 model(s) ready")
    assert executor().execute(PAYLOAD) == "The Salty Hoe"
    assert rig["mark"].exists()


def test_a_sticky_shared_folder_like_tmp_is_fine(rig: dict[str, Path]) -> None:
    rig["models"].chmod(0o1777)  # others may add files, but can't swap ours
    assert run_files.problems(rig["model"], "model file") == []


# -- (1) the program ------------------------------------------------------------------------------

def test_a_program_others_can_change_is_never_run(rig: dict[str, Path]) -> None:
    rig["cli"].chmod(0o777)
    reason = refused(rig)
    assert "other users can change the llama-cli program" in reason
    assert f"chmod go-w {rig['cli']}" in reason


def test_a_program_in_a_folder_others_can_write_is_never_run(rig: dict[str, Path]) -> None:
    rig["bin"].chmod(0o777)  # the replayed attack: `mv llama-cli` and put our own there
    reason = refused(rig)
    assert f"other users can add or swap files in {rig['bin']}, above the llama-cli" in reason


def test_every_folder_up_to_the_root_counts(rig: dict[str, Path]) -> None:
    rig["bin"].parent.chmod(0o777)  # they can rename `bin` and make their own
    reason = refused(rig)
    assert f"swap files in {rig['bin'].parent}, above the llama-cli program" in reason


def test_a_link_into_a_folder_others_can_write_is_checked_at_its_target(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    shared = rig["root"] / "shared"
    shared.mkdir(mode=0o777)
    shared.chmod(0o777)
    real = shared / "llama-cli"
    real.write_bytes(rig["cli"].read_bytes())
    real.chmod(0o755)
    link = rig["bin"] / "llama-link"
    link.symlink_to(real)
    monkeypatch.setenv("LLAMA_CLI", str(link))
    assert f"swap files in {shared}, above the llama-cli program" in refused(rig)


def test_a_link_kept_in_a_folder_others_can_write_is_checked_too(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    shared = rig["root"] / "shared"
    shared.mkdir()
    shared.chmod(0o777)  # they can replace the link itself
    link = shared / "llama-cli"
    link.symlink_to(rig["cli"])
    monkeypatch.setenv("LLAMA_CLI", str(link))
    assert f"swap files in {shared}, above the llama-cli program" in refused(rig)


def test_a_program_another_account_owns_is_never_run(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    if os.geteuid() == 0:
        os.chown(rig["cli"], 65534, 65534)  # a real `nobody`-owned file
    else:  # an ordinary account can't give a file away: pretend to be someone else
        real = os.geteuid()
        monkeypatch.setattr(os, "geteuid", lambda: real + 4242)
    assert any(f"llama-cli program ({rig['cli']}) belongs to another user" in p
               for p in run_files.problems(rig["cli"], "llama-cli program"))
    if os.geteuid() == 0:
        refused(rig)


def test_a_program_in_a_folder_another_account_owns_is_never_run(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """Even read-only to everyone else, that account can swap what is inside its folder."""
    if os.geteuid() == 0:
        os.chown(rig["bin"], 65534, 65534)
    else:
        real = os.geteuid()
        monkeypatch.setattr(os, "geteuid", lambda: real + 4242)
    assert any(p.startswith(f"the folder {rig['bin']} above the llama-cli program belongs to "
                            "another user") for p in run_files.problems(rig["cli"],
                                                                         "llama-cli program"))
    if os.geteuid() == 0:
        refused(rig)


# -- (2) the model file ---------------------------------------------------------------------------

def test_a_model_others_can_change_is_never_run(rig: dict[str, Path]) -> None:
    rig["model"].chmod(0o666)
    assert "other users can change the model file" in refused(rig)


def test_a_model_in_a_folder_others_can_write_is_never_run(rig: dict[str, Path]) -> None:
    rig["models"].chmod(0o777)  # the replayed attack: swap the file after the hash
    assert f"swap files in {rig['models']}, above the model file" in refused(rig)


def test_the_check_runs_before_every_job_not_only_at_start(rig: dict[str, Path]) -> None:
    assert executor().available()[0]
    rig["models"].chmod(0o777)  # changed while the worker runs
    refused(rig)


# -- the worker ----------------------------------------------------------------------------------

def test_the_worker_does_not_offer_ai_jobs_and_says_why(
        rig: dict[str, Path], capsys: pytest.CaptureFixture[str]) -> None:
    assert "llm:generate" in demo_worker.supported_tasks()
    assert demo_worker.run_file_notes() == []
    rig["bin"].chmod(0o777)
    assert "llm:generate" not in demo_worker.supported_tasks()
    ok, why = executor().available()
    assert not ok and why.startswith("run-files-v1: ")
    notes = demo_worker.run_file_notes()
    assert len(notes) == 1 and notes[0].startswith("llm:generate is not offered: run-files-v1")
    job = {"job_id": "job-1", "task_type": "llm:generate", "payload": PAYLOAD}
    assert demo_worker.run_job(job) is None
    assert "run-files-v1" in capsys.readouterr().out
    assert not rig["mark"].exists()


def test_one_safe_model_is_enough_to_offer_ai_jobs(rig: dict[str, Path]) -> None:
    """Only the models that are safe count; the job for an unsafe one is still refused."""
    assert executor().available() == (True, "1 model(s) ready")
    rig["model"].chmod(0o666)
    ok, why = executor().available()
    assert not ok and "model file" in why


# -- the rule's edges ----------------------------------------------------------------------------

@pytest.mark.parametrize("make", ["folder", "fifo"])
def test_not_a_regular_file_is_refused_without_waiting(rig: dict[str, Path], make: str) -> None:
    odd = rig["models"] / "odd"
    if make == "folder":
        odd.mkdir()
    else:
        os.mkfifo(odd)  # stat never opens it, so this can't hang
    expected = f"the model file ({odd}) is not a regular file"
    assert run_files.problems(odd, "model file") == [expected]


def test_a_missing_file_is_a_problem_not_a_crash(rig: dict[str, Path]) -> None:
    gone = rig["models"] / "gone.gguf"
    [problem] = run_files.problems(gone, "model file")
    assert problem.startswith(f"the model file ({gone}) can't be checked")


def test_group_write_counts_only_when_someone_else_is_in_the_group(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    rig["models"].chmod(0o775)
    rig["model"].chmod(0o664)
    monkeypatch.setattr(env_file, "_private_group", lambda gid, uid: True)
    assert run_files.problems(rig["model"], "model file") == []
    monkeypatch.setattr(env_file, "_private_group", lambda gid, uid: False)
    found = run_files.problems(rig["model"], "model file")
    assert len(found) == 2  # the file and its folder


def test_messages_show_only_printable_text(rig: dict[str, Path]) -> None:
    odd = rig["root"] / "bad\x1b[2Jname"
    odd.mkdir()
    odd.chmod(0o777)
    model = odd / "m.gguf"
    model.write_bytes(b"x")
    model.chmod(0o644)
    found = run_files.problems(model, "model file")
    assert found and all("\x1b" not in p and p.isprintable() for p in found)


def test_checking_never_changes_anything(rig: dict[str, Path]) -> None:
    rig["bin"].chmod(0o777)
    before = {p: (p.stat().st_mode, p.stat().st_mtime_ns) for p in
              (rig["cli"], rig["bin"], rig["model"], rig["models"])}
    run_files.check(rig["cli"], rig["model"])
    assert before == {p: (p.stat().st_mode, p.stat().st_mtime_ns) for p in before}
