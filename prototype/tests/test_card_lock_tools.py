"""`card-lock-v2`: `repeat_check collect` and `gpu_run` take the card lock too (0.5.150).

`card-lock-v1` (0.5.149) stopped two *workers* sharing a card, but the two rig tools that
also put work on a card took no lock: `repeat_check collect` runs llama-cli N times exactly
like a worker, and `gpu_run` runs any test command while reading every card's sensors. So a
repeat check could load a second copy of the model onto a card a worker was using (4 GB on
an RX 470: one of them fails or both crawl), and a recording made while a worker used the
other card said "other cards were busy too" or "the test most likely ran on the other card",
which is exactly the evidence `gpu_run` exists to get right.

Now:
* `repeat_check collect` follows the worker's rule: `LLM_VK_DEVICE=N` locks card N, unset
  locks every card, `LLM_GPU_LAYERS=0` (CPU only) locks nothing.
* `gpu_run` locks **every** card: its `cardN` names are sysfs names that don't reliably match
  Vulkan's numbers, and its readings of every card are the point of the recording.
* Either one, refused for a busy card, runs and writes nothing and exits 2, naming the card
  and the process.

The fakes below take the lock *from their own process* while they run, so these tests see
what another program on the machine would see.
"""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from app import card_lock, repeat_check
from app import gpu_run as gr
from tests.test_card_lock import free, hold_in_child, posix_only, stop
from tests.test_gpu_sensors import make_card
from tests.test_repeat_check import payload, pinned  # noqa: F401  (pinned is a fixture)

PROTOTYPE = Path(__file__).resolve().parents[1]
# The test run's own import path, for the probe below. `gpu_run` starts its command through
# the program's real path with an empty environment (on purpose), so when the tests run in a
# venv (as in the Quick start) the venv's python3 resolves to the system one and httpx,
# which `card_lock` needs, was missing: this test failed in every venv and passed in CI.
_RUNNER_PATH = repr([p for p in sys.path if p]).replace("{", "{{").replace("}", "}}")
PROBE = """
import sys
sys.path.insert(0, {prototype!r})
sys.path.extend(""" + _RUNNER_PATH + """)
from pathlib import Path
from app import card_lock
seen = []
for card in (0, 1):
    try:
        card_lock.release(card_lock.take(card, where=Path({where!r})))
        seen.append(f"card{{card}}=free")
    except card_lock.CardBusy:
        seen.append(f"card{{card}}=busy")
"""


def probing_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: Path) -> Path:
    """A fake llama-cli that, from its own process, tries to take cards 0 and 1 and answers
    with what it saw. llama-cli gets a short environment, so the folder is written in."""
    log = tmp_path / "cli-runs.log"
    script = tmp_path / "llama-cli"
    script.write_text(f"#!{sys.executable}\n"
                      + PROBE.format(prototype=str(PROTOTYPE), where=str(where))
                      + f"open({str(log)!r}, 'a').write('ran\\n')\n"
                      + "print(' '.join(seen))\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("LLAMA_CLI", str(script))
    return log


def runs_logged(log: Path) -> int:
    return log.read_text().count("ran\n") if log.exists() else 0


@pytest.fixture
def where(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "card-locks"
    monkeypatch.setenv(card_lock.SETTING, str(folder))
    return folder


def set_card(monkeypatch: pytest.MonkeyPatch, card: int | None, layers: int | None = None) -> None:
    if card is None:
        monkeypatch.delenv("LLM_VK_DEVICE", raising=False)
    else:
        monkeypatch.setenv("LLM_VK_DEVICE", str(card))
    if layers is None:
        monkeypatch.delenv("LLM_GPU_LAYERS", raising=False)
    else:
        monkeypatch.setenv("LLM_GPU_LAYERS", str(layers))


# --- repeat_check collect -------------------------------------------------------------------

@posix_only
@pytest.mark.parametrize("held, mine", [(0, 0), (0, None), (None, 1), (None, None)],
                         ids=["same card", "unset vs card 0", "card 1 vs unset", "both unset"])
@pytest.mark.usefixtures("pinned")
def test_collect_on_a_busy_card_runs_and_writes_nothing(
        tmp_path, monkeypatch, where, held, mine) -> None:
    log = probing_cli(tmp_path, monkeypatch, where)
    set_card(monkeypatch, mine)
    child = hold_in_child(where, held)
    try:
        out = tmp_path / "repeat-card0"
        with pytest.raises(repeat_check.Refused) as err:
            repeat_check.collect(payload(), 3, out, "card0")
        message = str(err.value)
        assert "already using " in message and "Nothing was done" in message
        assert not os.path.lexists(out)
        assert runs_logged(log) == 0
    finally:
        stop(child)


@posix_only
@pytest.mark.usefixtures("pinned")
def test_collect_main_exits_2_and_names_the_process(tmp_path, monkeypatch, where,
                                                     capsys) -> None:
    log = probing_cli(tmp_path, monkeypatch, where)
    set_card(monkeypatch, 0)
    job = tmp_path / "job.json"
    job.write_text(payload())
    child = hold_in_child(where, 0)
    try:
        code = repeat_check.main(["collect", "--payload", str(job), "--runs", "2",
                                  "--label", "card0", "--out-dir", str(tmp_path / "o")])
    finally:
        stop(child)
    err = capsys.readouterr().err
    assert code == card_lock.BUSY_EXIT == 2
    assert err.startswith("refused: ")
    assert f"already using card 0 (process {child.pid}, started " in err
    assert runs_logged(log) == 0 and not (tmp_path / "o").exists()


@posix_only
@pytest.mark.usefixtures("pinned")
def test_collect_on_another_card_runs_while_a_card_is_busy(tmp_path, monkeypatch,
                                                           where) -> None:
    log = probing_cli(tmp_path, monkeypatch, where)
    set_card(monkeypatch, 1)
    child = hold_in_child(where, 0)
    try:
        m = repeat_check.collect(payload(), 2, tmp_path / "o", "card1")
    finally:
        stop(child)
    assert [r["ok"] for r in m["runs"]] == [True, True] and runs_logged(log) == 2


@posix_only
@pytest.mark.parametrize("mine, expect", [(0, "card0=busy card1=free"),
                                          (None, "card0=busy card1=busy")])
@pytest.mark.usefixtures("pinned")
def test_collect_holds_its_card_while_llama_cli_runs_and_frees_it_after(
        tmp_path, monkeypatch, where, mine, expect) -> None:
    probing_cli(tmp_path, monkeypatch, where)
    set_card(monkeypatch, mine)
    out = tmp_path / "o"
    m = repeat_check.collect(payload(), 2, out, "card0")
    answers = {(out / r["file"]).read_text().strip() for r in m["runs"]}
    assert answers == {expect}
    free(where, None)  # every card free again afterwards


@posix_only
@pytest.mark.usefixtures("pinned")
def test_collect_frees_the_card_when_a_run_fails_or_it_is_stopped(
        tmp_path, monkeypatch, where) -> None:
    probing_cli(tmp_path, monkeypatch, where)
    set_card(monkeypatch, 0)

    def boom(*_a, **_k):
        raise KeyboardInterrupt

    monkeypatch.setattr(repeat_check, "_write_new", boom)
    with pytest.raises(KeyboardInterrupt):
        repeat_check.collect(payload(), 2, tmp_path / "o", "card0")
    free(where, 0)
    free(where, None)


@posix_only
@pytest.mark.usefixtures("pinned")
def test_a_cpu_only_collect_takes_no_card(tmp_path, monkeypatch, where) -> None:
    log = probing_cli(tmp_path, monkeypatch, where)
    set_card(monkeypatch, 0, layers=0)
    child = hold_in_child(where, 0)
    try:
        m = repeat_check.collect(payload(), 1, tmp_path / "o", "cpu")
    finally:
        stop(child)
    assert m["runs"][0]["ok"] and runs_logged(log) == 1


@posix_only
@pytest.mark.parametrize("setup", ["relative folder", "planted link"])
@pytest.mark.usefixtures("pinned")
def test_an_unsafe_card_lock_is_a_plain_refusal(tmp_path, monkeypatch, where,
                                                setup) -> None:
    log = probing_cli(tmp_path, monkeypatch, where)
    set_card(monkeypatch, 0)
    if setup == "relative folder":
        monkeypatch.setenv(card_lock.SETTING, "card-locks")
    else:
        where.mkdir(mode=0o700)
        (tmp_path / "target").write_text("keep")
        (where / "card-0.lock").symlink_to(tmp_path / "target")
    with pytest.raises(repeat_check.Refused):
        repeat_check.collect(payload(), 1, tmp_path / "o", "card0")
    assert runs_logged(log) == 0 and not (tmp_path / "o").exists()
    assert (tmp_path / "target").read_text() == "keep" if setup == "planted link" else True


# --- gpu_run ----------------------------------------------------------------------------------

@pytest.fixture
def rig(tmp_path: Path) -> Path:
    make_card(tmp_path, 0, slot="0000:01:00.0", busy=0)
    return make_card(tmp_path, 1, slot="0000:02:00.0", busy=0)


def probe_command(tmp_path: Path, where: Path) -> tuple[list[str], Path]:
    log = tmp_path / "test-runs.log"
    code = (PROBE.format(prototype=str(PROTOTYPE), where=str(where))
            + f"open({str(log)!r}, 'a').write('ran\\n')\nprint(' '.join(seen))\n")
    return [sys.executable, "-c", code], log


@posix_only
@pytest.mark.parametrize("held", [0, 1, None], ids=["card 0", "card 1", "every card"])
def test_gpu_run_refuses_while_any_card_is_in_use(tmp_path, rig, where, held) -> None:
    command, log = probe_command(tmp_path, where)
    child = hold_in_child(where, held)
    try:
        with pytest.raises(gr.RunRefused) as err:
            gr.run(command, card="card1", sysfs_root=rig, interval=0.05)
    finally:
        stop(child)
    assert "already using " in str(err.value)
    assert runs_logged(log) == 0


@posix_only
def test_gpu_run_main_exits_2_and_writes_no_report(tmp_path, rig, where, capsys) -> None:
    command, log = probe_command(tmp_path, where)
    out = tmp_path / "run1.json"
    child = hold_in_child(where, 0)
    try:
        code = gr.main(["--card", "card1", "--out", str(out), "--", *command], sysfs_root=rig)
    finally:
        stop(child)
    err = capsys.readouterr().err
    assert code == 2 and err.startswith("refused: ")
    assert f"(process {child.pid}, started " in err
    assert not out.exists() and runs_logged(log) == 0


@posix_only
def test_gpu_run_holds_every_card_while_the_test_runs_and_frees_them_after(
        tmp_path, rig, where) -> None:
    command, log = probe_command(tmp_path, where)
    report = gr.run(command, card="card1", sysfs_root=rig, interval=0.05)
    assert report["evidence"]["exit_ok"] and runs_logged(log) == 1
    assert "card0=busy card1=busy" in report["output"]["stdout_tail"]
    free(where, None)


@posix_only
def test_a_worker_blocked_by_a_recording_is_not_told_it_is_another_worker(where) -> None:
    child = hold_in_child(where, None)
    try:
        with pytest.raises(card_lock.CardBusy) as err:
            card_lock.take(0, where=where)
    finally:
        stop(child)
    message = str(err.value)
    assert "LLM_VK_DEVICE not set" not in message
    assert "gpu_run" in message and "repeat_check collect" in message
    assert f"(process {child.pid}, started " in message


@posix_only
@pytest.mark.usefixtures("pinned")
def test_the_lock_rule_is_named_in_both_tools_reports(tmp_path, monkeypatch,
                                                      where, rig) -> None:
    probing_cli(tmp_path, monkeypatch, where)
    set_card(monkeypatch, 0)
    m = repeat_check.collect(payload(), 1, tmp_path / "o", "card0")
    assert m["card_lock"] == {"rule": card_lock.RULE, "cards": "card 0"}
    command, _ = probe_command(tmp_path, where)
    r = gr.run(command, card="card1", sysfs_root=rig, interval=0.05)
    assert r["card_lock"] == {"rule": card_lock.RULE, "cards": "every card"}
    assert json.dumps(r)  # still plain JSON
