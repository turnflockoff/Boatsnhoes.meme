"""`kaggle-timeouts-v1` (notebook v9): every time limit in the Kaggle notebook is a real limit.

Code audit, hundred-and-twenty-sixth pass. Found on notebook v8 (0.5.220):

* `sh()` ran `subprocess.run(cmd, shell=True, timeout=...)`. On a timeout Python kills the
  *shell* only. Whatever the shell started (the other side of `pytest | tail`, make's
  compilers under `cmake --build`, git's download helper after `git init &&`) kept running:
  a hung build kept the CPUs busy through the next cells, an orphaned llama-cli could keep
  the card during llama-bench, and a second Run All's `rm -rf build` raced it. What the
  command had printed so far was thrown away.
* Output that isn't UTF-8 (one stray byte from a compiler or a model) raised
  UnicodeDecodeError and failed the whole step.
* Cell 6 asked `nvidia-smi` (three times) and `nvcc` with no time limit at all. nvidia-smi
  is known to hang when a driver is stuck; Run All would sit there until Kaggle's session
  limit, spending the owner's weekly GPU hours. No card gave `IndexError: list index out of
  range` instead of a way forward.
* Cell 1 and cell 7 used `urlopen(timeout=...)`, which (as found in the site checker,
  0.5.218, and the vulnerability check, 0.5.220) limits each read, not the whole answer.
  Cell 7 then put the sha256 from Hugging Face's answer straight into a shell command, read
  the answer with no size limit, and a missing file gave `StopIteration` with no message.

Each test runs the real notebook code in a fresh interpreter, with stand-ins on PATH.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from tests.test_kaggle_notebook import (
    HF_LISTING, WORKDIR, _code_cells, _llama_pin, _run_build_cell, _run_cell, _setup_block,
    _step_cell,
)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")


def _setup(tmp_path: Path) -> str:
    return _setup_block(_code_cells()[0]).replace(WORKDIR, str(tmp_path / "working"))


def _run(code: str, tmp_path: Path, timeout: float = 60, env: dict | None = None):
    return subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                          timeout=timeout, cwd=tmp_path,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), **(env or {})})


def _alive(marker: str) -> list[int]:
    """Process ids whose command line holds `marker` (from /proc, no pgrep needed)."""
    found = []
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
                state = next((l for l in (d / "status").read_text().splitlines()
                              if l.startswith("State:")), "")
            except OSError:
                continue
            if marker in cmd and "zombie" not in state and str(os.getpid()) != d.name:
                found.append(int(d.name))
    return found


@pytest.fixture
def marker():
    """A unique `sleep` length, so the test finds only its own processes; all killed after."""
    secs = 3000 + uuid.uuid4().int % 5000
    yield f"sleep {secs}", secs
    for pid in _alive(f"sleep {secs}"):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


@pytest.mark.parametrize("shape", [
    "{s} | cat",                       # pytest ... | tail -15
    "true && {s}",                     # git init -q ... && git fetch ...
    "sh -c '{s} & {s}; wait'",         # make with compilers under it
    "echo started; ({s} &); {s}",      # something left in the background
])
def test_a_timed_out_command_stops_everything_it_started(tmp_path, marker, shape):
    sleep, secs = marker
    cmd = shape.format(s=sleep)
    code = _setup(tmp_path) + f"""
import time
t = time.time()
try:
    sh({cmd!r}, timeout=1)
    print("NO ERROR")
except BaseException as e:
    print("RAISED", type(e).__name__, "|", e)
print("SECONDS", round(time.time() - t, 1))
"""
    p = _run(code, tmp_path)
    assert "RAISED TimeoutError" in p.stdout, p.stdout + p.stderr
    assert float(p.stdout.split("SECONDS")[1]) < 10
    time.sleep(0.3)
    assert _alive(sleep) == [], f"left running after the time limit: {cmd}"


def test_a_timed_out_command_shows_what_it_said_and_its_limit(tmp_path, marker):
    sleep, _ = marker
    code = _setup(tmp_path) + f"""
try:
    sh("echo cmake got this far; {sleep} | cat", timeout=1)
except TimeoutError as e:
    print("MESSAGE", e)
"""
    p = _run(code, tmp_path)
    assert "cmake got this far" in p.stdout.split("MESSAGE")[0]
    msg = p.stdout.split("MESSAGE")[1]
    assert "1 s" in msg and "time limit" in msg and "everything it started" in msg


def test_a_timed_out_step_is_written_into_the_results_and_run_all_goes_on(tmp_path, marker):
    sleep, _ = marker
    code = _setup(tmp_path) + f"""
with step('tests'):
    sh("{sleep} | cat", timeout=1)
print("NEXT CELL RUNS")
"""
    p = _run(code, tmp_path)
    assert "NEXT CELL RUNS" in p.stdout, p.stderr
    saved = json.loads((tmp_path / "working" / "results-summary.json").read_text())
    assert saved["tests"].startswith("FAILED: TimeoutError: stopped after 1 s")


def test_a_command_that_escaped_its_group_cannot_hold_the_cell(tmp_path, marker):
    # A process that made itself a new session (or one stuck in the kernel, as a wedged
    # nvidia-smi can be) can't be stopped from here. The cell still goes on after a short
    # grace, instead of waiting for its output pipe to close.
    sleep, _ = marker
    code = _setup(tmp_path) + f"""
import time
t = time.time()
try:
    sh("setsid {sleep}", timeout=1)
except TimeoutError as e:
    print("RAISED")
print("SECONDS", round(time.time() - t, 1))
"""
    p = _run(code, tmp_path)
    assert "RAISED" in p.stdout, p.stdout + p.stderr
    assert float(p.stdout.split("SECONDS")[1]) < 15


# A Jupyter kernel always has Python's Ctrl-C handler. A Python started with SIGINT ignored
# (as `pytest ... &` from a script is: POSIX shells start background jobs that way) keeps it
# ignored and passes that on to every program it starts, so without this line the Stop below
# was ignored and the test waited out its 60 s limit (`kaggle-stop-v1`, 0.5.296).
_JUPYTER_CTRL_C = "signal.signal(signal.SIGINT, signal.default_int_handler)\n"


def test_a_manual_stop_also_stops_what_the_command_started(tmp_path, marker):
    sleep, _ = marker
    code = _setup(tmp_path) + f"""
import signal, threading, os
{_JUPYTER_CTRL_C}threading.Timer(1.0, lambda: os.kill(os.getpid(), signal.SIGINT)).start()
try:
    sh("{sleep} | cat", timeout=600)
except KeyboardInterrupt:
    print("STOPPED BY HAND")
"""
    p = _run(code, tmp_path)
    assert "STOPPED BY HAND" in p.stdout, p.stdout + p.stderr
    time.sleep(0.3)
    assert _alive(sleep) == []


# `kaggle-stop-v1` (0.5.296). Found on 0.5.295 by sending the Ctrl-C at 300 random moments
# in the first 4 ms of `sh()`: 21 times (89 with the CPUs busy) it landed while `subprocess.Popen` was still starting
# the command, after the shell had started but before `sh()` had its handle, so the
# KeyboardInterrupt left `sh()` with nothing to stop, and `sleep | cat` kept running. On
# Kaggle that is a build or a llama-cli left holding the CPUs or the card after a Stop. The
# stop is now held until the command has started, then honoured with everything it started.
# These tests put the Ctrl-C exactly inside that window instead of hoping a timer hits it.
_STOP_INSIDE_POPEN = """
import subprocess, signal, os
""" + _JUPYTER_CTRL_C + """
_real_init = subprocess.Popen.__init__
def _init(self, *a, **k):
    _real_init(self, *a, **k)            # the command has started ...
    os.kill(os.getpid(), signal.SIGINT)  # ... and the Stop arrives before Popen returns
    for _ in range(1000):
        pass
subprocess.Popen.__init__ = _init
"""


def test_a_stop_while_the_command_is_starting_still_stops_everything(tmp_path, marker):
    sleep, _ = marker
    code = _setup(tmp_path) + _STOP_INSIDE_POPEN + f"""
try:
    sh("{sleep} | cat", timeout=600)
    print("NOT STOPPED")
except KeyboardInterrupt:
    print("STOPPED BY HAND")
"""
    p = _run(code, tmp_path)
    assert "STOPPED BY HAND" in p.stdout, p.stdout + p.stderr
    time.sleep(0.3)
    assert _alive(sleep) == [], "a Stop while the command was starting left it running"


def test_a_stop_while_starting_inside_a_step_is_not_written_as_a_failure(tmp_path, marker):
    # A Stop is the owner's choice, not a failed step: it must still stop Run All.
    sleep, _ = marker
    code = _setup(tmp_path) + _STOP_INSIDE_POPEN + f"""
try:
    with step('tests'):
        sh("{sleep} | cat", timeout=600)
    print("NEXT CELL RUNS")
except KeyboardInterrupt:
    print("STOPPED BY HAND")
"""
    p = _run(code, tmp_path)
    assert "STOPPED BY HAND" in p.stdout and "NEXT CELL RUNS" not in p.stdout, p.stdout + p.stderr
    time.sleep(0.3)
    assert _alive(sleep) == []
    saved = json.loads((tmp_path / "working" / "results-summary.json").read_text())
    assert "tests" not in saved


def test_the_ctrl_c_handler_is_given_back_after_every_command(tmp_path):
    # Holding the Stop swaps the Ctrl-C handler for a moment; it must always be put back,
    # after a normal command, a failed start and a timed-out one alike.
    code = _setup(tmp_path) + """
import signal
before = signal.getsignal(signal.SIGINT)
sh("true", timeout=10)
same_after_ok = signal.getsignal(signal.SIGINT) is before
try:
    sh("true", timeout=10, env={"BAD\\0NAME": "x"})   # Popen itself refuses this
except ValueError:
    pass
same_after_refused = signal.getsignal(signal.SIGINT) is before
try:
    sh("sleep 5", timeout=0.2)
except TimeoutError:
    pass
print("SAME", same_after_ok, same_after_refused, signal.getsignal(signal.SIGINT) is before)
"""
    p = _run(code, tmp_path)
    assert "SAME True True True" in p.stdout, p.stdout + p.stderr


def test_sh_still_works_where_it_cannot_hold_the_stop(tmp_path):
    # Only the main thread may swap the Ctrl-C handler; from another thread sh() runs as before.
    code = _setup(tmp_path) + """
import threading
box = {}
def run():
    box["r"] = sh("echo from a thread", timeout=10)
t = threading.Thread(target=run); t.start(); t.join(20)
print("RESULT", box.get("r"))
"""
    p = _run(code, tmp_path)
    assert "RESULT (0, 'from a thread')" in p.stdout, p.stdout + p.stderr


# `kaggle-stop-v2` (0.5.297): two gaps `kaggle-stop-v1` left. On 0.5.296 the Ctrl-C handler
# was put back in a `finally` *outside* the `try` that ends the command's group, so a Stop
# landing just after it came back (before that `try` began) still left `sleep | cat` running;
# and a held Stop always raised KeyboardInterrupt, even where Ctrl-C was set to be ignored.
# Now the handler is put back inside that `try` and the held Stop is replayed to whatever
# handler was there (`signal.raise_signal`), so it does exactly what it would have done.


def test_a_stop_right_after_the_handler_comes_back_still_stops_everything(tmp_path, marker):
    # Sent from inside the handler swap, the instant sh() puts the kernel's handler back.
    sleep, _ = marker
    code = _setup(tmp_path) + f"""
import signal
def kernels_handler(signum, frame):
    raise KeyboardInterrupt
signal.signal(signal.SIGINT, kernels_handler)
_real_signal = signal.signal
def _spy(sig, handler):
    old = _real_signal(sig, handler)
    if handler is kernels_handler:      # sh() putting the kernel's handler back
        signal.raise_signal(signal.SIGINT)
    return old
signal.signal = _spy
try:
    sh("{sleep} | cat", timeout=600)
    print("NOT STOPPED")
except KeyboardInterrupt:
    print("STOPPED BY HAND")
"""
    p = _run(code, tmp_path, timeout=30)
    assert "STOPPED BY HAND" in p.stdout, p.stdout + p.stderr
    time.sleep(0.3)
    assert _alive(sleep) == [], "a Stop just after the handler came back left the command running"


def test_an_ignored_ctrl_c_while_starting_stays_ignored(tmp_path):
    code = _setup(tmp_path) + _STOP_INSIDE_POPEN + """
signal.signal(signal.SIGINT, signal.SIG_IGN)
rc, out = sh("echo ran", timeout=30)
print("RC", rc, out, signal.getsignal(signal.SIGINT) is signal.SIG_IGN)
"""
    p = _run(code, tmp_path, timeout=30)
    assert "RC 0 ran True" in p.stdout, p.stdout + p.stderr


def test_the_ctrl_c_handler_is_given_back_after_a_stop_too(tmp_path, marker):
    sleep, _ = marker
    code = _setup(tmp_path) + _STOP_INSIDE_POPEN + f"""
def kernels_handler(signum, frame):
    raise KeyboardInterrupt
signal.signal(signal.SIGINT, kernels_handler)
try:
    sh("{sleep} | cat", timeout=600)
except KeyboardInterrupt:
    print("STOPPED BY HAND")
print("HANDLER KEPT", signal.getsignal(signal.SIGINT) is kernels_handler)
"""
    p = _run(code, tmp_path, timeout=30)
    assert "STOPPED BY HAND" in p.stdout and "HANDLER KEPT True" in p.stdout, p.stdout + p.stderr


def test_output_that_is_not_utf8_does_not_fail_the_step(tmp_path):
    code = _setup(tmp_path) + r"""
rc, out = sh(r"printf 'built \377\376 ok\n'; printf 'warn \351\n' >&2", timeout=30)
print("RC", rc, "TAIL", out)
"""
    p = _run(code, tmp_path)
    assert "RC 0" in p.stdout, p.stderr
    assert "built" in p.stdout and "ok" in p.stdout and "warn" in p.stdout


def test_a_normal_command_works_as_before(tmp_path):
    code = _setup(tmp_path) + r"""
rc, out = sh("echo one; echo two; echo err >&2; exit 3", timeout=30, tail=2)
print("RESULT", json.dumps([rc, out]))
"""
    p = _run(code, tmp_path)
    rc, out = json.loads(p.stdout.split("RESULT")[1])
    assert rc == 3 and out == "two\nerr"   # stdout, then stderr, last `tail` lines


# --- cell 6: nvidia-smi and nvcc ------------------------------------------------------------


def test_no_cell_runs_a_program_without_a_time_limit():
    # Every program goes through sh() (own process group, time limit), and every web request
    # through get() (limit on the whole answer). Only the setup block itself calls them.
    for src in _code_cells():
        setup = _setup_block(src)
        body = src.replace(setup, "")
        for raw in ("subprocess.run(", "subprocess.Popen(", "subprocess.check_output(",
                    "os.system(", "urllib.request.urlopen(", "urlopen("):
            assert raw not in body, f"{raw} outside the setup block:\n{body[:200]}"
        assert "subprocess.Popen(" in setup and "start_new_session=True" in setup
        assert "os.killpg(" in setup


def test_a_hung_nvidia_smi_fails_the_build_step_instead_of_holding_run_all(tmp_path, monkeypatch):
    import tests.test_kaggle_notebook as nbt
    assert "SMI_LIMIT = 60" in _step_cell("llama_build")
    real = nbt._build_cell
    monkeypatch.setattr(nbt, "_build_cell", lambda: real().replace("SMI_LIMIT = 60", "SMI_LIMIT = 1"))
    tag, commit = _llama_pin()
    hang = '#!/bin/sh\nexec sleep 3333\n'
    t = time.time()
    saved, calls, _ = _run_build_cell(tmp_path, fetched=commit, smi=hang)
    assert time.time() - t < 30
    assert saved["llama_build"].startswith("FAILED: TimeoutError: stopped after 1 s")
    assert not any(c.startswith("cmake -B ") for c in calls)


def test_no_card_says_how_to_turn_the_gpu_on(tmp_path):
    tag, commit = _llama_pin()
    for smi in ('#!/bin/sh\necho "NVIDIA-SMI has failed because it could not communicate with the NVIDIA driver" >&2\nexit 9\n',
                '#!/bin/sh\nexit 0\n', '#!/bin/sh\necho "N/A"\n'):
        work = tmp_path / str(abs(hash(smi)))
        work.mkdir()
        saved, calls, _ = _run_build_cell(work, fetched=commit, smi=smi)
        assert saved["llama_build"].startswith("FAILED: RuntimeError: nvidia-smi named no compute capability")
        assert "GPU T4 x2" in saved["llama_build"]
        assert not any(c.startswith("cmake -B ") for c in calls)


def test_two_cards_build_for_the_first_cards_capability(tmp_path):
    tag, commit = _llama_pin()
    saved, calls, _ = _run_build_cell(tmp_path, fetched=commit, cmake_builds=True,
                                      smi='#!/bin/sh\necho 7.5\necho 7.5\n')
    assert saved["llama_build"].startswith("ok (CUDA arch 75")
    assert all("-DCMAKE_CUDA_ARCHITECTURES=75 " in c for c in calls if c.startswith("cmake -B "))


# --- cell 7 and cell 1: answers from the web ---------------------------------------------------

GOOD_SHA = "ab" * 32


def _listing(entries, raw: bytes | None = None, delay_each: float | None = None,
             body_expr: str | None = None) -> str:
    """Code that replaces urlopen with a stand-in answering `entries` (as JSON), `raw` bytes,
    or the bytes the Python expression `body_expr` makes (for answers too big for a command
    line); `delay_each` sends one byte per that many seconds."""
    body = body_expr or repr(raw if raw is not None else json.dumps(entries).encode())
    reader = "io.BytesIO(%s)" % body
    if delay_each is not None:
        reader = "_Drip(%s, %r)" % (body, delay_each)
    return ("import io, time as _t, urllib.request as _u\n"
            "class _Drip:\n"
            "    def __init__(self, body, gap): self.body, self.gap = body, gap\n"
            "    def __enter__(self): return self\n"
            "    def __exit__(self, *a): return False\n"
            "    def read(self, n=-1):\n"
            "        out = b''\n"
            "        for b in self.body[: n if n >= 0 else None]:\n"
            "            _t.sleep(self.gap); out += bytes([b])\n"
            "        return out\n"
            f"_u.urlopen = lambda *a, **k: {reader}\n")


def _model_cell(tmp_path: Path, prefix: str, limit: int | None = None):
    import tests.test_kaggle_notebook as nbt
    if limit is not None:
        real = nbt._step_cell
        nbt_step = lambda key: real(key).replace("limit=60", f"limit={limit}")  # noqa: E731
        orig, nbt._step_cell = nbt._step_cell, nbt_step
        try:
            return _run_cell("model", tmp_path, prefix=prefix)
        finally:
            nbt._step_cell = orig
    return _run_cell("model", tmp_path, prefix=prefix)


ENTRY = {"path": "Qwen2.5-0.5B-Instruct-Q4_K_M.gguf", "lfs": {"oid": GOOD_SHA}}


def test_the_model_list_is_read_as_before(tmp_path):
    out, calls, _ = _model_cell(tmp_path, _listing([{"path": "README.md"}, ENTRY]))
    assert out["model"] == "downloaded, hash matched, pinned"
    assert [c for c in calls if "model_registry download" in c][0].endswith("--expect-sha256 " + GOOD_SHA)


def test_a_dripping_model_list_is_given_up_on_at_the_whole_answer_limit(tmp_path):
    assert "limit=60" in _step_cell("model")
    t = time.time()
    out, calls, _ = _model_cell(tmp_path, _listing([ENTRY], delay_each=0.05), limit=1)
    assert time.time() - t < 20
    assert out["model"].startswith("FAILED: TimeoutError:") and "within 1 s" in out["model"]
    assert not any("model_registry" in c for c in calls)


@pytest.mark.parametrize("oid", [
    GOOD_SHA + "; touch PWNED", "$(touch PWNED)", GOOD_SHA[:63], GOOD_SHA.upper(), 12345, None,
])
def test_a_hash_that_is_not_a_sha256_never_reaches_the_shell(tmp_path, oid):
    out, calls, work = _model_cell(tmp_path, _listing([{"path": ENTRY["path"], "lfs": {"oid": oid}}]))
    assert out["model"].startswith("FAILED: ValueError:") and "not a sha256" in out["model"]
    assert not any("model_registry" in c for c in calls)
    assert not (tmp_path / "PWNED").exists() and not (work / "bnh" / "prototype" / "PWNED").exists()


@pytest.mark.parametrize("entries, says", [
    ([{"path": "README.md"}], "isn't in Hugging Face's file list"),
    ([ENTRY, ENTRY], "twice"),
    ({"path": ENTRY["path"]}, "not a list"),
    ([{"path": ENTRY["path"], "lfs": "x"}], "not a sha256"),
    ([{"path": ENTRY["path"]}], "not a sha256"),
])
def test_an_odd_model_list_says_what_was_wrong(tmp_path, entries, says):
    out, calls, _ = _model_cell(tmp_path, _listing(entries))
    assert out["model"].startswith("FAILED: ValueError:") and says in out["model"], out["model"]
    assert not any("model_registry" in c for c in calls)


def test_a_huge_model_list_is_not_read(tmp_path):
    out, calls, _ = _model_cell(tmp_path, _listing(None, body_expr='b"[" + b" " * 2_100_000 + b"]"'))
    assert out["model"].startswith("FAILED: ValueError:") and "over 2 MB" in out["model"]


def test_the_internet_check_has_a_whole_answer_limit(tmp_path):
    cell = _code_cells()[0]
    assert 'get("https://github.com", limit=30' in cell
    code = _listing(None, raw=b"<html>" * 10, delay_each=0.2) + cell.replace(WORKDIR, str(tmp_path / "working")).replace(
        'get("https://github.com", limit=30', 'get("https://github.com", limit=1')
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "nvidia-smi").write_text("#!/bin/sh\necho 'Tesla T4, 15360 MiB, 560.35.03, 7.5'\n")
    (fake / "nvidia-smi").chmod(0o755)
    t = time.time()
    p = _run(code, tmp_path, env={"PATH": f"{fake}:/usr/bin:/bin"})
    assert p.returncode == 0, p.stderr
    assert time.time() - t < 20
    saved = json.loads((tmp_path / "working" / "results-summary.json").read_text())
    assert saved["internet"].startswith("OFF")
    assert saved["gpu"] == ["Tesla T4, 15360 MiB, 560.35.03, 7.5"]


def test_a_hung_nvidia_smi_header_call_is_also_limited(tmp_path, monkeypatch):
    # The capability answer comes back, then plain `nvidia-smi` (for the driver's CUDA
    # version) hangs; and every nvidia-smi or nvcc call in the cell uses the same short limit.
    import re

    import tests.test_kaggle_notebook as nbt
    cell = _step_cell("llama_build")
    for call in re.findall(r'sh\(f?"[^"]*(?:nvidia-smi|nvcc)[^"]*"[^)]*\)', cell):
        assert "timeout=SMI_LIMIT" in call, call
    real = nbt._build_cell
    monkeypatch.setattr(nbt, "_build_cell", lambda: real().replace("SMI_LIMIT = 60", "SMI_LIMIT = 1"))
    tag, commit = _llama_pin()
    t = time.time()
    saved, calls, _ = _run_build_cell(
        tmp_path, fetched=commit, smi='#!/bin/sh\n[ -n "$1" ] && { echo 7.5; exit 0; }\nexec sleep 3334\n')
    assert time.time() - t < 30
    assert saved["llama_build"].startswith("FAILED: TimeoutError: stopped after 1 s")
    assert "nvidia-smi" in saved["llama_build"]


def _refusing(error: str) -> str:
    return ("import urllib.request as _u, urllib.error as _e\n"
            "def _refuse(*a, **k):\n"
            f"    raise {error}\n"
            "_u.urlopen = _refuse\n")


def test_a_failed_model_list_request_is_failed_with_its_reason(tmp_path):
    out, calls, _ = _model_cell(tmp_path, _refusing('_e.URLError("Name or service not known")'))
    assert out["model"].startswith("FAILED: URLError:") and "Name or service" in out["model"]
    assert not any("model_registry" in c for c in calls)


def test_no_internet_is_reported_as_off(tmp_path):
    cell = _code_cells()[0].replace(WORKDIR, str(tmp_path / "working"))
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "nvidia-smi").write_text("#!/bin/sh\necho 'Tesla T4, 15360 MiB, 560.35.03, 7.5'\n")
    (fake / "nvidia-smi").chmod(0o755)
    p = _run(_refusing('_e.URLError("Network is unreachable")') + cell, tmp_path,
             env={"PATH": f"{fake}:/usr/bin:/bin"})
    assert p.returncode == 0, p.stderr
    saved = json.loads((tmp_path / "working" / "results-summary.json").read_text())
    assert saved["internet"].startswith("OFF")
