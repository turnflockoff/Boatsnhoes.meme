"""`test-leaks-v1`: a test must leave the Python process the way it found it.

Many tests change something process-wide on purpose: the umask (who may read new files),
signal handlers (what Ctrl-C or `kill` does), the working folder, environment variables,
resource limits, or a library function swapped for a fake. If one forgets to put it back,
every later test in the same process runs in a different world, and a test far away fails
(or passes) for a reason that has nothing to do with it. Which tests share a process
changes from run to run (`pytest -n 4` hands them out differently each time), so such a
failure looks random.

This guard takes a snapshot of that state before every test and compares it afterwards.
Anything a test left changed fails *that* test, with the name of what changed, and is put
back so the next test starts clean. `monkeypatch` changes are undone before the
comparison, so they never count as leaks.
"""
from __future__ import annotations

import atexit
import logging
import os
import resource
import shutil
import signal
import socket
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

RULE = "test-leaks-v1"

# `card-lock-v1`: workers that tests start (in this process or as child programs, which
# inherit this) keep their card locks in a folder of this test run, never in the real
# ~/.local/state/bnh/cards, so two test runs at once, or a real rig on this machine, can't
# make each other's workers stop as "card busy". Set before any test, so the leak guard
# below sees it as the starting state.
_CARD_LOCKS = tempfile.mkdtemp(prefix="bnh-card-locks-")
os.environ["BNH_CARD_LOCK_DIR"] = _CARD_LOCKS
atexit.register(shutil.rmtree, _CARD_LOCKS, True)

# Signals whose handling the worker, the coordinator or the tests change on purpose.
SIGNALS = [s for s in ("SIGINT", "SIGTERM", "SIGHUP", "SIGPIPE", "SIGXFSZ", "SIGALRM",
                       "SIGCHLD", "SIGUSR1", "SIGUSR2") if hasattr(signal, s)]
LIMITS = [r for r in ("RLIMIT_FSIZE", "RLIMIT_NOFILE", "RLIMIT_CORE", "RLIMIT_AS")
          if hasattr(resource, r)]
# Library functions tests swap for fakes. A swap made outside `monkeypatch` and never put
# back changes what every later test calls.
OWN_VARIABLES = {"PYTEST_CURRENT_TEST"}
FUNCTIONS = [(time, "time"), (time, "monotonic"), (time, "sleep"), (time, "time_ns"),
             (os, "umask"), (os, "replace"), (os, "link"), (os, "fsync"), (os, "urandom"),
             (os, "getpid"), (socket, "socket"), (socket, "getaddrinfo")]


def _umask() -> int:
    old = os.umask(0o022)
    os.umask(old)
    return old


def snapshot() -> dict[str, Any]:
    state: dict[str, Any] = {
        "umask": _umask(),
        "cwd": os.getcwd(),
        # pytest itself keeps PYTEST_CURRENT_TEST up to date; that's not a leak.
        "environ": {k: v for k, v in os.environ.items() if k not in OWN_VARIABLES},
        "socket default timeout": socket.getdefaulttimeout(),
        "logging.disable level": logging.root.manager.disable,
        "sys.path": list(sys.path),
    }
    for name in SIGNALS:
        state[f"handler for {name}"] = signal.getsignal(getattr(signal, name))
    for name in LIMITS:
        state[f"resource limit {name}"] = resource.getrlimit(getattr(resource, name))
    for module, attr in FUNCTIONS:
        state[f"{module.__name__}.{attr}"] = getattr(module, attr)
    return state


def _restore(key: str, value: Any) -> None:
    if key == "umask":
        os.umask(value)
    elif key == "cwd":
        os.chdir(value)
    elif key == "environ":
        for k in [k for k in os.environ if k not in OWN_VARIABLES and k not in value]:
            del os.environ[k]
        os.environ.update(value)
    elif key == "socket default timeout":
        socket.setdefaulttimeout(value)
    elif key == "logging.disable level":
        logging.disable(value)
    elif key == "sys.path":
        sys.path[:] = value
    elif key.startswith("handler for "):
        signal.signal(getattr(signal, key.removeprefix("handler for ")), value)
    elif key.startswith("resource limit "):
        resource.setrlimit(getattr(resource, key.removeprefix("resource limit ")), value)
    else:
        module_name, attr = key.rsplit(".", 1)
        setattr(sys.modules[module_name], attr, value)


def _show(key: str, value: Any) -> str:
    if key == "umask":
        return oct(value)
    if key == "environ":
        return f"{len(value)} variables"
    return repr(value)


def leaks(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """What changed between two snapshots, in plain words (empty = nothing)."""
    found = []
    for key, old in before.items():
        new = after.get(key)
        if new is old or new == old:
            continue
        if key == "environ":
            changed = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
            found.append(f"environment variables changed: {', '.join(changed)}")
        else:
            found.append(f"{key}: was {_show(key, old)}, left as {_show(key, new)}")
    return found


# ---- `test-open-files-v1`: ledgers a test opened are closed when it ends -----------------
#
# Each ledger keeps about five files open (the database, its -wal and -shm side files, an
# idle connection and the run lock) until it's closed or garbage collected. A coordinator
# built by `create_app` is never garbage collected in a long test run: FastAPI keeps a
# module-level cache (up to 4,096 entries, `fastapi.dependencies.models`) keyed by each
# route function, and our route functions hold the ledger. So the last few hundred test
# coordinators all stayed open at once: one test process reached 1,670 open files, more than
# the 1,024 a normal Ubuntu shell allows (`ulimit -n`), which ends in "Too many open files".
# A real coordinator builds one app per process, so this only ever affected the tests.
# `Ledger.close()` is safe to call on a ledger something still holds: it keeps working,
# without its idle connection and run lock.
try:
    from app.ledger import Ledger as _Ledger
except ImportError:  # this file copied elsewhere on its own (tests/test_test_leaks.py)
    _Ledger = None  # type: ignore[assignment,misc]

_opened: list[Any] = []  # weak references to every ledger opened while a test runs

if _Ledger is not None and not getattr(_Ledger.__init__, "_bnh_tracked", False):
    import weakref

    _ledger_init = _Ledger.__init__

    def _tracked_init(self: Any, *args: Any, **kwargs: Any) -> None:
        _opened.append(weakref.ref(self))
        _ledger_init(self, *args, **kwargs)

    _tracked_init._bnh_tracked = True  # type: ignore[attr-defined]
    _Ledger.__init__ = _tracked_init  # type: ignore[method-assign]


def close_opened_ledgers() -> int:
    """Close every ledger opened since the last call; returns how many were still open."""
    closed = 0
    while _opened:
        ledger = _opened.pop()()
        if ledger is not None and (getattr(ledger, "_keeper", None) is not None
                                   or getattr(ledger, "_run_lock", None) is not None):
            ledger.close()
            closed += 1
    return closed


@pytest.fixture(autouse=True)
def _close_ledgers() -> Iterator[None]:
    # Set up before `_no_leaks` and the fixtures a test asks for, so this runs after all of
    # their teardowns: nothing still needs the ledger's files by then.
    _opened.clear()  # ledgers made while collecting (module level) aren't this test's
    yield
    close_opened_ledgers()


# ---- `test-leftovers-v1`/`-v2`: nothing a test started is still running when it ends ----
#
# A test that starts a program (a fake llama-cli, a worker, a coordinator) or a thread and
# doesn't stop it leaves it running for the rest of the run: it holds files, a port or a
# card, takes CPU from later tests, and on a real rig a leftover llama-cli would keep the
# GPU busy. Every test now gets a short grace period for what it started to finish on its
# own; anything still running after that fails the test by name. Leftover programs are then
# stopped (SIGTERM, then SIGKILL) so they can't affect later tests. A thread can't be
# stopped from outside in Python, so a leftover thread is only named.
#
# v2 (0.5.145) also sees *grandchildren*: programs started by a program the test started.
# v1 only looked one level down, which missed the case this project cares about most: a
# test starts a worker, the worker starts llama-cli, the test stops the worker and
# llama-cli keeps running. Two ways that can look:
#   * the worker is still running too: every process below this one is walked, at any
#     depth, and each is named with the program that started it;
#   * the worker ended and llama-cli carried on alone: Linux normally hands such an orphan
#     to process 1 (init), where no test can see it. This process registers as a "child
#     subreaper" (`prctl(PR_SET_CHILD_SUBREAPER)`), so orphans of anything it started are
#     handed here instead, and show up as running children like any other.
# Orphans that finish are collected (reaped) here, so they don't pile up as zombies; a child
# a `subprocess.Popen` or `multiprocessing` object still owns is left for that object.
#
# Not counted: helpers that are meant to outlive a single test and are shared by all of
# them. AnyIO's idle worker threads (Starlette's TestClient reuses them and they exit by
# themselves after a few idle seconds), and multiprocessing's resource tracker or fork
# server, started once per process by the first test that uses multiprocessing.
LEFTOVER_RULE = "test-leftovers-v2"
GRACE_SECONDS = 2.0
SHARED_THREADS = {"AnyIO worker thread"}
SHARED_PROGRAMS = ("multiprocessing.resource_tracker", "multiprocessing.forkserver")
PR_SET_CHILD_SUBREAPER = 36  # from <linux/prctl.h>, Linux 3.4+
# Tests swap these for fakes; the guard needs the real ones.
_real_getpid, _monotonic, _sleep = os.getpid, time.monotonic, time.sleep


def _become_subreaper() -> bool:
    """Ask Linux to hand orphans of our descendants to this process instead of init.

    Not inherited by the programs tests start (the kernel clears it on fork), so the worker,
    coordinator and llama-cli under test behave exactly as they do outside the tests. False
    where there is no such setting (macOS, an old kernel): grandchildren that outlive their
    parent are then not seen, and nothing else changes."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        import ctypes
        prctl = ctypes.CDLL(None, use_errno=True).prctl
    except (OSError, AttributeError):  # pragma: no cover - a libc without prctl
        return False
    prctl.restype = ctypes.c_int
    prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
                      ctypes.c_ulong]
    return prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0


SUBREAPER = _become_subreaper()


def _proc_text(pid: int, name: str) -> str | None:
    try:
        with open(f"/proc/{pid}/{name}", "rb") as f:
            return f.read().decode(errors="replace")
    except OSError:
        return None


def _state(pid: int) -> str:
    """The kernel's one-letter state ("R", "S", "Z" = exited, not reaped yet, ...), or ""
    when the process is gone. The letter follows the ")" that ends the program name."""
    stat = _proc_text(pid, "stat")
    if not stat or ")" not in stat:
        return ""
    return stat[stat.rfind(")") + 2:stat.rfind(")") + 3]


def _is_running(pid: int) -> bool:
    return _state(pid) not in ("", "Z", "X")


def _children_of(pid: int) -> set[int]:
    """Every child of `pid`, running or not. Linux lists them per thread of the parent."""
    try:
        tids = os.listdir(f"/proc/{pid}/task")
    except OSError:
        return set()
    kids: set[int] = set()
    for tid in tids:
        text = _proc_text(pid, f"task/{tid}/children")
        if text:
            kids.update(int(x) for x in text.split())
    return kids


def running_children() -> set[int]:
    """This process's direct child processes that are still running (zombies excluded).

    Empty where /proc doesn't list children (macOS, or a kernel without it): the check is
    then simply skipped, never failed."""
    return {kid for kid in _children_of(_real_getpid()) if _is_running(kid)}


def running_descendants() -> dict[int, int]:
    """Every process below this one, at any depth, still running: pid -> its parent's pid.

    Zombies are skipped (a finished program isn't running; its own children were handed on
    when it ended, so there is nothing below one)."""
    found: dict[int, int] = {}
    todo = [_real_getpid()]
    seen = set(todo)
    while todo:
        parent = todo.pop()
        for kid in _children_of(parent):
            if kid in seen or not _is_running(kid):
                continue
            seen.add(kid)
            found[kid] = parent
            todo.append(kid)
    return found


def program_name(pid: int) -> str:
    """Just the program's file name: its arguments may hold a prompt, a path or a token,
    and this goes into CI logs (the same reason the environment check shows no values)."""
    argv = (_proc_text(pid, "cmdline") or "").split("\0")
    if argv[0]:
        return os.path.basename(argv[0])
    # Empty while the program is still being started (or already exiting): fall back to
    # the kernel's short name for it, which never holds arguments either.
    return (_proc_text(pid, "comm") or "").strip() or "?"


def _is_shared_program(pid: int) -> bool:
    cmdline = _proc_text(pid, "cmdline") or ""
    return any(name in cmdline for name in SHARED_PROGRAMS)


def _thread_name(thread: threading.Thread) -> str:
    target = getattr(thread, "_target", None)
    where = f", running {getattr(target, '__qualname__', '?')}" if target else ""
    return f"thread {thread.name!r}{where}"


def leftovers(threads_before: set[int], children_before: set[int],
              grace: float = GRACE_SECONDS) -> tuple[list[threading.Thread], list[int]]:
    """Threads and programs (at any depth below this process) started since the snapshot
    and still running after the grace period, shared helpers excluded."""
    deadline = _monotonic() + grace
    while True:
        threads = [t for t in threading.enumerate()
                   if t.ident not in threads_before and t.is_alive()
                   and t.name not in SHARED_THREADS]
        kids = sorted(p for p in set(running_descendants()) - children_before
                      if not _is_shared_program(p))
        if (not threads and not kids) or _monotonic() >= deadline:
            return threads, kids
        for t in threads:
            t.join(min(0.05, max(0.0, deadline - _monotonic())))
        if not threads:
            _sleep(0.05)


def stop_program(pid: int, wait: float = 2.0) -> str:
    """SIGTERM, then SIGKILL if it's still there, and reap it if it's ours to reap.
    Works on a grandchild too (its own parent reaps it). Returns what it took, in words,
    for the failure message."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            return "ended on its own" if sig == signal.SIGTERM else "stopped by SIGTERM"
        deadline = _monotonic() + wait
        while _monotonic() < deadline:
            try:
                done, _ = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:  # reaped elsewhere (a Popen object), or not ours
                done = 0 if _is_running(pid) else pid
            if done:
                return ("stopped by SIGTERM" if sig == signal.SIGTERM
                        else "ignored SIGTERM, stopped by SIGKILL")
            _sleep(0.02)
    return "still running even after SIGKILL"


def _owned_pids() -> set[int]:
    """Children a `subprocess.Popen` or `multiprocessing` object will still wait for.
    Reaping one of those here would steal its exit code (Popen would then report 0)."""
    import gc
    import subprocess
    kinds: list[type] = [subprocess.Popen]
    if "multiprocessing.popen_fork" in sys.modules:
        kinds.append(sys.modules["multiprocessing.popen_fork"].Popen)
    owned = set()
    for obj in gc.get_objects():
        if isinstance(obj, tuple(kinds)) and getattr(obj, "returncode", None) is None:
            pid = getattr(obj, "pid", None)
            if isinstance(pid, int):
                owned.add(pid)
    return owned


def reap_orphans() -> list[int]:
    """Collect finished orphans the kernel handed to this process (see `_become_subreaper`).
    Nobody else will: their own parent is gone. Children a Popen or multiprocessing object
    owns are left alone."""
    zombies = [p for p in _children_of(_real_getpid()) if _state(p) == "Z"]
    if not zombies:
        return []
    owned = _owned_pids()
    reaped = []
    for pid in zombies:
        if pid in owned:
            continue
        try:
            done, _ = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            continue
        if done:
            reaped.append(pid)
    return reaped


def describe(pid: int, parents: dict[int, int]) -> str:
    """`program 'sleep' (pid 12, started by 'python3' pid 11)`; the parent is only named
    when it isn't this test process."""
    parent = parents.get(pid)
    by = (f", started by {program_name(parent)!r} pid {parent}"
          if parent is not None and parent != _real_getpid() else "")
    return f"program {program_name(pid)!r} (pid {pid}{by})"


def stop_order(kids: list[int], parents: dict[int, int]) -> list[int]:
    """Deepest first, so stopping a parent never hands a still-running child on to us
    half way through (its own clean-up may still stop it, which is fine either way)."""
    def depth(pid: int) -> int:
        n = 0
        while pid in parents and n < 1000:
            pid, n = parents[pid], n + 1
        return n
    return sorted(kids, key=lambda p: (-depth(p), p))


@pytest.fixture(autouse=True)
def _no_leftovers() -> Iterator[None]:
    threads_before = {t.ident for t in threading.enumerate()}
    children_before = set(running_descendants())
    yield
    threads, kids = leftovers(threads_before, children_before)
    found: list[str] = []
    if kids:
        parents = running_descendants()
        names = {p: describe(p, parents) for p in kids}  # before stopping: gone afterwards
        found = [f"{names[p]}: {stop_program(p)}" for p in stop_order(kids, parents)]
    reap_orphans()
    if not threads and not kids:
        return
    found += [f"{_thread_name(t)} (can't be stopped from outside; it keeps running)"
              for t in threads]
    pytest.fail(f"[{LEFTOVER_RULE}] this test left something running after it ended "
                f"(waited {GRACE_SECONDS:g} s):\n  " + "\n  ".join(found), pytrace=False)


@pytest.fixture(autouse=True)
def _no_leaks(request: pytest.FixtureRequest) -> Iterator[None]:
    # Autouse fixtures are set up before the ones a test asks for, so this teardown runs
    # last: after `monkeypatch` and every other fixture has put its changes back.
    before = snapshot()
    yield
    after = snapshot()
    found = leaks(before, after)
    for key in before:
        if not (after[key] is before[key] or after[key] == before[key]):
            _restore(key, before[key])  # so the next test starts clean either way
    if found:
        pytest.fail(f"[{RULE}] this test left the process changed for every later test:\n  "
                    + "\n  ".join(found), pytrace=False)
