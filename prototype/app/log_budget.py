"""A log a stranger can't fill without end (`log-budget-v1`, since 0.5.278).

Every request the coordinator answers leaves a line in its log (`bnh.access`), and every
request it refuses early leaves a second one (the reason, `bnh.coordinator`). The log goes
to standard error, which the operator usually sends to a file on the same disk as the
ledger. Shown on 0.5.277 with the real `python -m app.serve`, raw sockets from one address,
no token, 8 keep-alive connections for 10 seconds each:

    requests sent                     replies   log written in 10 s
    GET /health (never rate-limited)    5,200     1.1 MB
    GET /v1/ledger/public              22,200     9.0 MB (most of them 429, two lines each)
    GET /nope                          19,000     7.5 MB (most of them 429, two lines each)

The rate limiter refuses the flood, but each refusal still wrote two lines (about 400
bytes), and `/health` is never limited at all. About 0.9 MB a second from one machine on a
two-core test box: some 3 GB an hour, enough to fill a small disk in a day, and when the
disk is full the ledger can't take results either (`DISK_RESERVE_MB` keeps reads working,
not the log).

Now each request's log lines are paid for out of two buckets, filled again at a steady rate:

* **per client** (`LOG_LINES_PER_CLIENT_PER_MINUTE`, default 480, 0 = off): twice the
  default rate limit, so an honest rig, a monitor polling `/health` every second, or the
  operator never runs out. A client is grouped the way the rate limiter groups it (one IPv6
  /64 is one client; behind `TRUSTED_PROXIES`, the address the proxy reports).
* **all clients together** (`LOG_LINES_PER_MINUTE`, default 6,000): so many addresses at
  once can't fill the disk either. A client already over its own budget doesn't use any of
  this one, so one noisy machine can't push everyone else's lines out.

A request with no budget left is still answered exactly as before (same status, same
headers, same rate limiting); only its lines are left out and counted. At most once a
minute one `log lines skipped` warning says how many were left out and from how many
clients, and operator health shows the totals under `log_budget`. Two kinds of line are
never left out: a reply with a 5xx status (a fault in the coordinator, not a stranger's
noise) and a request that failed with an exception.

What it doesn't do: lines written by the routes themselves (`job created`, `worker
enrolled`, a wrong token) need a credential or are capped by the lock-out, so they aren't
counted here. With many addresses at once, honest clients' lines can be left out too once
the shared bucket is empty; the warning says so, and the requests themselves are unaffected.
It bounds how fast the log grows, not how big it gets over months: rotate or cap the log
file all the same (`logrotate`, or `journald`'s `SystemMaxUse`).
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable

RULE = "log-budget-v1"
DEFAULT_PER_CLIENT = 480
DEFAULT_TOTAL = 6000
DEFAULT_MAX_CLIENTS = 50_000
# At most one "log lines skipped" line per this many seconds.
SUMMARY_SECONDS = 60.0
# Entries looked at, oldest first, each time a new client arrives (as in app/rate_limit.py).
_SWEEP = 2
OVERFLOW = "(overflow)"


class _Silent:
    """Stands in for a logger when a request's lines are left out: every call does nothing."""

    def __getattr__(self, name: str) -> Callable[..., None]:
        return _nothing


def _nothing(*_args: Any, **_kwargs: Any) -> None:
    return None


SILENT = _Silent()


@dataclass
class _Bucket:
    tokens: float
    updated: float


class LogBudget:
    """Token buckets for log lines: one per client, one shared. `allow(key)` once per
    request; `summary_due()` gives the counts for a "log lines skipped" line when one is due.
    Thread-safe: the coordinator answers requests on several threads."""

    def __init__(self, per_client: int, total: int, clock: Callable[[], float],
                 max_clients: int = DEFAULT_MAX_CLIENTS) -> None:
        if per_client < 0 or total < 0:
            raise ValueError("log budgets can't be negative")
        if per_client and total < per_client:
            raise ValueError("LOG_LINES_PER_MINUTE must be at least "
                             "LOG_LINES_PER_CLIENT_PER_MINUTE")
        if max_clients < 1:
            raise ValueError("max_clients must be at least 1")
        self.per_client = per_client
        self.total = total
        self.clock = clock
        self.max_clients = max_clients
        self._lock = threading.Lock()
        now = clock()
        self._shared = _Bucket(float(total), now)
        self._clients: OrderedDict[str, _Bucket] = OrderedDict()
        self._overflow: _Bucket | None = None
        self.written = 0
        self.skipped_client = 0
        self.skipped_total = 0
        self.overflow_requests = 0
        # Since the last summary line.
        self._pending = 0
        self._pending_clients: set[str] = set()
        self._last_summary = now

    @property
    def on(self) -> bool:
        return self.per_client > 0

    def _refill(self, bucket: _Bucket, size: int, t: float) -> None:
        bucket.tokens = min(float(size), bucket.tokens + max(0.0, t - bucket.updated) * size / 60.0)
        bucket.updated = t

    def _full(self, bucket: _Bucket, t: float) -> bool:
        return bucket.tokens + max(0.0, t - bucket.updated) * self.per_client / 60.0 \
            >= float(self.per_client)

    def _client(self, key: str, t: float) -> _Bucket:
        bucket = self._clients.get(key)
        if bucket is not None:
            self._clients.move_to_end(key)
            return bucket
        # Forget the oldest entries that are full again: a new entry would be the same.
        for _ in range(min(_SWEEP, len(self._clients))):
            name, old = next(iter(self._clients.items()))
            if self._full(old, t):
                del self._clients[name]
            else:
                self._clients.move_to_end(name)
        if len(self._clients) >= self.max_clients:
            # Full of clients still paying back: newcomers share one bucket (fail closed).
            self.overflow_requests += 1
            if self._overflow is None:
                self._overflow = _Bucket(float(self.per_client), t)
            return self._overflow
        bucket = _Bucket(float(self.per_client), t)
        self._clients[key] = bucket
        return bucket

    def allow(self, key: str) -> bool:
        """True: write this request's lines. False: leave them out (counted)."""
        if not self.on:
            return True
        with self._lock:
            t = self.clock()
            mine = self._client(key, t)
            self._refill(mine, self.per_client, t)
            if mine.tokens < 1.0:
                self.skipped_client += 1
                self._note_skip(key)
                return False
            self._refill(self._shared, self.total, t)
            if self._shared.tokens < 1.0:
                self.skipped_total += 1
                self._note_skip(key)
                return False
            mine.tokens -= 1.0
            self._shared.tokens -= 1.0
            self.written += 1
            return True

    def _note_skip(self, key: str) -> None:
        self._pending += 1
        if len(self._pending_clients) < self.max_clients:
            self._pending_clients.add(key)

    def summary_due(self) -> dict[str, Any] | None:
        """The fields for one "log lines skipped" warning, if lines were left out and the
        last such warning is at least SUMMARY_SECONDS old; otherwise None."""
        if not self.on:
            return None
        with self._lock:
            t = self.clock()
            if not self._pending or t - self._last_summary < SUMMARY_SECONDS:
                return None
            fields = {"requests_not_logged": self._pending,
                      "clients": len(self._pending_clients),
                      "seconds": round(t - self._last_summary)}
            self._pending = 0
            self._pending_clients = set()
            self._last_summary = t
            return fields

    def snapshot(self) -> dict[str, Any]:
        """For operator health (`log_budget`)."""
        with self._lock:
            return {"rule": RULE, "on": self.on,
                    "lines_per_client_per_minute": self.per_client,
                    "lines_per_minute": self.total,
                    "since_start": {"requests_logged": self.written,
                                    "not_logged_client_over_budget": self.skipped_client,
                                    "not_logged_all_clients_over_budget": self.skipped_total,
                                    "overflow_requests": self.overflow_requests},
                    "clients_tracked": len(self._clients)}

    def warnings(self) -> list[str]:
        """Operator health warnings: lines were left out since start."""
        snap = self.snapshot()["since_start"]
        out = []
        if snap["not_logged_client_over_budget"]:
            out.append(f"{snap['not_logged_client_over_budget']} request(s) were answered but "
                       "not logged because their client went over "
                       "LOG_LINES_PER_CLIENT_PER_MINUTE (log-budget-v1): someone is sending "
                       "far more requests than any rig; see log_budget")
        if snap["not_logged_all_clients_over_budget"]:
            out.append(f"{snap['not_logged_all_clients_over_budget']} request(s) were answered "
                       "but not logged because all clients together went over "
                       "LOG_LINES_PER_MINUTE (log-budget-v1): many addresses at once, honest "
                       "clients' lines may be among them; see log_budget")
        return out
