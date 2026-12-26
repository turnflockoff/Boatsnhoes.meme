"""`test-file-v1`: how `challenge_pool add --file` reads the file of new hidden tests
(code audit, hundred-and-twenty-ninth pass, 0.5.225).

That file is where hidden-test answers come from, and an answer stored wrong marks honest
rigs as cheaters. Shown on 0.5.224:

  * a key written twice (`"expected_result"` twice) was stored as the last copy, and an
    `llm:generate` answer passes its verifier whatever it says;
  * `splitlines()` cut a line at U+2028 / U+2029 / U+0085 (allowed raw inside JSON text,
    written raw by `json.dumps(ensure_ascii=False)`, jq and JavaScript): the test was lost
    as two "not a JSON object" halves and later line numbers were off by one;
  * a Latin-1 file, a 5,000-digit number or deep nesting ended `add` with a traceback;
  * a byte-order mark lost the first test, a typo gave no column, a named pipe "doesn't
    exist", and there was no size limit.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from app import challenge_pool
from app.challenge_pool import PoolError
from tests.test_audits import llm_payload, pinned  # noqa: F401  (fixture)

pytestmark = pytest.mark.usefixtures("pinned")
NOW = 1_800_000_000.0
SECRET_PROMPT = "Secret prompt about the harbour"
SECRET_ANSWER = "The tide turns at noon."


def _pool(tmp_path: Path) -> Path:
    folder = tmp_path / "private"
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / "pool.json"
    challenge_pool.init_pool(path, NOW)
    return path


def _line(prompt: str = SECRET_PROMPT, answer: str = SECRET_ANSWER) -> str:
    return json.dumps({"task_type": "llm:generate", "payload": llm_payload(prompt),
                       "expected_result": answer}, ensure_ascii=False)


def _write(tmp_path: Path, data: bytes | str, name: str = "new.jsonl") -> Path:
    path = tmp_path / name
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    return path


def _add(pool: Path, file: Path, capsys) -> tuple[int, str]:
    code = challenge_pool.main(["add", "--pool", str(pool), "--file", str(file)])
    out = capsys.readouterr()
    text = out.out + out.err
    assert "Traceback" not in text
    assert SECRET_ANSWER not in text and SECRET_PROMPT not in text  # never the test itself
    return code, text


def _entries(pool: Path) -> list[dict]:
    return challenge_pool.load_pool(pool)["entries"]


# --- a key written twice ----------------------------------------------------------------

def test_an_answer_written_twice_is_refused_not_stored_as_the_last_one(tmp_path, capsys):
    pool = _pool(tmp_path)
    line = ('{"task_type": "llm:generate", "payload": ' + json.dumps(llm_payload(SECRET_PROMPT))
            + ', "expected_result": ' + json.dumps(SECRET_ANSWER)
            + ', "expected_result": "an older answer"}\n')
    code, text = _add(pool, _write(tmp_path, line), capsys)
    assert code == 1
    assert "line 1: key expected_result appears twice in one object" in text
    assert "keep only the one you mean" in text
    assert _entries(pool) == []


def test_a_payload_written_twice_is_refused(tmp_path, capsys):
    pool = _pool(tmp_path)
    line = ('{"task_type": "llm:generate", "payload": ' + json.dumps(llm_payload("one"))
            + ', "payload": ' + json.dumps(llm_payload(SECRET_PROMPT))
            + ', "expected_result": ' + json.dumps(SECRET_ANSWER) + '}\n')
    code, text = _add(pool, _write(tmp_path, line), capsys)
    assert code == 1 and "key payload appears twice" in text
    assert _entries(pool) == []


# --- lines are split at newlines only ---------------------------------------------------

@pytest.mark.parametrize("char", ["\u2028", "\u2029", "\u0085"])
def test_text_with_a_line_separator_inside_stays_one_test(tmp_path, capsys, char):
    pool = _pool(tmp_path)
    prompt = f"{SECRET_PROMPT}{char}second part"
    data = _line(prompt) + "\n"
    assert char in data  # written raw, as json.dumps(ensure_ascii=False), jq and JS do
    code, text = _add(pool, _write(tmp_path, data), capsys)
    assert code == 0, text
    [entry] = _entries(pool)
    assert json.loads(entry["payload"])["prompt"] == prompt


def test_line_numbers_match_the_file_after_a_line_separator(tmp_path, capsys):
    pool = _pool(tmp_path)
    data = (_line(f"{SECRET_PROMPT}\u2028more") + "\n"
            + '{"task_type": "llm:generate" "payload": "x"}\n')
    code, text = _add(pool, _write(tmp_path, data), capsys)
    assert code == 1
    assert "skipped line 2: broken JSON at column 30" in text
    assert "line 3" not in text
    assert len(_entries(pool)) == 1


def test_windows_line_endings_work(tmp_path, capsys):
    pool = _pool(tmp_path)
    data = _line("first") + "\r\n" + _line("second") + "\r\n"
    code, text = _add(pool, _write(tmp_path, data), capsys)
    assert code == 0, text
    assert len(_entries(pool)) == 2


def test_a_byte_order_mark_does_not_lose_the_first_test(tmp_path, capsys):
    pool = _pool(tmp_path)
    data = b"\xef\xbb\xbf" + (_line("first") + "\n" + _line("second") + "\n").encode()
    code, text = _add(pool, _write(tmp_path, data), capsys)
    assert code == 0, text
    assert len(_entries(pool)) == 2


# --- lines that aren't plain JSON: skipped with the reason, no traceback ----------------

def test_a_typo_names_the_line_and_column(tmp_path, capsys):
    pool = _pool(tmp_path)
    data = _line("good") + "\n\n" + '{"task_type": "llm:generate", "payload" "x"}\n'
    code, text = _add(pool, _write(tmp_path, data), capsys)
    assert code == 1
    assert "skipped line 3: broken JSON at column 41 (Expecting ':' delimiter)" in text
    assert len(_entries(pool)) == 1


def test_a_line_that_is_not_utf8_is_skipped_and_the_rest_added(tmp_path, capsys):
    pool = _pool(tmp_path)
    bad = _line("caf\u00e9 au lait").encode("latin-1")
    data = _line("plain").encode() + b"\n" + bad + b"\n"
    code, text = _add(pool, _write(tmp_path, data), capsys)
    assert code == 1
    assert "skipped line 2: not UTF-8 text (byte" in text and "save the file as UTF-8" in text
    assert len(_entries(pool)) == 1


@pytest.mark.parametrize("value, reason", [
    ("1" * 5000, "a number with 4,300 or more digits"),
    ("1e400", "not plain JSON (number too big)"),
    ("NaN", "not plain JSON (NaN is not JSON)"),
    ("-Infinity", "not plain JSON (-Infinity is not JSON)"),
])
def test_numbers_python_would_mangle_or_choke_on(tmp_path, capsys, value, reason):
    pool = _pool(tmp_path)
    line = _line()[:-1] + f', "answer_model_sha256": {value}}}\n'
    code, text = _add(pool, _write(tmp_path, line), capsys)
    assert code == 1 and f"skipped line 1: {reason}" in text
    assert _entries(pool) == []


@pytest.mark.parametrize("depth", [33, 100_000])
def test_deep_nesting_is_skipped(tmp_path, capsys, depth):
    pool = _pool(tmp_path)
    code, text = _add(pool, _write(tmp_path, "[" * depth + "]" * depth + "\n"), capsys)
    assert code == 1 and "skipped line 1: nested deeper than 32 levels" in text


# --- the file itself --------------------------------------------------------------------

def test_a_missing_file_is_named(tmp_path, capsys):
    pool = _pool(tmp_path)
    code, text = _add(pool, tmp_path / "nope.jsonl", capsys)
    assert code == 2 and "nope.jsonl doesn't exist" in text


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes")
def test_a_named_pipe_is_refused_without_waiting(tmp_path, capsys):
    pool = _pool(tmp_path)
    fifo = tmp_path / "pipe.jsonl"
    os.mkfifo(fifo)
    done: list[tuple[int, str]] = []
    worker = threading.Thread(target=lambda: done.append(_add(pool, fifo, capsys)),
                              daemon=True)
    worker.start()
    worker.join(5)
    if worker.is_alive():  # it opened the pipe and is waiting for a writer: let it go
        os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
        worker.join(5)
        pytest.fail("add waited on a named pipe")
    [(code, text)] = done
    assert code == 2 and "is not a regular file" in text
    assert "doesn't exist" not in text


def test_a_folder_is_refused(tmp_path, capsys):
    pool = _pool(tmp_path)
    code, text = _add(pool, tmp_path, capsys)
    assert code == 2 and "Refusing" in text


def test_a_file_over_the_limit_is_refused_before_anything_is_added(tmp_path, capsys,
                                                                    monkeypatch):
    monkeypatch.setattr(challenge_pool, "MAX_TEST_FILE_BYTES", 1000)
    pool = _pool(tmp_path)
    data = "".join(_line(f"prompt {i}") + "\n" for i in range(20))
    assert len(data) > 1000
    code, text = _add(pool, _write(tmp_path, data), capsys)
    assert code == 2 and "too big" in text
    assert _entries(pool) == []


def test_an_ordinary_file_still_adds_every_test(tmp_path, capsys):
    pool = _pool(tmp_path)
    data = "".join(_line(f"prompt {i}") + "\n" for i in range(3))
    code, text = _add(pool, _write(tmp_path, data), capsys)
    assert code == 0 and "Added 3 test(s)" in text
    assert [json.loads(e["payload"])["prompt"] for e in _entries(pool)] == [
        "prompt 0", "prompt 1", "prompt 2"]
    assert {e["expected_result"] for e in _entries(pool)} == {SECRET_ANSWER}


def test_read_jsonl_marks_bad_lines_and_keeps_good_ones(tmp_path):
    path = _write(tmp_path, '{"a": 1}\n{"a": 1, "a": 2}\n[1]\n')
    items = challenge_pool.read_jsonl(path)
    assert items[0] == ("line 1", {"a": 1})
    assert isinstance(items[1][1], challenge_pool.BadLine)
    assert items[2] == ("line 3", [1])


# --- the pool file (written by the tool; hand edits happen) -----------------------------

@pytest.mark.parametrize("edit, reason", [
    (lambda t: t.replace('"entries"', '"entries": [], "entries"', 1), "appears twice"),
    (lambda t: t.replace('"used": []', '"used": [], "n": ' + "9" * 5000, 1), "not plain JSON"),
    (lambda t: t.replace('"used": []', '"used": [], "n": ' + "[" * 5000 + "]" * 5000, 1),
     "nested deeper"),
])
def test_a_hand_edited_pool_file_gets_a_plain_refusal(tmp_path, capsys, edit, reason):
    pool = _pool(tmp_path)
    text = pool.read_text()
    assert '"used": []' in text
    pool.write_text(edit(text))
    with pytest.raises(PoolError, match=reason):
        challenge_pool.load_pool(pool)
    code = challenge_pool.main(["status", "--pool", str(pool)])
    out = capsys.readouterr()
    assert code == 2 and "isn't a readable pool file" in out.err + out.out
    assert "Traceback" not in out.err + out.out


def test_without_the_depth_check_python_s_own_limit_still_gives_a_reason(tmp_path,
                                                                        monkeypatch):
    # The depth check comes first, so this is the second line of defence behind it.
    monkeypatch.setattr(challenge_pool, "MAX_JSON_DEPTH", 10**9)
    path = _write(tmp_path, "[" * 100_000 + "]" * 100_000 + "\n")
    [(label, item)] = challenge_pool.read_jsonl(path)
    assert label == "line 1" and item.reason == "nested too deeply"
