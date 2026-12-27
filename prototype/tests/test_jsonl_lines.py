"""`jsonl-lines-v1`: JSON-lines files are cut into lines the way jq, `wc -l` and editors do
(code audit, hundred-and-seventy-third pass, 0.5.283).

0.5.225 (`test-file-v1`) stopped `challenge_pool add` cutting lines with `str.splitlines()`,
but `submit send`, the tool that queues normal work from a JSON-lines file, still did. Shown
on 0.5.282 with the real `submit.read_jobs`:

  * an honest file of three jobs whose second prompt held U+2028 (pasted from a web page) or
    U+0085 (an ellipsis from Windows-1252 text misread as Latin-1), written raw the way
    `json.dumps(ensure_ascii=False)` and jq write it, was refused as "line 2 ... line 3 is
    not plain JSON": line 3 was fine, and the job could never be sent;
  * one line holding two objects joined by U+2028, U+0085, a form feed, a vertical tab or
    `\\x1c`-`\\x1e`, which jq and `wc -l` call ONE broken line, was sent as TWO jobs, and
    every line number after it (printed, and taken by `--start-at`) was off by one.

Now both readers share `json_file.jsonl_lines`: lines end at `\\n` only (a `\\r` before it
dropped), a leading byte-order mark is ignored, nothing else ends a line.
"""
from __future__ import annotations

import io
import json
import shutil
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

from app import challenge_pool, json_file, submit

# Every character Python's str.splitlines() treats as a line end, besides \n and \r\n.
EXTRA_BREAKS = ["\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]
# The ones JSON allows raw inside a string (the others are control characters, which it
# doesn't).
RAW_IN_TEXT = ["\x85", "\u2028", "\u2029"]


def _file(tmp_path: Path, data: bytes, name: str = "jobs.jsonl") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _line(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False)


# -- the splitter on its own ------------------------------------------------------------

def test_lines_end_at_newline_only_and_keep_the_file_s_numbers() -> None:
    raw = "a\u2028b\nc\x85d\r\n\ne\x0cf".encode()
    assert json_file.jsonl_lines(raw) == [(1, "a\u2028b".encode()), (2, "c\x85d".encode()),
                                         (3, b""), (4, b"e\x0cf")]


def test_a_byte_order_mark_is_ignored_only_at_the_start() -> None:
    bom = b"\xef\xbb\xbf"
    assert json_file.jsonl_lines(bom + b"x\ny") == [(1, b"x"), (2, b"y")]
    assert json_file.jsonl_lines(b"x\n" + bom + b"y") == [(1, b"x"), (2, bom + b"y")]


def test_only_one_carriage_return_before_a_newline_is_dropped() -> None:
    assert json_file.jsonl_lines(b"a\r\r\nb\rc") == [(1, b"a\r"), (2, b"b\rc")]


@pytest.mark.parametrize("brk", EXTRA_BREAKS, ids=lambda c: f"U+{ord(c):04X}")
def test_count_matches_wc_l_for_every_extra_break(brk: str) -> None:
    raw = f"one{brk}still one\ntwo\n".encode()
    assert len([n for n, line in json_file.jsonl_lines(raw) if line]) == raw.count(b"\n")


# -- submit send --------------------------------------------------------------------------

@pytest.mark.parametrize("brk", RAW_IN_TEXT, ids=lambda c: f"U+{ord(c):04X}")
def test_an_honest_prompt_with_a_raw_line_separator_is_sent_whole(tmp_path: Path,
                                                                   brk: str) -> None:
    text = f"pasted from a web page{brk}second half"
    lines = [_line({"payload": "first"}), _line({"payload": text}), _line({"payload": "third"})]
    path = _file(tmp_path, ("\n".join(lines) + "\n").encode())
    jobs = submit.read_jobs(path)
    assert [(j["line"], j["body"]["payload"]) for j in jobs] == [
        (1, "first"), (2, text), (3, "third")]


@pytest.mark.parametrize("brk", RAW_IN_TEXT, ids=lambda c: f"U+{ord(c):04X}")
def test_an_llm_prompt_with_a_raw_line_separator_is_sent_whole(tmp_path: Path, brk: str) -> None:
    payload = json.dumps({"model_id": "m", "prompt": f"Wait{brk}what?"}, ensure_ascii=False)
    path = _file(tmp_path, (_line({"task_type": "llm:generate", "payload": payload}) + "\n")
                 .encode())
    [job] = submit.read_jobs(path)
    assert json.loads(job["body"]["payload"])["prompt"] == f"Wait{brk}what?"


@pytest.mark.parametrize("brk", EXTRA_BREAKS, ids=lambda c: f"U+{ord(c):04X}")
def test_two_objects_on_one_line_are_one_bad_line_not_two_jobs(tmp_path: Path, brk: str) -> None:
    raw = ('{"payload":"a"}' + brk + '{"payload":"b"}\n{"payload":"c"}\n').encode()
    path = _file(tmp_path, raw)
    with pytest.raises(submit.SubmitError) as caught:
        submit.read_jobs(path)
    words = str(caught.value)
    assert "nothing sent" in words and "line 1 " in words and "line 2" not in words


@pytest.mark.parametrize("brk", RAW_IN_TEXT, ids=lambda c: f"U+{ord(c):04X}")
def test_a_bad_line_after_a_separator_is_named_by_its_real_number(tmp_path: Path,
                                                                 brk: str) -> None:
    lines = [_line({"payload": f"a{brk}b"}), _line({"payload": "ok"}), _line({"payload": 5})]
    path = _file(tmp_path, ("\n".join(lines) + "\n").encode())
    with pytest.raises(submit.SubmitError, match=r"line 3: payload must be text") as caught:
        submit.read_jobs(path)
    assert "line 4" not in str(caught.value)


def test_windows_line_ends_and_a_byte_order_mark_are_read(tmp_path: Path) -> None:
    raw = b"\xef\xbb\xbf" + b'{"payload":"a"}\r\n\r\n{"payload":"b"}\r\n'
    jobs = submit.read_jobs(_file(tmp_path, raw))
    assert [(j["line"], j["body"]["payload"]) for j in jobs] == [(1, "a"), (3, "b")]


def test_a_byte_order_mark_inside_the_file_is_still_refused(tmp_path: Path) -> None:
    raw = b'{"payload":"a"}\n\xef\xbb\xbf{"payload":"b"}\n'
    with pytest.raises(submit.SubmitError, match="line 2 starts with a byte-order mark"):
        submit.read_jobs(_file(tmp_path, raw))


def test_start_at_takes_the_line_number_the_editor_shows(tmp_path: Path) -> None:
    """The run plan resumes at the job on line 3 of the file, not at whatever a cut-up
    count called line 3."""
    lines = [_line({"payload": "one\u2028still one"}), _line({"payload": "two"}),
             _line({"payload": "three"})]
    path = _file(tmp_path, ("\n".join(lines) + "\n").encode())
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = submit.main(["send", "--file", str(path), "--dry-run", "--start-at", "3",
                            "--mean-gap", "1"])
    assert code == 0, err.getvalue()
    assert "starting at line 3" in out.getvalue() + err.getvalue()
    assert "3 job(s)" in out.getvalue() + err.getvalue() or "3 jobs" in (out.getvalue()
                                                                       + err.getvalue())


@pytest.mark.skipif(shutil.which("jq") is None, reason="jq not installed")
@pytest.mark.parametrize("brk", RAW_IN_TEXT, ids=lambda c: f"U+{ord(c):04X}")
def test_submit_reads_the_same_jobs_jq_does(tmp_path: Path, brk: str) -> None:
    lines = [_line({"payload": "a"}), _line({"payload": f"b{brk}c"}), _line({"payload": "d"})]
    path = _file(tmp_path, ("\n".join(lines) + "\n").encode())
    jq = subprocess.run(["jq", "-c", ".payload", str(path)], capture_output=True, check=True,
                        timeout=30)
    assert [j["body"]["payload"] for j in submit.read_jobs(path)] == [
        json.loads(x) for x in jq.stdout.decode().split("\n") if x]


# -- challenge_pool add uses the same splitter --------------------------------------------

@pytest.mark.parametrize("brk", EXTRA_BREAKS, ids=lambda c: f"U+{ord(c):04X}")
def test_both_readers_agree_on_every_break(tmp_path: Path, brk: str) -> None:
    raw = ('{"payload":"a' + (brk if brk in RAW_IN_TEXT else "") + 'b"}\n'
           + '{"payload":"c"}' + brk + '{"payload":"d"}\n{"payload":"e"}\n').encode()
    path = _file(tmp_path, raw)
    pool = [(label, item) for label, item in challenge_pool.read_jsonl(path)]
    assert [label for label, _ in pool] == ["line 1", "line 2", "line 3"]
    good = {label for label, item in pool if not isinstance(item, challenge_pool.BadLine)}
    # Line 1 holds the character inside its text (where JSON allows it raw) or not at all;
    # line 2 is two objects on one line, which neither reader takes.
    assert good == {"line 1", "line 3"}
    with pytest.raises(submit.SubmitError) as caught:
        submit.read_jobs(path)
    named = {f"line {n}" for n in (1, 2, 3) if f"line {n} " in str(caught.value)
             or f"line {n}:" in str(caught.value)}
    assert named == {"line 1", "line 2", "line 3"} - good


def test_both_readers_use_the_shared_splitter() -> None:
    """No code in either tool calls `.splitlines()` (comments and docstrings may name it),
    and both call `json_file.jsonl_lines`."""
    import ast
    import inspect
    for module in (submit, challenge_pool):
        tree = ast.parse(inspect.getsource(module))
        calls = {node.func.attr for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
        assert "jsonl_lines" in calls, module.__name__
        assert "splitlines" not in calls, module.__name__
