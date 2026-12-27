"""`start-gap-v1`: a stop that lands while a GPU program is being started still stops it.

Every tool that starts a program in its own process group (`llm_runner`, `gpu_run`,
`llm_device_check`, `hw_inventory`) cleans up in a `try` that needs the `Popen` object. Before
0.5.298, a Ctrl-C (or SIGTERM/SIGHUP, which the worker turns into the same thing) arriving
*after* the program had started but *before* `subprocess.Popen(...)` handed the object back
came out of the `Popen` call itself. The variable was still None, so the clean-up skipped the
program: it kept running on its own (in-process nothing ever stops it; in the worker only the
die-with-parent backstop ended it, and never what it had started).

These tests put the stop exactly there, every run: `Popen.__init__` is wrapped so that, once
the real one has started the program and the program has written its process id, it sends
the stop to this process before returning. No timers, no luck, no GPU, no model.
"""
from __future__ import annotations

import ast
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
                                reason="process groups and /proc are what this checks")
GROUP_MODULES = ["llm_runner", "gpu_run", "llm_device_check", "hw_inventory"]


def _fake(tmp_path: Path) -> Path:
    """A stand-in GPU program: starts a helper of its own (same process group, like a real
    tool can), writes both process ids, then sleeps."""
    script = tmp_path / "fake-gpu-program"
    script.write_text(f"""#!{sys.executable}
import os, subprocess, sys, time
g = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
tmp = {str(tmp_path / "pids.tmp")!r}
open(tmp, "w").write(f"{{os.getpid()}} {{g.pid}}")
os.replace(tmp, {str(tmp_path / "pids")!r})
time.sleep(60)
""")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def _alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError, IndexError):
        return False


def _gone_within(pid: int, seconds: float = 10) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def pids(tmp_path):
    """Process ids written by the fake; whatever is still running afterwards is killed."""
    found: list[int] = []
    yield found
    pid_file = tmp_path / "pids"
    if pid_file.exists():
        found.extend(int(p) for p in pid_file.read_text().split())
    for pid in found:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


@pytest.fixture
def terminal_signals():
    """test-signals-v1: Ctrl-C handled the way a terminal or a Jupyter kernel does, whatever
    way this test run was started (a background job starts with Ctrl-C ignored)."""
    old = {s: signal.getsignal(s) for s in (signal.SIGINT, *child_guard.STOP_SIGNALS)}
    signal.signal(signal.SIGINT, signal.default_int_handler)
    for s in child_guard.STOP_SIGNALS:
        signal.signal(s, signal.SIG_DFL)
    yield
    for s, h in old.items():
        signal.signal(s, h)


def _stop_inside_popen(monkeypatch, tmp_path: Path, sig: int, when: list[float]) -> None:
    """Wrap Popen.__init__: after the real one has started the fake and the fake has written
    its process ids, send `sig` to this process, then return. Only the first call (the GPU
    program) is touched."""
    real_init = subprocess.Popen.__init__
    done: list[int] = []

    def init(self, *args, **kwargs):
        real_init(self, *args, **kwargs)
        if done:
            return
        done.append(1)
        end = time.monotonic() + 20
        while not (tmp_path / "pids").exists() and time.monotonic() < end:
            time.sleep(0.01)
        when.append(time.monotonic())
        os.kill(os.getpid(), sig)
        for _ in range(20):  # give the old code every chance to act on it here
            time.sleep(0.005)

    monkeypatch.setattr(subprocess.Popen, "__init__", init)


def _call(module: str, tmp_path: Path, fake: Path):
    """Start the fake through `module` the way its real callers do."""
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/root"),
           "LLM_GPU_LAYERS": "0"}
    model = tmp_path / "model.gguf"
    model.write_bytes(b"GGUF fake")
    if module == "llm_runner":
        from app import llm_runner
        return llm_runner.run(str(fake), model, "hidden test 42", max_tokens=8, seed=1,
                              timeout_s=60, config=llm_runner.config_from_env(env), env=env)
    if module == "gpu_run":
        from app import gpu_run
        (tmp_path / "sysfs").mkdir(exist_ok=True)
        return gpu_run.run([str(fake)], card="card0", sysfs_root=tmp_path / "sysfs",
                           timeout=60, interval=0.2, ambient=env)
    if module == "llm_device_check":
        from app import llm_device_check
        return llm_device_check.check(str(fake), model, env=env, timeout_s=60)
    if module == "hw_inventory":
        from app import hw_inventory
        return hw_inventory._run_capped([str(fake)], env, 60)
    raise AssertionError(module)


# --------------------------------------------------------------- the bug, put exactly there

@linux_only
@pytest.mark.parametrize("module", GROUP_MODULES)
@pytest.mark.parametrize("sig", ["SIGINT", "SIGTERM"])
def test_a_stop_while_the_program_starts_stops_it_and_everything_it_started(
        module, sig, tmp_path, pids, terminal_signals, monkeypatch):
    """Failed on 0.5.297 for all four tools: the fake and its helper kept running."""
    fake = _fake(tmp_path)
    when: list[float] = []
    _stop_inside_popen(monkeypatch, tmp_path, getattr(signal, sig), when)
    result = None
    with child_guard.stop_signals():  # what the worker and gpu_run's command line do
        if module == "gpu_run":  # gpu_run reports a stop instead of raising it
            try:
                result = _call(module, tmp_path, fake)
            except KeyboardInterrupt:  # 0.5.297: "stopped before the test started"
                result = None
        else:
            with pytest.raises(KeyboardInterrupt) as caught:
                _call(module, tmp_path, fake)
            if sig == "SIGTERM":
                assert isinstance(caught.value, child_guard.Stopped)
    assert when, "the stop was never sent"
    pids.extend(int(p) for p in (tmp_path / "pids").read_text().split())
    program, helper = pids
    assert _gone_within(program), f"{module}: the GPU program kept running"
    assert _gone_within(helper), f"{module}: a program the GPU program started kept running"
    if module == "gpu_run":
        assert result is not None, "gpu_run wrote no report although the test had started"
        assert result["run"]["stopped_early"] is True
        assert result["evidence"]["exit_ok"] is False


@linux_only
@pytest.mark.parametrize("module", GROUP_MODULES)
def test_the_handlers_are_the_same_ones_afterwards(module, tmp_path, pids, terminal_signals,
                                                   monkeypatch):
    fake = _fake(tmp_path)
    _stop_inside_popen(monkeypatch, tmp_path, signal.SIGINT, [])
    before = {s: signal.getsignal(s) for s in (signal.SIGINT, *child_guard.STOP_SIGNALS)}
    try:
        _call(module, tmp_path, fake)
    except KeyboardInterrupt:
        pass
    assert {s: signal.getsignal(s) for s in before} == before


@linux_only
@pytest.mark.parametrize("module", ["llm_runner", "hw_inventory"])
def test_an_ignored_ctrl_c_stays_ignored(module, tmp_path, pids, terminal_signals,
                                         monkeypatch):
    """`worker &` in a script starts with Ctrl-C ignored; a Ctrl-C then must not stop the run
    just because it arrived while the program was starting."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    quick = tmp_path / "quick"
    quick.write_text(f"#!{sys.executable}\nimport os\n"
                     f"open({str(tmp_path / 'pids')!r}, 'w').write(f'{{os.getpid()}}')\n"
                     "print('The Salty Gull')\n")
    quick.chmod(0o755)
    _stop_inside_popen(monkeypatch, tmp_path, signal.SIGINT, [])
    out = _call(module, tmp_path, quick)
    text = out if isinstance(out, str) else out[1].decode()
    assert "The Salty Gull" in text
    assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN


@linux_only
def test_a_program_that_cannot_start_still_says_so(tmp_path, terminal_signals):
    """The hold is given back when `Popen` itself fails, and the usual message comes out."""
    from app import llm_runner
    missing = tmp_path / "not-there"
    model = tmp_path / "model.gguf"
    model.write_bytes(b"x")
    env = {"PATH": "/usr/bin:/bin", "LLM_GPU_LAYERS": "0"}
    with pytest.raises(llm_runner.RunError, match="could not start llama-cli"):
        llm_runner.run(str(missing), model, "p", max_tokens=1, seed=1, timeout_s=5,
                       config=llm_runner.config_from_env(env), env=env)
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


# ------------------------------------------------------------------ child_guard.held_stops

def test_held_stops_holds_then_replays_to_the_old_handler(terminal_signals):
    seen: list[int] = []
    signal.signal(signal.SIGTERM, lambda s, f: seen.append(s))
    with child_guard.held_stops():
        os.kill(os.getpid(), signal.SIGTERM)
        for _ in range(10):
            time.sleep(0.001)
        assert seen == []  # held, not acted on
    assert seen == [signal.SIGTERM]


def test_held_stops_replays_ctrl_c_as_a_keyboard_interrupt_after_the_block(terminal_signals):
    reached: list[str] = []
    with pytest.raises(KeyboardInterrupt):
        with child_guard.held_stops():
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(0.01)
            reached.append("end of block")
    assert reached == ["end of block"]
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_held_stops_turns_sigterm_into_stopped_inside_stop_signals(terminal_signals):
    with child_guard.stop_signals():
        with pytest.raises(child_guard.Stopped) as caught:
            with child_guard.held_stops():
                os.kill(os.getpid(), signal.SIGTERM)
                time.sleep(0.01)
    assert caught.value.signum == signal.SIGTERM


def test_held_stops_replays_each_signal_once_even_if_sent_twice(terminal_signals):
    seen: list[int] = []
    signal.signal(signal.SIGTERM, lambda s, f: seen.append(s))
    with child_guard.held_stops():
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(0.01)
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(0.01)
    assert seen == [signal.SIGTERM]


def test_held_stops_leaves_ignored_and_default_signals_alone(terminal_signals):
    """Only Python handlers are held. An ignored signal stays ignored; one the system acts on
    directly (SIG_DFL) behaves exactly as without the hold."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    with child_guard.held_stops():
        assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
        assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL
        os.kill(os.getpid(), signal.SIGINT)  # ignored: nothing happens
        time.sleep(0.01)
    assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN


def test_held_stops_gives_handlers_back_when_the_block_raises(terminal_signals):
    before = {s: signal.getsignal(s) for s in (signal.SIGINT, *child_guard.STOP_SIGNALS)}
    with pytest.raises(OSError):
        with child_guard.held_stops():
            raise OSError("could not start")
    assert {s: signal.getsignal(s) for s in before} == before


def test_held_stops_a_held_stop_wins_over_an_error_in_the_block(terminal_signals):
    with pytest.raises(KeyboardInterrupt):
        with child_guard.held_stops():
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(0.01)
            raise OSError("could not start")


def test_held_stops_does_nothing_outside_the_main_thread(terminal_signals):
    out: list[object] = []

    def run() -> None:
        try:
            with child_guard.held_stops():
                out.append(signal.getsignal(signal.SIGINT))
        except Exception as exc:  # noqa: BLE001 - the test reports it
            out.append(exc)

    t = threading.Thread(target=run)
    t.start()
    t.join(5)
    assert out == [signal.default_int_handler]


@pytest.mark.parametrize("other_thread", [False, True])
def test_held_stops_a_stop_during_the_handover_is_not_lost(terminal_signals, monkeypatch,
                                                           other_thread):
    """A stop arriving while the handlers are being put back (one already back, the next
    not yet) must neither be lost nor leave a holding handler installed. With another thread
    alive the kernel may hand the signal to that thread; Python still runs the handler on
    the main thread. (A first version blocked the signals in this thread only: it passed on
    its own and failed in the full suite, where other tests' threads were alive.)"""
    if other_thread:
        quit_ = threading.Event()
        t = threading.Thread(target=quit_.wait, daemon=True)
        t.start()
    seen: list[int] = []

    def record(s, _f):
        seen.append(s)

    for s in child_guard.STOP_SIGNALS:  # all three held, so there is a "half-way"
        signal.signal(s, record)
    real_signal = signal.signal
    calls: list[int] = []

    def signal_then_stop(sig, handler):
        result = real_signal(sig, handler)
        calls.append(sig)
        if len(calls) == len(child_guard.HELD_SIGNALS) + 1:  # the first one put back
            os.kill(os.getpid(), signal.SIGINT)
            for _ in range(10):  # every chance to act on it right here
                time.sleep(0.001)
        return result

    monkeypatch.setattr(child_guard.signal, "signal", signal_then_stop)
    with pytest.raises(KeyboardInterrupt):
        with child_guard.held_stops():
            pass
    monkeypatch.undo()
    if other_thread:
        quit_.set()
        t.join(5)
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
    for s in child_guard.STOP_SIGNALS:
        assert signal.getsignal(s) is record
    assert seen == []


def test_a_handler_that_could_not_be_put_back_passes_its_signal_on(terminal_signals,
                                                                   monkeypatch):
    """If putting one back keeps failing, the error comes out, and the `hold` left behind
    behaves like the old handler: the next SIGTERM reaches it and puts it back."""
    seen: list[int] = []

    def record(s, _f):
        seen.append(s)

    signal.signal(signal.SIGTERM, record)
    real_signal = signal.signal
    tries: list[int] = []

    def refuse_sigterm_back(sig, handler):
        if sig == signal.SIGTERM and handler is record:
            tries.append(1)
            raise RuntimeError("cannot put it back")
        return real_signal(sig, handler)

    monkeypatch.setattr(child_guard.signal, "signal", refuse_sigterm_back)
    with pytest.raises(RuntimeError):
        with child_guard.held_stops():
            pass
    monkeypatch.undo()
    assert len(tries) == 16  # a bounded number of tries, never a hang
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler  # the others went back
    assert signal.getsignal(signal.SIGTERM) is not record
    os.kill(os.getpid(), signal.SIGTERM)
    for _ in range(10):
        time.sleep(0.001)
    assert seen == [signal.SIGTERM]
    assert signal.getsignal(signal.SIGTERM) is record


# ------------------------------------------------------------------------------ tripwire

def _popen_calls_outside_held_stops(source: str) -> list[int]:
    """Line numbers of `subprocess.Popen(...)` calls not inside `with child_guard.held_stops()`."""
    tree = ast.parse(source)
    bad: list[int] = []

    def walk(node: ast.AST, held: bool) -> None:
        if isinstance(node, ast.With):
            held = held or any(
                isinstance(i.context_expr, ast.Call)
                and ast.unparse(i.context_expr.func) == "child_guard.held_stops"
                for i in node.items)
        if (isinstance(node, ast.Call) and ast.unparse(node.func) == "subprocess.Popen"
                and not held):
            bad.append(node.lineno)
        for child in ast.iter_child_nodes(node):
            walk(child, held)

    walk(tree, False)
    return bad


@pytest.mark.parametrize("module", GROUP_MODULES)
def test_every_process_group_start_is_inside_the_hold(module):
    """A new `Popen` in these modules must not reopen the gap (a cheap tripwire)."""
    source = (PROTOTYPE / "app" / f"{module}.py").read_text()
    assert "subprocess.Popen(" in source
    assert _popen_calls_outside_held_stops(source) == []


def test_the_tripwire_covers_every_module_that_starts_a_process_group():
    starters = sorted(p.stem for p in (PROTOTYPE / "app").glob("*.py")
                      if "start_new_session=True" in p.read_text())
    assert starters == sorted(GROUP_MODULES)


def test_the_tripwire_itself_sees_a_bare_popen():
    assert _popen_calls_outside_held_stops("import subprocess\nsubprocess.Popen(['x'])\n") == [2]
    assert _popen_calls_outside_held_stops(
        "with child_guard.held_stops():\n    p = subprocess.Popen(['x'])\n") == []
