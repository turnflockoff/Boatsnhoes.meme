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

import logging
import os
import resource
import signal
import socket
import sys
import time
from collections.abc import Iterator
from typing import Any

import pytest

RULE = "test-leaks-v1"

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
