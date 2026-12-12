"""Operator tools open the ledger the coordinator uses (`tool-ledger-v1`, code audit
eighty-seventh pass).

The coordinator opens `DATABASE_PATH` (from the shell or `.env`, else
./data/prototype.sqlite3). Before 0.5.161 the eight operator tools that take `--db`
ignored it and always used ./data/prototype.sqlite3. With the ledger set somewhere else
and an older ledger still at the default path (from the Quick start, say), a tool run
without `--db` worked on the old file and reported success: `incident pause` paused a
ledger nobody serves while the real coordinator kept handing out work, `workers enroll`
made a code the coordinator never heard of, `backup restore` put a backup in the wrong
place. Now `--db` wins, then `DATABASE_PATH`, then the old default, and the tools that
change a ledger say on stderr which one they changed and why.
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app import (
    backup,
    config,
    incident,
    ledger_copy,
    ledger_format,
    review,
    rewards,
    vouches,
    workers,
)
from app.ledger import Ledger


@pytest.fixture
def two(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """A stale ledger at the default path (relative to the working folder) and the live
    one at DATABASE_PATH. No developer `.env` is read."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "_DOTENV_PATH", "")
    stale = tmp_path / "data" / "prototype.sqlite3"
    live = tmp_path / "srv" / "ledger.sqlite3"
    for p in (stale, live):
        p.parent.mkdir(parents=True)
        Ledger(p)
    monkeypatch.setenv("DATABASE_PATH", str(live))
    return stale, live


def paused(path: Path) -> bool:
    return Ledger(path, read_only=True).pause_state() is not None


def codes(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as db:
        return [o for (o,) in db.execute("SELECT owner FROM enrollments")]


def test_incident_pause_pauses_the_ledger_the_coordinator_uses(
        two: tuple[Path, Path], capsys: pytest.CaptureFixture) -> None:
    stale, live = two
    assert incident.main(["pause", "--reason", "leaked key"]) == 0
    assert paused(live) and not paused(stale)
    err = capsys.readouterr().err
    assert f"ledger: {live} (from DATABASE_PATH" in err
    assert incident.main(["resume", "--note", "rotated"]) == 0
    assert not paused(live)


def test_workers_enroll_makes_the_code_in_the_ledger_the_coordinator_uses(
        two: tuple[Path, Path], capsys: pytest.CaptureFixture) -> None:
    stale, live = two
    assert workers.main(["enroll", "--owner", "alice"]) == 0
    out, err = capsys.readouterr()
    assert out.strip()  # the code
    assert f"ledger: {live} (from DATABASE_PATH" in err
    assert codes(live) == ["alice"]
    assert codes(stale) == []  # the stale ledger never saw it


def test_db_flag_still_wins(two: tuple[Path, Path], capsys: pytest.CaptureFixture) -> None:
    stale, live = two
    assert incident.main(["--db", str(stale), "pause", "--reason", "x"]) == 0
    assert paused(stale) and not paused(live)
    # The operator named the file, so nothing extra is printed about where it came from.
    assert "ledger:" not in capsys.readouterr().err


def test_without_database_path_the_old_default_is_used(
        two: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture) -> None:
    stale, live = two
    monkeypatch.delenv("DATABASE_PATH")
    assert incident.main(["pause", "--reason", "x"]) == 0
    assert paused(stale) and not paused(live)
    assert "ledger: data/prototype.sqlite3 (the default" in capsys.readouterr().err


def test_database_path_from_dotenv_counts_like_for_the_coordinator(
        two: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stale, live = two
    env = tmp_path / ".env"
    env.write_text(f"DATABASE_PATH={live}\n")
    monkeypatch.setattr(config, "_DOTENV_PATH", str(env))
    # Recorded first so the value .env loads is removed again after the test.
    monkeypatch.setenv("DATABASE_PATH", "placeholder")
    monkeypatch.delenv("DATABASE_PATH")
    assert incident.main(["pause", "--reason", "x"]) == 0
    assert paused(live) and not paused(stale)
    assert config.tool_ledger_path(None) == (live, "DATABASE_PATH")


def test_shell_value_beats_dotenv_like_for_the_coordinator(
        two: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stale, live = two
    env = tmp_path / ".env"
    env.write_text(f"DATABASE_PATH={stale}\n")
    monkeypatch.setattr(config, "_DOTENV_PATH", str(env))
    assert config.tool_ledger_path(None) == (live, "DATABASE_PATH")
    assert config.tool_ledger_path(None) == (config.database_path_setting(), "DATABASE_PATH")


def test_backup_restore_targets_the_ledger_the_coordinator_uses(
        two: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    _, live = two
    snap = tmp_path / "snap.sqlite3"
    assert backup.main(["make", "--out", str(snap)]) == 0
    capsys.readouterr()
    assert backup.main(["restore", str(snap)]) == 0  # dry run
    err = capsys.readouterr().err
    assert f"ledger: {live} (from DATABASE_PATH" in err


# Every tool with `--db`, run without it while DATABASE_PATH names a file that doesn't
# exist: each must look there (and say so), never fall back to the stale default file.
MISSING_RUNS = [
    (workers, ["list"]),
    (workers, ["enroll", "--owner", "x"]),
    (incident, ["status"]),
    (incident, ["pause", "--reason", "x"]),
    (review, []),
    (vouches, []),
    (ledger_format, ["check"]),
    (rewards, ["report"]),
    (backup, ["make", "--out", "b.sqlite3"]),
    (ledger_copy, ["export", "--until", "1", "--out", "c.sqlite3"]),
]


@pytest.mark.parametrize(("tool", "argv"), MISSING_RUNS,
                         ids=[f"{t.__name__.split('.')[-1]} {' '.join(a)}"
                              for t, a in MISSING_RUNS])
def test_each_tool_looks_at_database_path(
        two: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture, tool, argv: list[str]) -> None:
    stale, _ = two
    gone = tmp_path / "srv" / "moved.sqlite3"
    monkeypatch.setenv("DATABASE_PATH", str(gone))
    before = stale.stat().st_mtime_ns, stale.stat().st_size
    assert tool.main(argv) != 0
    err = capsys.readouterr().err
    assert str(gone) in err
    assert "DATABASE_PATH" in err  # says where the path came from
    assert (stale.stat().st_mtime_ns, stale.stat().st_size) == before
    assert not gone.exists()  # never created


HELP_RUNS = [
    (workers, ["--help"]), (incident, ["--help"]), (review, ["--help"]),
    (vouches, ["--help"]), (ledger_format, ["check", "--help"]),
    (rewards, ["report", "--help"]), (rewards, ["verify", "--help"]),
    (backup, ["make", "--help"]), (backup, ["restore", "--help"]),
    (ledger_copy, ["export", "--help"]),
]


@pytest.mark.parametrize(("tool", "argv"), HELP_RUNS,
                         ids=[f"{t.__name__.split('.')[-1]} {' '.join(a)}"
                              for t, a in HELP_RUNS])
def test_help_says_where_the_default_comes_from(
        capsys: pytest.CaptureFixture, tool, argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        tool.main(argv)
    out = " ".join(capsys.readouterr().out.split())
    assert "DATABASE_PATH" in out, out


def test_no_tool_hard_codes_the_default_ledger_any_more() -> None:
    app = Path(__file__).resolve().parents[1] / "app"
    offenders = [p.name for p in app.glob("*.py")
                 if p.name != "config.py"
                 and 'default=Path("./data/prototype.sqlite3")' in p.read_text()]
    assert offenders == []
    assert "DEFAULT_DB" not in (app / "incident.py").read_text()
    assert os.path.basename(config.DEFAULT_DATABASE_PATH) == "prototype.sqlite3"
