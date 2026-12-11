"""`test-leftovers-v1`: the guard in tests/conftest.py fails a test that leaves a program or
a thread running after it ends, names it, stops the program, and lets shared helpers be."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import conftest as guard
import pytest

HERE = Path(__file__).resolve().parent
LINUX_PROC = Path(f"/proc/{os.getpid()}/task/{os.getpid()}/children").exists()
needs_proc = pytest.mark.skipif(not LINUX_PROC, reason="needs Linux /proc children lists")


def _state(pid: int) -> str:
    stat = Path(f"/proc/{pid}/stat").read_text()
    return stat[stat.rfind(")") + 2]


@needs_proc
def test_a_running_child_is_seen_and_one_that_ended_is_not() -> None:
    before = guard.running_children()
    proc = subprocess.Popen(["sleep", "30"])
    try:
        assert proc.pid in guard.running_children() - before
        # Popen can return a moment before the kernel has finished swapping in the new
        # program (seen under a busy CPU: name "?" for a few ms), so wait for it.
        deadline = time.monotonic() + 10
        while guard.program_name(proc.pid) != "sleep":
            assert time.monotonic() < deadline, guard.program_name(proc.pid)
            time.sleep(0.01)
    finally:
        proc.kill()
        proc.wait()
    assert proc.pid not in guard.running_children()


@needs_proc
def test_a_child_that_exited_but_was_not_reaped_yet_is_not_running() -> None:
    proc = subprocess.Popen(["true"])
    try:
        deadline = time.monotonic() + 10
        while _state(proc.pid) != "Z":  # exited; nobody has called wait() yet
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert proc.pid not in guard.running_children()
    finally:
        proc.wait()


def test_something_that_finishes_inside_the_grace_period_is_not_a_leftover() -> None:
    threads_before = {t.ident for t in threading.enumerate()}
    children_before = guard.running_children()
    worker = threading.Thread(target=time.sleep, args=(0.2,), name="short-job")
    worker.start()
    proc = subprocess.Popen(["sleep", "0.2"])
    try:
        threads, kids = guard.leftovers(threads_before, children_before, grace=5)
        assert (threads, kids) == ([], [])
    finally:
        proc.wait()
        worker.join()


@needs_proc
def test_a_thread_and_a_program_still_running_after_the_grace_period_are_both_named() -> None:
    threads_before = {t.ident for t in threading.enumerate()}
    children_before = guard.running_children()
    stop = threading.Event()
    worker = threading.Thread(target=stop.wait, args=(30,), name="forgotten", daemon=True)
    worker.start()
    proc = subprocess.Popen(["sleep", "30"])
    try:
        started = time.monotonic()
        threads, kids = guard.leftovers(threads_before, children_before, grace=0.3)
        assert time.monotonic() - started >= 0.3  # it did wait
        assert threads == [worker]
        assert guard._thread_name(worker) == "thread 'forgotten', running Event.wait"
        assert kids == [proc.pid]
    finally:
        stop.set()
        worker.join()
        proc.kill()
        proc.wait()


def test_shared_helper_threads_are_not_leftovers() -> None:
    threads_before = {t.ident for t in threading.enumerate()}
    stop = threading.Event()
    pooled = threading.Thread(target=stop.wait, args=(30,), name="AnyIO worker thread",
                              daemon=True)
    pooled.start()
    try:
        threads, _ = guard.leftovers(threads_before, guard.running_children(), grace=0)
        assert pooled not in threads
    finally:
        stop.set()
        pooled.join()


@needs_proc
def test_a_program_that_ignores_sigterm_is_still_stopped() -> None:
    code = ("import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "print('ready', flush=True); time.sleep(60)")
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout is not None and proc.stdout.readline() == "ready\n"
        assert guard.stop_program(proc.pid, wait=0.3) == "ignored SIGTERM, stopped by SIGKILL"
        assert proc.pid not in guard.running_children()
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        proc.stdout.close()  # type: ignore[union-attr]


@needs_proc
def test_a_program_that_obeys_sigterm_is_stopped_politely() -> None:
    proc = subprocess.Popen(["sleep", "30"])
    try:
        assert guard.stop_program(proc.pid) == "stopped by SIGTERM"
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


@needs_proc
def test_a_real_test_that_leaves_things_running_fails_by_name_and_they_are_stopped(
        tmp_path: Path) -> None:
    """End to end in a separate pytest run, the way it shows up in CI."""
    shutil.copy(HERE / "conftest.py", tmp_path / "conftest.py")
    (tmp_path / "test_probe.py").write_text(textwrap.dedent("""
        import os, subprocess, sys, threading, time
        from pathlib import Path

        def test_a_leaves_a_program_running():
            p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)",
                                  "SECRET-LOOKING-ARGUMENT"])
            Path("pid").write_text(str(p.pid))

        def test_b_the_program_was_stopped_before_this_test_began():
            pid = int(Path("pid").read_text())
            assert not os.path.exists(f"/proc/{pid}") or open(f"/proc/{pid}/stat").read(
                ).rsplit(")", 1)[1].split()[0] in ("Z", "X")

        STOP = threading.Event()

        def test_c_leaves_a_thread_running():
            threading.Thread(target=STOP.wait, args=(30,), name="forgotten-poller",
                             daemon=True).start()

        def test_d_cleans_up_after_itself():
            STOP.set()
            p = subprocess.Popen(["sleep", "0.2"])
            t = threading.Thread(target=time.sleep, args=(0.2,))
            t.start()  # both end inside the grace period without being waited for
    """))
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST")}
    run = ("import os, sys, pytest; os.umask(0o022); "
           "sys.exit(pytest.main(['-q', '-p', 'no:cacheprovider', '-p', 'no:xdist', "
           "'-p', 'no:randomly', 'test_probe.py']))")
    done = subprocess.run([sys.executable, "-c", run], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=120, check=False)
    out = done.stdout + done.stderr
    assert done.returncode == 1, out
    assert "4 passed, 2 errors" in out, out  # a and c pass their bodies, then fail teardown
    assert "ERROR test_probe.py::test_a_leaves_a_program_running" in out
    assert "ERROR test_probe.py::test_c_leaves_a_thread_running" in out
    assert "[test-leftovers-v1] this test left something running after it ended" in out
    name = os.path.basename(sys.executable)
    pid = (tmp_path / "pid").read_text()
    assert f"program '{name}' (pid {pid}): stopped by SIGTERM" in out
    assert "thread 'forgotten-poller', running Event.wait" in out
    assert "SECRET-LOOKING-ARGUMENT" not in out  # arguments never reach the CI log
