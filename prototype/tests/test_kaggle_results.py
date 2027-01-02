"""`kaggle-results-v1`: the pasted Kaggle results block, read step by step.

The point of the checker is that a block can't be read as more than it shows: a run where
llama-cli quietly fell back to the CPU must never tick "the worker's run used the GPU",
however good llama-bench's CUDA numbers look, and nothing from Kaggle ever says anything
about the RX 470s.
"""
from __future__ import annotations

import copy
import io
import json
import re
from pathlib import Path

import pytest

from app import code_files
from app import kaggle_results as kr

NOTEBOOK_FILE = Path(__file__).resolve().parents[2] / "kaggle" / "boatsnhoes-gpu-test.ipynb"
BENCH = [
    "| model                          |       size |     params | backend    | ngl |            test |                  t/s |",
    "| ------------------------------ | ---------: | ---------: | ---------- | --: | --------------: | -------------------: |",
    "| qwen2 1B Q4_K - Medium         | 373.71 MiB |   494.03 M | CUDA       |  99 |           pp512 |     10584.16 ± 49.89 |",
    "| qwen2 1B Q4_K - Medium         | 373.71 MiB |   494.03 M | CUDA       |  99 |           tg128 |        201.12 ± 1.06 |",
]
GOOD = {
    "notebook": "boatsnhoes-gpu-test v9",
    "started_utc": "2026-12-19 10:00:00",
    "gpu": ["Tesla T4, 15360 MiB, 560.35.03, 7.5", "Tesla T4, 15360 MiB, 560.35.03, 7.5"],
    "internet": "on",
    "commit": "18b4791 GPU or quietly CPU: llm_device_check and Kaggle notebook v7 (0.5.213)",
    "packages": "ok",
    "python": "Python 3.13.5",
    "tests": "5160 passed, 21 skipped in 1301.20s (0:21:41)",
    "inventory": "saved",
    "driver_cuda": "12.6",
    "cuda_toolkits": ["/usr/local/cuda-12.6 (12.6)", "/usr/local/cuda (13.0, newer than the driver)"],
    "build_tools": "cmake version 3.31.6",
    "llama_commit": "4762ad7316dc",
    "llama_build": "ok (CUDA arch 75)",
    "llama_built_with": "/usr/local/cuda-12.6",
    "model": "downloaded, hash matched, pinned",
    "device_check": {"verdict": "gpu", "reason": "llama.cpp offloaded 25/25 layers to CUDA0",
                     "offloaded": "25/25"},
    "repeat_check": {"answers": 10, "failed_runs": 0, "distinct_exact": 1,
                     "distinct_under_rule": 1, "current_rule_holds": True, "findings": []},
    "repeat_check_ran_on": "gpu",
    "llama_bench": BENCH,
    "finished_utc": "2026-12-19 10:26:00",
}
CPU = {"verdict": "cpu", "reason": "llama.cpp found no GPU: failed to initialize CUDA: CUDA "
                                   "driver version is insufficient for CUDA runtime version",
       "init_errors": ["failed to initialize CUDA: ..."]}


def block(data: dict, before: str = "", after: str = "") -> str:
    """What the notebook's last cell prints, as copied (with whatever came before/after)."""
    return (before + "=" * 20 + " BOATS N HOES KAGGLE RESULTS: copy from here " + "=" * 20
            + "\n" + json.dumps(data, indent=1) + "\n" + "=" * 20 + " copy to here "
            + "=" * 20 + "\n" + after)


def run(tmp_path: Path, text: str | bytes, *args: str) -> tuple[int, str, str]:
    path = tmp_path / "results.txt"
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    import contextlib
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = kr.main([str(path), *args])
    return code, out.getvalue(), err.getvalue()


def judged(changes: dict, drop: tuple[str, ...] = ()) -> dict:
    data = copy.deepcopy(GOOD)
    data.update(changes)
    for key in drop:
        data.pop(key, None)
    return kr.judge(data)


@pytest.fixture(autouse=True)
def door_shut(monkeypatch):
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: [])


# --- a clean run ---

def test_a_clean_v8_run_shows_all_four_claims_and_nothing_about_the_rx470(tmp_path):
    code, out, err = run(tmp_path, block(GOOD, before="cell output...\n", after="\n[done]\n"))
    assert (code, err) == (0, "")
    assert out.count("[x]") == 4
    assert "[ ] Anything about the RX 470s" in out
    result = kr.judge(copy.deepcopy(GOOD))
    assert result["all_ok"] and all(result["claims"].values())
    assert result["about_rx470"] is False


def test_the_json_file_from_the_output_panel_reads_the_same(tmp_path):
    code, out, _ = run(tmp_path, json.dumps(GOOD), "--json")
    assert code == 0
    data = json.loads(out)
    assert data["schema"] == kr.SCHEMA and data["claims"]["repeats_on_gpu"] is True


def test_standard_input(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(block(GOOD).encode())))
    assert kr.main(["-"]) == 0
    assert "[x] The worker's own llama-cli run used the GPU" in capsys.readouterr().out


# --- the honesty rules ---

def test_cpu_fallback_never_ticks_the_gpu_claims_even_with_cuda_bench_numbers():
    result = judged({"device_check": CPU, "repeat_check_ran_on": "cpu"})
    assert result["steps"]["device_check"]["status"] == "problem"
    assert result["steps"]["llama_bench"]["status"] == "ok"  # CUDA numbers, still...
    assert not result["claims"]["worker_run_on_gpu"]
    assert not result["claims"]["repeats_on_gpu"]
    assert result["claims"]["llama_builds_on_cuda"]  # the build itself did work
    assert "doesn't speak for the worker" in result["steps"]["llama_bench"]["note"]


def test_a_repeat_check_tagged_gpu_does_not_count_when_the_device_check_says_cpu():
    # The tag is copied from the device check; if they disagree the block was edited or
    # broken, and the stricter one wins.
    result = judged({"device_check": CPU, "repeat_check_ran_on": "gpu"})
    assert not result["claims"]["repeats_on_gpu"]


def test_a_repeat_check_on_the_cpu_is_a_problem_not_ok():
    result = judged({"repeat_check_ran_on": "cpu"})
    assert result["steps"]["repeat_check"]["status"] == "problem"
    assert not result["claims"]["repeats_on_gpu"] and result["claims"]["worker_run_on_gpu"]


def test_partial_offload_is_not_the_gpu():
    result = judged({"device_check": {"verdict": "partial", "reason": "12/25 layers",
                                      "hint": "LD_LIBRARY_PATH is set but not passed"}})
    assert result["steps"]["device_check"]["status"] == "problem"
    assert "LD_LIBRARY_PATH" in result["steps"]["device_check"]["note"]
    assert not result["claims"]["worker_run_on_gpu"]


def test_the_device_check_missing_from_main_says_merge_the_drafts():
    result = judged({"device_check": "FAILED: /kaggle/working/venv/bin/python: No module "
                                     "named app.llm_device_check"})
    note = result["steps"]["device_check"]["note"]
    assert result["steps"]["device_check"]["status"] == "failed" and "drafts" in note
    assert not result["claims"]["worker_run_on_gpu"]


def test_a_repeat_check_that_does_not_hold_or_lost_runs_fails():
    # Counts the repeat check can really write (`kaggle-results-v5`: 3 groups from 1 exact
    # answer, or "holds" with 1 answer, is a contradiction, see test_kaggle_consistent.py).
    for change in ({"current_rule_holds": False, "distinct_under_rule": 3, "distinct_exact": 3},
                   {"failed_runs": 2}, {"answers": 1, "current_rule_holds": False}):
        rep = {**GOOD["repeat_check"], **change}
        result = judged({"repeat_check": rep})
        assert result["steps"]["repeat_check"]["status"] == "failed", change
        assert not result["claims"]["repeats_on_gpu"]


def test_wrong_llama_commit_is_a_problem():
    for commit in ("deadbeef0000", "", "4762ad7"):
        result = judged({"llama_commit": commit})
        assert result["steps"]["llama_commit"]["status"] == "problem", commit
        assert not result["claims"]["llama_builds_on_cuda"]


def test_failed_build_and_off_switches():
    result = judged({"llama_build": {"FAILED": [{"cmake_flags": "x", "cmake_errors": ["e"]}]},
                     "gpu": "OFF: Settings > Accelerator > GPU T4 x2, then Run All again",
                     "internet": "OFF: Settings > Internet > On"})
    assert {result["steps"][k]["status"] for k in ("llama_build", "gpu", "internet")} == {
        "failed"}
    assert not result["claims"]["llama_builds_on_cuda"] and not result["all_ok"]


def test_a_toolkit_newer_than_the_driver_chosen_first_is_a_problem():
    result = judged({"cuda_toolkits": ["/usr/local/cuda (13.0, newer than the driver)"],
                     "llama_built_with": "/usr/local/cuda"})
    assert result["steps"]["driver_cuda"]["status"] == "problem"
    # With no build, only the order can be judged, and it still says so.
    result = judged({"cuda_toolkits": ["/usr/local/cuda (13.0, newer than the driver)"],
                     "llama_build": {"FAILED": []}}, drop=("llama_built_with",))
    assert result["steps"]["driver_cuda"]["status"] == "problem"


# --- 0.5.217 (`kaggle-results-v2`): the toolkit that really built it, the commit line ---

def test_the_toolkit_that_really_built_llama_cli_is_judged_not_the_first_tried():
    # cuda-12.6 was tried first and failed; the CUDA 13 toolkit, newer than the driver,
    # built llama-cli. v1 read only the first entry and said ok.
    result = judged({"llama_built_with": "/usr/local/cuda"})
    step = result["steps"]["driver_cuda"]
    assert step["status"] == "problem" and "built with a newer toolkit" in step["note"]
    assert not result["all_ok"]


def test_the_toolkit_used_is_named_when_it_fits_the_driver():
    step = kr.judge(copy.deepcopy(GOOD))["steps"]["driver_cuda"]
    assert step["status"] == "ok" and "built with /usr/local/cuda-12.6 (12.6)" in step["note"]


@pytest.mark.parametrize("used", [None, "", "unknown", "/opt/other-cuda"])
def test_a_build_that_does_not_say_how_it_was_made_is_a_problem(used):
    result = judged({} if used is None else {"llama_built_with": used},
                    drop=("llama_built_with",) if used is None else ())
    note = result["steps"]["driver_cuda"]["note"]
    assert result["steps"]["driver_cuda"]["status"] == "problem", used
    # Say what's wrong: no toolkit named at all, or one this machine doesn't list.
    assert ("not in this machine's toolkit list" in note) is (used == "/opt/other-cuda"), note


def test_a_failed_build_has_no_toolkit_to_name():
    result = judged({"llama_build": {"FAILED": []}}, drop=("llama_built_with",))
    assert result["steps"]["driver_cuda"]["status"] == "ok"
    assert "nothing built" in result["steps"]["driver_cuda"]["note"]


@pytest.mark.parametrize("line", [
    "fatal: not a git repository (or any of the parent directories): .git",
    "Cloning into 'bnh'...",
    "18b4791",
    "XYZ1234 subject",
])
def test_a_commit_line_that_is_not_a_commit_is_a_problem(line):
    result = judged({"commit": line})
    assert result["steps"]["commit"]["status"] == "problem", line


def test_a_model_kept_from_an_earlier_run_and_hash_checked_again_is_ok():
    result = judged({"model": kr.MODEL_KEPT})
    assert result["steps"]["model"]["status"] == "ok" and result["all_ok"]


@pytest.mark.parametrize("line, ok", [
    ("5160 passed, 21 skipped in 1301.20s (0:21:41)", True),
    ("3 failed, 5157 passed, 21 skipped in 1300s", False),
    ("5160 passed, 1 error in 1300s", False),
    ("2 errors in 3.1s", False),
    ("no tests ran in 0.01s", False),
])
def test_test_suite_line(line, ok):
    result = judged({"tests": line})
    assert (result["steps"]["tests"]["status"] == "ok") is ok
    assert result["claims"]["tests_pass_on_kaggle"] is ok


def test_old_notebook_and_missing_steps():
    result = judged({"notebook": "boatsnhoes-gpu-test v4"}, drop=("device_check", "driver_cuda",
                                                                 "finished_utc"))
    assert result["steps"]["notebook"]["status"] == "problem"
    assert "v9" in result["steps"]["notebook"]["note"]
    for key in ("device_check", "driver_cuda", "finished_utc"):
        assert result["steps"][key]["status"] == "missing"
    assert not result["claims"]["worker_run_on_gpu"]


def test_a_cell_run_on_its_own_is_flagged():
    result = judged({"note": "earlier cells did not run in this session"})
    assert result["steps"]["notebook"]["status"] == "problem"


# --- odd shapes never crash and never count ---

@pytest.mark.parametrize("key, value", [
    ("tests", ["5160 passed"]), ("gpu", "Tesla T4"), ("gpu", [1, 2]), ("packages", True),
    ("llama_commit", 4762), ("llama_build", ["ok"]), ("model", "pinned"),
    ("device_check", {"verdict": 1}), ("device_check", {"verdict": "maybe"}),
    ("repeat_check", {**GOOD["repeat_check"], "answers": "10"}),
    ("repeat_check", {**GOOD["repeat_check"], "current_rule_holds": "true"}),
    ("repeat_check", {**GOOD["repeat_check"], "answers": True}),
    ("repeat_check", {**GOOD["repeat_check"], "failed_runs": False}),  # false is not 0
    ("llama_bench", [1]), ("llama_bench", {"pp512": 1}), ("finished_utc", 0),
    ("cuda_toolkits", "cuda-12"), ("driver_cuda", 12.6), ("internet", True), ("commit", ""),
    ("llama_built_with", 5), ("llama_built_with", ["/usr/local/cuda-12.6"]),
])
def test_wrong_shapes_are_problems_not_crashes(key, value):
    result = judged({key: value})
    step = "driver_cuda" if key in ("cuda_toolkits", "llama_built_with") else key
    assert result["steps"][step]["status"] in ("problem", "failed"), (key, value)
    assert not result["all_ok"]


def test_bench_rows():
    rows = kr.bench_rows(BENCH)
    assert [(r["backend"], r["test"]) for r in rows] == [("CUDA", "pp512"), ("CUDA", "tg128")]
    assert rows[1]["tokens_per_s"] == "201.12 ± 1.06"
    assert kr.bench_rows(["| model | t/s |", "| --- | ---: |"]) == []


# --- reading it safely ---

def test_a_block_cut_short_while_copying_is_refused(tmp_path):
    text = block(GOOD)
    code, out, err = run(tmp_path, text[: text.index("copy to here") - 30])
    assert code == 2 and out == "" and "cut short" in err
    code, _, err = run(tmp_path, text[text.index("{"):])  # end line but no start line
    assert code == 2 and "copy from here" in err


@pytest.mark.parametrize("text, words", [
    ('{"tests": "1 passed", "tests": "0 passed"}', "not plain JSON"),
    ('{"tests": NaN}', "not plain JSON"),
    ("[" * 40 + "]" * 40, "nested"),
    ("[1, 2]", "not a JSON object"),
    ("", "empty"),
    (b"\xff\xfe{}", "UTF-8"),
])
def test_unreadable_blocks_are_one_line_and_exit_2(tmp_path, text, words):
    code, out, err = run(tmp_path, text)
    assert code == 2 and out == "" and words in err and err.count("\n") == 1


def test_too_big_and_not_a_file(tmp_path):
    code, _, err = run(tmp_path, "{" + " " * (kr.MAX_BYTES + 1) + "}")
    assert code == 2 and "too big" in err
    assert kr.main([str(tmp_path)]) == 2
    assert kr.main([str(tmp_path / "nope.txt")]) == 2


def test_terminal_codes_in_the_block_are_not_printed(tmp_path):
    data = {**GOOD, "commit": "18b4791 \x1b[2J\x1b]0;owned\x07 fine"}
    code, out, _ = run(tmp_path, block(data))
    assert code == 0 and "\x1b" not in out and "\x07" not in out


def test_the_code_check_comes_first(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(code_files, "problems", lambda: ["other users can add files to x"])
    path = tmp_path / "results.txt"
    path.write_text(block(GOOD))
    read: list[str] = []
    monkeypatch.setattr(kr, "read_block", lambda *a: read.append("read") or (GOOD, {}))
    assert kr.main([str(path)]) == 2
    assert read == [] and capsys.readouterr().err.startswith("Refusing:")
    with pytest.raises(code_files.CodeFilesError):
        kr.judge(copy.deepcopy(GOOD))


# --- kept equal to the notebook ---

def _notebook_code() -> str:
    nb = json.loads(NOTEBOOK_FILE.read_text(encoding="utf-8"))
    return "\n".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code")


def test_constants_match_the_notebook():
    code = _notebook_code()
    assert f'"notebook": "{kr.NOTEBOOK}"' in code
    assert f'"{kr.LLAMA_COMMIT}"' in code
    assert f'"{kr.MODEL_OK}"' in code and f'"{kr.MODEL_KEPT}"' in code
    assert kr.START_MARK in code and kr.END_MARK in code


def test_every_key_the_notebook_writes_is_known_here():
    # A new notebook step must be added to the checker, or a failure in it would go unseen.
    code = _notebook_code()
    written = set(re.findall(r'RESULTS\["([a-z_]+)"\]', code)) | set(
        re.findall(r"step\('([a-z_]+)'\)", code))
    read_elsewhere = {"started_utc", "python", "cuda_toolkits", "build_tools",
                      "repeat_check_ran_on", "llama_built_with", "note"}
    assert written - read_elsewhere == {k for k, _ in kr.STEPS} - {"notebook"}
