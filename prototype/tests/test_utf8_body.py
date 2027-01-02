"""Request bodies in UTF-16 or UTF-32 (`utf8-body-v1`, code audit, 146th pass).

The coordinator's nesting guard (`input-limits-v1`, first pass) counts brackets byte by
byte and skips anything between `"` bytes. That is right for UTF-8, the only encoding any
client of ours sends. But Python's JSON reader, which FastAPI uses, also reads UTF-16 and
UTF-32 when the bytes look like them, and there one character can contain a `"` byte:
`∀` (U+2200) is `00 22` in UTF-16-LE. So in a body like

    ["∀", [[[[ ... 10,000 levels ... ]]]], "∀"]     sent as UTF-16 or UTF-32

the guard paired the wrong quote bytes, saw depth 1 and let it through, and the parser
then ran out of recursion depth. Before this pass the coordinator still answered 400, but
only because FastAPI turns any parsing exception into "There was an error parsing the
body"; the guard itself was not doing its job. A normal job sent as UTF-16 or UTF-32 was
accepted (200): the coordinator read the same bytes differently from every tool that
treats them as UTF-8.

Now the coordinator refuses a body Python's JSON reader would read as anything but UTF-8
(400, saying so), and `json_depth` counts brackets in the text the parser will see, so the
guard holds for any future caller that hands it raw bytes.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import input_limits
from app.json_limits import MAX_JSON_DEPTH, json_depth
from tests.auth_helpers import OP
from tests.test_input_limits import make

JSON = {"Content-Type": "application/json"}
WIDE = ("utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be")
DEEP = 10_000


def quote_trick(levels: int = DEEP) -> str:
    """Valid JSON whose `∀` characters carry a `"` byte in UTF-16 and UTF-32."""
    return '["\u2200", ' + "[" * levels + "]" * levels + ', "\u2200"]'


# -- the counter -----------------------------------------------------------------------------

@pytest.mark.parametrize("encoding", WIDE)
def test_the_counter_sees_the_nesting_the_parser_sees(encoding: str) -> None:
    raw = quote_trick(50).encode(encoding)
    assert json.loads(raw)  # Python's reader really takes it
    assert json_depth(raw) == 51


@pytest.mark.parametrize("encoding", WIDE)
def test_plain_wide_text_is_counted_the_same(encoding: str) -> None:
    raw = '{"a": [1, {"b": [2]}], "s": "[[[["}'.encode(encoding)
    assert json_depth(raw) == 4


def test_utf8_is_counted_as_before() -> None:
    assert json_depth(quote_trick(50).encode("utf-8")) == 51
    assert json_depth(b'\xef\xbb\xbf[[1]]') == 2  # a UTF-8 byte-order mark changes nothing
    assert json_depth(b'["\\"[[[[", [[]]]') == 3


def test_wide_bytes_that_do_not_decode_are_counted_raw() -> None:
    # An odd number of bytes after a UTF-16 mark: the parser can't read it either.
    raw = b"\xff\xfe[\x00[\x00["
    assert json_depth(raw) == 3


# -- the coordinator -------------------------------------------------------------------------

@pytest.mark.parametrize("encoding", WIDE)
def test_the_deep_quote_trick_is_refused_by_the_guard_not_the_parser(tmp_path: Path,
                                                                     encoding: str) -> None:
    client = make(tmp_path)
    raw = quote_trick().encode(encoding)
    assert len(raw) < input_limits.DEFAULT_MAX_BODY_BYTES  # small enough to get past the size limit
    r = client.post("/v1/workers/register", content=raw, headers=JSON)  # no login needed
    assert r.status_code == 400, r.text
    assert "UTF-8" in r.json()["detail"]
    assert "error parsing" not in r.text


@pytest.mark.parametrize("encoding", WIDE)
def test_a_normal_job_in_utf16_or_utf32_is_refused_and_not_queued(tmp_path: Path,
                                                                  encoding: str) -> None:
    client = make(tmp_path)
    raw = json.dumps({"payload": "hello"}).encode(encoding)
    r = client.post("/v1/jobs", content=raw, headers=JSON | OP)
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert "UTF-8" in detail and "utf-" in detail.split("UTF-8", 1)[1]  # names what it read
    assert sum(client.app.state.ledger.status_counts().values()) == 0


def test_utf8_jobs_with_any_characters_still_work(tmp_path: Path) -> None:
    client = make(tmp_path)
    for text in ("hello", "\u2200 boats \u26f5 \U0001f6a4", "\u00e9t\u00e9", "\u5c00\u2200"):
        r = client.post("/v1/jobs", content=json.dumps({"payload": text},
                                                       ensure_ascii=False).encode("utf-8"),
                        headers=JSON | OP)
        assert r.status_code == 200, r.text
        assert r.json()["payload"] == text


def test_a_utf8_byte_order_mark_is_still_accepted(tmp_path: Path) -> None:
    # Some Windows tools add one; Python's reader skips it, and it hides no brackets.
    client = make(tmp_path)
    r = client.post("/v1/jobs", content=b"\xef\xbb\xbf" + json.dumps({"payload": "x"}).encode(),
                    headers=JSON | OP)
    assert r.status_code == 200, r.text


def test_deep_utf8_is_still_refused_as_nesting(tmp_path: Path) -> None:
    client = make(tmp_path)
    r = client.post("/v1/workers/register", content=quote_trick().encode("utf-8"),
                    headers=JSON)
    assert r.status_code == 400
    assert "nested" in r.json()["detail"]
    assert str(MAX_JSON_DEPTH) in r.json()["detail"]


def test_the_refusal_is_logged_and_counted_like_other_refusals(tmp_path: Path,
                                                               caplog: pytest.LogCaptureFixture
                                                               ) -> None:
    client = make(tmp_path, per_minute=2)
    raw = json.dumps({"payload": "secret-ish words"}).encode("utf-16")
    with caplog.at_level("INFO"):
        statuses = [client.post("/v1/jobs", content=raw, headers=JSON | OP).status_code
                    for _ in range(3)]
    assert statuses[:2] == [400, 400] and statuses[2] == 429
    assert "secret-ish" not in caplog.text
