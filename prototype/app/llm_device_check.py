"""Did llama-cli really run on the GPU, or quietly on the CPU? (`llm-device-v1`, 0.5.213)

llama.cpp does not stop when its GPU backend can't start. If the CUDA (or Vulkan) driver is
missing, too old for the toolkit it was built with, or can't be found, it prints one line
such as `ggml_cuda_init: failed to initialize CUDA: CUDA driver version is insufficient for
CUDA runtime version`, registers no GPU, and runs the whole model on the CPU with exit code 0.
The worker throws llama-cli's log away (it can repeat a hidden test's prompt, `llm-run-v1`),
so an AI job, the repeat check and the Kaggle notebook would all "pass" on the CPU and nothing
would say so.

This runs llama-cli **once, exactly as the worker does** (`llm_runner.child_env` and
`llm_runner.build_command`: the same short environment, `-ngl` from `LLM_GPU_LAYERS`, the
card from `LLM_VK_DEVICE`) with a fixed harmless prompt, keeps the log this one time, and reads
what llama.cpp itself says about where the model went:

  * `found N CUDA devices` / `failed to initialize CUDA: ...` (the backend starting or not);
  * `offloaded 25/25 layers to GPU` (printed only when a GPU device was registered);
  * `CUDA0 model buffer size = ... MiB` / `Vulkan0 ...` / `CPU_Mapped ...` (where the
    weights were actually put).

Verdict: `gpu` when every layer was offloaded and some weights sit in a GPU buffer
(`CUDA0`, `Vulkan1`, ...); `partial` when only some were; `cpu` otherwise. Only the matching
lines are kept as evidence (at most 24, each cut to 200 characters), never the whole log.

    python -m app.llm_device_check --llama-cli ./llama.cpp/build/bin/llama-cli \\
        --model ./models/Qwen2.5-0.5B-Instruct-Q4_K_M.gguf [--out device-check.json]

Exit 0 = `gpu`; 1 = `partial`, `cpu`, or llama-cli failed; 2 = refused or bad arguments.

Before it runs anything it makes the same checks as the worker and the other rig tools:
`code-before-rig-v1` (nobody else can change the Python code), `run-files-v1` (nor the
program or the model), `gpu-files-v1` (nor the driver files llama-cli's settings name).
The log is written into a private folder (`tmp-dir-v1`) and deleted with it.

`card-lock-v3` (0.5.216): it takes the worker's card lock (`app.card_lock`), like
`repeat_check collect`: `LLM_VK_DEVICE=N` locks card N, unset locks every card,
`LLM_GPU_LAYERS=0` (CPU only) locks nothing. Until then it started llama-cli on a card a
worker was using: on a 4 GB RX 470 that is a second copy of the model, so the worker's AI job
(maybe a hidden test) or this check fails to load or crawls, and the verdict can say `cpu`
for a card that works. A busy card is refused after the file checks and before the private
folder is made or llama-cli starts (exit 2, naming the card and the process); the lock is
held until llama-cli has ended, and the report's `card_lock` names what was held.

Honest limits: it shows where llama.cpp *says* the weights went for one short run. It does
not measure speed, check answers, or say anything about a card it wasn't run on. The worker
does not pass `LD_LIBRARY_PATH` to llama-cli (`llm-run-v1`); where the driver library is only
found through it (some cloud GPU containers), this check is what shows that, and the report
says so in `hint`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
from collections.abc import Mapping
from contextlib import ExitStack
from pathlib import Path

from app import (card_lock, child_guard, code_files, gpu_files, llm_runner, out_file,
                 run_files, secret_file, tmp_dir)

RULE = "llm-device-v1"
PROMPT = "Name one part of a boat."
MAX_TOKENS = 8
SEED = 0
DEFAULT_TIMEOUT_S = 300.0
MAX_LOG_BYTES = 512 * 1024
MAX_EVIDENCE = 24
MAX_LINE = 200
DOING = "checking which device llama-cli runs on"
NOTHING = "Nothing was run."

_GPU_NAMES = "CUDA|ROCm|MUSA|Vulkan|SYCL|Metal|CANN|OpenCL"
_FOUND = re.compile(rf"\bfound (\d+) ({_GPU_NAMES}) devices?\b", re.IGNORECASE)
_FAILED = re.compile(rf"\bfailed to initiali[sz]e ({_GPU_NAMES})\b\s*:?\s*(.*)", re.IGNORECASE)
_OFFLOADED = re.compile(r"\boffloaded (\d+)/(\d+) layers to GPU\b")
_BUFFER = re.compile(r"\b([A-Za-z][A-Za-z0-9_]*) model buffer size\s*=\s*([0-9.]+) MiB")
_GPU_BUFFER = re.compile(rf"^(?:{_GPU_NAMES})\d+$")


class CheckError(Exception):
    """Refused before llama-cli was started (exit 2). The message says why."""


def _clip(line: str) -> str:
    line = "".join(ch if ch.isprintable() else "?" for ch in line.strip())
    return line[:MAX_LINE]


def parse_log(text: str) -> dict:
    """What llama.cpp's own log says about where the model went. Pure: reads `text` only."""
    found: dict[str, int] = {}
    init_errors: list[str] = []
    offloaded: list[int] | None = None
    buffers: list[dict] = []
    evidence: list[str] = []
    for raw in text.splitlines():
        hit = False
        if m := _FOUND.search(raw):
            found[m.group(2)] = int(m.group(1))
            hit = True
        if m := _FAILED.search(raw):
            init_errors.append(_clip(f"{m.group(1)}: {m.group(2)}"))
            hit = True
        if m := _OFFLOADED.search(raw):
            offloaded = [int(m.group(1)), int(m.group(2))]
            hit = True
        if m := _BUFFER.search(raw):
            buffers.append({"buffer": m.group(1), "mib": float(m.group(2))})
            hit = True
        if hit and len(evidence) < MAX_EVIDENCE:
            evidence.append(_clip(raw))
    gpu_buffers = [b["buffer"] for b in buffers if _GPU_BUFFER.match(b["buffer"])]
    if offloaded and offloaded[1] > 0 and offloaded[0] >= offloaded[1] and gpu_buffers:
        verdict = "gpu"
        reason = (f"all {offloaded[1]} layers offloaded; weights in "
                  f"{', '.join(sorted(set(gpu_buffers)))}")
    elif offloaded and offloaded[0] > 0:
        verdict = "partial"
        reason = (f"{offloaded[0]} of {offloaded[1]} layers offloaded"
                  + ("" if gpu_buffers else ", but no GPU model buffer was reported"))
    else:
        verdict = "cpu"
        if init_errors:
            reason = "the GPU backend did not start (" + init_errors[0] + "), so it ran on the CPU"
        elif offloaded:
            reason = "0 layers offloaded (is LLM_GPU_LAYERS 0?), so it ran on the CPU"
        elif not text.strip():
            reason = "llama-cli printed no log, so where it ran can't be told"
        else:
            reason = "no GPU device was registered and no layer was offloaded, so it ran on the CPU"
    return {"verdict": verdict, "reason": reason, "gpu_devices_found": found,
            "init_errors": init_errors[:4], "offloaded": offloaded, "model_buffers": buffers[:8],
            "evidence": evidence}


def _hint(report: dict, ambient: Mapping[str, str], passed: Mapping[str, str]) -> str | None:
    if report["verdict"] == "gpu":
        return None
    if ambient.get("LD_LIBRARY_PATH") and "LD_LIBRARY_PATH" not in passed:
        return ("LD_LIBRARY_PATH is set here, but the worker doesn't pass it to llama-cli "
                "(llm-run-v1). If the GPU driver library is only found through it, "
                "llama-cli can't start the GPU when the worker runs it. Running llama-cli by "
                "hand with your own environment would hide this.")
    return None


def check(binary: str | os.PathLike[str], model: str | os.PathLike[str], *,
          env: Mapping[str, str] | None = None,
          timeout_s: float = DEFAULT_TIMEOUT_S) -> dict:
    """Run llama-cli once like the worker does and return the report. Raises CheckError when
    refused before anything ran."""
    code_files.before_rig(DOING)  # before any file is read or anything runs
    ambient = os.environ if env is None else env
    try:
        config = llm_runner.config_from_env(ambient)
    except llm_runner.RunError as exc:
        raise CheckError(f"{exc}. {NOTHING}") from None
    binary = os.path.abspath(binary)
    model_path = Path(os.path.abspath(model))
    if not os.path.isfile(binary):
        raise CheckError(f"llama-cli not found at {binary}. {NOTHING}")
    if not model_path.is_file():
        raise CheckError(f"model file not found at {model_path}. {NOTHING}")
    found = run_files.check(binary, model_path)
    if found:
        raise CheckError(f"{run_files.reason(found)} {NOTHING}")
    passed = llm_runner.child_env(config, ambient)
    found = gpu_files.problems(passed)
    if found:
        raise CheckError(f"{gpu_files.reason(found)} {NOTHING}")
    # `card-lock-v3`: the worker's own card rule, taken before the private folder is made or
    # llama-cli starts and held until it has ended, so this check never loads a second model
    # copy onto a card a worker (or gpu_run, or a repeat check) is using.
    on_gpu = config.gpu_layers != 0
    try:
        cards = card_lock.take(config.vk_device) if on_gpu else None
    except card_lock.CardBusy as exc:  # its message names the card and the process
        raise CheckError(f"{exc} {NOTHING}") from None
    except (secret_file.UnsafeFileError, ValueError) as exc:
        raise CheckError(f"{exc}. {NOTHING}") from None
    try:
        report = _run_once(binary, model_path, config, ambient, passed, timeout_s)
    finally:
        card_lock.release(cards)
    report["card_lock"] = {"rule": card_lock.RULE,
                           "cards": card_lock.card_name(config.vk_device) if on_gpu
                           else "none (CPU only)"}
    return report


def _run_once(binary: str, model_path: Path, config: llm_runner.RunnerConfig,
              ambient: Mapping[str, str], passed: Mapping[str, str], timeout_s: float) -> dict:
    """Start llama-cli once in a private folder, keep its log, and build the report."""
    with ExitStack() as stack:  # the private folder (prompt and log) is removed afterwards
        try:
            tmp = stack.enter_context(tmp_dir.private_dir("bnh-dev-", ambient))
        except tmp_dir.TmpDirError as exc:
            raise CheckError(f"{exc} {NOTHING}") from None
        prompt_file = Path(tmp) / "prompt.txt"
        log_file = Path(tmp) / "llama.log"
        fd = os.open(prompt_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(PROMPT.encode())
        cmd = llm_runner.build_command(binary, model_path, prompt_file, max_tokens=MAX_TOKENS,
                                       seed=SEED, config=config)
        exit_code: int | None = None
        failure: str | None = None
        proc: subprocess.Popen[bytes] | None = None
        log_fd = os.open(log_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        # `start-gap-v1`: llama-cli is started inside the `try` that stops its group, and a
        # stop landing inside `Popen` (llama-cli started, `proc` not yet set) is held until
        # `proc` is set. Before 0.5.298 such a stop, or one just after `Popen` returned,
        # skipped the clean-up and llama-cli kept running.
        try:
            with child_guard.held_stops():
                try:
                    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL, stderr=log_fd,
                                            env=passed, cwd=tmp, start_new_session=True,
                                            preexec_fn=child_guard.die_with_parent())  # noqa: PLW1509
                except OSError as exc:
                    failure = f"could not start llama-cli ({exc.strerror or type(exc).__name__})"
                finally:
                    os.close(log_fd)
            if proc is not None:
                exit_code = proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            failure = f"llama-cli took longer than {timeout_s:g} s and was stopped"
        finally:  # llama-cli and anything it started go, whatever happened
            if proc is not None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                proc.wait()
        with open(log_file, "rb") as fh:
            text = fh.read(MAX_LOG_BYTES).decode("utf-8", errors="replace")
    report = {"rule": RULE, **parse_log(text)}
    if failure is None and exit_code not in (0, None):
        failure = f"llama-cli exited {exit_code}"
    report["llama_cli_ok"] = failure is None
    if failure:
        report["llama_cli_error"] = failure
    report["gpu_layers"] = config.gpu_layers
    report["card"] = config.vk_device
    report["env_passed"] = sorted(passed)  # names only, never values
    hint = _hint(report, ambient, passed)
    if hint:
        report["hint"] = hint
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.llm_device_check",
        description="Run llama-cli once exactly as the worker does and say whether the model "
                    "ran on the GPU or quietly on the CPU (llm-device-v1).")
    parser.add_argument("--llama-cli", default=os.environ.get("LLAMA_CLI", ""),
                        help="path to llama-cli (default: $LLAMA_CLI)")
    parser.add_argument("--model", required=True, help="path to the .gguf model file")
    parser.add_argument("--out", type=Path, help="also save the report here (new file only)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S,
                        help=f"seconds before llama-cli is stopped (default {DEFAULT_TIMEOUT_S:g})")
    args = parser.parse_args(argv)
    if not args.llama_cli:
        parser.error("give --llama-cli or set LLAMA_CLI")
    if not 1 <= args.timeout <= 3600:
        parser.error("--timeout must be from 1 to 3600 seconds")
    refusal = code_files.rig_refusal(DOING)
    if refusal:
        print(refusal, file=sys.stderr)
        return 2
    try:
        if args.out is not None:
            out_file.check_new(args.out, NOTHING)
        report = check(args.llama_cli, args.model, timeout_s=args.timeout)
    except (CheckError, out_file.OutFileError, code_files.CodeFilesError) as exc:
        print(f"Refusing: {exc}", file=sys.stderr)
        return 2
    data = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode()
    if args.out is not None:
        out_file.save_or_show(args.out, data, what="device check")
    print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=True))
    return 0 if report["verdict"] == "gpu" and report["llama_cli_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
