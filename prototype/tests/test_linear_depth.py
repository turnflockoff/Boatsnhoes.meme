"""The bracket counter takes time in step with the body, never its square (`linear-depth-v1`,
code audit two-hundred-and-thirty-fifth pass, 0.5.347).

`json_limits.json_depth` removes JSON strings with a regular expression before counting
brackets. Up to 0.5.346 that expression only matched a string with its closing quote. On a
body that opens a string and never closes it, written as `"` followed by many `\\"` pairs,
every quote in the body started a new attempt that read to the end of the body and failed:
about n^2/2 steps. Measured on 0.5.346: 32 KB took 4.6 s and 64 KB 19 s, so one request
at the coordinator's default 256 KB limit held its event loop for about five minutes, and
the guard runs on every route before any login. The same counter guards the worker's reading
of coordinator replies and the file readers (4 MB files, 64 MB reports).

Now an unfinished string matches to the end of the body in one attempt, so no attempt
fails and none is repeated. Its brackets are still counted (they always were), so the count
never goes down for any body.
"""
from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import json_file, json_limits, worker_guard
from app.config import Settings
from app.main import create_app

T0 = 1_800_000_000
OPERATOR = "operator-token-that-is-long-enough-123"

# The counter as it was up to 0.5.346, kept here to prove the new one never counts less.
_OLD_STRING = re.compile(rb'"(?:[^"\\]|\\.)*"', re.DOTALL)
_NOT_BRACKETS = bytes(b for b in range(256) if b not in b"[]{}")


def old_depth(raw: bytes) -> int:
    depth = deepest = 0
    for b in _OLD_STRING.sub(b"", raw).translate(None, _NOT_BRACKETS):
        depth += 1 if b in (0x5B, 0x7B) else -1
        deepest = max(deepest, depth)
    return deepest


def reference_depth(raw: bytes) -> int:
    """A plain character-by-character reading, written independently of the regex: text
    inside a finished string doesn't count; an unfinished string's brackets do."""
    spans: list[tuple[int, int]] = []
    i, n = 0, len(raw)
    while i < n:
        if raw[i] != 0x22:
            i += 1
            continue
        j = i + 1
        while j < n and raw[j] != 0x22:
            j += 2 if raw[j] == 0x5C else 1
        if j >= n:
            break  # unfinished: leave it in
        spans.append((i, j + 1))
        i = j + 1
    kept = bytearray()
    last = 0
    for a, b in spans:
        kept += raw[last:a]
        last = b
    kept += raw[last:]
    depth = deepest = 0
    for b in bytes(kept).translate(None, _NOT_BRACKETS):
        depth += 1 if b in (0x5B, 0x7B) else -1
        deepest = max(deepest, depth)
    return deepest


# Bodies shaped to make the old expression start a fresh, failing attempt at every quote.
def hostile(size: int, shape: str) -> bytes:
    pairs = size // 2
    if shape == "escaped quotes":
        return b'"' + b'\\"' * pairs
    if shape == "inside an object":
        return b'{"payload": "' + b'\\"' * pairs
    if shape == "ends on a backslash":
        return b'"' + b'\\"' * pairs + b"\\"
    if shape == "as UTF-16":  # decoded to UTF-8 first, then counted
        return ('"' + '\\"' * (pairs // 2)).encode("utf-16-le")
    raise AssertionError(shape)


SHAPES = ["escaped quotes", "inside an object", "ends on a backslash", "as UTF-16"]


def timed(fn, *args) -> tuple[object, float]:
    start = time.perf_counter()
    out = fn(*args)
    return out, time.perf_counter() - start


@pytest.mark.parametrize("shape", SHAPES)
def test_a_hostile_body_at_the_default_limit_is_counted_at_once(shape: str) -> None:
    raw = hostile(256 * 1024, shape)
    depth, took = timed(json_limits.json_depth, raw)
    assert took < 1.0, f"{took:.2f} s for {len(raw)} bytes"  # 0.5.346: about 5 minutes
    assert depth <= 1


def test_four_megabytes_of_it_is_still_quick() -> None:
    """The file readers take up to 4 MB (`MAX_JSON_BYTES`)."""
    raw = hostile(json_file.MAX_JSON_BYTES, "escaped quotes")
    _, took = timed(json_limits.json_depth, raw)
    assert took < 3.0, f"{took:.2f} s"


def test_time_grows_in_step_with_size_not_its_square() -> None:
    small = min(timed(json_limits.json_depth, hostile(128 * 1024, "escaped quotes"))[1]
                for _ in range(3))
    big = min(timed(json_limits.json_depth, hostile(1024 * 1024, "escaped quotes"))[1]
              for _ in range(3))
    # 8 times the bytes: about 8 times the time when linear, 64 times when quadratic.
    assert big < max(small, 0.002) * 24, (small, big)


def test_the_coordinator_refuses_the_hostile_body_quickly(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "db.sqlite3", operator_token=OPERATOR,
                        rate_limit_per_minute=0, auth_failure_limit=0)
    client = TestClient(create_app(settings, clock=lambda: T0),
                        raise_server_exceptions=False, base_url="http://127.0.0.1:8000")
    raw = hostile(250 * 1024, "inside an object")  # under the 256 KiB default
    start = time.perf_counter()
    r = client.post("/v1/jobs", content=raw, headers={"Content-Type": "application/json"})
    took = time.perf_counter() - start
    assert took < 3.0, f"{took:.2f} s"
    assert 400 <= r.status_code < 500, r.text
    assert r.status_code != 500
    # And the coordinator still answers straight after.
    assert client.get("/health").status_code == 200


def test_a_file_reader_refuses_the_hostile_file_quickly() -> None:
    raw = hostile(json_file.MAX_JSON_BYTES - 64, "inside an object")
    start = time.perf_counter()
    with pytest.raises(json_file.UnsafeJSONError):
        json_file.parse(raw, "manifest")
    assert time.perf_counter() - start < 3.0


def test_a_worker_refuses_a_hostile_reply_quickly() -> None:
    raw = hostile(1024 * 1024, "inside an object")
    start = time.perf_counter()
    with pytest.raises(worker_guard.CoordinatorError):
        worker_guard.parse_json(raw)
    assert time.perf_counter() - start < 3.0


@pytest.mark.parametrize("raw,depth", [
    (b'{"a": [1, 2, {"b": "]]]"}]}', 3),          # brackets inside a string don't count
    (b'["\\"[[[", 1]', 1),                          # an escaped quote doesn't end a string
    (b'["\\\\", [[]]]', 3),                         # an escaped backslash does let it end
    (b'"abc' + b"[" * 40, 40),                      # an unfinished string: still counted
    (b'"\\' + b"[" * 40, 40),                       # ... even straight after a backslash
    (b'[[["x"]]] "' + b"{" * 50, 50),               # a finished part, then an unfinished one
    (b'[[["x" "' + b"{" * 50, 53),                  # ... with the finished part still open
    (b'["\\\n[[[", 1]', 1),                         # a backslash before a newline escapes it
    (b"[" * 33 + b"]" * 33, 33),
    (b"", 0),
])
def test_the_count_is_what_it_was(raw: bytes, depth: int) -> None:
    assert json_limits.json_depth(raw) == depth
    assert old_depth(raw) == depth


def test_deep_nesting_behind_a_hostile_string_is_still_refused() -> None:
    raw = b"[" * 40 + b'"' + b'\\"' * 100_000
    assert json_limits.json_depth(raw) >= 40
    with pytest.raises(json_file.UnsafeJSONError, match="nested deeper"):
        json_file.parse(raw, "manifest")


def test_never_less_than_before_and_equal_to_a_plain_reading() -> None:
    rng = random.Random(347)
    alphabet = b'[]{}"\\a ,:'
    for _ in range(4000):
        raw = bytes(rng.choice(alphabet) for _ in range(rng.randint(0, 40)))
        new = json_limits.json_depth(raw)
        assert new == reference_depth(raw), raw
        assert new >= old_depth(raw), raw


def test_real_json_counts_the_same_as_before() -> None:
    rng = random.Random(1347)

    def value(level: int) -> object:
        pick = rng.randint(0, 5 if level < 6 else 2)
        if pick == 0:
            return rng.randint(-5, 5)
        if pick == 1:
            return "".join(rng.choice('ab"\\[]{}\u2200\U0001F6A4') for _ in range(rng.randint(0, 8)))
        if pick == 2:
            return None
        if pick in (3, 4):
            return [value(level + 1) for _ in range(rng.randint(0, 3))]
        return {f"k{i}": value(level + 1) for i in range(rng.randint(0, 3))}

    for _ in range(1500):
        for ascii_only in (True, False):
            raw = json.dumps(value(0), ensure_ascii=ascii_only).encode()
            assert json_limits.json_depth(raw) == old_depth(raw) == reference_depth(raw), raw
