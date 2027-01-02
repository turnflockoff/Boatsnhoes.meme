"""`own-message-v1` (0.5.252): a refusal of our own making is printed whole.

The worker, `repeat_check collect` and `gpu_run` stop with a plain message when the card lock
folder or a lock file in it is unsafe: others can change it, or a link was planted there. The
message names the file and ends with the fix (`run: chmod 600 <the file>`, or "remove it and
start the worker again").

Before 0.5.252 that message went through `say()`'s 200-character limit, which is meant for
text from the coordinator. With the default folder (`~/.local/state/bnh/cards`) and a home
folder of about 30 characters or more, the end was cut off: the `chmod` command stopped
mid-path (copying it would chmod a file that doesn't exist) or the last words of the fix
were missing. The same cut made `test_card_lock.py`'s planted-link test fail whenever
pytest's temporary folder had a longer name (as it does under `pytest -n`).

Now these messages keep up to `MAX_OWN_MESSAGE_CHARS` and are still made safe to print:
every path in them is cut on its own at 160 characters and has ESC and other control
characters replaced, as before.
"""
from __future__ import annotations

from pathlib import Path

import pytest

import demo_worker
from app import card_lock, repeat_check
from app import gpu_run as gr
from app.screen import MAX_OWN_MESSAGE_CHARS, MAX_SAY_CHARS, say
from tests.test_card_lock import posix_only
from tests.test_card_lock_tools import probe_command, probing_cli, set_card
from tests.test_gpu_sensors import make_card
from tests.test_repeat_check import payload, pinned  # noqa: F401  (pinned is a fixture)

# A home folder name of the length real ones have (a full name, a domain account).
HOME_NAME = "a-volunteer-called-firstname-lastname"
FAULTS = ["folder others can change", "lock file others can change", "planted link"]
TOOLS = ["worker", "repeat_check collect", "gpu_run"]


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home folder, with the card lock setting unset so the default folder in it is used."""
    folder = tmp_path / "home" / HOME_NAME
    folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.delenv(card_lock.SETTING, raising=False)
    return folder


def plant(fault: str, where: Path, tmp_path: Path) -> str:
    """Make the default card lock folder unsafe one way; return the fix the message must end
    with. Every tool opens the every-card lock file first, so the fault is put there."""
    where.mkdir(parents=True, mode=0o700)
    lock = where / card_lock.ALL_CARDS
    if fault == "folder others can change":
        where.chmod(0o777)
        return f"run: chmod 700 {where}"
    if fault == "lock file others can change":
        lock.touch()
        lock.chmod(0o666)
        return f"run: chmod 600 {lock} and check it still holds the right key"
    (tmp_path / "target").write_text("keep")
    lock.symlink_to(tmp_path / "target")
    return "not a link: remove it and start the worker again"


def refusal(tool: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """What `tool` says when the card lock is unsafe, as the person running it sees it."""
    if tool == "worker":
        monkeypatch.setenv("LLM_VK_DEVICE", "0")
        monkeypatch.delenv("LLM_GPU_LAYERS", raising=False)
        with pytest.raises(SystemExit) as stopped:
            demo_worker.take_card_lock(["llm:generate"])
        assert isinstance(stopped.value.code, str)
        return stopped.value.code
    if tool == "repeat_check collect":
        log = probing_cli(tmp_path, monkeypatch, tmp_path / "unused")
        set_card(monkeypatch, 0)
        with pytest.raises(repeat_check.Refused) as err:
            repeat_check.collect(payload(), 1, tmp_path / "out", "card0")
        assert not log.exists() and not (tmp_path / "out").exists()
        return str(err.value)
    make_card(tmp_path, 0, slot="0000:01:00.0", busy=0)
    rig = make_card(tmp_path, 1, slot="0000:02:00.0", busy=0)
    command, log = probe_command(tmp_path, tmp_path / "unused")
    with pytest.raises(gr.RunRefused) as err:
        gr.run(command, card="card1", sysfs_root=rig, interval=0.05)
    assert not log.exists()
    return str(err.value)


@posix_only
@pytest.mark.usefixtures("pinned")
@pytest.mark.parametrize("fault", FAULTS)
@pytest.mark.parametrize("tool", TOOLS)
def test_the_fix_is_printed_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                  home: Path, tool: str, fault: str) -> None:
    where = card_lock.folder()
    assert where == home / ".local" / "state" / "bnh" / "cards"
    fix = plant(fault, where, tmp_path)
    message = refusal(tool, tmp_path, monkeypatch)
    # The message really is longer than the coordinator-text limit, so the old cut applied.
    assert len(message) > MAX_SAY_CHARS + len("Stopped: ")
    assert "..." not in message
    ending = {"worker": "", "repeat_check collect": ". Nothing was run or written.",
              "gpu_run": ". Nothing was run or written."}[tool]
    assert message.endswith(fix + ending), message
    if tool == "worker":
        assert message.startswith("Stopped: ")
    if fault == "planted link":
        assert (tmp_path / "target").read_text() == "keep"


@posix_only
@pytest.mark.parametrize("fault", ["folder others can change", "lock file others can change"])
def test_the_chmod_command_names_the_real_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                               home: Path, fault: str) -> None:
    # Copied from the screen and run, the command fixes the file the worker complained about.
    where = card_lock.folder()
    plant(fault, where, tmp_path)
    message = refusal("worker", tmp_path, monkeypatch)
    target = Path(message.rsplit("chmod ", 1)[1].split()[1])
    mode = int(message.rsplit("chmod ", 1)[1].split()[0], 8)
    assert target.exists() and target in (where, where / card_lock.ALL_CARDS)
    target.chmod(mode)
    held = card_lock.take(0, where=where)
    assert held
    card_lock.release(held)


@posix_only
def test_a_hostile_home_folder_name_still_cannot_act_on_the_screen(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The longer limit keeps more of *our* words; it must not let a path's ESC codes through.
    folder = tmp_path / "home" / ("evil\x1b]0;owned\x07\x1b[2J\u202e" + HOME_NAME)
    folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.delenv(card_lock.SETTING, raising=False)
    plant("lock file others can change", card_lock.folder(), tmp_path)
    message = refusal("worker", tmp_path, monkeypatch)
    assert message.isprintable()
    assert "\x1b" not in message and "\u202e" not in message
    assert message.endswith("and check it still holds the right key")


@posix_only
def test_a_very_long_path_is_still_cut_on_its_own(tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    # A path over 160 characters is cut where it is shown (as before); the fix's words after
    # it are kept, and the whole message stays under the own-message limit.
    deep = tmp_path / "home" / ("d" * 120) / ("e" * 120)
    deep.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(deep))
    monkeypatch.delenv(card_lock.SETTING, raising=False)
    plant("lock file others can change", card_lock.folder(), tmp_path)
    message = refusal("worker", tmp_path, monkeypatch)
    assert message.endswith("and check it still holds the right key")
    assert message.count("...") == 2  # the file's name, twice: each part cut on its own
    assert len(message) < MAX_OWN_MESSAGE_CHARS


def test_the_own_message_limit_is_long_enough_and_still_a_limit() -> None:
    # Two paths at 160 (+ "...") and the longest fix sentence fit with room to spare.
    assert MAX_OWN_MESSAGE_CHARS >= 2 * 163 + 300
    long = "x" * (MAX_OWN_MESSAGE_CHARS + 50)
    assert say(long, MAX_OWN_MESSAGE_CHARS) == "x" * MAX_OWN_MESSAGE_CHARS + "..."
    assert say("a\x1bb\nc", MAX_OWN_MESSAGE_CHARS) == "a?b?c"
