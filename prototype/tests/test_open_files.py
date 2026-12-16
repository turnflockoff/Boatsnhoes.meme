"""`test-open-files-v1`: the test suite doesn't pile up open files.

Every test coordinator stays in memory (FastAPI caches its route functions), so before
0.5.143 its ledger's files stayed open too: one test process reached 1,670 open files,
past the 1,024 a normal Ubuntu shell allows. tests/conftest.py now closes every ledger a
test opened when the test ends. These tests check that, including end to end in a separate
pytest run under a low open-file limit, the way it fails on a stock machine."""
from __future__ import annotations

import gc
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import conftest as guard
import pytest

from app.config import Settings
from app.ledger import Ledger
from app.main import create_app

HERE = Path(__file__).resolve().parent
PROTOTYPE = HERE.parent
needs_proc = pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="Linux /proc only")


def open_files(folder: Path) -> int:
    """How many files this process has open inside `folder`. Counting only the test's own
    folder keeps unrelated files (closed by garbage collection mid-test) out of the count."""
    inside = 0
    for fd in os.listdir("/proc/self/fd"):
        try:
            target = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:  # closed while we looked
            continue
        if target.startswith(f"{folder.resolve()}{os.sep}"):
            inside += 1
    return inside


def settings(tmp_path: Path, name: str = "db") -> Settings:
    return Settings(database_path=tmp_path / f"{name}.sqlite3",
                    signing_key_path=tmp_path / f"{name}-key.pem", operator_token="t" * 40)


@needs_proc
def test_a_ledger_opened_in_a_test_is_closed_and_its_files_let_go(tmp_path: Path) -> None:
    guard.close_opened_ledgers()
    ledger = Ledger(tmp_path / "db.sqlite3")
    assert open_files(tmp_path) >= 3  # it really holds files while open
    assert guard.close_opened_ledgers() == 1
    assert open_files(tmp_path) == 0
    assert ledger.status_counts() is not None  # still usable afterwards, as documented


@needs_proc
def test_a_coordinator_fastapi_keeps_in_memory_still_lets_go_of_its_files(
        tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    guard.close_opened_ledgers()
    app = create_app(settings(tmp_path))
    TestClient(app, base_url="http://127.0.0.1:8000").get("/health")
    del app
    gc.collect()
    assert open_files(tmp_path) >= 3  # FastAPI's cache keeps it alive past garbage collection
    assert guard.close_opened_ledgers() >= 1
    assert open_files(tmp_path) == 0


def test_a_ledger_already_closed_is_not_counted_twice(tmp_path: Path) -> None:
    guard.close_opened_ledgers()
    Ledger(tmp_path / "db.sqlite3").close()
    assert guard.close_opened_ledgers() == 0


@needs_proc
def test_many_coordinators_fit_under_a_low_open_file_limit(tmp_path: Path) -> None:
    """End to end: 60 tests, each building a coordinator and sending one request, under a
    limit of 160 open files. Without the closing step they need about 300 (fails with
    "Too many open files"); with it, they pass."""
    shutil.copy(HERE / "conftest.py", tmp_path / "conftest.py")
    (tmp_path / "test_many.py").write_text(textwrap.dedent("""
        import pytest
        from fastapi.testclient import TestClient
        from app.config import Settings
        from app.main import create_app

        @pytest.mark.parametrize("n", range(60))
        def test_one_coordinator(n, tmp_path):
            app = create_app(Settings(database_path=tmp_path / "db.sqlite3",
                                      signing_key_path=tmp_path / "key.pem",
                                      operator_token="t" * 40))
            reply = TestClient(app, base_url="http://127.0.0.1:8000").get("/health")
            assert reply.status_code == 200
    """))
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST")}
    env["PYTHONPATH"] = str(PROTOTYPE)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    run = ("import resource, sys, pytest; "
           "hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]; "
           "resource.setrlimit(resource.RLIMIT_NOFILE, (160, hard)); "
           "sys.exit(pytest.main(['-q', '-p', 'no:cacheprovider', '-p', 'no:xdist', "
           "'-p', 'no:randomly', 'test_many.py']))")
    done = subprocess.run([sys.executable, "-c", run], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=300, check=False)
    out = done.stdout + done.stderr
    assert done.returncode == 0, out[-3000:]
    assert "60 passed" in out, out[-3000:]
