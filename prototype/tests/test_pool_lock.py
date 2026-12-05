"""`pool-lock-v1`: one challenge_pool command at a time changes a pool file (app/pool_lock.py).

Shown on 0.5.121 with real processes (docs/BUILD-LOG.md): two `issue` runs at once sent the
same hidden tests twice, an `add` during an `issue` printed "Added 5" and was then written
away, and two saves shared one temporary file so one swapped in the other's half-written
file and crashed. These tests run the second command as a real process while the first one
is mid-way, the same way it happens on a real machine.
"""
from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from app import challenge_pool, pool_lock
from app.challenge_pool import PoolError

PROTOTYPE = Path(__file__).resolve().parents[1]
NOW = 1_800_000_000.0
TOKEN = "operator-token-for-tests"
BUSY = "another challenge_pool command is using this pool file"


def new_pool(tmp_path: Path, n: int = 3) -> Path:
    path = tmp_path / "pool.json"
    challenge_pool.init_pool(path, NOW)
    pool = challenge_pool.load_pool(path)
    added, skipped = challenge_pool.add_tests(pool, challenge_pool.make_demo_tests(n), "t", NOW)
    assert (added, skipped) == (n, [])
    challenge_pool.save_pool(path, pool)
    return path


def write_tests_file(tmp_path: Path, n: int = 5) -> Path:
    path = tmp_path / "new.jsonl"
    with path.open("w") as fh:
        for task_type, item in challenge_pool.make_demo_tests(n):
            fh.write(json.dumps({"task_type": task_type, **item}) + "\n")
    return path


def cli(*args: str) -> subprocess.CompletedProcess[str]:
    """`python -m app.challenge_pool ...` as its own process, like a second terminal."""
    env = {**os.environ, "OPERATOR_TOKEN": TOKEN, "PYTHONPATH": str(PROTOTYPE)}
    return subprocess.run([sys.executable, "-m", "app.challenge_pool", *args], cwd=PROTOTYPE,
                          env=env, capture_output=True, text=True, timeout=60, check=False)


def mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://coordinator")


def ok_handler(sent: list[dict]):
    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"job_id": f"job-{len(sent)}",
                                         "blend_check": {"checked": True}})
    return handler


class Holder:
    """Another process holding the pool's lock (`raw`: flock only, writes no note)."""

    def __init__(self, pool: Path, raw: bool = False) -> None:
        code = ("import fcntl, os, sys\n"
                "fd = os.open(sys.argv[1] + '.lock', os.O_RDWR | os.O_CREAT, 0o600)\n"
                "fcntl.flock(fd, fcntl.LOCK_EX)\n" if raw else
                "import sys\nfrom pathlib import Path\nfrom app import pool_lock\n"
                "cm = pool_lock.hold(Path(sys.argv[1])); cm.__enter__()\n")
        code += "print('held', flush=True)\nsys.stdin.read()\n"
        self.proc = subprocess.Popen([sys.executable, "-c", code, str(pool)], cwd=PROTOTYPE,
                                     env={**os.environ, "PYTHONPATH": str(PROTOTYPE)},
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert self.proc.stdout.readline().strip() == "held"

    def stop(self, kill: bool = False) -> None:
        if kill:
            self.proc.send_signal(signal.SIGKILL)
        else:
            self.proc.stdin.close()
        self.proc.wait(timeout=30)


@pytest.fixture
def holder():
    made: list[Holder] = []

    def make(pool: Path, raw: bool = False) -> Holder:
        made.append(Holder(pool, raw))
        return made[-1]
    yield make
    for h in made:
        if h.proc.poll() is None:
            h.stop(kill=True)


# -- the bug, the way it happened: a second command while `issue` is waiting on the network --

def test_an_add_during_an_issue_is_refused_not_written_away(tmp_path: Path) -> None:
    path = new_pool(tmp_path, 3)
    new = write_tests_file(tmp_path, 5)
    sent: list[dict] = []
    during: list[subprocess.CompletedProcess[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if not during:
            during.append(cli("add", "--pool", str(path), "--file", str(new)))
        return ok_handler(sent)(request)

    out = challenge_pool.issue_tests(path, mock_client(handler), TOKEN, 2)
    assert len(out["issued"]) == 2
    add = during[0]
    # Before: exit 0, "Added 5 test(s)", and issue's next save threw all 5 away.
    assert add.returncode == 2, add.stdout + add.stderr
    assert BUSY in add.stderr and f"process {os.getpid()}" in add.stderr
    assert "Nothing was changed" in add.stderr and "Added" not in add.stdout
    pool = challenge_pool.load_pool(path)
    assert len(pool["entries"]) == 1 and len(pool["used"]) == 2
    # Afterwards the same add works, and its tests stay.
    again = cli("add", "--pool", str(path), "--file", str(new))
    assert again.returncode == 0, again.stderr
    assert len(challenge_pool.load_pool(path)["entries"]) == 6


def test_two_issue_runs_never_send_the_same_test(tmp_path: Path) -> None:
    path = new_pool(tmp_path, 2)
    sent: list[dict] = []
    during: list[subprocess.CompletedProcess[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if not during:
            # Port 9 on this machine: nothing listens. Before, the second run crossed a
            # test off and "lost the connection"; then the first run's save undid that.
            during.append(cli("issue", "--pool", str(path), "--url", "http://127.0.0.1:9",
                              "--count", "2"))
        return ok_handler(sent)(request)

    challenge_pool.issue_tests(path, mock_client(handler), TOKEN, 2)
    assert during[0].returncode == 2 and BUSY in during[0].stderr
    payloads = [b["payload"] for b in sent]
    assert len(payloads) == 2 and len(set(payloads)) == 2
    pool = challenge_pool.load_pool(path)
    assert pool["entries"] == [] and [u["outcome"] for u in pool["used"]] == ["issued"] * 2


# -- every command that changes the pool waits its turn; reading doesn't ---------------------

@pytest.mark.parametrize("args", [
    ["add", "--file", "NEW"], ["make-demo", "--count", "2"], ["stamp-model"],
    ["issue", "--url", "http://127.0.0.1:9", "--count", "1"],
    ["issue-leads", "--url", "http://127.0.0.1:9", "--dry-run"],
    ["reclaim", "--url", "http://127.0.0.1:9"]])
def test_each_changing_command_is_refused_while_another_holds_the_pool(
        tmp_path: Path, holder, capsys, monkeypatch, args: list[str]) -> None:
    path = new_pool(tmp_path, 3)
    new = write_tests_file(tmp_path, 2)
    before = path.read_bytes()
    h = holder(path)
    args = [str(new) if a == "NEW" else a for a in args]
    monkeypatch.setenv("OPERATOR_TOKEN", TOKEN)
    code = challenge_pool.main([args[0], "--pool", str(path), *args[1:]])
    err = capsys.readouterr().err
    assert code == 2 and BUSY in err and f"process {h.proc.pid}" in err
    assert path.read_bytes() == before
    assert not list(tmp_path.glob(".pool.json.*.tmp"))


def test_library_calls_are_refused_before_anything_is_sent(tmp_path: Path, holder) -> None:
    path = new_pool(tmp_path, 3)
    before = path.read_bytes()
    holder(path)
    seen: list[httpx.Request] = []
    client = mock_client(lambda r: seen.append(r) or httpx.Response(200, json={}))
    with pytest.raises(pool_lock.PoolBusy, match=BUSY):
        challenge_pool.issue_tests(path, client, TOKEN, 1)
    with pytest.raises(pool_lock.PoolBusy):
        challenge_pool.reclaim_tests(path, client)
    with pytest.raises(pool_lock.PoolBusy):
        challenge_pool.issue_to_leads(path, client, TOKEN)
    with pytest.raises(pool_lock.PoolBusy):
        challenge_pool.save_pool(path, {"format": "x", "entries": [], "used": []})
    assert seen == [] and path.read_bytes() == before


def test_status_still_reads_while_another_holds_the_pool(tmp_path: Path, holder,
                                                        capsys) -> None:
    path = new_pool(tmp_path, 3)
    holder(path)
    assert challenge_pool.main(["status", "--pool", str(path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ready_total"] == 3


@pytest.mark.parametrize("command, step", [
    (["add", "--file", "NEW"], "add_tests"), (["make-demo", "--count", "2"], "add_tests"),
    (["stamp-model"], "stamp_model")])
def test_the_pool_is_read_and_written_in_one_turn(tmp_path: Path, monkeypatch, capsys,
                                                  command: list[str], step: str) -> None:
    """Another command arriving after this one read the pool and before it wrote it back is
    refused; before, it went ahead and this one's save then wrote its changes away."""
    path = new_pool(tmp_path, 3)
    new = write_tests_file(tmp_path, 2)
    real = getattr(challenge_pool, step)
    during: list[subprocess.CompletedProcess[str]] = []

    def in_between(*args, **kwargs):
        during.append(cli("make-demo", "--pool", str(path), "--count", "4"))
        return real(*args, **kwargs)

    monkeypatch.setattr(challenge_pool, step, in_between)
    command = [str(new) if a == "NEW" else a for a in command]
    challenge_pool.main([command[0], "--pool", str(path), *command[1:]])
    capsys.readouterr()
    assert during[0].returncode == 2 and BUSY in during[0].stderr
    assert len(challenge_pool.load_pool(path)["entries"]) == 3 + (2 if step == "add_tests" else 0)


def test_an_init_racing_another_init_never_overwrites_a_filled_pool(tmp_path: Path,
                                                                    monkeypatch) -> None:
    path = tmp_path / "pool.json"
    real = challenge_pool.inside_git_folder

    def in_between(p: Path):
        # Another terminal creates the pool and fills it after our first "exists?" check.
        assert cli("init", "--pool", str(path)).returncode == 0
        assert cli("make-demo", "--pool", str(path), "--count", "3").returncode == 0
        return real(p)

    monkeypatch.setattr(challenge_pool, "inside_git_folder", in_between)
    with pytest.raises(PoolError, match="already exists"):
        challenge_pool.init_pool(path, NOW)
    assert len(challenge_pool.load_pool(path)["entries"]) == 3


def test_init_holds_the_pool_from_its_last_check_to_its_write(tmp_path: Path,
                                                              monkeypatch) -> None:
    path = tmp_path / "pool.json"
    real = challenge_pool.save_pool
    during: list[subprocess.CompletedProcess[str]] = []

    def in_between(p: Path, pool: dict) -> None:
        if not during:
            during.append(cli("init", "--pool", str(path)))
        real(p, pool)

    monkeypatch.setattr(challenge_pool, "save_pool", in_between)
    challenge_pool.init_pool(path, NOW)
    assert during[0].returncode == 2 and BUSY in during[0].stderr


def test_two_inits_cant_both_write(tmp_path: Path, holder) -> None:
    path = tmp_path / "fresh.json"
    holder(path)  # someone else is creating it right now
    with pytest.raises(pool_lock.PoolBusy):
        challenge_pool.init_pool(path, NOW)
    assert not path.exists()


# -- freed when the holder ends, however it ends ---------------------------------------------

def test_freed_when_the_holder_ends_even_by_kill_9(tmp_path: Path, holder) -> None:
    path = new_pool(tmp_path, 3)
    h = holder(path)
    assert cli("make-demo", "--pool", str(path), "--count", "1").returncode == 2
    h.stop(kill=True)
    done = cli("make-demo", "--pool", str(path), "--count", "1")
    assert done.returncode == 0, done.stderr
    assert len(challenge_pool.load_pool(path)["entries"]) == 4


def test_freed_after_a_refusal_inside_issue_and_after_success(tmp_path: Path) -> None:
    path = new_pool(tmp_path, 1)
    with pytest.raises(PoolError, match="no unused tests"):
        challenge_pool.issue_tests(path, mock_client(ok_handler([])), TOKEN, 1,
                                   task_type="llm:generate")
    assert not pool_lock.held(path)
    assert cli("make-demo", "--pool", str(path), "--count", "1").returncode == 0
    challenge_pool.issue_tests(path, mock_client(ok_handler([])), TOKEN, 1)
    assert not pool_lock.held(path)
    assert cli("make-demo", "--pool", str(path), "--count", "1").returncode == 0


def test_nested_use_in_one_process_takes_it_once(tmp_path: Path) -> None:
    path = new_pool(tmp_path, 2)
    with pool_lock.hold(path):
        assert pool_lock.held(path)
        # issue-leads calls issue once per lead; both hold the same lock.
        challenge_pool.issue_tests(path, mock_client(ok_handler([])), TOKEN, 1)
        assert pool_lock.held(path)
        assert cli("make-demo", "--pool", str(path), "--count", "1").returncode == 2
    assert not pool_lock.held(path)
    assert cli("make-demo", "--pool", str(path), "--count", "1").returncode == 0


def test_a_missing_pool_gets_the_usual_message_and_no_lock_file(tmp_path: Path) -> None:
    path = tmp_path / "nope.json"
    with pytest.raises(PoolError, match="doesn't exist; make one with `init`"):
        challenge_pool.issue_tests(path, mock_client(ok_handler([])), TOKEN, 1)
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    with pytest.raises(PoolError, match="git folder"):
        challenge_pool.init_pool(tmp_path / "repo" / "pool.json", NOW)
    assert sorted(p.name for p in tmp_path.rglob("*.lock")) == []


# -- saving: a temporary file of its own -------------------------------------------------------

def test_a_save_in_between_cant_swap_in_the_other_ones_file(tmp_path: Path,
                                                           monkeypatch) -> None:
    """Before: every save used `<pool>.tmp`; a second save deleted and remade it while the
    first was writing, and the first then swapped in the second's file and crashed."""
    path = new_pool(tmp_path, 1)
    mine = challenge_pool.load_pool(path)
    mine["note"] = "mine"
    other = dict(mine, note="other")
    real_replace = os.replace
    calls: list[str] = []

    def replace(src, dst):
        calls.append(str(src))
        if len(calls) == 1:
            challenge_pool.save_pool(path, other)  # another save lands in between
        real_replace(src, dst)

    monkeypatch.setattr(challenge_pool.os, "replace", replace)
    challenge_pool.save_pool(path, mine)
    assert len(set(calls)) == 2  # two different temporary files
    assert challenge_pool.load_pool(path)["note"] == "mine"
    assert not list(tmp_path.glob("*.tmp")) and not list(tmp_path.glob(".*.tmp"))


def test_a_failed_save_leaves_the_pool_and_no_temporary_file(tmp_path: Path,
                                                             monkeypatch) -> None:
    path = new_pool(tmp_path, 2)
    before = path.read_bytes()

    def broken(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(challenge_pool.json, "dump", broken)
    with pytest.raises(OSError):
        challenge_pool.save_pool(path, challenge_pool.load_pool(path))
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["pool.json", "pool.json.lock"]
    assert not pool_lock.held(path)


# -- the lock file itself --------------------------------------------------------------------

def test_lock_file_is_owner_only_and_says_who_holds_it(tmp_path: Path) -> None:
    path = new_pool(tmp_path, 1)
    lock = pool_lock.lock_path(path)
    assert stat.S_IMODE(lock.stat().st_mode) == 0o600
    with pool_lock.hold(path):
        assert lock.read_text().startswith(f"pid={os.getpid()} since=")


def test_a_planted_link_is_refused_and_its_target_untouched(tmp_path: Path) -> None:
    path = new_pool(tmp_path, 1)
    lock = pool_lock.lock_path(path)
    lock.unlink()
    target = tmp_path / "precious.txt"
    target.write_text("keep me")
    lock.symlink_to(target)
    done = cli("make-demo", "--pool", str(path), "--count", "1")
    assert done.returncode == 2 and "must be a plain file of yours, not a link" in done.stderr
    assert target.read_text() == "keep me"
    assert len(challenge_pool.load_pool(path)["entries"]) == 1


@pytest.mark.skipif(os.name != "posix", reason="file modes")
def test_a_lock_file_others_can_change_is_refused(tmp_path: Path) -> None:
    path = new_pool(tmp_path, 1)
    os.chmod(pool_lock.lock_path(path), 0o666)
    done = cli("make-demo", "--pool", str(path), "--count", "1")
    assert done.returncode == 2 and "can be changed by other users" in done.stderr


def test_a_strange_note_is_never_printed(tmp_path: Path, holder) -> None:
    path = new_pool(tmp_path, 1)
    pool_lock.lock_path(path).write_text("\x1b[2J\x1b]0;owned\x07pid=1 since=now\n")
    h = holder(path, raw=True)  # holds the lock and leaves the planted note as it is
    done = cli("make-demo", "--pool", str(path), "--count", "1")
    assert done.returncode == 2 and BUSY in done.stderr
    assert "\x1b" not in done.stderr and "\x07" not in done.stderr
    assert "process" not in done.stderr.split(BUSY, 1)[1].split(".", 1)[0]
    h.stop()


def test_no_lock_where_the_system_has_none(tmp_path: Path, monkeypatch) -> None:
    path = new_pool(tmp_path, 2)
    pool_lock.lock_path(path).unlink()
    monkeypatch.setattr(pool_lock, "fcntl", None)
    challenge_pool.issue_tests(path, mock_client(ok_handler([])), TOKEN, 1)
    assert not pool_lock.lock_path(path).exists()
    assert len(challenge_pool.load_pool(path)["used"]) == 1
