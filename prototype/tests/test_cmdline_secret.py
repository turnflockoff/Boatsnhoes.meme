"""Secrets never go on a command line (`cmdline-secret-v1`, code audit ninety-second pass).

Every account on a Linux machine can read every running program's command line (`ps`,
/proc/<pid>/cmdline), for as long as the program runs. Shown on 0.5.166 on this cloud
machine, with the Quick start's own commands and a coordinator that never answers:

    runuser -u nobody -- ps -eo user,pid,args
    root  824 python demo_worker.py ... --enrollment-code bnhe_SECRET-ONE-TIME-CODE ...
    root  825 curl -s ... -H X-Operator-Token: op_SECRET-OPERATOR-TOKEN

A one-time code works once: whoever sends it first gets the rig's place (and the owner
label it was made for). The worker shows it while it first fetches the coordinator key,
and for its whole run after that. The operator token is the master key; curl shows it for
as long as the request takes.

Now the worker refuses the code typed after `--enrollment-code` before it sends anything;
the code comes from BNH_ENROLLMENT_CODE (the environment or `.env`; only this account and
root can read a process's environment) or from standard input (`--enrollment-code -`,
asked for without echo on a terminal, and only when the rig has no key yet). The docs
pipe the token into curl (`printf ... | curl -H @-`; `printf` is part of the shell, so the
token is never a program's argument), and a scan keeps any doc from putting a secret on a
command line again.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

import demo_worker
from tests.test_first_contact import CODE, REAL_CLIENT, WORKER_KEY, FakeCoordinator

PROTOTYPE = Path(__file__).resolve().parents[1]
REPO = PROTOTYPE.parent
URL = "http://127.0.0.1:8000"


def run_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *argv: str,
               env_code: str | None = None, stdin: object = None,
               saved_key: bool = False) -> tuple[FakeCoordinator, str]:
    """demo_worker.main() against a fake local coordinator; returns it and all output."""
    from app.signing import ManifestSigner
    fake = FakeCoordinator(ManifestSigner.load_or_create(tmp_path / "real.key"))
    monkeypatch.setattr(demo_worker.httpx, "Client", lambda **kw: REAL_CLIENT(
        transport=httpx.MockTransport(fake.handler), **kw))
    monkeypatch.setattr(demo_worker, "pause", lambda s: None)
    for name in ("BNH_COORDINATOR_KEY", "BNH_HANDOVER_KEY", "BNH_ENROLLMENT_CODE"):
        monkeypatch.delenv(name, raising=False)
    if env_code is not None:
        monkeypatch.setenv("BNH_ENROLLMENT_CODE", env_code)
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", stdin)
    work = tmp_path / "rig"
    work.mkdir(mode=0o700)
    monkeypatch.chdir(work)
    if saved_key:
        (work / "data").mkdir(mode=0o700)
        demo_worker.save_key(work / "data" / "worker-rig-1.key", WORKER_KEY, "worker key")
    out: list[str] = []
    monkeypatch.setattr("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a))))
    try:
        demo_worker.main(["--url", URL, "--worker-id", "rig-1", "--once", *argv])
    except SystemExit as stop:
        out.append(str(stop.code))
    return fake, "\n".join(out)


def registrations(fake: FakeCoordinator) -> list[bytes]:
    return [body for path, body in fake.requests if path == "/v1/workers/register"]


# --- the code typed on the command line ---------------------------------------------------

@pytest.mark.parametrize("argv", [("--enrollment-code", CODE), (f"--enrollment-code={CODE}",)])
def test_the_code_typed_on_the_command_line_is_refused_before_anything_is_sent(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: tuple[str, ...]) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, *argv)
    assert fake.requests == [], "nothing sent, not even the key request"
    assert demo_worker.CMDLINE_SECRET_RULE in out
    assert "BNH_ENROLLMENT_CODE=<code>" in out and "--enrollment-code -" in out
    assert CODE not in out, "the refusal never repeats the code"
    assert not (tmp_path / "rig" / "data").exists(), "nothing saved either"


def test_refused_even_when_the_rig_already_has_a_key(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The code was already shown by the time the worker starts, key or no key: the habit
    is what's refused, so a cron line can't keep a fresh code in `ps` for months."""
    fake, out = run_worker(tmp_path, monkeypatch, "--enrollment-code", CODE, saved_key=True)
    assert fake.requests == []
    assert demo_worker.CMDLINE_SECRET_RULE in out


def test_help_says_never_the_code_itself() -> None:
    proc = subprocess.run([sys.executable, str(PROTOTYPE / "demo_worker.py"), "--help"],
                          cwd=PROTOTYPE, capture_output=True, text=True, timeout=60,
                          check=False)
    assert proc.returncode == 0, proc.stderr
    text = " ".join(proc.stdout.split())
    assert "--enrollment-code -" in text and "Never the code itself" in text
    assert "BNH_ENROLLMENT_CODE" in text and "cmdline-secret-v1" in text


# --- the safe ways -------------------------------------------------------------------------

def test_the_code_from_the_environment_enrolls(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, env_code=f"  {CODE}\n")
    assert [CODE.encode() in body for body in registrations(fake)] == [True]
    assert "No queued jobs." in out
    assert (tmp_path / "rig" / "data" / "worker-rig-1.key").read_text().strip() == WORKER_KEY


def test_dash_reads_the_code_from_standard_input(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, "--enrollment-code", "-",
                           stdin=io.StringIO(CODE + "\nleft for someone else\n"))
    assert [CODE.encode() in body for body in registrations(fake)] == [True]
    assert b"someone else" not in b"".join(registrations(fake)), "one line only"
    assert "No queued jobs." in out


def test_dash_beats_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = "bnhe_" + "E" * 43
    fake, _ = run_worker(tmp_path, monkeypatch, "--enrollment-code", "-", env_code=other,
                         stdin=io.StringIO(CODE + "\n"))
    bodies = registrations(fake)
    assert len(bodies) == 1 and CODE.encode() in bodies[0] and other.encode() not in bodies[0]


class NeverRead(io.StringIO):
    def readline(self, *a: object) -> str:  # type: ignore[override]
        raise AssertionError("standard input was read")

    def isatty(self) -> bool:
        raise AssertionError("standard input was looked at")


def test_dash_is_not_read_when_the_rig_has_a_key(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, "--enrollment-code", "-", stdin=NeverRead(),
                           saved_key=True)
    bodies = registrations(fake)
    assert len(bodies) == 1 and b"enrollment_code" not in bodies[0]
    assert "No queued jobs." in out


@pytest.mark.parametrize("text, words", [("", "got no code"), ("   \n", "got no code"),
                                         ("x" * 201 + "\n", "longer than 200")])
def test_dash_with_nothing_usable_stops_without_registering(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, words: str) -> None:
    fake, out = run_worker(tmp_path, monkeypatch, "--enrollment-code", "-",
                           stdin=io.StringIO(text))
    assert registrations(fake) == []
    assert words in out
    assert "x" * 50 not in out, "what was typed is never echoed"


def test_dash_on_a_terminal_asks_without_echo(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    asked: list[str] = []
    import getpass
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": asked.append(prompt) or CODE)
    fake, _ = run_worker(tmp_path, monkeypatch, "--enrollment-code", "-", stdin=Terminal())
    assert asked == ["One-time enrollment code (not shown): "]
    assert [CODE.encode() in body for body in registrations(fake)] == [True]


def test_no_code_at_all_names_the_safe_ways(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake, out = run_worker(tmp_path, monkeypatch)
    assert registrations(fake) == []
    assert "BNH_ENROLLMENT_CODE=<code>" in out and "--enrollment-code -" in out
    assert "pass --enrollment-code" not in out


def test_read_enrollment_code_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    assert demo_worker.read_enrollment_code(None, environ={}) is None
    assert demo_worker.read_enrollment_code(None, environ={"BNH_ENROLLMENT_CODE": " "}) is None
    assert demo_worker.read_enrollment_code(
        None, environ={"BNH_ENROLLMENT_CODE": f"\t{CODE} "}) == CODE
    with pytest.raises(SystemExit, match="cmdline-secret-v1"):
        demo_worker.read_enrollment_code(CODE, environ={})
    # Started with no standard input at all (`<&-`): Python sets sys.stdin to None.
    monkeypatch.setattr(sys, "stdin", None)
    with pytest.raises(SystemExit, match="there is none"):
        demo_worker.read_enrollment_code("-", environ={})


# --- a real worker process, as another account would see it ------------------------------

class SilentServer:
    """Accepts connections and never answers, so the worker waits in plain sight."""

    def __init__(self) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.sock.settimeout(0.05)
        self.port = self.sock.getsockname()[1]
        self.connections: list[socket.socket] = []
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        while not self.stopped.is_set():
            try:
                conn, _ = self.sock.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            self.connections.append(conn)

    def close(self) -> None:
        self.stopped.set()
        self.thread.join(timeout=5)
        self.sock.close()
        for conn in self.connections:
            conn.close()


def _worker_copy(tmp_path: Path) -> Path:
    work = tmp_path / "prototype"
    work.mkdir(mode=0o700)
    shutil.copytree(PROTOTYPE / "app", work / "app",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(PROTOTYPE / "demo_worker.py", work / "demo_worker.py")
    return work


def _env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("BNH_") and k not in ("OPERATOR_TOKEN", "SUBMITTER_TOKEN")}
    return {**env, **extra}


@pytest.mark.skipif(not Path("/proc/self/cmdline").exists(), reason="Linux /proc only")
def test_a_running_worker_shows_no_code_in_its_command_line(tmp_path: Path) -> None:
    server = SilentServer()
    work = _worker_copy(tmp_path)
    proc = subprocess.Popen(
        [sys.executable, "demo_worker.py", "--url", f"http://127.0.0.1:{server.port}",
         "--worker-id", "rig-1", "--coordinator-key", "ab" * 32],
        cwd=work, env=_env(BNH_ENROLLMENT_CODE=CODE), stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 30
        while not server.connections:  # past its start-up checks, waiting on the network
            assert proc.poll() is None, proc.stdout.read().decode() if proc.stdout else ""
            assert time.monotonic() < deadline
            time.sleep(0.05)
        cmdline = Path(f"/proc/{proc.pid}/cmdline").read_bytes()
        assert b"demo_worker.py" in cmdline and CODE.encode() not in cmdline
        # What other accounts can open: the command line is for everyone, the environment
        # only for this account (and root).
        assert Path(f"/proc/{proc.pid}/cmdline").stat().st_mode & 0o004
        assert not Path(f"/proc/{proc.pid}/environ").stat().st_mode & 0o044
    finally:
        proc.kill()
        proc.wait(timeout=10)
        server.close()


@pytest.mark.skipif(not Path("/proc/self/cmdline").exists(), reason="Linux /proc only")
def test_a_worker_given_the_code_on_its_command_line_never_connects(tmp_path: Path) -> None:
    server = SilentServer()
    work = _worker_copy(tmp_path)
    try:
        proc = subprocess.run(
            [sys.executable, "demo_worker.py", "--url", f"http://127.0.0.1:{server.port}",
             "--worker-id", "rig-1", "--enrollment-code", CODE],
            cwd=work, env=_env(), capture_output=True, text=True, timeout=60, check=False)
        assert proc.returncode == 1, proc.stdout + proc.stderr
        assert "cmdline-secret-v1" in proc.stderr and CODE not in proc.stderr + proc.stdout
        time.sleep(0.2)
        assert server.connections == [], "stopped before contacting the coordinator"
        assert not (work / "data").exists()
    finally:
        server.close()


def _can_be_nobody() -> bool:
    return (hasattr(os, "geteuid") and os.geteuid() == 0 and shutil.which("runuser") is not None
            and Path("/proc/self/cmdline").exists())


@pytest.mark.skipif(not _can_be_nobody(), reason="needs root, runuser and a 'nobody' account")
def test_another_account_sees_neither_the_code_nor_the_environment(tmp_path: Path) -> None:
    """The real thing, with a real second account: `nobody` lists every process and tries
    the worker's environment while it waits on a silent coordinator."""
    try:
        import pwd
        pwd.getpwnam("nobody")
    except KeyError:
        pytest.skip("no 'nobody' account")
    server = SilentServer()
    work = _worker_copy(tmp_path)
    proc = subprocess.Popen(
        [sys.executable, "demo_worker.py", "--url", f"http://127.0.0.1:{server.port}",
         "--worker-id", "rig-1", "--coordinator-key", "ab" * 32],
        cwd=work, env=_env(BNH_ENROLLMENT_CODE=CODE), stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 30
        while not server.connections:
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(0.05)
        seen = subprocess.run(["runuser", "-u", "nobody", "--", "ps", "-eo", "pid,args"],
                              capture_output=True, text=True, timeout=30, check=True).stdout
        assert f"{proc.pid} " in seen or f" {proc.pid} " in seen, "nobody does see the worker"
        assert CODE not in seen
        env_read = subprocess.run(["runuser", "-u", "nobody", "--", "cat",
                                   f"/proc/{proc.pid}/environ"],
                                  capture_output=True, timeout=30, check=False)
        assert env_read.returncode != 0 and CODE.encode() not in env_read.stdout
    finally:
        proc.kill()
        proc.wait(timeout=10)
        server.close()


# --- the docs ------------------------------------------------------------------------------

# A token header given to curl as an argument (`-H "X-Operator-Token: ..."`), or the code
# itself after --enrollment-code. `-H @-` (read from a pipe) and `--enrollment-code -` are
# the safe forms and don't match.
SECRET_ON_COMMAND_LINE = [
    re.compile(r"(?:-H|--header)\s*=?\s*[\"']?\s*(?:X-Operator-Token|X-Submitter-Token|"
               r"Authorization)\s*:", re.IGNORECASE),
    re.compile(r"--enrollment-code(?:\s+|=)(?!-(?:[\s`'\")\\]|$))[\"'$<\w]"),
]
# The build log is history: it quotes the old commands as the problem they were.
HISTORY = {REPO / "docs" / "BUILD-LOG.md"}


def doc_files() -> list[Path]:
    found: set[Path] = set()
    for pattern in ("*.md", "*.html", "docs/**/*.md", "prototype/**/*.md", ".github/**/*.yml",
                    ".github/**/*.yaml", "prototype/.env.example", "prompts/**/*.md"):
        found.update(p for p in REPO.glob(pattern)
                     if p.is_file() and ".venv" not in p.parts and "node_modules" not in p.parts)
    found.add(PROTOTYPE / "demo_worker.py")
    return sorted(found - HISTORY)


def offending_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines()
            if any(rule.search(line) for rule in SECRET_ON_COMMAND_LINE)]


def test_the_scan_catches_the_old_commands() -> None:
    """Guard: the 0.5.166 Quick start and incident plan lines are caught, so a clean scan
    means something."""
    old = '''
    curl -s -X POST http://127.0.0.1:8000/v1/jobs -H "X-Operator-Token: $OPERATOR_TOKEN" \\
    python demo_worker.py --url http://127.0.0.1:8000 --worker-id rig-gpu0 --enrollment-code "$CODE" \\
    curl -s http://127.0.0.1:8000/v1/ledger -H "X-Operator-Token: $OPERATOR_TOKEN"
         -H "X-Operator-Token: $OPERATOR_TOKEN" -H "Content-Type: application/json" \\
    curl -s -H 'Authorization: Bearer bnhw_x' http://127.0.0.1:8000/v1/jobs/next
    python demo_worker.py --worker-id rig-gpu0 --enrollment-code bnhe_...
    python demo_worker.py --enrollment-code=<code from the operator>
    curl --header "X-Submitter-Token: $SUBMITTER_TOKEN" http://127.0.0.1:8000/v1/jobs
'''
    assert len(offending_lines(old)) == 8
    safe = '''
    printf 'X-Operator-Token: %s\\n' "$OPERATOR_TOKEN" | curl -s -H @- http://x/v1/ledger
    BNH_ENROLLMENT_CODE="$CODE" python demo_worker.py --worker-id rig-gpu0
    python demo_worker.py --worker-id rig-gpu0 --enrollment-code -
    (or `--enrollment-code -` to paste it when asked)
    -H 'Content-Type: application/json'
'''
    assert offending_lines(safe) == []


def test_no_doc_puts_a_secret_on_a_command_line() -> None:
    files = doc_files()
    assert REPO / "prototype" / "README.md" in files and REPO / "docs" / "INCIDENT-RESPONSE.md" \
        in files
    found = {str(p.relative_to(REPO)): offending_lines(p.read_text(encoding="utf-8"))
             for p in files}
    assert {k: v for k, v in found.items() if v} == {}


def test_the_quick_start_uses_the_safe_forms() -> None:
    from tests.test_quickstart import quickstart_blocks
    second = quickstart_blocks()[1]
    assert 'BNH_ENROLLMENT_CODE="$CODE" python demo_worker.py' in second
    assert second.count("| curl -s -H @-") == 2
    assert "--enrollment-code" not in second
