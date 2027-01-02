"""`card-lock-v3`: the device check (`llm_device_check`, 0.5.213) takes the card lock too.

`card-lock-v2` (0.5.150) made every rig tool that puts work on a card take the worker's card
lock: `repeat_check collect` and `gpu_run`. `python -m app.llm_device_check`, added later in
0.5.213, runs llama-cli once *exactly like a worker* (same environment, same `-ngl`, same
card) but took no lock. Shown on 0.5.215 with these tests: with a worker holding card 0, the
device check started llama-cli on card 0 anyway. On a 4 GB RX 470 that is a second copy of
the model in a card a worker is using: the worker's AI job (maybe a hidden test, where a
failure is a strike against an honest rig) or the check itself fails to load or crawls, and
the check can then report `cpu` or `partial` for a card that works.

Now it follows the worker's rule, like `repeat_check collect`: `LLM_VK_DEVICE=N` locks card
N, unset locks every card, `LLM_GPU_LAYERS=0` (CPU only) locks nothing. A busy card is
refused before the private folder is made or llama-cli starts (`Nothing was run.`, exit 2,
naming the card and the process), the lock is held until llama-cli has ended, and the report
names the lock it held.

The fake llama-cli below tries to take cards 0 and 1 *from its own process* while it runs,
so these tests see what another program on the machine would see.
"""
from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

from app import card_lock
from app import llm_device_check as dc
from tests.test_card_lock import free, hold_in_child, posix_only, stop
from tests.test_card_lock_tools import PROBE, PROTOTYPE
from tests.test_llm_device_check import T4_LOG, _env, _model


@pytest.fixture
def where(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "card-locks"
    monkeypatch.setenv(card_lock.SETTING, str(folder))
    return folder


@pytest.fixture
def tmp_folder(tmp_path: Path) -> Path:
    """The TMPDIR the device check gets, to see whether it made its private folder."""
    folder = tmp_path / "tmp"
    folder.mkdir(mode=0o700)
    return folder


def probing_cli(tmp_path: Path, where: Path, *, sleep: float = 0) -> tuple[Path, Path]:
    """A stand-in llama-cli that writes which cards it could take into `seen.txt`, then
    prints a GPU log like llama.cpp's on stderr. Returns (program, seen file)."""
    seen = tmp_path / "seen.txt"
    (tmp_path / "log.txt").write_text(T4_LOG)
    script = tmp_path / "bin" / "llama-cli"
    script.parent.mkdir(mode=0o700, exist_ok=True)
    script.write_text(f"#!{sys.executable}\n"
                      + PROBE.format(prototype=str(PROTOTYPE), where=str(where))
                      + f"open({str(seen)!r}, 'a').write(' '.join(seen) + '\\n')\n"
                      + (f"import time\ntime.sleep({sleep})\n" if sleep else "")
                      + f"sys.stderr.write(open({str(tmp_path / 'log.txt')!r}).read())\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script, seen


def env_for(card: int | None, tmp_folder: Path, layers: int | None = None) -> dict[str, str]:
    extra = {"TMPDIR": str(tmp_folder)}
    if card is not None:
        extra["LLM_VK_DEVICE"] = str(card)
    if layers is not None:
        extra["LLM_GPU_LAYERS"] = str(layers)
    return _env(**extra)


def runs(seen: Path) -> list[str]:
    return seen.read_text().splitlines() if seen.exists() else []


# --- refused while the card is in use ----------------------------------------------------

@posix_only
@pytest.mark.parametrize("held, mine", [(0, 0), (0, None), (None, 1), (None, None)],
                         ids=["same card", "unset vs card 0", "card 1 vs unset", "both unset"])
def test_a_busy_card_runs_nothing_and_makes_nothing(tmp_path, where, tmp_folder,
                                                     held, mine) -> None:
    cli, seen = probing_cli(tmp_path, where)
    child = hold_in_child(where, held)
    try:
        with pytest.raises(dc.CheckError) as err:
            dc.check(cli, _model(tmp_path), env=env_for(mine, tmp_folder))
    finally:
        stop(child)
    message = str(err.value)
    assert "already using " in message and dc.NOTHING in message
    assert card_lock.RULE in message
    assert runs(seen) == []                      # llama-cli never started
    assert list(tmp_folder.iterdir()) == []      # no private folder made
    free(where, None)                            # nothing left held by the refused check


@posix_only
def test_main_exits_2_names_the_process_and_saves_no_report(tmp_path, where, tmp_folder,
                                                             monkeypatch, capsys) -> None:
    cli, seen = probing_cli(tmp_path, where)
    monkeypatch.setenv("LLM_VK_DEVICE", "0")
    monkeypatch.setenv("TMPDIR", str(tmp_folder))
    out = tmp_path / "device-check.json"
    child = hold_in_child(where, 0)
    try:
        code = dc.main(["--llama-cli", str(cli), "--model", str(_model(tmp_path)),
                        "--out", str(out)])
    finally:
        stop(child)
    err = capsys.readouterr().err
    assert code == 2 and err.startswith("Refusing: ")
    assert f"(process {child.pid}, started " in err and "card 0" in err
    assert not out.exists() and runs(seen) == []


@posix_only
def test_the_busy_message_names_the_device_check_among_the_tools(where) -> None:
    child = hold_in_child(where, 0)
    try:
        with pytest.raises(card_lock.CardBusy) as err:
            card_lock.take(0, where=where)
    finally:
        stop(child)
    message = str(err.value)
    assert "llm_device_check" in message
    assert "gpu_run" in message and "repeat_check collect" in message


# --- runs, holding its card, when it may ---------------------------------------------------

@posix_only
@pytest.mark.parametrize("mine, expect", [(0, "card0=busy card1=free"),
                                          (1, "card0=free card1=busy"),
                                          (None, "card0=busy card1=busy")],
                         ids=["card 0", "card 1", "unset"])
def test_it_holds_its_card_while_llama_cli_runs_and_frees_it_after(
        tmp_path, where, tmp_folder, mine, expect) -> None:
    cli, seen = probing_cli(tmp_path, where)
    r = dc.check(cli, _model(tmp_path), env=env_for(mine, tmp_folder))
    assert r["verdict"] == "gpu" and r["llama_cli_ok"]
    assert runs(seen) == [expect]
    free(where, None)                            # every card free again afterwards


@posix_only
def test_another_card_being_busy_does_not_stop_it(tmp_path, where, tmp_folder) -> None:
    cli, seen = probing_cli(tmp_path, where)
    child = hold_in_child(where, 1)
    try:
        r = dc.check(cli, _model(tmp_path), env=env_for(0, tmp_folder))
    finally:
        stop(child)
    assert r["llama_cli_ok"] and runs(seen) == ["card0=busy card1=busy"]


@posix_only
def test_a_cpu_only_check_takes_no_card(tmp_path, where, tmp_folder) -> None:
    cli, seen = probing_cli(tmp_path, where)
    child = hold_in_child(where, 0)
    try:
        r = dc.check(cli, _model(tmp_path), env=env_for(0, tmp_folder, layers=0))
    finally:
        stop(child)
    assert r["llama_cli_ok"] and len(runs(seen)) == 1
    assert r["card_lock"] == {"rule": card_lock.RULE, "cards": "none (CPU only)"}


@posix_only
@pytest.mark.parametrize("mine, cards", [(0, "card 0"), (None, "every card")])
def test_the_report_names_the_lock_it_held(tmp_path, where, tmp_folder, mine, cards) -> None:
    cli, _ = probing_cli(tmp_path, where)
    r = dc.check(cli, _model(tmp_path), env=env_for(mine, tmp_folder))
    assert r["card_lock"] == {"rule": card_lock.RULE, "cards": cards}
    assert json.dumps(r)


# --- freed whatever happens ----------------------------------------------------------------

@posix_only
def test_the_card_is_freed_after_a_hanging_llama_cli_is_stopped(tmp_path, where,
                                                                  tmp_folder) -> None:
    cli, seen = probing_cli(tmp_path, where, sleep=30)
    r = dc.check(cli, _model(tmp_path), env=env_for(0, tmp_folder), timeout_s=2)
    assert not r["llama_cli_ok"] and "longer than 2 s" in r["llama_cli_error"]
    free(where, 0)
    free(where, None)


@posix_only
def test_the_card_is_freed_when_the_check_is_interrupted(tmp_path, where, tmp_folder,
                                                          monkeypatch) -> None:
    cli, _ = probing_cli(tmp_path, where)

    def boom(*_a, **_k):
        raise KeyboardInterrupt

    monkeypatch.setattr(dc, "parse_log", boom)   # after llama-cli ran, before the report
    with pytest.raises(KeyboardInterrupt):
        dc.check(cli, _model(tmp_path), env=env_for(0, tmp_folder))
    free(where, 0)
    free(where, None)


@posix_only
@pytest.mark.parametrize("setup", ["relative folder", "planted link"])
def test_an_unsafe_card_lock_is_a_plain_refusal(tmp_path, where, tmp_folder, monkeypatch,
                                                 setup) -> None:
    cli, seen = probing_cli(tmp_path, where)
    if setup == "relative folder":
        monkeypatch.setenv(card_lock.SETTING, "card-locks")
    else:
        where.mkdir(mode=0o700)
        (tmp_path / "target").write_text("keep")
        (where / "card-0.lock").symlink_to(tmp_path / "target")
    with pytest.raises(dc.CheckError, match="Nothing was run"):
        dc.check(cli, _model(tmp_path), env=env_for(0, tmp_folder))
    assert runs(seen) == [] and list(tmp_folder.iterdir()) == []
    if setup == "planted link":
        assert (tmp_path / "target").read_text() == "keep"
