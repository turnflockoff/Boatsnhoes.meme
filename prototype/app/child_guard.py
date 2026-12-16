"""Don't leave a GPU job running after the program that started it stops (`child-stop-v1`).

The worker starts llama-cli for every `llm:generate` job, and `app.gpu_run` starts the test
command you give it. Both run the program in its own process group, so that on a timeout the
whole group can be stopped (`llm-run-v1`). The side effect, shown in docs/BUILD-LOG.md 0.5.83:
only Ctrl-C was handled. When the worker or `gpu_run` was stopped any other way, the program
kept running on its own:

  * `kill <pid>`, `pkill`, `docker stop`, a reboot script: SIGTERM, Python's default is to
    exit at once, so no clean-up ran;
  * an SSH session that drops or a terminal window that closes: SIGHUP, the same;
  * the out-of-memory killer or `kill -9`: SIGKILL, which no program can catch.

The orphaned llama-cli kept the card (and its VRAM) busy, so the next job on that card could
run out of memory or time; an orphaned `gpu_run` test kept a card busy while the next test was
being recorded, which can make a CPU-only run look like it used that card; and the hidden
test's prompt file was left in /tmp.

Two fixes, both used by `app.llm_runner` and `app.gpu_run`:

  * `die_with_parent()`: on Linux the kernel is asked to kill the child (SIGKILL) the moment
    the thread that started it ends, however it ends, SIGKILL and crashes included
    (`prctl(PR_SET_PDEATHSIG)`). If the parent was already gone before that took effect, the
    child exits before running anything.
  * `stop_signals()`: while the worker or `gpu_run` runs, SIGTERM and SIGHUP become a
    `Stopped` exception (a kind of KeyboardInterrupt), so the same clean-up as Ctrl-C runs:
    the process group is stopped, the prompt file deleted, and `gpu_run` still writes its
    report, marked as stopped early. A signal someone set to "ignore" stays ignored, so
    `nohup python demo_worker.py` still survives a closed terminal.

`die_with_parent` runs a few lines between fork and exec (`preexec_fn`). Python warns that this
is unsafe while other threads run; the worker and `gpu_run` start their program from the main
thread before starting any reader thread, and the function only makes one system call that was
looked up in advance.

Honest limits: `die_with_parent` is Linux only (macOS and Windows get nothing from it; the
rigs run Linux). A program that moves itself out of the process group (`setsid`) and outlives
llama-cli isn't followed; llama-cli doesn't do that. Under systemd, stopping a service already
kills everything in it by default (`KillMode=control-group`), so this matters for workers run
by hand, in tmux/screen, over SSH or in scripts.
"""
from __future__ import annotations

import contextlib
import os
import signal
import sys
import threading
from collections.abc import Callable, Iterator

RULE = "child-stop-v1"
PR_SET_PDEATHSIG = 1  # from <linux/prctl.h>
STOP_SIGNALS = tuple(s for s in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGHUP", None))
                     if s is not None)


class Stopped(KeyboardInterrupt):
    """SIGTERM or SIGHUP arrived. A KeyboardInterrupt, so every `finally` and every
    `except KeyboardInterrupt` written for Ctrl-C handles it the same way."""

    def __init__(self, signum: int) -> None:
        self.signum = signum
        self.signal_name = signal.Signals(signum).name
        super().__init__(self.signal_name)


def exit_code(exc: KeyboardInterrupt) -> int:
    """The usual shell exit code for a stop by signal: 128 + the signal number."""
    return 128 + (exc.signum if isinstance(exc, Stopped) else signal.SIGINT)


def die_with_parent() -> Callable[[], None] | None:
    """A `preexec_fn` for `subprocess.Popen`: the child gets SIGKILL when the thread that
    started it ends. None (nothing to do) where the kernel has no such setting."""
    if not sys.platform.startswith("linux"):
        return None
    import ctypes

    try:
        prctl = ctypes.CDLL(None, use_errno=True).prctl
    except (OSError, AttributeError):  # pragma: no cover - a Linux without prctl in libc
        return None
    prctl.restype = ctypes.c_int
    prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
                      ctypes.c_ulong]
    parent = os.getpid()
    sig = int(signal.SIGKILL)

    def arm() -> None:  # runs in the child, between fork and exec
        if prctl(PR_SET_PDEATHSIG, sig, 0, 0, 0) != 0:
            os._exit(126)  # couldn't arm it: don't run a program that might outlive us
        if os.getppid() != parent:  # the parent died before the line above took effect
            os._exit(126)

    return arm


def _raise_stopped(signum: int, _frame) -> None:
    raise Stopped(signum)


@contextlib.contextmanager
def stop_signals() -> Iterator[None]:
    """Turn SIGTERM and SIGHUP into `Stopped` for the length of the block, then put the old
    handlers back. Only Python's default handler is replaced: an ignored signal (`nohup`) or
    a handler someone else installed is left alone. Does nothing outside the main thread,
    where Python can't install signal handlers."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous: dict[int, object] = {}
    try:
        for sig in STOP_SIGNALS:
            if signal.getsignal(sig) is signal.SIG_DFL:
                previous[sig] = signal.signal(sig, _raise_stopped)
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
