"""`code-before-registry-v1` (code audit hundred-and-seventeenth pass, 0.5.193): the code
check (`code-files-v1`, app/code_files.py) comes before `model_registry` decides which
model file is trusted, not only before keys (0.5.190), the ledger (0.5.191) and the
hidden-test pool (0.5.192).

The registry's pin is the sha256 every AI job's model file is checked against. Shown
before the fix, on a copy of the prototype with `app/__pycache__` open to other accounts
(`python -m app.code_files` named it): `pin` wrote a new pin (exit 0), `verify` said `ok`
(exit 0) and `download` made its folder and went to the network. Planted code doing the
hashing could pin a file of its choosing or say a swapped file matches.

Each test replays one of those with a fake problem list, so nothing depends on this
machine's folders. No network is used and no model runs."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
import pytest

from app import code_files
from app import model_registry as mr

OPEN = ("other users can add files to /rig/app/__pycache__, which Python loads code from; "
        "run: chmod go-w /rig/app/__pycache__")
MODEL_ID = "tiny-test-model"
URL = "https://models.example/tiny.gguf"
BODY = b"GGUF fake weights for registry tests " * 50
SHA = hashlib.sha256(BODY).hexdigest()


def _shut(monkeypatch) -> list[int]:
    calls: list[int] = []
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: calls.append(1) or [])
    return calls


def _open(monkeypatch) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(code_files, "problems", lambda: [OPEN])


def _snapshot(folder: Path) -> dict[str, str]:
    """Every file under the folder and its sha256: what a refused command must leave alone."""
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def _entry(**overrides) -> dict:
    return {"model_id": MODEL_ID, "file_name": "tiny.gguf", "source_url": URL,
            "license": "Apache-2.0", "sha256": None, "size_bytes": None,
            "min_vram_mb": 1} | overrides


@pytest.fixture
def made(monkeypatch, tmp_path):
    """A registry with one model pinned to tiny.gguf, a second file beside it, made with
    the door shut; then the door is opened. Returns the folder."""
    folder = tmp_path / "models"
    folder.mkdir(mode=0o700)
    (folder / "tiny.gguf").write_bytes(BODY)
    (folder / "other.gguf").write_bytes(b"a different file")
    reg = folder / "registry.json"
    reg.write_text(json.dumps({"models": [_entry(sha256=SHA, size_bytes=len(BODY))]}))
    monkeypatch.setenv("MODEL_REGISTRY", str(reg))
    _open(monkeypatch)
    return folder


def _commands(folder: Path) -> list[list[str]]:
    tiny, other = str(folder / "tiny.gguf"), str(folder / "other.gguf")
    return [
        ["pin", MODEL_ID, other, "--no-expected-hash", "--replace"],
        ["pin", MODEL_ID, tiny, "--expect-sha256", SHA],
        ["verify", MODEL_ID, tiny],
        ["verify", MODEL_ID, other],
        ["download", MODEL_ID, str(folder / "new"), "--yes-download"],
        ["download", MODEL_ID, str(folder / "new")],  # even before the --yes-download check
    ]


class NoNetwork:
    """Any client made with the door open fails the test."""

    def __init__(self, seen: list[str]) -> None:
        self.seen = seen

    def __call__(self, *a, **k):
        self.seen.append("client")
        raise AssertionError("the network was used with the door open")


# --- every command ---------------------------------------------------------------------

@pytest.mark.parametrize("index", range(6))
def test_each_command_stops_with_a_plain_error_and_changes_nothing(made, index, capsys,
                                                                   monkeypatch) -> None:
    seen: list[str] = []
    monkeypatch.setattr(mr, "_client", NoNetwork(seen))
    argv = _commands(made)[index]
    before = _snapshot(made)
    code = mr.main(argv)
    out, err = capsys.readouterr()
    assert code == 2, (argv, out, err)
    assert err.startswith("Refusing: other users on this machine"), err
    assert "code-files-v1" in err and "so it stopped before" in err and "chmod go-w" in err
    assert "Traceback" not in err and out == ""  # no "ok", no "pinned", no sha256
    assert _snapshot(made) == before  # registry, lock file, model files all as they were
    assert not (made / "new").exists() and seen == []


def test_the_list_covers_every_command_that_decides_trust(made) -> None:
    assert {argv[0] for argv in _commands(made)} == {"pin", "verify", "download"}


@pytest.mark.parametrize("index, words", [
    (0, "so it stopped before pinning a model in registry.json"),
    (2, "so it stopped before checking tiny.gguf against the pin"),
    (4, "so it stopped before downloading a model into new"),
])
def test_the_message_says_what_was_not_done(made, index, words, capsys) -> None:
    assert mr.main(_commands(made)[index]) == 2
    assert words in capsys.readouterr().err


def test_verify_never_hashes_the_file(made, monkeypatch, capsys) -> None:
    hashed: list[Path] = []
    monkeypatch.setattr(mr, "hash_file", lambda path, *a, **k: hashed.append(path) or ("", 0))
    assert mr.main(_commands(made)[2]) == 2
    assert hashed == []


def test_the_registry_is_not_read(made, monkeypatch, capsys) -> None:
    read: list[Path] = []
    monkeypatch.setattr(mr, "_read_registry", lambda path: read.append(path) or {})
    for argv in _commands(made):
        assert mr.main(argv) == 2
    assert read == []


def test_list_still_works_with_the_door_open(made, capsys) -> None:
    # `list` only shows what the file says; it decides nothing.
    assert mr.main(["list"]) == 0
    assert "PINNED" in capsys.readouterr().out


# --- the library calls (the backstop) --------------------------------------------------

def test_library_pin_is_refused_before_anything_is_read(made, monkeypatch) -> None:
    hashed: list[Path] = []
    monkeypatch.setattr(mr, "hash_file", lambda path, *a, **k: hashed.append(path) or ("", 0))
    before = _snapshot(made)
    with pytest.raises(code_files.CodeFilesError) as exc:
        mr.pin(MODEL_ID, made / "other.gguf", replace=True)
    assert "so it stopped before pinning a model in registry.json" in str(exc.value)
    assert hashed == [] and _snapshot(made) == before
    assert not (made / "registry.json.lock").exists()


def test_library_download_makes_no_folder_and_asks_no_server(made, tmp_path) -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=BODY)

    client = httpx.Client(transport=httpx.MockTransport(handle))
    entry = mr.ModelEntry(MODEL_ID, "tiny.gguf", URL, "Apache-2.0", SHA, len(BODY), 1, {})
    with pytest.raises(code_files.CodeFilesError) as exc:
        mr.download(entry, tmp_path / "fresh", client=client)
    assert "so it stopped before downloading a model into fresh" in str(exc.value)
    assert seen == [] and not (tmp_path / "fresh").exists()


# --- once fixed, everything works, and the check isn't paid for twice ------------------

def test_with_the_door_shut_every_command_works_and_checks_once(monkeypatch, tmp_path,
                                                                capsys) -> None:
    calls = _shut(monkeypatch)
    folder = tmp_path / "models"
    folder.mkdir(mode=0o700)
    (folder / "tiny.gguf").write_bytes(BODY)
    reg = folder / "registry.json"
    reg.write_text(json.dumps({"models": [_entry()]}))
    monkeypatch.setenv("MODEL_REGISTRY", str(reg))
    assert mr.main(["pin", MODEL_ID, str(folder / "tiny.gguf"), "--expect-sha256", SHA]) == 0
    assert mr.main(["verify", MODEL_ID, str(folder / "tiny.gguf")]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "ok"
    # A file already matching the pin is "downloaded" without the network.
    got = mr.download(mr.load()[MODEL_ID], folder, client=NoNetwork([]))
    assert got.already_present and got.sha256 == SHA
    assert calls == [1]
    assert code_files.registry_refusal("anything") is None


def test_the_check_is_asked_again_after_a_refusal(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    answers = [[OPEN], []]
    monkeypatch.setattr(code_files, "problems", lambda: answers.pop(0))
    (tmp_path / "tiny.gguf").write_bytes(BODY)
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({"models": [_entry()]}))
    monkeypatch.setenv("MODEL_REGISTRY", str(reg))
    argv = ["pin", MODEL_ID, str(tmp_path / "tiny.gguf"), "--expect-sha256", SHA]
    assert mr.main(argv) == 2
    assert not mr.load()[MODEL_ID].pinned
    assert mr.main(argv) == 0  # fixed: no restart needed
    assert mr.load()[MODEL_ID].sha256 == SHA


def test_a_refusal_is_never_remembered_as_a_pass(made, capsys) -> None:
    for _ in range(3):
        assert mr.main(_commands(made)[2]) == 2
        with pytest.raises(code_files.CodeFilesError):
            mr.pin(MODEL_ID, made / "tiny.gguf")
    assert code_files.registry_refusal("x") is not None


def test_registry_refusal_is_one_printable_line_plus_the_problems(monkeypatch) -> None:
    _open(monkeypatch)
    text = code_files.registry_refusal("pinning a model in r.json")
    assert text is not None and text.startswith("Refusing: other users on this machine")
    assert "so it stopped before pinning a model in r.json" in text
    assert code_files.REGISTRY_RULE == "code-before-registry-v1"
    assert text.endswith(f"  - {OPEN}")


def test_a_hostile_file_name_is_shown_safely(made, capsys) -> None:
    odd = made / "bad\x1b[2Jname.gguf"
    odd.write_bytes(b"x")
    assert mr.main(["verify", MODEL_ID, str(odd)]) == 2
    err = capsys.readouterr().err
    assert "\x1b" not in err
