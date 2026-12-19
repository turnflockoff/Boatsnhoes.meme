"""Limits for reading JSON from strangers, standard library only (`bare-python-v1`, 0.5.236).

  MAX_JSON_DEPTH / json_depth   how deeply brackets nest, counted without parsing.
  finite_float                  `parse_float` hook that refuses numbers like `1e400`.

These lived in `app/input_limits.py` (the coordinator's web middleware, which imports
FastAPI) and `app/worker_guard.py` (the worker's network code, which imports httpx).
`app/json_file.py` only needed these three names, but importing them pulled in both
packages, so `python3 -m app.phase3_check` on a rig's plain `python3`, the way USER_TODO
says to run it, stopped with "No module named 'fastapi'" before reading a byte. Both old
modules re-export the names, so existing callers keep working.
"""
from __future__ import annotations

import math
import re

# No coordinator request nests deeper than 2 (an object holding a list of names).
MAX_JSON_DEPTH = 32

_STRING = re.compile(rb'"(?:[^"\\]|\\.)*"', re.DOTALL)
_NOT_BRACKETS = bytes(b for b in range(256) if b not in b"[]{}")


def json_depth(raw: bytes) -> int:
    """The deepest bracket nesting in `raw`, ignoring brackets inside JSON strings.
    Doesn't check the JSON is valid; the framework's parser does that afterwards."""
    brackets = _STRING.sub(b"", raw).translate(None, _NOT_BRACKETS)
    depth = deepest = 0
    for b in brackets:
        depth += 1 if b in (0x5B, 0x7B) else -1  # [ {  vs  ] }
        deepest = max(deepest, depth)
    return deepest


def finite_float(text: str) -> float:
    """`parse_float` hook: `1e400` would otherwise quietly become infinity."""
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("number too big")
    return value
