"""The README's Quick start, run word for word (`quickstart-v1`, 0.5.109).

Shown before (fresh clone of 0.5.108, every step typed as written): the coordinator started,
the worker enrolled, and then queuing the demo job got `403 job creation is disabled`,
because no step set `OPERATOR_TOKEN`. The worker, started before any job existed, said
"No queued jobs." and stopped, so the documented order never showed a job done.

And the worker (`given-key-pin-v1`): a key given with `--coordinator-key` was used for that
run only and never saved, so the "later runs" step (no key on the command line) trusted
whatever key the server sent on first contact, which is exactly what passing the key was
meant to prevent. A `--handover-key` given on that same run was ignored too.

The end-to-end test below reads the shell blocks from prototype/README.md and runs them in
a copy of the prototype folder, with a real uvicorn coordinator and the real worker. The
only changes it makes: setup lines that need the network (venv, pip) are skipped (the test
already runs inside an installed environment), port 8000 becomes a free port, and the
`<public key printed above>` placeholder gets the key the first block printed.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from app.signing import ManifestSigner
from demo_worker import handover_pin_path, load_or_pin_coordinator_key
from tests.test_handover_key import make

PROTOTYPE = Path(__file__).resolve().parents[1]
README = PROTOTYPE / "README.md"
PLACEHOLDER = "<public key printed above>"
SETUP_ONLY = ("python3 -m venv .venv", ". .venv/bin/activate",
              "pip install --require-hashes -r requirements.lock")


# --- the README section ------------------------------------------------------------------

def quickstart_blocks() -> list[str]:
    """The indented shell blocks of the "Quick start (Ubuntu)" section, in order."""
    text = README.read_text(encoding="utf-8")
    start = text.index("## Quick start (Ubuntu)")
    end = text.index("\n## ", start + 1)
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in text[start:end].splitlines()[1:]:
        if line.startswith("    "):
            current.append(line[4:])
        elif line.strip():
            if current:
                blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return ["\n".join(b) for b in blocks]


def test_quickstart_sets_a_token_queues_a_job_and_shows_the_ledger() -> None:
    blocks = quickstart_blocks()
    assert len(blocks) >= 3, "coordinator, first worker run, later run"
    first, second = blocks[0], blocks[1]
    for line in SETUP_ONLY:
        assert any(row.split("#")[0].strip() == line for row in first.splitlines()), line
    assert "OPERATOR_TOKEN=" in first, "without a token nobody can queue jobs (403)"
    assert "secrets.token_urlsafe" in first, "a fresh random token, never a fixed example"
    # The job is queued before the worker runs (it stops when the queue is empty).
    assert second.index("/v1/jobs") < second.index("demo_worker.py")
    assert PLACEHOLDER in second
    assert "--coordinator-key" not in blocks[2], "later runs rely on the pin"


def test_quickstart_never_prints_or_commits_the_token() -> None:
    text = "\n".join(quickstart_blocks())
    assert not re.search(r"OPERATOR_TOKEN=[A-Za-z0-9_-]{8,}", text), "no literal token"
    assert not re.search(r"echo\s+\$OPERATOR_TOKEN", text)
    assert ".env" in (PROTOTYPE / ".gitignore").read_text().split()


# --- running it --------------------------------------------------------------------------

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _shims(folder: Path) -> Path:
    """`python`, `python3` and `uvicorn` that run inside the test's own environment."""
    folder.mkdir()
    for name, run in (("python", ""), ("python3", ""), ("uvicorn", "-m uvicorn ")):
        path = folder / name
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" {run}"$@"\n')
        path.chmod(0o755)
    return folder


def _runnable(block: str, port: int) -> str:
    lines = [row for row in block.splitlines() if row.split("#")[0].strip() not in SETUP_ONLY]
    return "\n".join(lines).replace("127.0.0.1:8000", f"127.0.0.1:{port}").replace(
        "--port 8000", f"--port {port}")


@pytest.mark.skipif(shutil.which("curl") is None or shutil.which("bash") is None,
                    reason="the Quick start uses bash and curl")
def test_quickstart_runs_word_for_word(tmp_path: Path) -> None:
    blocks = quickstart_blocks()
    root = tmp_path / "clone"
    (root / "prototype").mkdir(parents=True)
    shutil.copytree(PROTOTYPE / "app", root / "prototype" / "app",
                    ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("demo_worker.py", ".env.example"):
        shutil.copy(PROTOTYPE / name, root / "prototype" / name)
    env = {"PATH": f"{_shims(tmp_path / 'bin')}:/usr/bin:/bin", "HOME": str(tmp_path),
           "LANG": "C.UTF-8"}
    port = _free_port()
    log = tmp_path / "terminal-1.txt"
    with log.open("wb") as out:
        server = subprocess.Popen(["bash", "-eo", "pipefail", "-c", _runnable(blocks[0], port)],
                                  cwd=root, env=env, stdout=out, stderr=subprocess.STDOUT,
                                  start_new_session=True)
    try:
        deadline = time.monotonic() + 60
        while True:
            assert server.poll() is None, log.read_text()
            try:
                if httpx.get(f"http://127.0.0.1:{port}/health", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            assert time.monotonic() < deadline, log.read_text()
            time.sleep(0.2)
        found = re.search(r"^public_key\s+([0-9a-f]{64})$", log.read_text(), re.MULTILINE)
        assert found, log.read_text()
        key = found.group(1)

        env_path = root / "prototype" / ".env"
        # `env-file-v1`: the token sits in a file only the owner can read (the coordinator
        # would not have started otherwise).
        assert stat.S_IMODE(env_path.stat().st_mode) == 0o600
        env_file = env_path.read_text()
        tokens = re.findall(r"^OPERATOR_TOKEN=(\S+)$", env_file, re.MULTILINE)
        assert len(tokens) == 1 and len(tokens[0]) >= 24

        second = _runnable(blocks[1], port).replace(PLACEHOLDER, key)
        run = subprocess.run(["bash", "-eo", "pipefail", "-c", second], cwd=root, env=env,
                             capture_output=True, text=True, timeout=120, check=False)
        assert run.returncode == 0, run.stdout + run.stderr
        out = run.stdout
        assert '"job_id"' in out.splitlines()[0] or '"job_id"' in out, out
        assert '"status": "accepted"' in out, out
        assert "No queued jobs." in out
        assert tokens[0] not in out + run.stderr, "the token is never printed"
        ledger = json.loads(out.strip().splitlines()[-1])
        assert ledger["view"] == "operator-live"
        assert ledger["total_simulated_points"] == 1
        assert ledger["points_by_status"]["confirmed"] == 1
        assert ledger["consistency_problems"] == []
        assert ledger["entries"][0]["worker_id"] == "rig-gpu0"

        pin = root / "prototype" / "data" / "coordinator.pub"
        assert pin.read_text().strip() == key, "the key given on the first run is pinned"
        assert stat.S_IMODE(pin.stat().st_mode) == 0o600

        # Typed in terminal 2, which is already in prototype/ with the venv active.
        later = subprocess.run(["bash", "-eo", "pipefail", "-c", _runnable(blocks[2], port)],
                               cwd=root / "prototype", env=env, capture_output=True, text=True, timeout=60,
                               check=False)
        assert later.returncode == 0, later.stdout + later.stderr
        assert "First contact" not in later.stdout, "no trust-on-first-use on the later run"
        assert "No queued jobs." in later.stdout
    finally:
        try:
            os.killpg(server.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(server.pid, signal.SIGKILL)
            server.wait()


# --- the worker keeps the key it was given (`given-key-pin-v1`) --------------------------

def test_a_given_coordinator_key_is_pinned_owner_only(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    client = make(tmp_path)
    real = client.get("/v1/coordinator/key").json()["public_key"]
    pin = tmp_path / "worker" / "coordinator.pub"
    assert load_or_pin_coordinator_key(client, pin, real.upper()) == real
    assert pin.read_text().strip() == real
    assert stat.S_IMODE(pin.stat().st_mode) == 0o600
    assert "Pinned the coordinator key you gave" in capsys.readouterr().out
    # The next run, with no key on the command line, uses the pin: no first-contact trust.
    assert load_or_pin_coordinator_key(client, pin) == real
    assert "First contact" not in capsys.readouterr().out


def test_later_run_refuses_an_impostor_after_a_given_key(tmp_path: Path) -> None:
    real = make(tmp_path, name="real")
    real_key = real.get("/v1/coordinator/key").json()["public_key"]
    pin = tmp_path / "worker" / "coordinator.pub"
    load_or_pin_coordinator_key(real, pin, real_key)
    impostor = make(tmp_path, name="impostor")
    with pytest.raises(SystemExit, match="CHANGED"):
        load_or_pin_coordinator_key(impostor, pin)
    assert pin.read_text().strip() == real_key


def test_a_given_key_that_differs_from_the_pin_stops_and_keeps_the_pin(tmp_path: Path) -> None:
    client = make(tmp_path)
    pin = tmp_path / "worker" / "coordinator.pub"
    pinned = load_or_pin_coordinator_key(client, pin)  # first contact
    other = ManifestSigner.load_or_create(tmp_path / "other.key").public_key_hex
    with pytest.raises(SystemExit, match="differs from the one pinned") as caught:
        load_or_pin_coordinator_key(client, pin, other)
    assert "without --coordinator-key" in str(caught.value), "points at the signed handover"
    assert pin.read_text().strip() == pinned
    # The same key again is fine (e.g. BNH_COORDINATOR_KEY kept in the environment).
    assert load_or_pin_coordinator_key(client, pin, pinned) == pinned


def test_a_given_key_is_checked_before_anything_is_saved(tmp_path: Path) -> None:
    pin = tmp_path / "worker" / "coordinator.pub"
    with pytest.raises(SystemExit, match="Bad coordinator key"):
        load_or_pin_coordinator_key(make(tmp_path), pin, "xyz")
    assert not pin.exists()


def test_a_given_handover_key_is_pinned_with_a_given_coordinator_key(tmp_path: Path) -> None:
    client = make(tmp_path)
    real = client.get("/v1/coordinator/key").json()["public_key"]
    offline = ManifestSigner.load_or_create(tmp_path / "usb" / "handover.key").public_key_hex
    pin = tmp_path / "worker" / "coordinator.pub"
    load_or_pin_coordinator_key(client, pin, real, offline)
    assert handover_pin_path(pin).read_text().strip() == offline
    assert stat.S_IMODE(handover_pin_path(pin).stat().st_mode) == 0o600
    other = ManifestSigner.load_or_create(tmp_path / "other.key").public_key_hex
    with pytest.raises(SystemExit, match="differs from the one pinned"):
        load_or_pin_coordinator_key(client, pin, real, other)


def test_a_given_key_needs_no_contact_with_the_coordinator(tmp_path: Path) -> None:
    """Pinning the operator's key never depends on what the server says (it may be down
    or not the real one); a wrong server shows up later as refused, unsigned jobs."""
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    client = httpx.Client(base_url="http://127.0.0.1:9", transport=httpx.MockTransport(
        unreachable))
    key = ManifestSigner.load_or_create(tmp_path / "op.key").public_key_hex
    pin = tmp_path / "worker" / "coordinator.pub"
    assert load_or_pin_coordinator_key(client, pin, key) == key
    assert pin.read_text().strip() == key
