"""`log-screen-v1` (code audit, thirtieth pass): what strangers can put in the coordinator's log.

The coordinator logs one line per request, and the line includes the URL path. Anyone who
can reach the coordinator chooses that path, with no key or token, and uvicorn decodes
`%xx` escapes before the app sees it. The JSON log escaped ESC and line feeds (JSON always
does), but it was written with `ensure_ascii=False`, so the 8-bit CSI byte (U+009B, acts
like ESC on some terminals), right-to-left marks (make the rest of the line read
backwards), NEL and the Unicode line/paragraph separators (line breaks to many log tools)
went to the operator's terminal and log files raw. The text log printed exception text raw.
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import pytest

from app import observability
from app.config import Settings
from app.main import create_app
from tests.auth_helpers import OPERATOR, FirstPickRng, WorkerClient

# Characters a terminal or a log tool acts on, beyond what JSON escapes anyway.
HOSTILE = {
    "csi-8bit": "\x9b",          # one-byte "escape code" start on some terminals
    "nel": "\x85",               # next line: a line break to Python's splitlines
    "line-sep": " ",        # line separator: a line break to many viewers
    "para-sep": " ",
    "rlo": "‮",             # right-to-left override: the rest of the line reads backwards
    "rlm": "‏",
    "lri": "⁦",
    "zwsp": "​",            # invisible
    "bom": "﻿",
    "file-sep": "\x1c",          # a line break to splitlines
    "esc": "\x1b",               # already escaped by JSON; kept so it stays that way
    "bell": "\x07",
    "newline": "\n",
}
POISON = "".join(HOSTILE.values())


def _clean(line: str) -> bool:
    """True if a terminal or log tool can't act on anything in `line`."""
    return line.isascii() and line.isprintable()


def _record(msg: str = "request", args: tuple = (), exc_info=None, **extra) -> logging.LogRecord:
    record = logging.LogRecord("bnh.test", logging.WARNING, __file__, 1, msg, args, exc_info)
    for name, value in extra.items():
        setattr(record, name, value)
    return record


def _raised(message: str):
    try:
        raise ValueError(message)
    except ValueError:
        return sys.exc_info()


@pytest.fixture
def client(tmp_path: Path) -> WorkerClient:
    settings = Settings(database_path=tmp_path / "db.sqlite3", operator_token=OPERATOR)
    return WorkerClient(create_app(settings, rng=FirstPickRng(7)))


# -- the real app: an anonymous request with a hostile path ---------------------------------

def test_an_anonymous_path_reaches_the_json_log_only_as_escapes(client, caplog) -> None:
    caplog.set_level(logging.INFO, logger="bnh")
    # %C2%9B = U+009B, %E2%80%AE = U+202E, %E2%80%A8 = U+2028, %C2%85 = U+0085
    r = client.get("/v1/jobs/%C2%9B2J%E2%80%AEevil%E2%80%A8%C2%85x")
    # Refused since 0.5.257 (`plain-path-v1`: no path here needs a %-escape), but still
    # logged, and nobody needed a key to get it into the log.
    assert r.status_code == 400
    fmt = observability.JsonFormatter()
    access = [r for r in caplog.records if r.name == "bnh.access"]
    assert len(access) == 1
    line = fmt.format(access[0])
    assert _clean(line), ascii(line)
    assert len(line.splitlines()) == 1
    # The operator still sees exactly what was sent, once the line is read as JSON.
    assert json.loads(line)["path"] == "/v1/jobs/\x9b2J‮evil \x85x"


def test_every_bnh_line_of_a_hostile_request_is_clean_in_both_formats(client, caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="bnh")
    client.get("/%C2%9B%E2%80%AE")
    client.post("/v1/jobs/%E2%80%AE/submit", json={"worker_id": "x"},
                headers={"Authorization": "Bearer " + "k" * 43})
    records = [r for r in caplog.records if r.name.startswith("bnh")]
    assert len(records) >= 2
    for fmt in (observability.JsonFormatter(), observability.TextFormatter()):
        for record in records:
            for line in fmt.format(record).split("\n"):
                assert _clean(line), (type(fmt).__name__, ascii(line))


# -- the JSON formatter ---------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_json_log_escapes_each_character_a_terminal_acts_on(name: str) -> None:
    bad = f"a{HOSTILE[name]}b"
    record = _record("result %s", (bad,), _raised(bad), path=bad, reason=[bad], detail={bad: bad})
    line = observability.JsonFormatter().format(record)
    assert _clean(line), ascii(line)
    assert len(line.splitlines()) == 1
    data = json.loads(line)
    assert data["path"] == bad and data["reason"] == [bad] and data["detail"] == {bad: bad}
    assert data["msg"] == f"result {bad}" and bad in data["error"]


def test_json_log_keeps_ordinary_non_ascii_exact_after_decoding() -> None:
    label = "⛵ ünïcödé owner"
    line = observability.JsonFormatter().format(_record(owner=label))
    assert line.isascii() and json.loads(line)["owner"] == label


# -- the text formatter ---------------------------------------------------------------------

def test_text_log_cleans_the_message_and_its_arguments() -> None:
    out = observability.TextFormatter().format(_record("refused %s", (POISON + "⛵",),
                                                       job_id="j-1"))
    assert "\n" not in out and _clean(out), ascii(out)
    assert "job_id=j-1" in out


def test_text_log_exception_text_cant_act_on_the_screen_or_fake_a_line() -> None:
    fake = "2026-01-01T00:00:00.000Z INFO    bnh.access: request status=200"
    record = _record("request failed", (), _raised(f"bad {POISON}\n{fake}"), status=500)
    out = observability.TextFormatter().format(record)
    first, *rest = out.split("\n")
    assert first.startswith(tuple("0123456789")) and "status=500" in first
    assert rest, "the traceback is still shown"
    for line in out.split("\n"):
        assert _clean(line), ascii(line)
    # Every traceback line is indented, so none of them can pass for a log line of its own.
    assert all(line.startswith(" ") for line in rest)
    assert not any(line.startswith("2026-01-01") for line in rest)
    assert any("ValueError" in line for line in rest)


def test_text_log_still_prints_plain_values_bare_and_quotes_the_rest() -> None:
    out = observability.TextFormatter().format(_record(job_id="j-1", owner="⛵ boat"))
    assert "job_id=j-1" in out and 'owner="\\u26f5 boat"' in out and _clean(out)
