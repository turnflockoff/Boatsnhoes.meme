"""`rhythm-index-v1` (code audit, eighty-fourth pass): what a big ledger costs every new job.

The question: run the coordinator for months, not minutes. Does anything a rig or a
submitter does every day get slower as the ledger grows?

Shown on 0.5.157 with a real `uvicorn` coordinator and a real worker process on this cloud
machine (6 rounds of 1,500 demo jobs, 9,000 in all): open files stayed at 22 and memory at
about 80 MB, and a worker's claim-and-submit round took the same 12 s every time. But
queuing the jobs took longer every round: 5.0, 6.7, 8.3, 9.8, 11.5, 12.8 s for the same
1,500. A profile put 80 % of `POST /v1/jobs` in one query: the work-rhythm check
(`release-with-work-v1`, `steady-work-v1`) asks for "the newest 200 normal jobs of this
type" on every new job, and no index answered that, so SQLite read and sorted *every* job
in the ledger each time. The cost of queuing one job grew with the whole ledger's size.

Now a partial index (`jobs_work_by_type`: task type, time, id, normal work only) answers it
by reading those 200 rows. Adding an index changes the ledger's layout, so the ledger format
goes to 4 (`ledger-format-v1`); a format-3 ledger is upgraded in one locked, recorded step.

These tests check it with SQLite's own query plan and its own instruction counter, never a
stopwatch, so they don't depend on how fast the machine is:
- every statement behind queuing, claiming and submitting a job reads an index, not a whole
  jobs, events or submissions table;
- queuing one job costs about the same on a ledger with 20,000 jobs as on one with 300;
- the upgrade from format 3 adds the index and writes it down.
"""
from __future__ import annotations

import json
import random
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app import ledger_format
from app.config import Settings
from app.ledger import Ledger
from app.main import create_app
from tests.auth_helpers import OPERATOR, WorkerClient, enroll, receipt
from tests.test_audits import T0, Clock, sha

BIG_TABLES = ("jobs", "events", "submissions")
FULL_SCAN = re.compile(r"\bSCAN (" + "|".join(BIG_TABLES) + r")\b(?! USING)")


def make(tmp_path: Path):
    """A coordinator with the work-rhythm check on, as a normally started one has it
    (RELEASE_WITH_WORK_MAX_SECONDS defaults to 3600 there; `Settings` built in code to 0)."""
    clock = Clock()
    fields = {"database_path": tmp_path / "db" / "db.sqlite3", "operator_token": OPERATOR,
              "rate_limit_per_minute": 0, "audit_rate": 0.0, "audit_rate_new": 0.0,
              "audit_rate_suspect": 0.0, "release_with_work_max_seconds": 3600}
    app = create_app(Settings(**fields), clock=clock, rng=random.Random(7))
    client = WorkerClient(app)
    enroll(client, "wk-a")
    return client, clock, app.state.ledger


def queue(client: WorkerClient, payload: str) -> str:
    r = client.post("/v1/jobs", json={"task_type": "demo:sha256", "payload": payload})
    assert r.status_code == 200, r.text
    return r.json()["job_id"]


def add_old_jobs(ledger: Ledger, n: int) -> None:
    """`n` finished demo jobs written straight into the ledger, older than anything the test
    queues (far faster than the API, which the tests use for the job they measure)."""
    with closing(sqlite3.connect(ledger.path)) as db, db:
        db.executemany(
            "INSERT INTO jobs(job_id, task_type, payload, payload_hash, reward_points, "
            "expires_at, signature, status, worker_id, attempts, max_attempts, created_at, "
            "updated_at, schema_version) VALUES (?, 'demo:sha256', ?, ?, 1, ?, 's', "
            "'accepted', 'wk-a', 1, 3, ?, ?, 'bnh-job/1')",
            [(f"old-{i:06d}", f"p{i}", sha(f"p{i}"), T0 - 1_000_000 + i + 600,
              T0 - 1_000_000 + i, T0 - 1_000_000 + i) for i in range(n)])


class Recorder:
    """Every statement the ledger runs, and SQLite's instruction count, while on."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.on = False
        self.statements: list[str] = []
        self.steps = 0
        real = Ledger._connect

        def connect(ledger: Ledger) -> sqlite3.Connection:
            db = real(ledger)
            db.set_trace_callback(self._trace)
            db.set_progress_handler(self._step, 100)
            return db
        monkeypatch.setattr(Ledger, "_connect", connect)

    def _trace(self, statement: str) -> None:
        if self.on:
            self.statements.append(statement)

    def _step(self) -> int:
        if self.on:
            self.steps += 100
        return 0  # never interrupt

    def __enter__(self) -> Recorder:  # noqa: PYI034 - only ever used as a context manager
        self.statements, self.steps, self.on = [], 0, True
        return self

    def __exit__(self, *exc: object) -> None:
        self.on = False


def full_scans(ledger: Ledger, statements: list[str]) -> list[str]:
    """Statements whose query plan reads a whole jobs, events or submissions table."""
    found = []
    with closing(sqlite3.connect(ledger.path)) as db:
        for s in statements:
            if not s.lstrip().upper().startswith(("SELECT", "UPDATE", "DELETE", "INSERT",
                                                  "WITH")):
                continue
            plan = " | ".join(r[3] for r in db.execute("EXPLAIN QUERY PLAN " + s))
            if FULL_SCAN.search(plan):
                found.append(f"{' '.join(s.split())[:160]}  ->  {plan}")
    return found


# -- the query behind the work-rhythm check ---------------------------------------------------

def test_queuing_a_job_reads_no_whole_table(tmp_path: Path, monkeypatch) -> None:
    rec = Recorder(monkeypatch)
    client, _, ledger = make(tmp_path)
    add_old_jobs(ledger, 50)
    with rec:
        queue(client, "measured")
    assert any("job_kind='work' AND task_type=" in s for s in rec.statements), (
        "the work-rhythm check didn't run, so this test proves nothing")
    assert full_scans(ledger, rec.statements) == []


def test_claiming_and_submitting_read_no_whole_table(tmp_path: Path, monkeypatch) -> None:
    """The rig's side was already flat in the soak (12 s per 1,500 jobs every round); this
    keeps it so."""
    rec = Recorder(monkeypatch)
    client, _, ledger = make(tmp_path)
    add_old_jobs(ledger, 50)
    job_id = queue(client, "measured")
    with rec:
        r = client.post("/v1/jobs/next", params={"worker_id": "wk-a"})
        assert r.status_code == 200 and r.json()["job_id"] == job_id
        r = client.post(f"/v1/jobs/{job_id}/submit", json={
            "worker_id": "wk-a", "result": sha("measured"), "result_hash": sha(sha("measured")),
            "started_at": T0, "completed_at": T0, **receipt(client, job_id)})
        assert r.status_code == 200, r.text
    assert len(rec.statements) > 5
    assert full_scans(ledger, rec.statements) == []


def test_queuing_one_job_costs_the_same_on_a_big_ledger(tmp_path: Path, monkeypatch) -> None:
    """SQLite's own instruction count for one `POST /v1/jobs`, on a ledger of 300 jobs and on
    one of 20,000. On 0.5.157 the second cost about 60 times the first; now about the same."""
    rec = Recorder(monkeypatch)
    costs = {}
    for size in (300, 20_000):
        client, _, ledger = make(tmp_path / str(size))
        add_old_jobs(ledger, size)
        queue(client, "warm-up")  # first-use work (caches, statements) out of the way
        with rec:
            queue(client, "measured")
        costs[size] = rec.steps
    assert costs[300] > 0
    assert costs[20_000] < 2 * costs[300], costs


def test_the_rhythm_check_reads_its_own_index(tmp_path: Path) -> None:
    """Pinned by name, so the index can't be dropped or changed to one SQLite won't use."""
    from app.ledger import RHYTHM_INDEXES  # here, so the other tests run on older code too
    lg = Ledger(tmp_path / "db.sqlite3")
    lg.close()
    assert [d.split()[5] for d in RHYTHM_INDEXES] == ["jobs_work_by_type"]
    with closing(sqlite3.connect(lg.path)) as db:
        plan = " | ".join(r[3] for r in db.execute(
            "EXPLAIN QUERY PLAN SELECT created_at FROM jobs WHERE job_kind='work' AND "
            "task_type=? ORDER BY created_at DESC, job_id DESC LIMIT 200", ("demo:sha256",)))
    assert "jobs_work_by_type" in plan and "TEMP B-TREE" not in plan, plan


def test_the_rhythm_still_reads_the_same_with_the_index(tmp_path: Path, monkeypatch) -> None:
    """Same answer as before: the newest 200 normal jobs of the type, hidden tests and other
    task types left out, ties in one second broken by job id."""
    _, _, ledger = make(tmp_path)
    add_old_jobs(ledger, 250)
    with closing(sqlite3.connect(ledger.path)) as db, db:
        db.execute("UPDATE jobs SET job_kind='challenge' WHERE job_id='old-000249'")
        db.execute("UPDATE jobs SET task_type='demo:echo' WHERE job_id='old-000248'")
    with closing(sqlite3.connect(ledger.path)) as db:
        newest = [r[0] for r in db.execute(
            "SELECT created_at FROM jobs WHERE job_kind='work' AND task_type='demo:sha256' "
            "ORDER BY created_at DESC, job_id DESC LIMIT 200")]
        without_index = [r[0] for r in db.execute(
            "SELECT created_at FROM jobs NOT INDEXED WHERE job_kind='work' AND "
            "task_type='demo:sha256' ORDER BY created_at DESC, job_id DESC LIMIT 200")]
    assert newest == without_index
    assert newest[0] == T0 - 1_000_000 + 247 and len(newest) == 200


# -- ledger format 4 ------------------------------------------------------------------------

def test_the_index_raises_the_ledger_format_to_4() -> None:
    assert ledger_format.FORMAT >= 4
    assert ledger_format.FINGERPRINTS[4] != ledger_format.FINGERPRINTS[3]


def test_a_format_3_ledger_gets_the_index_in_one_recorded_step(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite3"
    Ledger(path).close()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP INDEX jobs_work_by_type")
        db.execute("PRAGMA user_version = 3")
    lg = Ledger(path)
    lg.close()
    with closing(sqlite3.connect(path)) as db:
        assert ledger_format.read(db) == ledger_format.FORMAT
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        assert "jobs_work_by_type" in names
        assert ledger_format.fingerprint(db) == ledger_format.FINGERPRINTS[ledger_format.FORMAT]
    ups = [json.loads(e["detail"]) for e in lg.events()
           if e["event"] == ledger_format.UPGRADE_EVENT]
    assert [(u["from"], u["to"]) for u in ups] == [(3, ledger_format.FORMAT)]


def test_format_3_code_would_refuse_a_format_4_ledger(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "new.sqlite3"
    Ledger(path).close()
    monkeypatch.setattr(ledger_format, "FORMAT", 3)
    with pytest.raises(ledger_format.LedgerTooNew):
        Ledger(path)
