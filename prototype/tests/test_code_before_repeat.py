"""`code-before-repeat-v1` (code audit hundred-and-eighteenth pass, 0.5.194): the code
check (`code-files-v1`, app/code_files.py) comes before `repeat_check` measures how much
honest AI answers differ, not only before keys (0.5.190), the ledger (0.5.191), the
hidden-test pool (0.5.192) and the model pin (0.5.193).

The tolerance rule (when two rigs' answers count as "the same") is to be set from what
`compare` says. Shown before the fix, on a copy of the prototype with `app/__pycache__`
open to other accounts (`python -m app.code_files` named it): `collect` re-hashed the
pinned model, ran the job twice and saved both answers (exit 0), and `compare` printed
"Current rule holds." (exit 0). Planted code could choose the answers or the verdict.

Each test replays one of those with a fake problem list, so nothing depends on this
machine's folders. A fake llama-cli stands in for the model; no GPU is used."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from app import card_lock, code_files, json_file, repeat_check
from tests.test_repeat_check import fake_cli, payload, pinned  # noqa: F401 (fixture)

OPEN = ("other users can add files to /rig/app/__pycache__, which Python loads code from; "
        "run: chmod go-w /rig/app/__pycache__")


def _shut(monkeypatch) -> list[int]:
    calls: list[int] = []
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: calls.append(1) or [])
    return calls


def _open(monkeypatch) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: [OPEN])


def _snapshot(folder: Path) -> dict[str, str]:
    """Every file under the folder and its sha256: what a refused command must leave alone
    (the fake llama-cli's call counter included, so a run shows up here too)."""
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


@pytest.fixture
def made(pinned, tmp_path, monkeypatch):  # noqa: F811
    """A pinned model, a fake llama-cli, a job file and two folders already collected with
    the door shut; then the door is opened. Returns tmp_path."""
    _shut(monkeypatch)
    fake_cli(tmp_path, monkeypatch, ["The Salty Gull sails at dawn"])
    (tmp_path / "job.json").write_text(payload())
    for label in ("card0", "card1"):
        repeat_check.collect(payload(), 2, tmp_path / f"repeat-{label}", label)
    _open(monkeypatch)
    return tmp_path


def _commands(base: Path) -> list[list[str]]:
    job, new = str(base / "job.json"), str(base / "new-card")
    c0, c1 = str(base / "repeat-card0"), str(base / "repeat-card1")
    return [
        ["collect", "--payload", job, "--runs", "2", "--label", "card2", "--out-dir", new],
        ["collect", "--payload", str(base / "none.json"), "--label", "x", "--out-dir", new],
        ["compare", c0],
        ["compare", c0, c1, "--out", str(base / "report.json")],
        ["compare", c0, c1, "--show"],
    ]


# --- every command ---------------------------------------------------------------------

@pytest.mark.parametrize("index", range(5))
def test_each_command_stops_with_a_plain_error_and_changes_nothing(made, index, capsys,
                                                                   monkeypatch) -> None:
    taken: list[object] = []
    monkeypatch.setattr(card_lock, "take", lambda *a, **k: taken.append(a) or None)
    argv = _commands(made)[index]
    before = _snapshot(made)
    code = repeat_check.main(argv)
    out, err = capsys.readouterr()
    assert code == 2, (argv, out, err)
    assert err.startswith("Refusing: other users on this machine"), err
    assert "code-files-v1" in err and "so it stopped before" in err and "chmod go-w" in err
    assert "Traceback" not in err and out == ""  # no "runs answered", no "rule holds"
    assert _snapshot(made) == before  # no answer saved, no llama-cli run, no report
    assert not (made / "new-card").exists() and not (made / "report.json").exists()
    assert taken == []  # no card was locked


def test_the_list_covers_every_command(made) -> None:
    assert {argv[0] for argv in _commands(made)} == {"collect", "compare"}


@pytest.mark.parametrize("index, words", [
    (0, "so it stopped before running the AI job and saving its answers in new-card"),
    (2, "so it stopped before comparing the answers in 1 folder;"),
    (3, "so it stopped before comparing the answers in 2 folders;"),
])
def test_the_message_says_what_was_not_done(made, index, words, capsys) -> None:
    assert repeat_check.main(_commands(made)[index]) == 2
    assert words in capsys.readouterr().err


def test_no_file_is_read(made, monkeypatch, capsys) -> None:
    # Not the payload, not a repeat-runs record, not an answer.
    read: list[Path] = []
    monkeypatch.setattr(json_file, "read_bytes", lambda path, *a, **k: read.append(path))
    monkeypatch.setattr(json_file, "load", lambda path, *a, **k: read.append(path))
    for argv in _commands(made):
        assert repeat_check.main(argv) == 2
    assert read == []


def test_help_still_works_with_the_door_open(made, capsys) -> None:
    with pytest.raises(SystemExit) as exc:
        repeat_check.main(["collect", "--help"])
    assert exc.value.code == 0 and "--payload" in capsys.readouterr().out


# --- the library calls (the backstop) --------------------------------------------------

def test_library_collect_is_refused_before_the_card_or_the_model(made, monkeypatch) -> None:
    taken: list[object] = []
    monkeypatch.setattr(card_lock, "take", lambda *a, **k: taken.append(a) or None)
    before = _snapshot(made)
    with pytest.raises(code_files.CodeFilesError) as exc:
        repeat_check.collect(payload(), 2, made / "lib-card", "lib")
    assert "so it stopped before running the AI job and saving its answers in lib-card" \
        in str(exc.value)
    assert taken == [] and _snapshot(made) == before
    assert not (made / "lib-card").exists()


def test_library_load_folder_reads_nothing(made, monkeypatch) -> None:
    read: list[Path] = []
    monkeypatch.setattr(json_file, "load", lambda path, *a, **k: read.append(path))
    with pytest.raises(code_files.CodeFilesError) as exc:
        repeat_check.load_folder(made / "repeat-card0")
    assert "so it stopped before reading the answers in repeat-card0" in str(exc.value)
    assert read == []


def test_library_compare_gives_no_verdict(made, monkeypatch) -> None:
    # Folders loaded while the door was shut; a later compare with it open is refused.
    _shut(monkeypatch)
    folders = [repeat_check.load_folder(made / f"repeat-card{n}") for n in (0, 1)]
    _open(monkeypatch)
    with pytest.raises(code_files.CodeFilesError) as exc:
        repeat_check.compare(folders)
    assert "so it stopped before comparing the answers in 2 folders" in str(exc.value)


# --- once fixed, everything works, and the check isn't paid for twice ------------------

def test_with_the_door_shut_every_command_works_and_checks_once(made, monkeypatch,
                                                                capsys) -> None:
    calls = _shut(monkeypatch)
    argv = _commands(made)
    assert repeat_check.main(argv[0]) == 0
    assert "2 of 2 runs answered" in capsys.readouterr().out
    assert repeat_check.main(["compare", str(made / "repeat-card0"), str(made / "new-card"),
                              "--out", str(made / "report.json")]) == 0
    assert "Current rule holds." in capsys.readouterr().out
    assert (made / "report.json").is_file()
    assert calls == [1]
    assert code_files.repeat_refusal("anything") is None


def test_the_check_is_asked_again_after_a_refusal(made, monkeypatch, capsys) -> None:
    answers = [[OPEN], []]
    monkeypatch.setattr(code_files, "problems", lambda: answers.pop(0))
    argv = _commands(made)[0]
    assert repeat_check.main(argv) == 2
    assert not (made / "new-card").exists()
    assert repeat_check.main(argv) == 0  # fixed: no restart needed
    assert (made / "new-card" / "repeat-runs.json").is_file()


def test_a_refusal_is_never_remembered_as_a_pass(made, capsys) -> None:
    for _ in range(3):
        assert repeat_check.main(_commands(made)[2]) == 2
        with pytest.raises(code_files.CodeFilesError):
            repeat_check.load_folder(made / "repeat-card0")
    assert code_files.repeat_refusal("x") is not None


def test_repeat_refusal_is_one_printable_line_plus_the_problems(monkeypatch) -> None:
    _open(monkeypatch)
    text = code_files.repeat_refusal("comparing the answers in 3 folders")
    assert text is not None and text.startswith("Refusing: other users on this machine")
    assert "so it stopped before comparing the answers in 3 folders" in text
    assert code_files.REPEAT_RULE == "code-before-repeat-v1"
    assert text.endswith(f"  - {OPEN}")


def test_a_hostile_folder_name_is_shown_safely(made, capsys) -> None:
    odd = made / "bad\x1b[2Jname"
    assert repeat_check.main(["collect", "--payload", str(made / "job.json"), "--label", "c",
                              "--out-dir", str(odd)]) == 2
    err = capsys.readouterr().err
    assert "\x1b" not in err and not odd.exists()
