"""One AI-job worker per GPU card on a machine (`card-lock-v1`, code audit seventy-seventh
pass, 0.5.149).

`worker-lock-v1` (0.5.148) stops the *same* rig key from running twice. It does not stop two
*different* rigs pointed at the same card: `rig-a` and `rig-b` both with `LLM_VK_DEVICE=0`
(a copy-pasted `.env`), or both with it unset on a two-card box, where llama.cpp picks the
card itself. Shown on 0.5.148 with a real uvicorn coordinator, two real workers with their
own keys and a fake llama-cli that logs each run (docs/BUILD-LOG.md): both took AI jobs and
two llama-cli runs were on card 0 at the same moment. On a 4 GB RX 470 that is two copies
of the model in one card's memory: the second fails to load or both crawl past the timeout.

So a worker that will run AI jobs on a GPU holds a lock for its card from before its first
request until it exits:

* `LLM_VK_DEVICE=N` takes `card-N.lock` (exclusive) and a *shared* hold on
  `all-cards.lock`. Workers on different cards don't block each other.
* `LLM_VK_DEVICE` unset means llama.cpp may use any card, so it takes `all-cards.lock`
  *exclusively*: it can't start while any card is in use, and no card worker can start
  while it runs.
* `LLM_GPU_LAYERS=0` (CPU only) and a worker that can't run AI jobs at all take nothing.

A second worker for a busy card stops at once, before contacting the coordinator, with a
plain message naming the card and the process holding it, and exit code 2, like a busy key.
It never waits (a queue of waiting workers would all jump onto the card at once).

The locks live in one folder per account, the same for every rig, whatever folder each one
runs from: `~/.local/state/bnh/cards`, or `BNH_CARD_LOCK_DIR` if set (an absolute path; give
every rig on the machine the same one). The folder is owner-only; the files follow the same
rules as the worker lock (no planted links, no pipes, nothing others can change, only a
strict `pid=... since=...` note ever printed, close-on-exec so llama-cli never holds them,
dropped by the OS when the worker ends for any reason).

`card-lock-v2` (0.5.150): the two rig tools that also put work on a card take the same lock.
`python -m app.repeat_check collect` runs llama-cli exactly like a worker, so it follows the
worker's rule above. `python -m app.gpu_run` locks *every* card: its `card0`/`card1` names are
sysfs names that don't reliably match Vulkan's numbers, and its readings of every card (which
one was busy?) are the point of the recording, so work on any other card would spoil them.
Refused, either one runs nothing, writes nothing and exits 2. The busy message no longer
assumes the holder is a worker, since it can be one of these tools.

`card-lock-v3` (0.5.216): `python -m app.llm_device_check` (0.5.213), which runs llama-cli
once exactly like a worker to see whether it really used the GPU, follows the worker's rule
too (card N, every card when unset, nothing on the CPU). It had taken no lock, so it could
load a second model copy onto a card a worker was using. The busy message names it.

Honest limits: advisory `flock`, same machine *and same account* only (rigs under two
different Linux accounts each have their own folder; give them separate cards); no lock on
Windows. Card numbers are Vulkan's (`LLM_VK_DEVICE`), not the sysfs `card0`/`card1` names
`gpu_run` uses, and a driver option like `GGML_VK_VISIBLE_DEVICES` set by hand is not
read (unset `LLM_VK_DEVICE` already locks every card, the safe side). Software only: nothing
here ran on a GPU.
"""
from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator, Mapping
from pathlib import Path

from . import secret_file
from .screen import say
from .worker_lock import BUSY_EXIT, fcntl, holder, open_lock_file, write_note

RULE = "card-lock-v3"
SETTING = "BNH_CARD_LOCK_DIR"
ALL_CARDS = "all-cards.lock"
MAX_CARD = 15  # same range as llm_runner.MAX_VK_DEVICE

__all__ = ["ALL_CARDS", "BUSY_EXIT", "RULE", "SETTING", "CardBusy", "folder", "hold",
           "release", "take"]


class CardBusy(RuntimeError):
    """Another worker on this machine is using this card. The message says what to do."""


def folder(env: Mapping[str, str] | None = None) -> Path:
    """Where the card locks live: `BNH_CARD_LOCK_DIR` (absolute) or ~/.local/state/bnh/cards.
    Raises ValueError for a relative path, which would differ per rig folder."""
    env = os.environ if env is None else env
    raw = env.get(SETTING, "").strip()
    if raw:
        path = Path(raw)
        if not path.is_absolute():
            raise ValueError(f"{SETTING} must be an absolute path, the same for every rig "
                             f"on this machine (got {say(raw, 120)})")
        return path
    return Path.home() / ".local" / "state" / "bnh" / "cards"


def card_name(vk_device: int | None) -> str:
    """What a lock covers, in words: `card N`, or `every card` (a worker or repeat check with
    `LLM_VK_DEVICE` unset, or a `gpu_run` recording)."""
    return "every card" if vk_device is None else f"card {vk_device}"


def _busy(what: str, who: str, path: Path) -> CardBusy:
    return CardBusy(
        f"another worker or rig tool (gpu_run, repeat_check collect, llm_device_check) on "
        f"this machine is "
        f"already using {what}{who}. Nothing was done; this run is skipped. Two AI jobs on "
        "one card don't fit in its memory, and a gpu_run recording needs every card to "
        "itself. Give each rig its own card (LLM_VK_DEVICE=0 for one, LLM_VK_DEVICE=1 for "
        "the next); if they already have their own, this is normal while the other run is "
        "busy: wait for it to end, or stop the worker before a recording. Lock file: "
        f"{say(str(path), 160)} ({RULE})")


def _who_uses_cards(where: Path) -> tuple[str, Path]:
    """For an every-card worker that was refused: which card is busy, and by whom. Looks
    without taking anything: a shared probe on a card's file fails only while a worker
    holds it."""
    for n in range(MAX_CARD + 1):
        path = where / f"card-{n}.lock"
        try:
            fd = open_lock_file(path, "a card lock file") if path.exists() else None
        except secret_file.UnsafeFileError:
            continue
        if fd is None:
            continue
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return f"card {n}{holder(fd)}", path
        finally:
            os.close(fd)  # closing drops the probe; it never touches another holder's lock
    return "a card", where / ALL_CARDS


def take(vk_device: int | None, *, where: Path | None = None) -> list[int] | None:
    """Lock the card a worker will run AI jobs on, for this process. Returns the open locks
    (pass them to `release`), or None where there are no advisory locks (Windows). Never
    waits. Raises CardBusy if another process uses the card, secret_file.UnsafeFileError for
    an unsafe lock folder or file, ValueError for a bad `BNH_CARD_LOCK_DIR`."""
    if fcntl is None:
        return None
    if vk_device is not None and not 0 <= vk_device <= MAX_CARD:
        raise ValueError(f"card number must be from 0 to {MAX_CARD} (got {vk_device})")
    where = folder() if where is None else where
    secret_file.make_private_folder(where, "the card lock folder")
    held: list[int] = []
    try:
        all_path = where / ALL_CARDS
        all_fd = open_lock_file(all_path, "the card lock file")
        held.append(all_fd)
        if vk_device is None:
            try:
                fcntl.flock(all_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                try:  # an every-card worker holds it exclusively: its note is current
                    fcntl.flock(all_fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise _busy(card_name(None), holder(all_fd), all_path) from None
                fcntl.flock(all_fd, fcntl.LOCK_UN)
                what, path = _who_uses_cards(where)  # card workers hold it shared
                raise _busy(what, "", path) from None
            write_note(all_fd)
            return held
        try:
            fcntl.flock(all_fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise _busy(card_name(None), holder(all_fd), all_path) from None
        card_path = where / f"card-{vk_device}.lock"
        card_fd = open_lock_file(card_path, "the card lock file")
        held.append(card_fd)
        try:
            fcntl.flock(card_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise _busy(card_name(vk_device), holder(card_fd), card_path) from None
        write_note(card_fd)
        return held
    except BaseException:
        release(held)  # closing drops whatever we took
        raise


def release(fds: list[int] | None) -> None:
    """Drop the card locks (closing the files drops them)."""
    for fd in reversed(fds or []):
        os.close(fd)


@contextlib.contextmanager
def hold(vk_device: int | None, *, where: Path | None = None) -> Iterator[None]:
    """Hold the card's lock for the `with` block; see `take`."""
    fds = take(vk_device, where=where)
    try:
        yield
    finally:
        release(fds)
