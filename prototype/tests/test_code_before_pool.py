"""`code-before-pool-v1` (code audit hundred-and-sixteenth pass, 0.5.192): the code check
(`code-files-v1`, app/code_files.py) comes before any `challenge_pool` command opens the
private pool of hidden tests, not only before the operator token (0.5.190) and the ledger
(0.5.191).

The pool file holds the expected answer of every hidden test not sent yet; `make-demo`
computes those answers with this code and `add` reads an answers file. Shown before the
fix, on a copy of the prototype with `app/__pycache__` open to other accounts (`python -m
app.code_files` named it): `init`, `make-demo`, `add`, `stamp-model` and `status` all
read or wrote the pool with exit 0 and not a word; only `issue` (through the operator URL
check) refused.

Each test replays one of those with a fake problem list, so nothing depends on this
machine's folders."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from app import challenge_pool, code_files

OPEN = ("other users can add files to /rig/app/__pycache__, which Python loads code from; "
        "run: chmod go-w /rig/app/__pycache__")
WORDS = "so it stopped before opening the hidden-test pool"


def _shut(monkeypatch) -> list[int]:
    calls: list[int] = []
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: calls.append(1) or [])
    return calls


def _open(monkeypatch) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: [OPEN])


def _snapshot(folder: Path) -> dict[str, str]:
    """Every file in the folder and its sha256: what a refused command must leave alone."""
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.iterdir()) if p.is_file()}


def _answers(folder: Path) -> Path:
    path = folder / "answers.jsonl"
    payload = "hello pool"
    path.write_text(json.dumps({"task_type": "demo:sha256", "payload": payload,
                                "expected_result": hashlib.sha256(payload.encode())
                                .hexdigest()}) + "\n", encoding="utf-8")
    path.chmod(0o600)
    return path


@pytest.fixture
def made(monkeypatch, tmp_path):
    """A pool with 3 practice tests and an answers file beside it, made with the door
    shut; then the door is opened."""
    _shut(monkeypatch)
    folder = tmp_path / "private"
    folder.mkdir(mode=0o700)
    pool = folder / "pool.json"
    challenge_pool.init_pool(pool, 1_000)
    challenge_pool.add_tests(loaded := challenge_pool.load_pool(pool),
                             challenge_pool.make_demo_tests(3), "make-demo", 1_000)
    challenge_pool.save_pool(pool, loaded)
    _answers(folder)
    (folder / "pool.json.lock").unlink(missing_ok=True)  # only what a run leaves counts
    _open(monkeypatch)
    return pool


def _commands(pool: Path) -> list[list[str]]:
    p = str(pool)
    answers = str(pool.parent / "answers.jsonl")
    url = "http://127.0.0.1:9"
    return [
        ["init", "--pool", str(pool.parent / "new-pool.json")],
        ["add", "--pool", p, "--file", answers],
        ["make-demo", "--pool", p, "--count", "2"],
        ["stamp-model", "--pool", p],
        ["status", "--pool", p],
        ["status", "--pool", p, "--json"],
        ["issue", "--pool", p, "--url", url, "--count", "1"],
        ["issue-leads", "--pool", p, "--url", url, "--dry-run"],
        ["reclaim", "--pool", p, "--url", url, "--dry-run"],
    ]


# --- every command ---------------------------------------------------------------------

@pytest.mark.parametrize("index", range(9))
def test_each_command_stops_with_a_plain_error_and_changes_nothing(made, index, capsys,
                                                                   monkeypatch) -> None:
    monkeypatch.setenv("OPERATOR_TOKEN", "operator-token-for-the-test")
    argv = _commands(made)[index]
    before = _snapshot(made.parent)
    code = challenge_pool.main(argv)
    out, err = capsys.readouterr()
    assert code == 2, (argv, out, err)
    assert err.startswith("Refusing: other users on this machine"), err
    assert "code-files-v1" in err and WORDS in err and "chmod go-w" in err
    assert "Traceback" not in err and out == ""  # no count, no answer, nothing added
    assert _snapshot(made.parent) == before  # no new pool, no lock file, nothing written


def test_the_list_covers_every_command(made) -> None:
    names = {argv[0] for argv in _commands(made)}
    assert names == {"init", "add", "make-demo", "stamp-model", "status", "issue",
                     "issue-leads", "reclaim"}


def test_the_command_line_names_the_pool_file(made, capsys) -> None:
    assert challenge_pool.main(["status", "--pool", str(made)]) == 2
    assert f"{WORDS} pool.json" in capsys.readouterr().err


def test_add_never_reads_the_answers_file(made, monkeypatch, capsys) -> None:
    read: list[Path] = []
    monkeypatch.setattr(challenge_pool, "read_jsonl", lambda path: read.append(path) or [])
    assert challenge_pool.main(_commands(made)[1]) == 2
    assert read == []


def test_make_demo_computes_no_answers(made, monkeypatch, capsys) -> None:
    made_demo: list[int] = []
    monkeypatch.setattr(challenge_pool, "make_demo_tests",
                        lambda count: made_demo.append(count) or [])
    assert challenge_pool.main(_commands(made)[2]) == 2
    assert made_demo == []


@pytest.mark.parametrize("index", [6, 7, 8])
def test_the_coordinator_is_never_contacted(made, index, monkeypatch, capsys) -> None:
    monkeypatch.setenv("OPERATOR_TOKEN", "operator-token-for-the-test")
    clients: list[str] = []

    class NoClient:
        def __init__(self, url: str, **_: object) -> None:
            clients.append(url)
            raise AssertionError("a client was made with the door open")

    monkeypatch.setattr(challenge_pool, "OperatorClient", NoClient)
    assert challenge_pool.main(_commands(made)[index]) == 2
    assert clients == []


def test_without_the_token_the_code_problem_is_still_what_is_said(made, monkeypatch,
                                                                  capsys) -> None:
    # The code problem is the more serious one, and it is what the operator must fix first.
    monkeypatch.delenv("OPERATOR_TOKEN", raising=False)
    assert challenge_pool.main(_commands(made)[6]) == 2
    assert WORDS in capsys.readouterr().err


# --- the library calls every command goes through (the backstop) ----------------------

def test_a_new_pool_is_not_made(monkeypatch, tmp_path) -> None:
    _open(monkeypatch)
    with pytest.raises(code_files.CodeFilesError) as exc:
        challenge_pool.init_pool(tmp_path / "pool.json", 1_000)
    assert f"{WORDS} pool.json" in str(exc.value)
    assert list(tmp_path.iterdir()) == []  # no pool, no lock file


def test_load_pool_reads_no_byte(made, monkeypatch) -> None:
    opened: list[str] = []
    real = Path.read_text
    monkeypatch.setattr(Path, "read_text",
                        lambda self, *a, **k: opened.append(self.name) or real(self, *a, **k))
    with pytest.raises(code_files.CodeFilesError):
        challenge_pool.load_pool(made)
    assert opened == []


def test_save_pool_writes_nothing(made) -> None:
    before = _snapshot(made.parent)
    with pytest.raises(code_files.CodeFilesError):
        challenge_pool.save_pool(made, {"format": challenge_pool.POOL_FORMAT,
                                        "entries": [], "used": []})
    assert _snapshot(made.parent) == before


def test_locked_pool_makes_no_lock_file(made) -> None:
    with pytest.raises(code_files.CodeFilesError):
        challenge_pool.locked_pool(made)
    assert not (made.parent / "pool.json.lock").exists()


def test_library_issue_is_refused_before_the_pool_is_read(made, monkeypatch) -> None:
    # A script calling issue_tests() directly, not through main().
    read: list[Path] = []
    monkeypatch.setattr(Path, "read_text",
                        lambda self, *a, **k: read.append(self) or "")
    with pytest.raises(code_files.CodeFilesError):
        challenge_pool.issue_tests(made, object(), "token", 1)
    assert read == []


# --- once fixed, everything works, and the check isn't paid for twice ------------------

def test_with_the_door_shut_every_local_command_works_and_checks_once(monkeypatch,
                                                                      tmp_path,
                                                                      capsys) -> None:
    calls = _shut(monkeypatch)
    folder = tmp_path / "private"
    folder.mkdir(mode=0o700)
    pool = folder / "pool.json"
    answers = _answers(folder)
    for argv in (["init", "--pool", str(pool)],
                 ["make-demo", "--pool", str(pool), "--count", "2"],
                 ["add", "--pool", str(pool), "--file", str(answers)],
                 ["stamp-model", "--pool", str(pool)],
                 ["status", "--pool", str(pool), "--json"]):
        assert challenge_pool.main(argv) == 0, (argv, capsys.readouterr())
    capsys.readouterr()
    assert challenge_pool.main(["status", "--pool", str(pool), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ready_total"] == 3  # 2 practice + 1 added
    assert calls == [1]
    assert code_files.pool_refusal(pool) is None


def test_the_check_is_asked_again_after_a_refusal(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    answers = [[OPEN], []]
    monkeypatch.setattr(code_files, "problems", lambda: answers.pop(0))
    pool = tmp_path / "pool.json"
    assert challenge_pool.main(["init", "--pool", str(pool)]) == 2
    assert challenge_pool.main(["init", "--pool", str(pool)]) == 0  # fixed: no restart
    assert pool.is_file()


def test_a_refusal_is_never_remembered_as_a_pass(made, capsys) -> None:
    for _ in range(3):
        assert challenge_pool.main(["status", "--pool", str(made)]) == 2
        with pytest.raises(code_files.CodeFilesError):
            challenge_pool.load_pool(made)
    assert code_files.pool_refusal(made) is not None


def test_pool_refusal_is_one_printable_line_plus_the_problems(monkeypatch, tmp_path) -> None:
    _open(monkeypatch)
    text = code_files.pool_refusal(tmp_path / "x.json")
    assert text is not None and text.startswith("Refusing: other users on this machine")
    assert f"{WORDS} x.json" in text and code_files.POOL_RULE == "code-before-pool-v1"
    assert text.endswith(f"  - {OPEN}")
