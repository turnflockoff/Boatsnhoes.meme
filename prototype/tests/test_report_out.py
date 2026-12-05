"""Where `rewards report --out` writes (`report-out-v1`, code audit sixty-fifth pass).

Shown on 0.5.128 with real runs (docs/BUILD-LOG.md): the same `--out` name for period 2
silently replaced period 1's signed report; an `--out` that was a link wrote the report
into the file it pointed at; a folder that didn't exist crashed with a traceback *after*
the ledger had recorded the signature; and `--out` naming the ledger itself replaced the
ledger with JSON.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import sqlite3
import stat
from pathlib import Path

import pytest

from app import out_file, rewards
from tests.test_audits import make
from tests.test_rewards import sha_job

needs_posix = pytest.mark.skipif(os.name != "posix", reason="POSIX links and modes")


def signed_count(db: Path) -> int:
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT count(*) FROM events "
                            "WHERE event='reward_report_signed'").fetchone()[0]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def leftovers(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.name.endswith(".partial"))


@pytest.fixture()
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    client, clock, ledger = make(tmp_path)
    sha_job(client, "wk-a")
    clock.t += 60
    monkeypatch.setattr(rewards.time, "time", lambda: float(clock.t))
    key = client.app.state.settings.resolved_signing_key_path()
    out_dir = tmp_path / "reports"
    out_dir.mkdir()
    return client, clock, ledger, key, out_dir


def sign(ledger, key: Path, out: Path, *extra: str) -> int:
    return rewards.main(["report", "--db", str(ledger.path), "--sign", "--key-file",
                         str(key), "--out", str(out), *extra])


# -- the four cases shown before the fix ----------------------------------------------------
def test_a_second_period_never_replaces_a_signed_report(setup, capsys) -> None:
    client, clock, ledger, key, out_dir = setup
    out = out_dir / "period-1.json"
    assert sign(ledger, key, out, "--since", "0") == 0
    first, recorded = out.read_bytes(), signed_count(ledger.path)
    until = json.loads(first)["period"]["until"]
    sha_job(client, "wk-b")
    clock.t += 60
    capsys.readouterr()
    assert sign(ledger, key, out, "--since", str(until)) == 2
    err = capsys.readouterr().err
    assert "already exists" in err and "Traceback" not in err
    assert "nothing was signed" in err.lower()
    assert out.read_bytes() == first  # period 1's signed report is untouched
    assert signed_count(ledger.path) == recorded  # refused before signing: nothing recorded


@needs_posix
def test_a_link_is_never_written_through(setup, capsys) -> None:
    _client, _clock, ledger, key, out_dir = setup
    notes = out_dir / "notes.txt"
    notes.write_text("operator's own notes\n")
    link = out_dir / "period-1.json"
    link.symlink_to(notes)
    assert sign(ledger, key, link, "--since", "0") == 2
    assert notes.read_text() == "operator's own notes\n"
    assert link.is_symlink()
    assert "already exists" in capsys.readouterr().err


@needs_posix
def test_a_dangling_link_is_refused_and_its_target_never_made(setup, capsys) -> None:
    _client, _clock, ledger, key, out_dir = setup
    target = out_dir / "elsewhere.json"
    link = out_dir / "period-1.json"
    link.symlink_to(target)
    before = signed_count(ledger.path)
    assert sign(ledger, key, link, "--since", "0") == 2
    assert not target.exists()
    # Refused up front, not only when the name turns out to be taken at the end.
    assert "already exists (a link)" in capsys.readouterr().err
    assert signed_count(ledger.path) == before and leftovers(out_dir) == []


def test_a_missing_folder_is_refused_before_anything_is_signed(setup, capsys) -> None:
    _client, _clock, ledger, key, out_dir = setup
    before = signed_count(ledger.path)
    out = out_dir / "typo" / "period-1.json"
    assert sign(ledger, key, out, "--since", "0") == 2
    err = capsys.readouterr().err
    assert "does not exist" in err and "Traceback" not in err
    assert signed_count(ledger.path) == before
    assert not out.parent.exists()


def test_the_ledger_itself_is_never_overwritten(setup, capsys) -> None:
    _client, _clock, ledger, key, _out_dir = setup
    before = digest(ledger.path)
    assert sign(ledger, key, ledger.path, "--since", "0") == 2
    assert digest(ledger.path) == before
    with sqlite3.connect(ledger.path) as conn:  # still a working database
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_a_folder_name_is_refused(setup, capsys) -> None:
    _client, _clock, ledger, key, out_dir = setup
    before = signed_count(ledger.path)
    assert sign(ledger, key, out_dir, "--since", "0") == 2
    assert out_dir.is_dir()
    assert "already exists (a folder)" in capsys.readouterr().err
    assert signed_count(ledger.path) == before


def test_unsigned_reports_never_overwrite_either(setup, capsys) -> None:
    _client, _clock, ledger, _key, out_dir = setup
    out = out_dir / "draft.json"
    out.write_text("keep me\n")
    assert rewards.main(["report", "--db", str(ledger.path), "--out", str(out)]) == 2
    assert out.read_text() == "keep me\n"
    assert "already exists" in capsys.readouterr().err


# -- whole or not at all --------------------------------------------------------------------
def test_success_writes_exactly_what_stdout_would_and_leaves_no_partial(setup, capsys) -> None:
    _client, clock, ledger, _key, out_dir = setup
    until = str(clock.t)
    assert rewards.main(["report", "--db", str(ledger.path), "--until", until]) in (0, 1)
    printed = capsys.readouterr().out
    out = out_dir / "draft.json"
    assert rewards.main(["report", "--db", str(ledger.path), "--until", until,
                         "--out", str(out)]) in (0, 1)
    assert out.read_text() == printed
    assert leftovers(out_dir) == []
    assert "wrote" in capsys.readouterr().out


@needs_posix
def test_the_report_is_readable_by_others_whatever_the_temp_file_was(setup) -> None:
    _client, _clock, ledger, key, out_dir = setup
    out = out_dir / "period-1.json"
    assert sign(ledger, key, out, "--since", "0") == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o644
    assert not out.is_symlink() and out.stat().st_nlink == 1  # the temp name is gone


def test_a_write_that_fails_half_way_leaves_nothing_and_records_nothing(
        setup, capsys, monkeypatch) -> None:
    _client, _clock, ledger, key, out_dir = setup
    before = signed_count(ledger.path)
    real_write = os.write

    def half_then_full(fd: int, data) -> int:
        if len(data) > 64:
            real_write(fd, bytes(data[: len(data) // 2]))
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_write(fd, data)

    monkeypatch.setattr(out_file.os, "write", half_then_full)
    out = out_dir / "period-1.json"
    assert sign(ledger, key, out, "--since", "0") == 2
    err = capsys.readouterr().err
    assert "No space left" in err and "Traceback" not in err
    assert not out.exists() and leftovers(out_dir) == []
    assert signed_count(ledger.path) == before  # staged before recording, so nothing recorded


def test_a_failed_signature_record_places_no_file(setup, monkeypatch) -> None:
    _client, _clock, ledger, key, out_dir = setup

    def boom(self, *a, **k):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(rewards.Ledger, "record_signed_report", boom)
    out = out_dir / "period-1.json"
    with pytest.raises(sqlite3.OperationalError):
        sign(ledger, key, out, "--since", "0")
    assert not out.exists() and leftovers(out_dir) == []


def test_a_plain_refusal_after_staging_leaves_no_temp_file(setup, capsys, monkeypatch) -> None:
    _client, _clock, ledger, key, out_dir = setup

    def refuse(self, *a, **k):
        raise ValueError("refused for a reason of its own")

    monkeypatch.setattr(rewards.Ledger, "record_signed_report", refuse)
    out = out_dir / "period-1.json"
    assert sign(ledger, key, out, "--since", "0") == 2
    assert "refused for a reason of its own" in capsys.readouterr().err
    assert not out.exists() and leftovers(out_dir) == []


def test_a_file_that_appears_meanwhile_is_kept(setup, capsys, monkeypatch) -> None:
    _client, _clock, ledger, key, out_dir = setup
    out = out_dir / "period-1.json"
    real = rewards.Ledger.record_signed_report

    def and_someone_saves(self, *a, **k):
        out.write_text("saved by an editor\n")
        return real(self, *a, **k)

    monkeypatch.setattr(rewards.Ledger, "record_signed_report", and_someone_saves)
    assert sign(ledger, key, out, "--since", "0") == 2
    err = capsys.readouterr().err
    assert "appeared" in err and "Traceback" not in err
    assert "recorded as signed" in err  # says what state the ledger is in
    assert out.read_text() == "saved by an editor\n"
    assert leftovers(out_dir) == []


# -- folders without hard links (a FAT USB stick) -------------------------------------------
@needs_posix
def test_without_hard_links_it_still_writes_once_and_never_overwrites(setup, monkeypatch) -> None:
    _client, _clock, ledger, key, out_dir = setup

    def no_links(src, dst, *a, **k):
        raise PermissionError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(out_file.os, "link", no_links)
    out = out_dir / "period-1.json"
    old_umask = os.umask(0o077)  # a strict umask must not hide a published report
    try:
        assert sign(ledger, key, out, "--since", "0") == 0
    finally:
        os.umask(old_umask)
    report = json.loads(out.read_text())
    assert "signature" in report and leftovers(out_dir) == []
    assert stat.S_IMODE(out.stat().st_mode) == 0o644
    # The fallback creates the name exclusively too.
    with pytest.raises(out_file.OutFileError, match="appeared"):
        out_file.place(out_file.stage(out, b"{}\n"), out)
    assert json.loads(out.read_text()) == report
    assert leftovers(out_dir) == []


# -- the helper on its own ------------------------------------------------------------------
def test_check_new_accepts_a_bare_name_in_the_current_folder(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert out_file.check_new(Path("r.json")) == Path("r.json")


def test_discard_is_safe_to_call_twice(tmp_path) -> None:
    staged = out_file.stage(tmp_path / "r.json", b"x")
    out_file.discard(staged)
    out_file.discard(staged)
    assert leftovers(tmp_path) == []
