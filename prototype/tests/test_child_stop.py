"""`child-stop-v1`: a stopped worker or `gpu_run` doesn't leave its GPU program running.

Each test starts a small "worker" Python process (a helper script in tmp_path) that runs the
real `llm_runner.run`, `demo_worker.main` or `gpu_run.main` with a fake llama-cli / test
command. The fake writes its process id and prompt file name, then sleeps. The test stops
the helper the way a real worker gets stopped (SIGTERM from `kill`, SIGHUP from a dropped SSH
session, SIGKILL from the out-of-memory killer) and checks the fake is gone too.
No GPU, no model.
"""
from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app import child_guard

PROTOTYPE = Path(__file__).resolve().parents[1]
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                reason="PR_SET_PDEATHSIG is Linux only")


def _fake(tmp_path: Path, sleep_s: float = 60, grandchild: bool = False) -> Path:
    """A fake llama-cli / GPU test: writes `<pid> <prompt file or ->` to child.pid, sleeps,
    then prints an answer. With `grandchild`, it first starts a program of its own (in its
    process group, like a helper llama-cli might start) and writes that one's pid to
    grandchild.pid."""
    script = tmp_path / "fake-gpu-program"
    start_grandchild = (
        "import subprocess\n"
        "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(tmp_path / 'grandchild.pid')!r}, 'w').write(str(g.pid))\n"
        if grandchild else "")
    script.write_text(f"""#!{sys.executable}
import os, sys, time
{start_grandchild}argv = sys.argv[1:]
pf = argv[argv.index("-f") + 1] if "-f" in argv else "-"
tmp = {str(tmp_path / "child.pid.tmp")!r}
open(tmp, "w").write(f"{{os.getpid()}} {{pf}}")
os.replace(tmp, {str(tmp_path / "child.pid")!r})
time.sleep({sleep_s})
print("The Salty Gull", flush=True)
""")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


HELPERS = {
    # llm_runner.run on its own (what tasks.LlmGenerateTask calls)
    "runner": """
from app import llm_runner
model = Path(TMP) / "model.gguf"; model.write_bytes(b"x")
print(llm_runner.run(FAKE, model, "hidden test 42", max_tokens=8, seed=1, timeout_s=120,
                     config=llm_runner.config_from_env({})), flush=True)
""",
    # the worker's real entry point, with the coordinator part replaced by one llm run
    "worker": """
import demo_worker
from app import llm_runner
def one_job(argv):
    model = Path(TMP) / "model.gguf"; model.write_bytes(b"x")
    print(llm_runner.run(FAKE, model, "hidden test 42", max_tokens=8, seed=1, timeout_s=120,
                         config=llm_runner.config_from_env({})), flush=True)
demo_worker._main = one_job
demo_worker.main([])
""",
    # the Phase 3 one-run recorder's real entry point
    "gpu_run": """
from app import gpu_run
(Path(TMP) / "sysfs").mkdir(exist_ok=True)
sys.exit(gpu_run.main(["--card", "card0", "--out", str(Path(TMP) / "run.json"), "--", FAKE],
                      sysfs_root=Path(TMP) / "sysfs"))
""",
}


# test-signals-v1: a child inherits "ignore this signal" from whoever started it. Under
# `nohup pytest` SIGHUP arrives ignored, and a script's background job (`pytest &`) gets
# SIGINT ignored, so Python never installs its Ctrl-C handler. The worker leaves ignored
# signals alone on purpose (that's how nohup works), so these tests failed depending on how
# the suite was started, not on the code. Each helper therefore starts the way a worker
# typed into a terminal does, and the tests that want something else say so.
TERMINAL_START = ("signal.signal(signal.SIGHUP, signal.SIG_DFL)\n"
                  "signal.signal(signal.SIGTERM, signal.SIG_DFL)\n"
                  "signal.signal(signal.SIGINT, signal.default_int_handler)\n")
BACKGROUND_START = "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"  # `worker &` in a script

# test-stop-gap-v1: on a busy machine the first thread start right after the GPU program was
# launched (the output reader) can wait a long time for the scheduler. This holds it open on
# purpose: the main thread's first `Thread.start()` sleeps (a stop signal interrupts it) before
# really starting the thread, so a stop arrives in exactly that gap every time.
SLOW_THREAD_START = """
import threading, time
_real_start = threading.Thread.start
_held = []
def _slow_start(self, *a, **k):
    if threading.current_thread() is threading.main_thread() and not _held:
        _held.append(1)
        time.sleep(60)
    return _real_start(self, *a, **k)
threading.Thread.start = _slow_start
"""


def _start(tmp_path: Path, kind: str, *, sleep_s: float = 60, ignore_hup: bool = False,
           background: bool = False, grandchild: bool = False,
           slow_thread_start: bool = False) -> tuple[subprocess.Popen, int, str]:
    fake = _fake(tmp_path, sleep_s, grandchild)
    helper = tmp_path / f"helper_{kind}.py"
    helper.write_text(
        "import signal, sys\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(PROTOTYPE)!r})\n"
        f"TMP = {str(tmp_path)!r}\nFAKE = {str(fake)!r}\n"
        + TERMINAL_START
        + ("signal.signal(signal.SIGHUP, signal.SIG_IGN)\n" if ignore_hup else "")
        + (BACKGROUND_START if background else "")
        + (SLOW_THREAD_START if slow_thread_start else "")
        + HELPERS[kind])
    proc = subprocess.Popen([sys.executable, str(helper)], cwd=tmp_path,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env={**os.environ, "PYTHONPATH": str(PROTOTYPE)})
    pid_file = tmp_path / "child.pid"
    deadline = time.monotonic() + 20
    while not pid_file.exists():
        if proc.poll() is not None or time.monotonic() > deadline:
            out, err = proc.communicate(timeout=5) if proc.poll() is None else proc.communicate()
            raise AssertionError(f"fake never started: {out!r} {err!r}")
        time.sleep(0.02)
    pid, prompt_file = pid_file.read_text().split()
    return proc, int(pid), prompt_file


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # a zombie (finished, not yet collected by init) counts as gone
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


def _gone_within(pid: int, seconds: float = 5) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def cleanup():
    pids: list[int] = []
    yield pids
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


# ------------------------------------------------------------------ the worker's llama-cli

@linux_only
@pytest.mark.parametrize("kind", ["runner", "worker"])
def test_llama_cli_stops_when_the_worker_is_killed_outright(tmp_path, cleanup, kind):
    """SIGKILL (out-of-memory killer, `kill -9`) can't be caught: the kernel has to do it."""
    proc, pid, _ = _start(tmp_path, kind)
    cleanup.append(pid)
    proc.send_signal(signal.SIGKILL)
    proc.communicate(timeout=10)
    assert _gone_within(pid), "llama-cli kept running after its worker was killed"


@linux_only
@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP])
def test_worker_stop_signal_stops_llama_cli_and_deletes_the_prompt(tmp_path, cleanup, sig):
    proc, pid, prompt_file = _start(tmp_path, "worker")
    cleanup.append(pid)
    assert os.path.exists(prompt_file)
    proc.send_signal(sig)
    out, err = proc.communicate(timeout=15)
    assert _gone_within(pid), f"llama-cli kept running after {sig.name} to the worker"
    assert not os.path.exists(prompt_file), "the hidden test's prompt file was left behind"
    assert not os.path.exists(os.path.dirname(prompt_file))
    assert proc.returncode == 128 + sig
    assert f"Stopped ({sig.name})" in out
    assert "Traceback" not in err


@linux_only
def test_worker_ctrl_c_is_a_clean_stop_too(tmp_path, cleanup):
    proc, pid, prompt_file = _start(tmp_path, "worker")
    cleanup.append(pid)
    proc.send_signal(signal.SIGINT)
    out, err = proc.communicate(timeout=15)
    assert _gone_within(pid)
    assert not os.path.exists(prompt_file)
    assert proc.returncode == 130
    assert "Stopped (Ctrl-C)" in out
    assert "Traceback" not in err


@linux_only
def test_nohup_worker_survives_a_closed_terminal(tmp_path, cleanup):
    """A worker started with nohup (SIGHUP ignored) must keep running and finish its job."""
    proc, pid, _ = _start(tmp_path, "worker", sleep_s=1.5, ignore_hup=True)
    cleanup.append(pid)
    proc.send_signal(signal.SIGHUP)
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == 0, err
    assert "The Salty Gull" in out


@linux_only
def test_background_worker_ignores_ctrl_c_but_still_stops_cleanly_on_kill(tmp_path, cleanup):
    """A worker started with `&` from a script has Ctrl-C switched off by the shell. That is
    left alone, but a plain `kill` (SIGTERM) must still stop llama-cli and delete the prompt."""
    proc, pid, prompt_file = _start(tmp_path, "worker", background=True)
    cleanup.append(pid)
    proc.send_signal(signal.SIGINT)
    time.sleep(0.5)
    assert proc.poll() is None and _alive(pid), "an ignored Ctrl-C still stopped the worker"
    proc.send_signal(signal.SIGTERM)
    out, err = proc.communicate(timeout=15)
    assert _gone_within(pid)
    assert not os.path.exists(prompt_file)
    assert proc.returncode == 143
    assert "Stopped (SIGTERM)" in out
    assert "Traceback" not in err


# ------------------------------------------------------------------ gpu_run's test command

@linux_only
@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP])
def test_gpu_run_stop_signal_stops_the_test_and_still_writes_the_report(tmp_path, cleanup, sig):
    proc, pid, _ = _start(tmp_path, "gpu_run")
    cleanup.append(pid)
    proc.send_signal(sig)
    out, err = proc.communicate(timeout=30)
    assert _gone_within(pid), f"the GPU test kept running after {sig.name} to gpu_run"
    # If this fails, say why: exit code and gpu_run's own words (0.5.146 lost both).
    assert (tmp_path / "run.json").exists(), (proc.returncode, out, err)
    report = json.loads((tmp_path / "run.json").read_text())
    assert report["run"]["stopped_early"] is True
    assert report["evidence"]["exit_ok"] is False
    assert proc.returncode == 1
    assert "Stopped before the command finished" in out


@linux_only
@pytest.mark.parametrize("kind", ["worker", "gpu_run"])
def test_a_stop_just_after_the_gpu_program_started_still_stops_it_properly(
        tmp_path, cleanup, kind):
    """test-stop-gap-v1: before 0.5.146 the program was started before the `try` that handles
    a stop. A SIGTERM landing while the output reader thread was being started skipped the
    proper stop: the program's own helpers were left running, and gpu_run said "stopped
    before the test started; no report written" although the test had started."""
    proc, pid, _ = _start(tmp_path, kind, grandchild=True, slow_thread_start=True)
    cleanup.append(pid)
    grandchild = int((tmp_path / "grandchild.pid").read_text())
    cleanup.append(grandchild)
    proc.send_signal(signal.SIGTERM)
    out, err = proc.communicate(timeout=30)
    assert _gone_within(pid), "the GPU program kept running"
    assert _gone_within(grandchild), "a program the GPU program started kept running"
    assert "Traceback" not in err, err
    if kind == "gpu_run":
        assert "no report written" not in err, err
        report = json.loads((tmp_path / "run.json").read_text())
        assert report["run"]["stopped_early"] is True
        assert report["evidence"]["exit_ok"] is False
        assert proc.returncode == 1, (out, err)
        assert "Stopped before the command finished" in out


@linux_only
def test_gpu_run_killed_outright_takes_the_test_with_it(tmp_path, cleanup):
    proc, pid, _ = _start(tmp_path, "gpu_run")
    cleanup.append(pid)
    proc.send_signal(signal.SIGKILL)
    proc.communicate(timeout=10)
    assert _gone_within(pid), "the GPU test kept running after gpu_run was killed"


# ------------------------------------------------------------------ the pieces

@pytest.fixture
def terminal_signals():
    """These tests run inside pytest itself: start them from the defaults a terminal gives,
    whatever pytest was started with (`nohup` hands it SIGHUP ignored), and put it back."""
    old = {s: signal.signal(s, signal.SIG_DFL) for s in child_guard.STOP_SIGNALS}
    try:
        yield
    finally:
        for s, h in old.items():
            signal.signal(s, h)


def test_stop_signals_raise_stopped_and_restore_the_old_handlers(terminal_signals):
    before = {s: signal.getsignal(s) for s in child_guard.STOP_SIGNALS}
    assert all(h is signal.SIG_DFL for h in before.values())
    with child_guard.stop_signals():
        with pytest.raises(child_guard.Stopped) as info:
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(1)
        assert info.value.signum == signal.SIGTERM
        assert isinstance(info.value, KeyboardInterrupt)
        assert child_guard.exit_code(info.value) == 143
    assert {s: signal.getsignal(s) for s in child_guard.STOP_SIGNALS} == before
    assert child_guard.exit_code(KeyboardInterrupt()) == 130


def test_stop_signals_leave_ignored_and_custom_handlers_alone():
    def mine(signum, frame):
        pass

    old_hup = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    old_term = signal.signal(signal.SIGTERM, mine)
    try:
        with child_guard.stop_signals():
            assert signal.getsignal(signal.SIGHUP) is signal.SIG_IGN
            assert signal.getsignal(signal.SIGTERM) is mine
        assert signal.getsignal(signal.SIGHUP) is signal.SIG_IGN
        assert signal.getsignal(signal.SIGTERM) is mine
    finally:
        signal.signal(signal.SIGHUP, old_hup)
        signal.signal(signal.SIGTERM, old_term)


def test_stop_signals_do_nothing_outside_the_main_thread(terminal_signals):
    seen: list[object] = []

    def body():
        with child_guard.stop_signals():
            seen.append(signal.getsignal(signal.SIGTERM))

    t = threading.Thread(target=body)
    t.start()
    t.join()
    assert seen == [signal.SIG_DFL]


def test_die_with_parent_is_skipped_where_the_kernel_has_no_such_setting(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert child_guard.die_with_parent() is None


@linux_only
def test_die_with_parent_arms_the_child():
    """The child really has PR_SET_PDEATHSIG = SIGKILL (read back with PR_GET_PDEATHSIG)."""
    probe = ("import ctypes, signal; v = ctypes.c_int(); "
             "ctypes.CDLL(None).prctl(2, ctypes.byref(v), 0, 0, 0); print(v.value)")
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                         preexec_fn=child_guard.die_with_parent(), check=True).stdout
    assert int(out) == signal.SIGKILL
    plain = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                           check=True).stdout
    assert int(plain) == 0


@pytest.mark.parametrize("module", ["app/llm_runner.py", "app/gpu_run.py"])
def test_every_gpu_program_start_uses_the_guard(module):
    """A new Popen in these modules must not forget the guard (a cheap tripwire)."""
    text = (PROTOTYPE / module).read_text()
    assert text.count("subprocess.Popen(") == text.count("preexec_fn=child_guard.die_with_parent()")
    assert text.count("subprocess.Popen(") >= 1
