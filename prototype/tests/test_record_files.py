"""`record-files-v1` (0.5.185, code audit hundred-and-ninth pass): a `gpu_run` recording only
runs a program, argument files and GPU driver code that no other account can change.

Before 0.5.185 the worker checked all of these before every AI job (`run-files-v1`,
`gpu-files-v1` and the rules after it), but `python -m app.gpu_run`, the Phase 3 recorder,
checked none of them: shown on 0.5.184 with the real Vulkan loader and the real `nobody`
account, a "driver" `nobody` put in a shared folder named by `VK_DRIVER_FILES` ran inside the
recorded program as the rig's owner (here root), read its prompt file, and the report only
said the setting was "recorded". Now the recording is refused before any card is locked or
anything is hashed or started, and an `XDG_RUNTIME_DIR` that isn't private is not passed
(`runtime-dir-v1`, the limit 0.5.184 listed).

The "GPU" is a fake sysfs tree, as in test_gpu_run.py. Nothing here says an RX 470 works.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

from app import card_lock, gpu_files
from app import gpu_run as gr
from tests.test_gpu_files import (  # noqa: F401 (pytest fixtures used by name)
    STAND_IN_INSTANCE,
    home_rig,
    loader_rig,
)
from tests.test_gpu_run import FAST, child
from tests.test_gpu_sensors import make_card

PRINT_ENV = child("""
    import json, os
    print(json.dumps(dict(os.environ), sort_keys=True))
""")


@pytest.fixture
def rig(tmp_path: Path) -> Path:
    make_card(tmp_path, 0, slot="0000:01:00.0", busy=0)
    return make_card(tmp_path, 1, slot="0000:02:00.0", busy=0)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    return home


def env_for(home: Path, **extra: str) -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), **extra}


def folder(path: Path, mode: int) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(mode)
    return path


def script(path: Path, body: str = "print('ran')\n", mode: int = 0o755) -> Path:
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(mode)
    return path


def refused(command: list[str], rig: Path, **kw) -> str:
    with pytest.raises(gr.RunRefused) as caught:
        gr.run(command, card="card1", sysfs_root=rig, interval=FAST, **kw)
    text = str(caught.value)
    assert text.startswith("record-files-v1: ")
    assert text.endswith("Nothing was run or written.")
    return text


# --- the hole, with the real loader and the real `nobody` account ----------------------------

def test_a_planted_vulkan_driver_never_runs_in_a_recording(loader_rig, rig, home) -> None:  # noqa: F811
    """On 0.5.184 this recording ran `nobody`'s library as the rig owner and wrote the
    prompt to `stolen.txt` (see the 0.5.185 build log); now nothing starts."""
    r = loader_rig
    r["cli"].write_text(STAND_IN_INSTANCE.format(python=sys.executable))
    prompt = r["tmp"] / "prompt.txt"
    prompt.write_text("my own test prompt")
    prompt.chmod(0o600)
    text = refused([str(r["cli"]), "-f", str(prompt)], rig,
                   ambient=env_for(home, VK_DRIVER_FILES=str(r["shared"])))
    assert "Vulkan drivers folder named by VK_DRIVER_FILES" in text
    assert not r["stolen"].exists()


def test_a_planted_layer_under_home_never_runs_in_a_recording(home_rig, rig) -> None:  # noqa: F811
    r = home_rig
    prompt = r["tmp"] / "prompt.txt"
    prompt.write_text("my own test prompt")
    prompt.chmod(0o600)
    text = refused([str(r["cli"]), "-f", str(prompt)], rig,
                   ambient={"PATH": "/usr/bin:/bin", "HOME": str(r["home"])})
    assert "(gpu-home-v1)" in text
    assert not r["stolen"].exists()


def test_the_driver_check_sees_settings_given_with_env_too(loader_rig, rig, home) -> None:  # noqa: F811
    """The check reads the environment the program will get, `--env` included."""
    r = loader_rig
    r["cli"].write_text(STAND_IN_INSTANCE.format(python=sys.executable))
    prompt = r["tmp"] / "prompt.txt"
    prompt.write_text("x")
    refused([str(r["cli"]), "-f", str(prompt)], rig, ambient=env_for(home),
            env={"VK_DRIVER_FILES": str(r["shared"])})
    assert not r["stolen"].exists()


# --- the same rules without a real driver ----------------------------------------------------

def test_a_shared_driver_folder_is_refused(tmp_path, rig, home) -> None:
    drivers = folder(tmp_path / "icd", 0o777)
    text = refused(PRINT_ENV, rig, ambient=env_for(home, VK_DRIVER_FILES=str(drivers)))
    assert "VK_DRIVER_FILES" in text and "chmod go-w" in text


def test_a_shared_shader_cache_is_refused(tmp_path, rig, home) -> None:
    cache = folder(tmp_path / "cache", 0o777)
    text = refused(PRINT_ENV, rig, ambient=env_for(home, MESA_SHADER_CACHE_DIR=str(cache)))
    assert "MESA_SHADER_CACHE_DIR" in text


def test_a_home_others_can_write_is_refused(tmp_path, rig) -> None:
    shared_home = folder(tmp_path / "shared-home", 0o777)
    assert "(gpu-home-v1)" in refused(PRINT_ENV, rig, ambient=env_for(shared_home))


def test_a_home_that_does_not_exist_is_refused(tmp_path, rig) -> None:
    assert "is not an existing folder" in refused(PRINT_ENV, rig,
                                                  ambient=env_for(tmp_path / "nowhere"))


def test_a_program_others_can_change_is_refused(tmp_path, rig, home) -> None:
    prog = script(folder(tmp_path / "bin", 0o755) / "test-prog", mode=0o777)
    text = refused([str(prog)], rig, ambient=env_for(home))
    assert "other users can change the test program" in text


def test_a_program_in_a_folder_others_can_write_is_refused(tmp_path, rig, home) -> None:
    prog = script(folder(tmp_path / "shared-bin", 0o777) / "test-prog")
    text = refused([str(prog)], rig, ambient=env_for(home))
    assert "above the test program" in text


def test_a_link_in_a_shared_folder_is_refused_though_its_target_is_safe(
        tmp_path, rig, home) -> None:
    """The name as written is checked too: another account could swap the link itself."""
    target = script(folder(tmp_path / "bin", 0o755) / "test-prog")
    link = folder(tmp_path / "shared-bin", 0o777) / "test-prog"
    link.symlink_to(target)
    assert "shared-bin" in refused([str(link)], rig, ambient=env_for(home))


def test_an_argument_file_others_can_change_is_refused(tmp_path, rig, home) -> None:
    model = folder(tmp_path / "models", 0o777) / "tiny.gguf"
    model.write_bytes(b"GGUF not really a model")
    text = refused([*child("pass"), str(model)], rig, ambient=env_for(home))
    assert "file argument 3 names" in text


def test_an_argument_after_equals_is_checked_too(tmp_path, rig, home) -> None:
    model = tmp_path / "tiny.gguf"
    model.write_bytes(b"GGUF")
    model.chmod(0o666)
    text = refused([*child("pass"), f"--model={model}"], rig, ambient=env_for(home))
    assert "other users can change the file argument 3 names" in text


def test_nothing_is_locked_before_the_check(tmp_path, rig, home, monkeypatch) -> None:
    def never(*a, **kw):
        raise AssertionError("a card was locked before the file check")
    monkeypatch.setattr(card_lock, "take", never)
    refused(PRINT_ENV, rig, ambient=env_for(home, VK_DRIVER_FILES=str(
        folder(tmp_path / "icd", 0o777))))


def test_every_problem_is_listed_at_once(tmp_path, rig, home) -> None:
    prog = script(folder(tmp_path / "shared-bin", 0o777) / "test-prog")
    cache = folder(tmp_path / "cache", 0o777)
    text = refused([str(prog)], rig, ambient=env_for(home, MESA_SHADER_CACHE_DIR=str(cache)))
    assert "test program" in text and "MESA_SHADER_CACHE_DIR" in text


# --- what still runs --------------------------------------------------------------------------

def test_your_own_files_and_driver_folder_still_run(tmp_path, rig, home) -> None:
    drivers = folder(tmp_path / "icd", 0o755)
    (drivers / "test_icd.json").write_text(json.dumps(
        {"file_format_version": "1.0.0",
         "ICD": {"library_path": "./libvk_test.so", "api_version": "1.3.0"}}))
    (drivers / "libvk_test.so").write_bytes(b"\x7fELF not really a driver")
    model = tmp_path / "tiny.gguf"
    model.write_bytes(b"GGUF")
    r = gr.run([*PRINT_ENV, str(model)], card="card1", sysfs_root=rig, interval=FAST,
               ambient=env_for(home, VK_DRIVER_FILES=str(drivers)))
    assert r["evidence"]["exit_ok"] is True
    assert r["command"]["files_rule"] == "record-files-v1"
    assert r["command"]["inherited_settings"]["VK_DRIVER_FILES"] == str(drivers)
    assert [f["path"] for f in r["command"]["files"]] == [str(model)]
    assert "runtime_dir" not in r["command"]


def test_a_program_in_a_sticky_shared_folder_of_your_own_still_runs(tmp_path, rig, home) -> None:
    prog = script(folder(tmp_path / "sticky", 0o1777) / "test-prog")
    r = gr.run([str(prog)], card="card1", sysfs_root=rig, interval=FAST, ambient=env_for(home))
    assert r["evidence"]["exit_ok"] is True


# --- `runtime-dir-v1` in a recording ---------------------------------------------------------

def _seen(report) -> dict[str, str]:
    return json.loads(report["output"]["stdout_tail"])


def test_a_shared_runtime_folder_is_not_passed_and_the_report_says_so(tmp_path, rig, home):
    shared = folder(tmp_path / "run-shared", 0o777)
    r = gr.run(PRINT_ENV, card="card1", sysfs_root=rig, interval=FAST,
               ambient=env_for(home, XDG_RUNTIME_DIR=str(shared)))
    assert r["evidence"]["exit_ok"] is True
    assert "XDG_RUNTIME_DIR" not in _seen(r)
    runtime = r["command"]["runtime_dir"]
    assert runtime["rule"] == "runtime-dir-v1" and runtime["passed"] is False
    assert "mode 777" in runtime["why"]
    msgs = " | ".join(f["msg"] for f in r["findings"])
    assert "XDG_RUNTIME_DIR from your shell was not passed to the test (runtime-dir-v1:" in msgs


@pytest.mark.parametrize("mode", [0o755, 0o750, 0o1777])
def test_a_runtime_folder_with_any_access_for_others_is_not_passed(tmp_path, rig, home, mode):
    shared = folder(tmp_path / "run-x", mode)
    r = gr.run(PRINT_ENV, card="card1", sysfs_root=rig, interval=FAST,
               ambient=env_for(home, XDG_RUNTIME_DIR=str(shared)))
    assert "XDG_RUNTIME_DIR" not in _seen(r)
    assert f"mode {mode:o}" in r["command"]["runtime_dir"]["why"]


def test_a_runtime_folder_given_with_env_is_held_back_too(tmp_path, rig, home):
    shared = folder(tmp_path / "run-shared", 0o777)
    r = gr.run(PRINT_ENV, card="card1", sysfs_root=rig, interval=FAST, ambient=env_for(home),
               env={"XDG_RUNTIME_DIR": str(shared)})
    assert "XDG_RUNTIME_DIR" not in _seen(r)
    assert r["command"]["runtime_dir"]["passed"] is False


def test_a_private_runtime_folder_is_passed(tmp_path, rig, home):
    private = folder(tmp_path / "run-private", 0o700)
    r = gr.run(PRINT_ENV, card="card1", sysfs_root=rig, interval=FAST,
               ambient=env_for(home, XDG_RUNTIME_DIR=str(private)))
    assert _seen(r)["XDG_RUNTIME_DIR"] == str(private)
    assert "runtime_dir" not in r["command"]
    assert "XDG_RUNTIME_DIR" not in " ".join(f["msg"] for f in r["findings"])


def test_an_empty_runtime_folder_is_dropped_quietly(rig, home):
    r = gr.run(PRINT_ENV, card="card1", sysfs_root=rig, interval=FAST,
               ambient=env_for(home, XDG_RUNTIME_DIR=""))
    assert "XDG_RUNTIME_DIR" not in _seen(r)
    assert "runtime_dir" not in r["command"]


def test_the_same_runtime_rule_as_the_worker(tmp_path, home):
    """One rule: what the recording holds back is what the worker's runner holds back."""
    for mode in (0o700, 0o755, 0o777):
        f = folder(tmp_path / f"run-{mode:o}", mode)
        env = env_for(home, XDG_RUNTIME_DIR=str(f))
        assert (gpu_files.RUNTIME_VAR in gpu_files.withheld(env)) is (mode != 0o700)


# --- the command line --------------------------------------------------------------------------

def test_the_command_line_refuses_and_writes_no_report(tmp_path, rig, home, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("VK_DRIVER_FILES", str(folder(tmp_path / "icd", 0o777)))
    out = tmp_path / "run.json"
    code = gr.main(["--card", "card1", "--out", str(out), "--", *PRINT_ENV], sysfs_root=rig,
                   min_interval=FAST)
    assert code == 2
    assert not out.exists()
    err = capsys.readouterr().err
    assert err.startswith("refused: record-files-v1: ")
    assert "python -m app.gpu_files" in err


def test_the_help_text_names_the_rule(capsys) -> None:
    assert "record-files-v1" in (gr.__doc__ or "")
    with pytest.raises(SystemExit):
        gr.main(["--help"])
    # argparse wraps long lines, at hyphens too
    assert "record-files-v1" in re.sub(r"-\s+", "-", capsys.readouterr().out)
