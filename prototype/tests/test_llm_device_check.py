"""`llm-device-v1`: did llama-cli really run on the GPU, or quietly on the CPU?

The log lines below are shaped like those llama.cpp b6000 (commit 4762ad73, the one the
Kaggle notebook builds) prints: `ggml_cuda_init` in ggml-cuda.cu, `load_tensors` in
llama-model.cpp. When CUDA can't start, b6000 prints one `failed to initialize CUDA` line,
registers no GPU and runs on the CPU with exit code 0.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from app import llm_device_check as dc

T4_LOG = """\
ggml_cuda_init: GGML_CUDA_FORCE_MMQ:    no
ggml_cuda_init: GGML_CUDA_FORCE_CUBLAS: no
ggml_cuda_init: found 2 CUDA devices:
  Device 0: Tesla T4, compute capability 7.5, VMM: no
  Device 1: Tesla T4, compute capability 7.5, VMM: no
llama_model_load_from_file_impl: using device CUDA0 (Tesla T4) - 14992 MiB free
load_tensors: offloading 24 repeating layers to GPU
load_tensors: offloading output layer to GPU
load_tensors: offloaded 25/25 layers to GPU
load_tensors:        CUDA0 model buffer size =   373.71 MiB
load_tensors:   CPU_Mapped model buffer size =   137.94 MiB
llama_context:  CUDA_Host  output buffer size =     0.58 MiB
"""

CPU_FALLBACK_LOG = """\
ggml_cuda_init: failed to initialize CUDA: CUDA driver version is insufficient for CUDA runtime version
llama_model_loader: loaded meta data with 26 key-value pairs
load_tensors:   CPU_Mapped model buffer size =   373.71 MiB
"""

VULKAN_LOG = """\
ggml_vulkan: 0 = AMD Radeon RX 470 Graphics (RADV POLARIS10) (radv) | uma: 0 | fp16: 0
load_tensors: offloaded 25/25 layers to GPU
load_tensors:      Vulkan0 model buffer size =   373.71 MiB
load_tensors:  Vulkan_Host model buffer size =   137.94 MiB
"""


# --- reading the log -------------------------------------------------------------------

def test_t4_log_is_gpu():
    r = dc.parse_log(T4_LOG)
    assert r["verdict"] == "gpu"
    assert r["offloaded"] == [25, 25]
    assert r["gpu_devices_found"] == {"CUDA": 2}
    assert "CUDA0" in r["reason"] and not r["init_errors"]
    assert any("offloaded 25/25" in e for e in r["evidence"])


def test_cuda_that_did_not_start_is_cpu_and_says_why():
    r = dc.parse_log(CPU_FALLBACK_LOG)
    assert r["verdict"] == "cpu"
    assert r["offloaded"] is None
    assert r["init_errors"] == ["CUDA: CUDA driver version is insufficient for CUDA runtime version"]
    assert "did not start" in r["reason"] and "driver version is insufficient" in r["reason"]


def test_some_layers_is_partial():
    log = T4_LOG.replace("offloaded 25/25", "offloaded 10/25")
    r = dc.parse_log(log)
    assert r["verdict"] == "partial" and r["reason"].startswith("10 of 25")


def test_all_layers_claimed_but_no_gpu_buffer_is_not_gpu():
    log = "load_tensors: offloaded 25/25 layers to GPU\n" \
          "load_tensors:   CPU_Mapped model buffer size =   373.71 MiB\n"
    r = dc.parse_log(log)
    assert r["verdict"] == "partial" and "no GPU model buffer" in r["reason"]


def test_host_buffers_are_not_gpu_buffers():
    log = "load_tensors: offloaded 25/25 layers to GPU\n" \
          "load_tensors:  CUDA_Host model buffer size = 1.00 MiB\n" \
          "load_tensors:  Vulkan_Host model buffer size = 1.00 MiB\n"
    assert dc.parse_log(log)["verdict"] == "partial"


def test_zero_layers_is_cpu():
    log = T4_LOG.replace("offloaded 25/25", "offloaded 0/25")
    r = dc.parse_log(log)
    assert r["verdict"] == "cpu" and "LLM_GPU_LAYERS" in r["reason"]


def test_vulkan_log_for_the_rx_470_reads_the_same_way():
    r = dc.parse_log(VULKAN_LOG)
    assert r["verdict"] == "gpu" and "Vulkan0" in r["reason"]


def test_no_log_is_cpu_and_says_it_cannot_tell():
    r = dc.parse_log("")
    assert r["verdict"] == "cpu" and "no log" in r["reason"]


def test_evidence_is_bounded_and_printable():
    log = ("load_tensors: CUDA0 model buffer size = 1.00 MiB \x1b[31m" + "x" * 500 + "\n") * 1000
    r = dc.parse_log(log)
    assert len(r["evidence"]) == dc.MAX_EVIDENCE
    assert all(len(e) <= dc.MAX_LINE and "\x1b" not in e for e in r["evidence"])
    assert len(r["model_buffers"]) <= 8


def test_only_matching_lines_are_kept():
    r = dc.parse_log(T4_LOG + "main: some other line that is not evidence\n")
    assert not any("not evidence" in e for e in r["evidence"])
    assert not any("Device 0" in e for e in r["evidence"])


# --- running llama-cli the way the worker does ----------------------------------------

def _fake_cli(tmp_path: Path, log: str, *, exit_code: int = 0, sleep: int = 0) -> Path:
    """A stand-in llama-cli: records its arguments, environment and folder, prints `log`."""
    seen = tmp_path / "seen"
    seen.mkdir(exist_ok=True)
    (tmp_path / "log.txt").write_text(log)
    script = tmp_path / "llama-cli"
    script.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$@" > "{seen}/args"\n'
        f'env > "{seen}/env"\n'
        f'pwd > "{seen}/cwd"\n'
        f"{'sleep ' + str(sleep) if sleep else ':'}\n"
        f'cat "{tmp_path}/log.txt" >&2\n'
        "echo 'Mast.'\n"
        f"exit {exit_code}\n")
    script.chmod(0o755)
    return script


def _model(tmp_path: Path) -> Path:
    model = tmp_path / "model.gguf"
    model.write_bytes(b"GGUF fake")
    return model


def _env(**extra: str) -> dict[str, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/root")}
    env.update(extra)
    return env


def _seen(tmp_path: Path, name: str) -> str:
    return (tmp_path / "seen" / name).read_text()


def test_check_runs_like_the_worker_and_reports_gpu(tmp_path):
    cli = _fake_cli(tmp_path, T4_LOG)
    r = dc.check(cli, _model(tmp_path), env=_env(OPERATOR_TOKEN="secret-xyz"))
    assert r["verdict"] == "gpu" and r["llama_cli_ok"] and r["rule"] == dc.RULE
    args = _seen(tmp_path, "args").splitlines()
    assert args[args.index("-ngl") + 1] == "99"            # the worker's default
    assert args[args.index("-n") + 1] == str(dc.MAX_TOKENS)
    assert args[args.index("--temp") + 1] == "0"
    assert "-f" in args and dc.PROMPT not in args           # prompt in a file, as the worker does
    seen_env = _seen(tmp_path, "env")
    assert "secret-xyz" not in seen_env and "OPERATOR_TOKEN" not in seen_env
    assert "OPERATOR_TOKEN" not in r["env_passed"]
    assert "secret-xyz" not in json.dumps(r)


def test_cpu_fallback_with_dropped_library_path_gets_a_hint(tmp_path):
    cli = _fake_cli(tmp_path, CPU_FALLBACK_LOG)
    r = dc.check(cli, _model(tmp_path), env=_env(LD_LIBRARY_PATH="/usr/local/nvidia/lib64"))
    assert r["verdict"] == "cpu" and r["llama_cli_ok"]      # exit 0, yet not on the GPU
    assert "LD_LIBRARY_PATH" not in _seen(tmp_path, "env")  # the worker's rule is unchanged
    assert "LD_LIBRARY_PATH" in r["hint"] and "llm-run-v1" in r["hint"]
    assert "/usr/local/nvidia" not in json.dumps(r)         # names only, never values


def test_no_hint_when_it_ran_on_the_gpu(tmp_path):
    cli = _fake_cli(tmp_path, T4_LOG)
    r = dc.check(cli, _model(tmp_path), env=_env(LD_LIBRARY_PATH="/x"))
    assert "hint" not in r


def test_gpu_layers_and_card_come_from_the_worker_settings(tmp_path):
    cli = _fake_cli(tmp_path, CPU_FALLBACK_LOG)
    r = dc.check(cli, _model(tmp_path), env=_env(LLM_GPU_LAYERS="0", LLM_VK_DEVICE="1"))
    args = _seen(tmp_path, "args").splitlines()
    assert args[args.index("-ngl") + 1] == "0"
    assert "GGML_VK_VISIBLE_DEVICES=1" in _seen(tmp_path, "env")
    assert r["gpu_layers"] == 0 and r["card"] == 1


def test_private_folder_is_gone_afterwards(tmp_path):
    cli = _fake_cli(tmp_path, T4_LOG)
    dc.check(cli, _model(tmp_path), env=_env())
    ran_in = Path(_seen(tmp_path, "cwd").strip())
    assert ran_in.name.startswith("bnh-dev-") and not ran_in.exists()


def test_llama_cli_failing_is_reported(tmp_path):
    cli = _fake_cli(tmp_path, "error: something broke\n", exit_code=3)
    r = dc.check(cli, _model(tmp_path), env=_env())
    assert not r["llama_cli_ok"] and r["llama_cli_error"] == "llama-cli exited 3"


def test_a_hanging_llama_cli_is_stopped(tmp_path):
    cli = _fake_cli(tmp_path, T4_LOG, sleep=30)
    start = time.monotonic()
    r = dc.check(cli, _model(tmp_path), env=_env(), timeout_s=1)
    assert time.monotonic() - start < 15
    assert not r["llama_cli_ok"] and "longer than 1 s" in r["llama_cli_error"]


def test_a_program_others_can_change_is_refused_before_it_runs(tmp_path):
    cli = _fake_cli(tmp_path, T4_LOG)
    cli.chmod(0o777)
    with pytest.raises(dc.CheckError, match="Nothing was run"):
        dc.check(cli, _model(tmp_path), env=_env())
    assert not (tmp_path / "seen" / "args").exists()


def test_a_bad_worker_setting_is_refused_before_it_runs(tmp_path):
    cli = _fake_cli(tmp_path, T4_LOG)
    with pytest.raises(dc.CheckError, match="LLM_GPU_LAYERS"):
        dc.check(cli, _model(tmp_path), env=_env(LLM_GPU_LAYERS="lots"))
    assert not (tmp_path / "seen" / "args").exists()


# --- the command line -------------------------------------------------------------------

def test_main_exit_codes_and_saved_report(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("LD_LIBRARY_PATH", raising=False)
    model = _model(tmp_path)
    cli = _fake_cli(tmp_path, T4_LOG)
    out = tmp_path / "device-check.json"
    assert dc.main(["--llama-cli", str(cli), "--model", str(model), "--out", str(out)]) == 0
    assert json.loads(out.read_text())["verdict"] == "gpu"
    assert json.loads(capsys.readouterr().out)["verdict"] == "gpu"
    (tmp_path / "log.txt").write_text(CPU_FALLBACK_LOG)
    assert dc.main(["--llama-cli", str(cli), "--model", str(model)]) == 1


def test_main_refuses_an_existing_out_file_before_running(tmp_path, capsys):
    cli = _fake_cli(tmp_path, T4_LOG)
    out = tmp_path / "old.json"
    out.write_text("{}")
    assert dc.main(["--llama-cli", str(cli), "--model", str(_model(tmp_path)),
                    "--out", str(out)]) == 2
    assert "already exists" in capsys.readouterr().err
    assert not (tmp_path / "seen" / "args").exists() and out.read_text() == "{}"


def test_main_refuses_a_missing_model(tmp_path, capsys):
    cli = _fake_cli(tmp_path, T4_LOG)
    assert dc.main(["--llama-cli", str(cli), "--model", str(tmp_path / "nope.gguf")]) == 2
    assert "model file not found" in capsys.readouterr().err
