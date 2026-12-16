"""`test-leftovers-v1`/`-v2`: the guard in tests/conftest.py fails a test that leaves a
program or a thread running after it ends, names it, stops the program, and lets shared
helpers be. v2: programs started by a program the test started (grandchildren) count too,
including ones whose own parent already ended (orphans)."""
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
needs_subreaper = pytest.mark.skipif(not (LINUX_PROC and guard.SUBREAPER),
                                     reason="needs Linux PR_SET_CHILD_SUBREAPER")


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
    assert "[test-leftovers-v2] this test left something running after it ended" in out
    name = os.path.basename(sys.executable)
    pid = (tmp_path / "pid").read_text()
    assert f"program '{name}' (pid {pid}): stopped by SIGTERM" in out
    assert "thread 'forgotten-poller', running Event.wait" in out
    assert "SECRET-LOOKING-ARGUMENT" not in out  # arguments never reach the CI log


# ---- v2: grandchildren and orphans -----------------------------------------------------

# A shell that starts `sleep` in the background, prints its pid and then waits (or exits).
# The background `sleep` gets its own output sent nowhere: otherwise it holds the pipe the
# test reads from, and reading to the end would wait for it.
SPAWN_AND_WAIT = 'sleep 30 >/dev/null 2>&1 & echo $!; wait'
SPAWN_AND_EXIT = 'sleep 30 >/dev/null 2>&1 & echo $!; exit 0'


def _wait_until(check, seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def _kill(pid: int) -> None:
    try:
        os.kill(pid, 9)
    except ProcessLookupError:
        pass


@needs_proc
def test_a_grandchild_is_seen_with_the_program_that_started_it() -> None:
    before = set(guard.running_descendants())
    shell = subprocess.Popen(["sh", "-c", SPAWN_AND_WAIT], stdout=subprocess.PIPE, text=True)
    try:
        assert shell.stdout is not None
        grandchild = int(shell.stdout.readline())
        found = guard.running_descendants()
        assert found[shell.pid] == os.getpid()
        assert found[grandchild] == shell.pid
        assert set(found) - before == {shell.pid, grandchild}
        assert grandchild not in guard.running_children()  # v1 looked here only
        _wait_until(lambda: guard.program_name(grandchild) == "sleep")
        assert guard.describe(grandchild, found) == (
            f"program 'sleep' (pid {grandchild}, started by 'sh' pid {shell.pid})")
        assert guard.describe(shell.pid, found) == f"program 'sh' (pid {shell.pid})"
        assert guard.stop_order([shell.pid, grandchild], found) == [grandchild, shell.pid]
        # stopping a grandchild works although only its own parent can reap it
        assert guard.stop_program(grandchild) == "stopped by SIGTERM"
    finally:
        _kill(grandchild)
        shell.kill()
        shell.wait()
        shell.stdout.close()  # type: ignore[union-attr]


@needs_proc
def test_a_grandchild_that_ignores_sigterm_is_still_stopped() -> None:
    """Only its own parent can reap it, so "stopped" is read from /proc, not from waitpid."""
    script = "(trap '' TERM; exec sleep 30) >/dev/null 2>&1 & echo $!; wait"
    shell = subprocess.Popen(["sh", "-c", script], stdout=subprocess.PIPE, text=True)
    try:
        assert shell.stdout is not None
        grandchild = int(shell.stdout.readline())
        _wait_until(lambda: guard.program_name(grandchild) == "sleep")
        assert guard.stop_program(grandchild, wait=0.3) == "ignored SIGTERM, stopped by SIGKILL"
        assert not guard._is_running(grandchild)
    finally:
        _kill(grandchild)
        shell.kill()
        shell.wait()
        shell.stdout.close()  # type: ignore[union-attr]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")
def test_on_linux_the_test_process_really_is_a_subreaper() -> None:
    """Without it the orphan tests below would only skip, so a lost setting must fail."""
    import ctypes
    value = ctypes.c_int(-1)
    assert ctypes.CDLL(None).prctl(37, ctypes.byref(value), 0, 0, 0) == 0
    assert (guard.SUBREAPER, value.value) == (True, 1)  # PR_GET_CHILD_SUBREAPER


@needs_subreaper
def test_an_orphan_whose_parent_ended_is_handed_here_and_seen() -> None:
    """The case v1 missed: the test's own child is gone, what it started carries on."""
    before = set(guard.running_descendants())
    shell = subprocess.run(["sh", "-c", SPAWN_AND_EXIT], capture_output=True, text=True,
                           timeout=30, check=True)
    orphan = int(shell.stdout)
    try:
        assert orphan in guard.running_children()  # handed to us, not to init
        _, kids = guard.leftovers({t.ident for t in threading.enumerate()}, before, grace=0.2)
        assert kids == [orphan]
        assert guard.stop_program(orphan) == "stopped by SIGTERM"
        assert not os.path.exists(f"/proc/{orphan}")  # and reaped: no zombie left behind
    finally:
        _kill(orphan)


@needs_subreaper
def test_a_finished_orphan_is_reaped_but_a_child_popen_still_owns_is_not() -> None:
    shell = subprocess.run(["sh", "-c", 'sleep 0.1 >/dev/null 2>&1 & echo $!; exit 0'], capture_output=True,
                           text=True, timeout=30, check=True)
    orphan = int(shell.stdout)
    owned = subprocess.Popen(["sh", "-c", "exit 3"])
    try:
        _wait_until(lambda: guard._state(orphan) == "Z" and guard._state(owned.pid) == "Z")
        assert guard.reap_orphans() == [orphan]
        assert guard._state(orphan) == ""  # gone for good
        assert guard._state(owned.pid) == "Z"  # still waiting for its Popen
    finally:
        assert owned.wait(timeout=10) == 3  # the real exit code, not a stolen 0


@needs_subreaper
def test_the_programs_tests_start_are_not_made_subreapers() -> None:
    """The kernel clears the setting on fork, so a worker under test sees the same world
    it sees on a rig (where its orphans go to init or systemd)."""
    code = ("import ctypes; v = ctypes.c_int(-1); "
            "ctypes.CDLL(None).prctl(37, ctypes.byref(v), 0, 0, 0); print(v.value)")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          timeout=30, check=True)
    assert done.stdout.strip() == "0"  # PR_GET_CHILD_SUBREAPER


@needs_subreaper
def test_a_real_test_that_leaves_a_grandchild_or_an_orphan_fails_by_name(
        tmp_path: Path) -> None:
    """End to end in a separate pytest run: both v2 cases, the way they show up in CI."""
    shutil.copy(HERE / "conftest.py", tmp_path / "conftest.py")
    (tmp_path / "test_probe.py").write_text(textwrap.dedent("""
        import os, subprocess, sys
        from pathlib import Path

        def test_a_a_worker_and_its_llama_cli_both_keep_running():
            p = subprocess.Popen(["sh", "-c", "sleep 61 >/dev/null 2>&1 & echo $!; wait",
                                  "sh", "SECRET-PROMPT"],
                                 stdout=subprocess.PIPE, text=True)
            Path("a").write_text(f"{p.pid} {p.stdout.readline().strip()}")

        def test_b_the_worker_ended_but_its_llama_cli_did_not():
            done = subprocess.run(["sh", "-c", "sleep 62 >/dev/null 2>&1 & echo $!; exit 0",
                                   "sh", "SECRET-PROMPT"],
                                  capture_output=True, text=True, check=True)
            Path("b").write_text(done.stdout.strip())

        def test_c_all_of_them_were_stopped_before_this_test_began():
            for pid in Path("a").read_text().split() + [Path("b").read_text()]:
                assert not os.path.exists(f"/proc/{pid}") or open(f"/proc/{pid}/stat").read(
                    ).rsplit(")", 1)[1].split()[0] in ("Z", "X"), pid

        def test_d_a_worker_that_stops_its_own_llama_cli_is_fine():
            p = subprocess.Popen(["sh", "-c", "sleep 0.2 & wait"])
            p.wait()
            done = subprocess.run(["sh", "-c", "sleep 0.2 >/dev/null 2>&1 & echo $!"],
                                  capture_output=True, text=True, check=True)
            Path("d").write_text(done.stdout.strip())  # an orphan that ends by itself

        def test_e_a_finished_orphan_was_collected_not_left_as_a_zombie():
            assert not os.path.exists(f"/proc/{Path('d').read_text()}")
    """))
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST")}
    run = ("import os, sys, pytest; os.umask(0o022); "
           "sys.exit(pytest.main(['-q', '-p', 'no:cacheprovider', '-p', 'no:xdist', "
           "'-p', 'no:randomly', 'test_probe.py']))")
    done = subprocess.run([sys.executable, "-c", run], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=120, check=False)
    out = done.stdout + done.stderr
    assert done.returncode == 1, out
    assert "5 passed, 2 errors" in out, out
    assert "ERROR test_probe.py::test_a_a_worker_and_its_llama_cli_both_keep_running" in out
    assert "ERROR test_probe.py::test_b_the_worker_ended_but_its_llama_cli_did_not" in out
    shell, sleeper = (tmp_path / "a").read_text().split()
    assert (f"program 'sleep' (pid {sleeper}, started by 'sh' pid {shell}): "
            "stopped by SIGTERM") in out
    assert f"program 'sh' (pid {shell}): stopped by SIGTERM" in out
    # the grandchild is listed (and stopped) before the program that started it
    assert out.index(f"pid {sleeper},") < out.index(f"program 'sh' (pid {shell})")
    orphan = (tmp_path / "b").read_text()
    assert f"program 'sleep' (pid {orphan}): stopped by SIGTERM" in out
    assert "SECRET-PROMPT" not in out  # arguments never reach the CI log


# ---- `test-fork-v1`: no bare fork() from Python code ---------------------------------------

def _fork_calls(path: Path) -> list[str]:
    import ast
    found = []
    for node in ast.walk(ast.parse(path.read_text(), str(path))):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        owner = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
        name = node.func.attr
        args = [a.value for a in node.args if isinstance(a, ast.Constant)]
        if ((owner, name) in {("os", "fork"), ("os", "forkpty"), ("pty", "fork")}
                or (name in ("get_context", "set_start_method") and "fork" in args)):
            found.append(f"{path.name}:{node.lineno} {owner}.{name}")
    return found


def test_no_code_forks_the_python_process_itself() -> None:
    """A fork() copies every thread's locks but only one thread: in a test run (AnyIO's idle
    threads) or the coordinator (uvicorn's), a copy that then runs Python can hang for good.
    Python 3.12+ warns, but a warning in a passing test is easy to miss, and CI runs 3.11,
    which doesn't warn at all. Start programs with `subprocess` (fork and exec in C) and
    use multiprocessing's "spawn" context instead."""
    root = HERE.parent
    files = [*sorted((root / "app").rglob("*.py")), *sorted(HERE.glob("*.py")),
             root / "demo_worker.py"]
    assert len(files) > 100
    found = [hit for path in files for hit in _fork_calls(path)]
    assert found == []


def test_the_fork_check_finds_each_kind(tmp_path: Path) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text("import os, pty, multiprocessing as mp\n"
                     "os.fork()\nos.forkpty()\npty.fork()\nmp.get_context('fork')\n"
                     "mp.set_start_method('fork')\nmp.get_context('spawn')\n")
    assert _fork_calls(probe) == ["probe.py:2 os.fork", "probe.py:3 os.forkpty",
                                  "probe.py:4 pty.fork", "probe.py:5 mp.get_context",
                                  "probe.py:6 mp.set_start_method"]
