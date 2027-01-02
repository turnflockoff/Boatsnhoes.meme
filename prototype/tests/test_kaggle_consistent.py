"""`kaggle-results-v5`: a results block's numbers must agree with each other, and a paste
holds one block.

Code audit, two-hundred-and-thirty-sixth pass (0.5.348). The Kaggle results checker exists
so a pasted block can't be read as more than it shows. Shown on 0.5.347:

  * `repeat_check` was judged on its `current_rule_holds` flag alone. A block saying the
    rule holds next to "3 different answers under the current rule" (or 0 answers, or more
    different answers than answers) was `ok` and ticked "the same AI job repeats on that
    GPU". `app/repeat_check.py` sets the flag as "at least 2 answers and 1 group under the
    rule", and its counts always satisfy answers >= different byte for byte >= different
    under the rule, so any other combination was not written by it.
  * a paste holding two results blocks (an old run and a new one, in either order) was
    judged on the first, silently, so the report could describe a run other than the one
    the owner meant.

Now a contradiction is a `problem` (never `ok`, never a ticked claim), and more than one
block is refused with what to do. Honest blocks are judged exactly as before.
"""
from __future__ import annotations

import copy
import random
from pathlib import Path

import pytest

from app import kaggle_results as kr
from app import repeat_check
from tests.test_kaggle_results import CPU, GOOD, block, judged, run
from tests.test_repeat_check import folders, pinned, run_collect  # noqa: F401 (fixture)

FIELDS = ("answers", "failed_runs", "distinct_exact", "distinct_under_rule",
          "current_rule_holds")


def repeat(answers: int, failed: int, exact: int, rule: int, holds: bool) -> dict:
    return dict(zip(FIELDS, (answers, failed, exact, rule, holds))) | {"findings": []}


# -- numbers that can't come from app/repeat_check.py ------------------------------------------

CONTRADICTIONS = [
    pytest.param(repeat(10, 0, 4, 3, True), id="holds-with-3-groups"),
    pytest.param(repeat(10, 0, 0, 0, True), id="holds-with-no-different-answers"),
    pytest.param(repeat(2, 0, 1, 2, True), id="more-groups-than-exact"),
    pytest.param(repeat(10, 0, 11, 1, True), id="more-different-than-answers"),
    pytest.param(repeat(1, 0, 1, 1, True), id="holds-with-one-answer"),
    pytest.param(repeat(0, 10, 0, 0, True), id="holds-with-no-answers"),
    pytest.param(repeat(10, 0, 1, 1, False), id="does-not-hold-with-one-group"),
    pytest.param(repeat(10, 0, 3, 0, False), id="answers-but-no-group"),
    pytest.param(repeat(0, 10, 1, 1, False), id="a-variant-without-answers"),
    pytest.param(repeat(10, -3, 1, 1, True), id="negative-failed-runs"),
    pytest.param(repeat(-1, 0, 0, 0, False), id="negative-answers"),
]


@pytest.mark.parametrize("value", CONTRADICTIONS)
def test_numbers_that_contradict_each_other_are_a_problem(value: dict) -> None:
    result = judged({"repeat_check": value})
    step = result["steps"]["repeat_check"]
    assert step["status"] == "problem", step
    assert "contradict" in step["note"] or "below zero" in step["note"], step
    assert result["claims"]["repeats_on_gpu"] is False
    assert result["all_ok"] is False
    # The other claims still stand on their own steps.
    assert result["claims"]["worker_run_on_gpu"] is True


def test_the_note_says_which_numbers_disagree() -> None:
    note = judged({"repeat_check": repeat(10, 0, 4, 3, True)})["steps"]["repeat_check"]["note"]
    assert "says the current rule holds" in note
    assert "3 different under the current rule" in note


def test_a_contradiction_is_a_problem_even_on_the_cpu() -> None:
    """A contradiction is named first; where the run happened comes after."""
    result = judged({"repeat_check": repeat(10, 0, 4, 3, True), "device_check": CPU,
                     "repeat_check_ran_on": "cpu"})
    assert result["steps"]["repeat_check"]["status"] == "problem"
    assert "contradict" in result["steps"]["repeat_check"]["note"]


def test_a_contradiction_fails_the_command(tmp_path: Path) -> None:
    data = copy.deepcopy(GOOD)
    data["repeat_check"] = repeat(10, 0, 4, 3, True)
    code, out, _err = run(tmp_path, block(data))
    assert code == 1
    assert "[ ] The same AI job repeats on that GPU" in out
    assert "problem" in out


# -- honest numbers: judged exactly as before --------------------------------------------------

HONEST = [
    pytest.param(repeat(10, 0, 1, 1, True), "ok", id="identical"),
    pytest.param(repeat(10, 0, 3, 1, True), "ok", id="spacing-only"),
    pytest.param(repeat(2, 0, 2, 1, True), "ok", id="two-answers-one-group"),
    pytest.param(repeat(10, 0, 3, 2, False), "failed", id="two-groups"),
    pytest.param(repeat(10, 0, 10, 10, False), "failed", id="all-different"),
    pytest.param(repeat(1, 9, 1, 1, False), "failed", id="one-answer"),
    pytest.param(repeat(0, 10, 0, 0, False), "failed", id="every-run-failed"),
    pytest.param(repeat(8, 2, 1, 1, True), "failed", id="holds-but-runs-failed"),
]


@pytest.mark.parametrize(("value", "status"), HONEST)
def test_honest_numbers_keep_their_verdict(value: dict, status: str) -> None:
    step = judged({"repeat_check": value})["steps"]["repeat_check"]
    assert step["status"] == status, step
    assert "contradict" not in step["note"]


def test_the_good_block_is_still_all_ok() -> None:
    result = kr.judge(copy.deepcopy(GOOD))
    assert result["all_ok"] is True
    assert all(result["claims"].values())


def consistent(answers: int, failed: int, exact: int, rule: int, holds: bool) -> bool:
    """The rule written out a second way: every count a real report can hold."""
    if min(answers, failed, exact, rule) < 0:
        return False
    if answers == 0:
        return exact == 0 and rule == 0 and holds is False
    return 1 <= rule <= exact <= answers and holds == (answers >= 2 and rule == 1)


def test_every_small_combination_is_judged_by_the_rule() -> None:
    """All counts from -1 to 4 with both flags: a problem exactly when they can't agree."""
    seen = {"problem": 0, "other": 0}
    for answers in range(-1, 5):
        for failed in (-1, 0, 2):
            for exact in range(-1, 5):
                for rule in range(-1, 5):
                    for holds in (True, False):
                        step = judged({"repeat_check": repeat(answers, failed, exact, rule,
                                                              holds)})["steps"]["repeat_check"]
                        ok = consistent(answers, failed, exact, rule, holds)
                        assert (step["status"] != "problem") is ok, (
                            answers, failed, exact, rule, holds, step)
                        seen["other" if ok else "problem"] += 1
    assert seen["problem"] > 100 and seen["other"] > 20


# -- real reports from app/repeat_check.py are never called contradictions ---------------------

ANSWER_SETS = [
    ["The Salty Gull"],
    ["The Salty\nGull", "The Salty Gull"],
    ["The Salty Gull", "The Sandy Gull"],
    ["FAIL"],
    ["The Salty Gull", "FAIL"],
    ["the salty gull", "The Salty Gull", "The  Salty Gull"],
]


@pytest.mark.parametrize("answers", ANSWER_SETS)
def test_a_real_compare_report_is_consistent(pinned, tmp_path, monkeypatch,  # noqa: F811
                                             answers: list[str]) -> None:
    out, _ = run_collect(tmp_path, monkeypatch, answers, runs=4)
    report = repeat_check.compare(folders(out))
    kept = {k: report[k] for k in FIELDS} | {"findings": report["findings"]}
    step = judged({"repeat_check": kept})["steps"]["repeat_check"]
    assert step["status"] in ("ok", "failed"), (report, step)
    assert step["status"] == ("ok" if report["current_rule_holds"]
                              and not report["failed_runs"] else "failed")


def test_random_real_reports_are_consistent(pinned, tmp_path, monkeypatch) -> None:  # noqa: F811
    rng = random.Random(348)
    pool = ["The Salty Gull", "The Salty  Gull", "the salty gull", "The Sandy Gull", "FAIL"]
    for i in range(12):
        answers = [rng.choice(pool) for _ in range(rng.randint(1, 5))]
        out, _ = run_collect(tmp_path, monkeypatch, answers, label=f"card{i}",
                             runs=len(answers))
        report = repeat_check.compare(folders(out))
        assert consistent(*(report[k] for k in FIELDS)), report
        kept = {k: report[k] for k in FIELDS}
        assert judged({"repeat_check": kept})["steps"]["repeat_check"]["status"] != "problem"


# -- one block per paste -----------------------------------------------------------------------

def older_cpu_run() -> dict:
    data = copy.deepcopy(GOOD)
    data["device_check"] = CPU
    data["repeat_check_ran_on"] = "cpu"
    return data


@pytest.mark.parametrize("order", ["old-then-new", "new-then-old"])
def test_two_blocks_in_one_paste_are_refused(tmp_path: Path, order: str) -> None:
    first, second = ((older_cpu_run(), GOOD) if order == "old-then-new"
                     else (GOOD, older_cpu_run()))
    text = block(first, before="my first run:\n") + "\nand again:\n" + block(second)
    code, out, err = run(tmp_path, text)
    assert code == 2, out
    assert out == ""
    assert "2 results blocks" in err
    assert "results-summary.json" in err


def test_three_blocks_are_counted(tmp_path: Path) -> None:
    code, _out, err = run(tmp_path, block(GOOD) + block(GOOD) + block(GOOD))
    assert code == 2
    assert "3 results blocks" in err


def test_a_second_block_cut_short_is_still_two(tmp_path: Path) -> None:
    second = block(GOOD).split("\n")
    text = block(older_cpu_run()) + "\n".join(second[:5])
    code, _out, err = run(tmp_path, text)
    assert code == 2
    assert "2 results blocks" in err


def test_a_stray_second_last_line_is_refused(tmp_path: Path) -> None:
    text = block(GOOD) + "=" * 20 + " copy to here " + "=" * 20 + "\n"
    code, _out, err = run(tmp_path, text)
    assert code == 2
    assert "2 results blocks" in err


def test_two_blocks_are_found_through_copy_damage(tmp_path: Path) -> None:
    """Both of the second block's ===== lines damaged, so neither matches undamaged."""
    damaged = (block(GOOD).replace("copy from here", "copy\u00a0from here")
               .replace("copy to here", "copy\u200bto here"))
    code, _out, err = run(tmp_path, block(older_cpu_run()) + damaged)
    assert code == 2
    assert "2 results blocks" in err


def test_one_block_with_text_around_it_still_reads(tmp_path: Path) -> None:
    code, out, _err = run(tmp_path, block(GOOD, before="Here it is:\n", after="thanks\n"))
    assert code == 0, out
    assert "[x] The same AI job repeats on that GPU" in out


def test_the_bare_json_file_still_reads(tmp_path: Path) -> None:
    import json
    code, _out, _err = run(tmp_path, json.dumps(GOOD))
    assert code == 0


def test_the_version_is_v5() -> None:
    assert kr.VERSION == "kaggle-results-v5"
