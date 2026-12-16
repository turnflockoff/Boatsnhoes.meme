"""`test-leaks-v1`: the guard in tests/conftest.py catches a test that leaves the process
changed, names what changed, and puts it back for the next test."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import conftest as guard

HERE = Path(__file__).resolve().parent


def test_nothing_changed_is_no_leak() -> None:
    assert guard.leaks(guard.snapshot(), guard.snapshot()) == []


def test_a_changed_umask_is_named_with_both_values() -> None:
    # Change it to something it isn't already: someone running the tests under umask 077
    # (a hardened account) must not turn "changed to 077" into "no change" (test-umask-v1).
    before = guard.snapshot()
    old = os.umask(0)
    new = 0o027 if old == 0o077 else 0o077
    os.umask(new)
    try:
        found = guard.leaks(before, guard.snapshot())
    finally:
        os.umask(old)
    assert found == [f"umask: was {oct(old)}, left as {oct(new)}"]


def test_a_left_behind_variable_is_named_and_its_value_never_shown() -> None:
    before = guard.snapshot()
    os.environ["BNH_LEAK_PROBE"] = "a-secret-looking-value"
    try:
        found = guard.leaks(before, guard.snapshot())
    finally:
        del os.environ["BNH_LEAK_PROBE"]
    assert found == ["environment variables changed: BNH_LEAK_PROBE"]
    assert "a-secret-looking-value" not in found[0]  # a leaked token must not reach CI logs


def test_pytests_own_current_test_variable_is_not_a_leak() -> None:
    before = guard.snapshot()
    os.environ["PYTEST_CURRENT_TEST"] = "something else"  # pytest rewrites it anyway
    assert guard.leaks(before, guard.snapshot()) == []


def test_a_changed_signal_handler_and_a_swapped_function_are_both_named() -> None:
    before = guard.snapshot()
    old_handler = signal.signal(signal.SIGUSR1, signal.SIG_IGN)
    real_sleep = time.sleep
    time.sleep = lambda _s: None  # type: ignore[assignment]
    try:
        found = guard.leaks(before, guard.snapshot())
    finally:
        time.sleep = real_sleep  # type: ignore[assignment]
        signal.signal(signal.SIGUSR1, old_handler)
    assert len(found) == 2
    assert found[0].startswith("handler for SIGUSR1: was ")
    assert found[1].startswith("time.sleep: was ")


def test_restore_puts_every_kind_of_change_back() -> None:
    before = guard.snapshot()
    old_umask = os.umask(0o077)
    os.environ["BNH_LEAK_PROBE"] = "x"
    old_handler = signal.signal(signal.SIGUSR2, signal.SIG_IGN)
    real_sleep = time.sleep
    time.sleep = lambda _s: None  # type: ignore[assignment]
    try:
        after = guard.snapshot()
        for key in before:
            if not (after[key] is before[key] or after[key] == before[key]):
                guard._restore(key, before[key])
        assert guard.leaks(before, guard.snapshot()) == []
    finally:  # belt and braces, in case the check above failed half-way
        os.umask(old_umask)
        os.environ.pop("BNH_LEAK_PROBE", None)
        signal.signal(signal.SIGUSR2, old_handler)
        time.sleep = real_sleep  # type: ignore[assignment]


def test_a_real_leaking_test_fails_by_name_and_the_next_test_starts_clean(
        tmp_path: Path) -> None:
    """End to end in a separate pytest run, the way it shows up in CI."""
    shutil.copy(HERE / "conftest.py", tmp_path / "conftest.py")
    (tmp_path / "test_probe.py").write_text(textwrap.dedent("""
        import os

        def test_a_leaks_its_umask():
            os.umask(0o077)

        def test_b_starts_with_the_umask_put_back():
            old = os.umask(0o022)
            os.umask(old)
            assert old == 0o022, oct(old)

        def test_c_cleans_up_after_itself():
            old = os.umask(0o077)
            os.umask(old)
    """))
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST")}
    run = ("import os, sys, pytest; os.umask(0o022); "
           "sys.exit(pytest.main(['-q', '-p', 'no:cacheprovider', '-p', 'no:xdist', "
           "'-p', 'no:randomly', 'test_probe.py']))")
    done = subprocess.run([sys.executable, "-c", run], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=120, check=False)
    out = done.stdout + done.stderr
    assert done.returncode == 1, out
    assert "3 passed, 1 error" in out, out  # a passes its body, then fails at teardown
    assert "ERROR test_probe.py::test_a_leaks_its_umask" in out
    assert "[test-leaks-v1] this test left the process changed" in out
    assert "umask: was 0o22, left as 0o77" in out
