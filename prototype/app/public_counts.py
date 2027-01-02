"""`public-counts-v1` (threat model #14): batched public job counts.

The public views (`GET /health`, `GET /v1/ledger`) show how many jobs are queued, leased,
accepted and so on. Shown live, they gave away re-checks: when a rig's result is picked
for one, the coordinator queues the re-check the instant the result is accepted, so
`queued` went up by one right after that rig's submit and not after the others. Leaving
re-checks out of the counts would only move the tell to the auditor, who would see the
counts *not* move when it claimed one.

So the counts are read once per clock-aligned window (`interval` seconds, e.g. 12:00:00,
12:15:00, ...) and the same numbers are repeated until the next window starts, for
everyone and every kind of job. A rig watching them sees at most one change per window,
the sum of everything that happened in it. Windows follow the clock, not the requests, so
asking at a clever moment can't restart one. The operator's live view doesn't use this.

One snapshot per coordinator process. Separate processes would each take their own
snapshot at different moments, so only one may serve a ledger: since 0.5.121
(`one-coordinator-v1`, app/coordinator_lock.py) a second one refuses to start.

`public-counts-timer-v1` (since 0.5.344): *who* takes a window's reading, and when. It used
to be taken by the first request in the window, at that request's second. On a quiet
coordinator the rig asking is often the only one asking, so it chose both moments: ask at
the last second of a window (reading A, after everyone else's work), submit, ask at the
first second of the next (reading B). B minus A was one second of activity, its own submit
alone, which is the tell the batching exists to blur. Now the coordinator's own timer (the
thread that releases held re-checks, app/main.py, every RECHECK_RELEASE_TICK_SECONDS, 1 s by
default) calls `refresh` on every tick, so each window's reading is taken within one tick
of the window's start whoever asks, or nobody. A request still reads for itself if it
comes before that tick (or there is no timer, as in tests), so the counts are never
missing; that read is also within one tick of the window's start when the timer runs.
"""
from __future__ import annotations

import copy
import threading
from typing import Any, Callable

RULE = "public-counts-v1"
TIMER_RULE = "public-counts-timer-v1"


class BatchedCounts:
    def __init__(self, interval: int, read: Callable[[], Any]) -> None:
        if interval < 0:
            raise ValueError("interval must be 0 (live) or a positive number of seconds")
        self.interval = interval
        self._read = read
        self._lock = threading.Lock()
        self._window: int | None = None
        self._counts: Any = {}
        self._taken_at = 0

    def take(self, now: int) -> tuple[Any, int, int | None]:
        """This window's reading, when it was taken, and when the next window starts
        (None when live). Reads at most once per window, however often it is asked
        (`ledger-pages-v1` also uses this for the public consistency check, which reads
        the whole ledger)."""
        if not self.interval:
            return self._read(), now, None
        window = now // self.interval
        with self._lock:
            if self._window != window:
                # Read before switching windows: if the read fails, nothing is cached.
                self._counts, self._taken_at, self._window = self._read(), now, window
            value, taken_at = copy.deepcopy(self._counts), self._taken_at
        return value, taken_at, (window + 1) * self.interval

    def refresh(self, now: int) -> bool:
        """`public-counts-timer-v1`: take this window's reading now if nobody has yet. The
        coordinator's timer calls this every tick, so the reading's moment is the window's
        start, not the moment some rig chose to ask. True if it read. Cheap when there is
        nothing to do (no copy is made); a failed read caches nothing and raises."""
        if not self.interval:
            return False
        window = now // self.interval
        with self._lock:
            if self._window == window:
                return False
            self._counts, self._taken_at, self._window = self._read(), now, window
        return True

    def view(self, now: int) -> dict[str, Any]:
        """The counts to show the public at `now`, and when they were taken."""
        counts, taken_at, next_at = self.take(now)
        return {"jobs": counts, "jobs_counted_at": taken_at, "jobs_next_count_at": next_at,
                "public_counts_interval_seconds": self.interval}


def live(read: Callable[[], dict[str, int]], now: int) -> dict[str, Any]:
    """The operator's view: same shape, always current."""
    return BatchedCounts(0, read).view(now)
