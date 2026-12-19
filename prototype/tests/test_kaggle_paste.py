"""`paste-repair-v1` (kaggle-results-v3): a results block damaged on its way back is read
for what the notebook printed, or refused with the line, column and character to blame.

The notebook prints its block with `json.dumps` and the default `ensure_ascii=True`, so the
real block is plain ASCII. Copying it through a phone, a chat app, an email reply or a Windows
shell changes some characters: spaces become non-breaking spaces, straight quotes become curly
ones, invisible characters appear, every line gets a `> ` in front, or the file is saved as
UTF-16. Each of those maps back to exactly one ASCII character, so the checker undoes them and
says how many it undid. Anything else that isn't ASCII (a dash, `...` as one character, an
accented letter, French quotes) can't be traced back to one character, so the block is
refused with where it is, never guessed at.
"""
from __future__ import annotations

import copy
import io
import json
from pathlib import Path

import pytest

from app import kaggle_results as kr
from tests.test_kaggle_results import CPU, GOOD, NOTEBOOK_FILE, _notebook_code, block, run

# A value with an apostrophe, so curly single quotes have something to damage.
APOS = {**GOOD, "commit": "18b4791 Don't read the last run's report (0.5.217)"}


def verdict(tmp_path: Path, text: str | bytes) -> tuple[int, dict, str]:
    code, out, err = run(tmp_path, text, "--json")
    return code, (json.loads(out) if out else {}), err


def clean_verdict(tmp_path: Path, data: dict) -> dict:
    code, result, _ = verdict(tmp_path, block(data))
    assert result["repaired"] == {}
    return result


def same_judgement(a: dict, b: dict) -> bool:
    keep = ("all_ok", "steps", "claims", "about_rx470")
    return all(a[k] == b[k] for k in keep)


def body_lines(text: str) -> tuple[list[str], int, int]:
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if kr.START_MARK in line)
    end = next(i for i, line in enumerate(lines) if kr.END_MARK in line)
    return lines, start, end


def damage_body(text: str, fn) -> str:
    """Apply `fn` to the JSON lines only, as copying would."""
    lines, start, end = body_lines(text)
    return "\n".join(lines[:start + 1] + [fn(line) for line in lines[start + 1:end]]
                     + lines[end:])


# --- the invariant everything below rests on ---

def test_the_notebook_prints_plain_ascii():
    code = _notebook_code()
    assert "print(json.dumps(RESULTS, indent=1, default=str))" in code
    assert "ensure_ascii" not in code
    # And what it prints for a value with non-ASCII text in it really is ASCII.
    printed = block({**GOOD, "commit": "18b4791 caf\u00e9 \u2014 \u201cquoted\u201d"})
    assert printed.isascii()


# --- damage that maps back to one character is undone, and counted ---

def test_a_clean_block_reports_no_repairs(tmp_path):
    code, out, _ = run(tmp_path, block(GOOD))
    assert code == 0 and "copy damage" not in out
    assert verdict(tmp_path, block(GOOD))[1]["repaired"] == {}


def test_curly_double_quotes_are_straightened(tmp_path):
    text = block(GOOD)
    lines, start, end = body_lines(text)
    quotes = sum(line.count('"') for line in lines[start + 1:end])
    curly = damage_body(text, lambda line: "".join(
        ("\u201c" if i % 2 == 0 else "\u201d") if ch == '"' else ch
        for i, ch in enumerate(line)))
    code, result, err = verdict(tmp_path, curly)
    assert code == 0, err
    assert result["repaired"] == {"curly double quotes": quotes}
    assert same_judgement(result, clean_verdict(tmp_path, GOOD))


def test_curly_single_quotes_inside_values_are_straightened(tmp_path):
    damaged = damage_body(block(APOS), lambda line: line.replace("'", "\u2019"))
    code, result, _ = verdict(tmp_path, damaged)
    assert code == 0 and result["repaired"] == {"curly single quotes": 2}
    assert result["steps"]["commit"]["note"].endswith("Don't read the last run's report "
                                                      "(0.5.217)")


def test_non_breaking_spaces_are_spaces_again(tmp_path):
    damaged = damage_body(block(GOOD), lambda line: line.replace(" ", "\u00a0"))
    damaged = damaged.replace("copy from here", "copy\u00a0from\u00a0here")
    code, result, err = verdict(tmp_path, damaged)
    assert code == 0, err
    assert result["repaired"]["non-breaking or other unusual spaces"] > 100
    assert same_judgement(result, clean_verdict(tmp_path, GOOD))


@pytest.mark.parametrize("char", ["\u200b", "\u200d", "\u2060", "\ufeff", "\u00ad"])
def test_invisible_characters_are_removed(tmp_path, char):
    damaged = damage_body(block(GOOD), lambda line: char + line.replace(": ", ":" + char + " "))
    code, result, err = verdict(tmp_path, damaged)
    assert code == 0, err
    assert result["repaired"]["invisible characters"] >= 20
    assert same_judgement(result, clean_verdict(tmp_path, GOOD))


@pytest.mark.parametrize("sep", ["\u2028", "\u2029", "\x85"])
def test_unicode_line_breaks_are_line_breaks(tmp_path, sep):
    text = block(GOOD)
    lines, start, end = body_lines(text)
    damaged = "\n".join(lines[:start + 1]) + "\n" + sep.join(lines[start + 1:end]) + sep + \
        "\n".join(lines[end:])
    code, result, err = verdict(tmp_path, damaged)
    assert code == 0, err
    assert result["repaired"] == {"unusual line breaks": end - start - 1}


@pytest.mark.parametrize("prefix", ["> ", ">", ">> ", "> > "])
def test_an_email_reply_quote_is_taken_off(tmp_path, prefix):
    text = block(GOOD, before="Here's my run:\n", after="Thanks!\n")
    quoted = "\n".join(prefix + line if line else line for line in text.split("\n"))
    code, result, err = verdict(tmp_path, quoted)
    assert code == 0, err
    lines, start, end = body_lines(text)
    assert result["repaired"] == {"email quote marks (>) at line starts": end - start - 1}
    assert same_judgement(result, clean_verdict(tmp_path, GOOD))


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_a_windows_utf16_file_is_read(tmp_path, encoding):
    raw = block(GOOD).encode(encoding)
    if encoding != "utf-16":  # utf-16 already writes a byte-order mark
        raw = ("\ufeff" + block(GOOD)).encode(encoding)
    code, result, err = verdict(tmp_path, raw)
    assert code == 0, err
    assert result["repaired"] == {"saved as UTF-16 (as Windows PowerShell does)": 1}


def test_everything_at_once_still_judges_a_cpu_fallback_as_one(tmp_path):
    # Repairs must never make a run look better than it was.
    data = {**APOS, "device_check": CPU}
    text = block(data, before="> Here\u2019s my run \u2014 GPU? \U0001f600\n")
    damaged = damage_body(text, lambda line: "> " + line.replace(" ", "\u00a0")
                          .replace("'", "\u2019").replace('"', "\u201d") + "\u200b")
    code, result, err = verdict(tmp_path, damaged)
    assert code == 1, err
    assert result["claims"]["worker_run_on_gpu"] is False
    assert result["steps"]["device_check"]["status"] == "problem"
    assert same_judgement(result, clean_verdict(tmp_path, data))
    assert set(result["repaired"]) == {
        "curly double quotes", "curly single quotes", "non-breaking or other unusual spaces",
        "invisible characters", "email quote marks (>) at line starts"}


def test_text_outside_the_block_is_neither_repaired_nor_refused(tmp_path):
    text = block(GOOD, before="R\u00e9sultats \u2014 \u201cfinal\u201d\u00a0\u2026\n",
                 after="\u2014 sent from my phone \u00e9\n")
    code, result, _ = verdict(tmp_path, text)
    assert code == 0 and result["repaired"] == {}


def test_the_saved_json_file_is_repaired_too(tmp_path):
    saved = json.dumps(GOOD, indent=1)
    raw = saved.replace("\n ", "\n\u00a0")
    code, result, err = verdict(tmp_path, raw)
    assert code == 0, err
    assert result["repaired"] == {"non-breaking or other unusual spaces": saved.count("\n ")}


def test_the_text_report_says_what_was_repaired(tmp_path):
    damaged = damage_body(block(GOOD), lambda line: line.replace(" ", "\u00a0", 1))
    code, out, _ = run(tmp_path, damaged)
    assert code == 0
    line = next(x for x in out.splitlines() if "copy damage" in x)
    assert "non-breaking or other unusual spaces" in line and "plain ASCII" in line


def test_escaped_text_the_notebook_wrote_is_left_alone(tmp_path):
    # `\u201c` written as six ASCII characters is the notebook's own text, not damage.
    data = {**GOOD, "commit": "18b4791 \u201cquoted\u201d \u00a0 caf\u00e9"}
    code, result, _ = verdict(tmp_path, block(data))
    assert code == 0 and result["repaired"] == {}
    assert "\u201cquoted\u201d" in result["steps"]["commit"]["note"]


# --- damage that can't be traced back to one character is refused, with where it is ---

@pytest.mark.parametrize("old, new, codepoint", [
    ("--", "\u2014", "U+2014"),          # smart punctuation: -- becomes an em dash
    ("...", "\u2026", "U+2026"),         # ... becomes one character
    ('"commit"', "\u00ab\u00a0commit\u00a0\u00bb", "U+00AB"),  # French quotes add spaces
    ("passed", "pass\u00e9d", "U+00E9"),
])
def test_other_non_ascii_is_refused_with_its_place(tmp_path, old, new, codepoint):
    data = {**GOOD, "llama_bench": GOOD["llama_bench"] + ["-- ..."]}
    damaged = damage_body(block(data), lambda line: line.replace(old, new))
    code, out, err = run(tmp_path, damaged)
    assert code == 2 and out == "" and err.count("\n") == 1
    assert codepoint in err and "line " in err and "column " in err
    assert "plain ASCII" in err and "results-summary.json" in err


def test_the_place_named_is_the_real_place(tmp_path):
    text = block(GOOD)
    lines, start, end = body_lines(text)
    target = next(i for i in range(start + 1, end) if '"tests"' in lines[i])
    lines[target] = lines[target].replace("passed", "pass\u2014ed")
    code, _, err = run(tmp_path, "\n".join(lines))
    column = lines[target].index("\u2014") + 1
    assert code == 2 and f"line {target - start}, column {column}" in err


def test_a_value_split_over_two_lines_is_refused_as_wrapping(tmp_path):
    text = block(GOOD)
    lines, start, end = body_lines(text)
    target = next(i for i in range(start + 1, end) if '"tests"' in lines[i])
    cut = lines[target].index("passed")
    lines[target:target + 1] = [lines[target][:cut], lines[target][cut:]]
    code, out, err = run(tmp_path, "\n".join(lines))
    assert code == 2 and out == "" and err.count("\n") == 1
    assert "split in two" in err and f"line {target - start}" in err
    assert "results-summary.json" in err


def test_other_bad_json_says_where(tmp_path):
    damaged = damage_body(block(GOOD), lambda line: line.replace('"packages": "ok",',
                                                                 '"packages": "ok"'))
    code, _, err = run(tmp_path, damaged)
    assert code == 2 and "line " in err and "column " in err and "results-summary.json" in err


def test_quote_marks_on_only_some_lines_are_not_taken_off(tmp_path):
    lines, start, end = body_lines(block(GOOD))
    lines[start + 2] = "> " + lines[start + 2]
    code, _, err = run(tmp_path, "\n".join(lines))
    assert code == 2 and "not plain JSON" in err


def test_utf16_that_is_not_the_block_is_still_not_utf8(tmp_path):
    code, _, err = run(tmp_path, b"\xff\xfe" + "\u7d7b\u2014".encode("utf-16-le"))
    assert code == 2 and "UTF-8" in err and err.count("\n") == 1
    code, _, err = run(tmp_path, b"\xff\xfe{")  # odd number of bytes
    assert code == 2 and "UTF-8" in err


def test_the_cut_short_check_still_works_through_the_damage(tmp_path):
    text = block(GOOD).replace("copy from here", "copy\u00a0from\u00a0here")
    code, _, err = run(tmp_path, text[:text.index(kr.END_MARK) - 30])
    assert code == 2 and "cut short" in err


def test_standard_input_is_repaired_too(tmp_path, monkeypatch, capsys):
    damaged = damage_body(block(GOOD), lambda line: line.replace('"', "\u201c"))
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(damaged.encode("utf-8"))))
    assert kr.main(["-", "--json"]) == 0
    assert "curly double quotes" in json.loads(capsys.readouterr().out)["repaired"]


def test_judging_is_unchanged_for_a_dict(tmp_path):
    # judge() itself never sees the damage; repairs happen while reading.
    assert kr.judge(copy.deepcopy(GOOD))["all_ok"] is True
    assert NOTEBOOK_FILE.exists()
