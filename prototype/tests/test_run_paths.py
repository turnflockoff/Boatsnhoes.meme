"""`run-paths-v1` (code audit eighty-ninth pass): relative paths to llama-cli and the model.

llama-cli is started inside a private temporary folder (`llm-run-v1`, so the prompt file can
be private). Shown on 0.5.162 with a fake llama-cli that, like the real one, has to *open*
the model file it is given:

  * `MODEL_DIR=./models`, the value the prototype README and `.env.example` show, was handed
    to llama-cli as `models/<file>` and looked up inside the temporary folder: "llama-cli
    exited 1" on every AI job, after the worker had hashed the right file and said it was
    ready.
  * `LLAMA_CLI=bin/llama-cli` (relative, with a slash): "could not start llama-cli (No such
    file or directory)".
  * `LLAMA_CLI=llama-cli` (bare name, file in the worker's folder): `run_files` checked the
    file in the worker's folder, then the start looked the name up on PATH and ran a
    *different* `llama-cli`, one nothing had checked.
  * A relative folder on PATH (`PATH=bin:...`) gave `bin/llama-cli` from `shutil.which`,
    which then couldn't be started either.

Now the worker makes both full paths from its own folder (links not followed, so
`run-link-v1`'s written name is kept) before checking, hashing and running, and the runner
does the same itself. Fake llama-cli only; nothing ran on a GPU.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from pathlib import Path

import pytest

from app import llm_runner, model_registry, run_files, tasks
from demo_worker import run_job

MODEL_ID = "tiny-test-model"
WEIGHTS = b"GGUF fake weights for path tests"


def _fake(path: Path, record: Path, label: str) -> Path:
    """A fake llama-cli that, like the real one, must open the model and prompt files it is
    given. It records which program ran, its folder, the -m argument and the model's hash."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"""#!{sys.executable}
import hashlib, json, os, sys
argv = sys.argv[1:]
model = argv[argv.index("-m") + 1]
prompt = argv[argv.index("-f") + 1]
try:
    digest = hashlib.sha256(open(model, "rb").read()).hexdigest()
    open(prompt, "rb").read()
except OSError as exc:
    print("cannot open", exc.filename, file=sys.stderr)
    sys.exit(1)
open({str(record)!r}, "w").write(json.dumps({{
    "label": {label!r}, "argv0": sys.argv[0], "cwd": os.getcwd(), "model_arg": model,
    "model_sha256": digest}}))
print("answer from {label}")
""")
    path.chmod(0o755)
    return path


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A worker folder laid out like the README's example: ./models/tiny.gguf, pinned, with
    the worker running from that folder."""
    home = tmp_path / "rig"
    (home / "models").mkdir(parents=True)
    model = home / "models" / "tiny.gguf"
    model.write_bytes(WEIGHTS)
    reg = home / "registry.json"
    reg.write_text(json.dumps({"models": [
        {"model_id": MODEL_ID, "file_name": "tiny.gguf", "source_url": "https://example.invalid/t",
         "license": "Apache-2.0", "sha256": None, "size_bytes": None, "min_vram_mb": 1}]}))
    monkeypatch.setenv("MODEL_REGISTRY", str(reg))
    model_registry.pin(MODEL_ID, model)
    for name in ("LLM_VK_DEVICE", "LLM_GPU_LAYERS", "LLM_THREADS", "GGML_VK_VISIBLE_DEVICES",
                 "LLAMA_CLI"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(home)
    monkeypatch.setenv("MODEL_DIR", "./models")
    return home


def payload() -> str:
    return json.dumps({"model_id": MODEL_ID, "prompt": "Name a boat.", "max_tokens": 8,
                       "seed": 7, "timeout_s": 30})


def _ran(record: Path) -> dict:
    assert record.exists(), "the fake llama-cli never ran"
    return json.loads(record.read_text())


def test_documented_relative_model_dir_works(rig: Path, tmp_path: Path,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    record = tmp_path / "record.json"
    cli = _fake(tmp_path / "llama" / "llama-cli", record, "abs")
    monkeypatch.setenv("LLAMA_CLI", str(cli))
    assert tasks.LlmGenerateTask().execute(payload()) == "answer from abs"
    info = _ran(record)
    assert info["model_sha256"] == hashlib.sha256(WEIGHTS).hexdigest()
    assert os.path.isabs(info["model_arg"])
    assert info["model_arg"] == str(rig / "models" / "tiny.gguf")
    assert info["cwd"] != str(rig)  # still runs in its private folder


def test_relative_llama_cli_with_a_folder_works(rig: Path, tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    record = tmp_path / "record.json"
    _fake(rig / "bin" / "llama-cli", record, "relative")
    monkeypatch.setenv("LLAMA_CLI", "bin/llama-cli")
    assert tasks.LlmGenerateTask().execute(payload()) == "answer from relative"
    assert _ran(record)["argv0"] == str(rig / "bin" / "llama-cli")


def test_bare_name_runs_the_file_that_was_checked_not_one_on_path(
        rig: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    record = tmp_path / "record.json"
    _fake(rig / "llama-cli", record, "checked")
    other = _fake(tmp_path / "elsewhere" / "llama-cli", record, "unchecked")
    monkeypatch.setenv("PATH", f"{other.parent}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("LLAMA_CLI", "llama-cli")
    assert tasks.LlmGenerateTask().execute(payload()) == "answer from checked"
    assert _ran(record)["label"] == "checked"


def test_unchecked_program_on_path_is_never_run_in_place_of_a_checked_one(
        rig: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The security side of the bare-name case: the program on PATH sits in a folder other
    accounts could change (so `run_files` would refuse it), the one in the worker's folder is
    fine. The worker must run the fine one, the one it checked."""
    record = tmp_path / "record.json"
    _fake(rig / "llama-cli", record, "checked")
    shared = tmp_path / "shared"
    other = _fake(shared / "llama-cli", record, "open-folder")
    shared.chmod(0o777)  # no sticky bit: anyone could swap llama-cli here
    try:
        assert run_files.problems(other, "llama-cli program")  # would be refused if checked
        monkeypatch.setenv("PATH", f"{shared}{os.pathsep}{os.environ.get('PATH', '')}")
        monkeypatch.setenv("LLAMA_CLI", "llama-cli")
        task = tasks.LlmGenerateTask()
        assert task._binary() == str(rig / "llama-cli")
        assert task.execute(payload()) == "answer from checked"
        assert _ran(record)["label"] == "checked"
    finally:
        shared.chmod(0o700)


def test_relative_folder_on_path_works(rig: Path, tmp_path: Path,
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    record = tmp_path / "record.json"
    _fake(rig / "tools" / "llama-cli", record, "on-path")
    monkeypatch.setenv("PATH", f"tools{os.pathsep}{os.environ.get('PATH', '')}")
    task = tasks.LlmGenerateTask()
    assert task._binary() == str(rig / "tools" / "llama-cli")
    assert task.execute(payload()) == "answer from on-path"


def test_worker_reports_ready_and_then_really_runs(rig: Path, tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """`available()` said "ready" on 0.5.162 too; the job then failed. Both must agree."""
    record = tmp_path / "record.json"
    _fake(rig / "bin" / "llama-cli", record, "ready")
    monkeypatch.setenv("LLAMA_CLI", "./bin/llama-cli")
    ok, why = tasks.LlmGenerateTask().available()
    assert ok, why
    job = {"job_id": "job-paths", "task_type": "llm:generate", "payload": payload()}
    assert run_job(job) == "answer from ready"


def test_paths_are_full_but_links_are_not_followed(rig: Path, tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """Full paths, but the written name is kept (`run-link-v1`): a link's own path runs."""
    record = tmp_path / "record.json"
    real = _fake(tmp_path / "build" / "llama-cli", record, "linked")
    (rig / "bin").mkdir()
    (rig / "bin" / "llama").symlink_to(real)
    monkeypatch.setenv("LLAMA_CLI", "bin/llama")
    task = tasks.LlmGenerateTask()
    assert task._binary() == str(rig / "bin" / "llama")
    entry = task.registry[MODEL_ID]
    assert task._model_path(entry) == rig / "models" / "tiny.gguf"
    assert task.execute(payload()) == "answer from linked"
    assert _ran(record)["argv0"] == str(rig / "bin" / "llama")


def test_runner_itself_makes_relative_paths_full(rig: Path, tmp_path: Path) -> None:
    record = tmp_path / "record.json"
    _fake(rig / "bin" / "llama-cli", record, "direct")
    out = llm_runner.run("bin/llama-cli", Path("models/tiny.gguf"), "Name a boat.",
                         max_tokens=8, seed=1, timeout_s=10,
                         config=llm_runner.config_from_env({}))
    assert out.strip() == "answer from direct"
    assert _ran(record)["model_arg"] == str(rig / "models" / "tiny.gguf")


def test_runner_never_looks_a_bare_name_up_on_path(rig: Path, tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    record = tmp_path / "record.json"
    other = _fake(tmp_path / "elsewhere" / "llama-cli", record, "path-lookup")
    monkeypatch.setenv("PATH", f"{other.parent}{os.pathsep}{os.environ.get('PATH', '')}")
    with pytest.raises(llm_runner.RunError, match="could not start"):
        llm_runner.run("llama-cli", Path("models/tiny.gguf"), "Name a boat.", max_tokens=8,
                       seed=1, timeout_s=10, config=llm_runner.config_from_env({}))
    assert not record.exists()


def test_a_missing_relative_model_is_still_refused_before_running(
        rig: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    record = tmp_path / "record.json"
    cli = _fake(tmp_path / "llama" / "llama-cli", record, "abs")
    monkeypatch.setenv("LLAMA_CLI", str(cli))
    monkeypatch.setenv("MODEL_DIR", "./no-such-folder")
    with pytest.raises(tasks.TaskError):
        tasks.LlmGenerateTask().execute(payload())
    assert not record.exists()
    ok, why = tasks.LlmGenerateTask().available()
    assert not ok and "no pinned model files" in why


def test_fake_needs_its_model_so_this_file_can_catch_the_old_bug(tmp_path: Path) -> None:
    """Guard on the test itself: the fake must fail when the model isn't where it was told."""
    record = tmp_path / "record.json"
    cli = _fake(tmp_path / "llama-cli", record, "guard")
    with pytest.raises(llm_runner.RunError, match="exited 1"):
        llm_runner.run(str(cli), tmp_path / "missing.gguf", "x", max_tokens=1, seed=1,
                       timeout_s=10, config=llm_runner.config_from_env({}))
    assert stat.S_IMODE(cli.stat().st_mode) == 0o755
