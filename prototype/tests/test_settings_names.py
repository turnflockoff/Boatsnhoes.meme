"""`settings-names-v1` (code audit pass 32): a setting name that nobody reads.

Before 0.5.84 a typo'd, duplicated or unreadable name in `.env` was ignored without a word,
so a protection the owner had switched on stayed off (POINTS_TABLES, BNH_COORDINATOR_KY,
lower-case names, a forgotten second line, `TRUSTED PROXIES=`). These tests go through the
real `config.get_settings()` and the real worker start-up, with a real `.env` file.
"""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient

import demo_worker
from app import config, settings_names
from app.config import Settings, get_settings
from app.main import create_app
from app.settings_names import KNOWN_SETTINGS, SettingsNameError, check, looks_like
from tests.auth_helpers import OP, OPERATOR

PROTO = Path(__file__).resolve().parents[1]
KEY = "3b6a27bcceb6a42d62a3a8d02a6f0d73653215771de243a63ac048a18b59da29"


@pytest.fixture
def dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Write a `.env`, load it the way `load_dotenv` does (a value already in the
    environment is kept) and point the coordinator's check at it. The environment is first
    cleared of every known setting so only the file (and what the test sets) counts."""
    for name in list(os.environ):  # also anything this machine has that looks like one
        if name in KNOWN_SETTINGS or looks_like(name):
            monkeypatch.delenv(name, raising=False)
    path = tmp_path / ".env"

    def write(text: str) -> Path:
        path.write_text(text, encoding="utf-8")
        path.chmod(0o600)  # as the Quick start makes it (`env-file-v1`)
        monkeypatch.setattr(config, "_DOTENV_PATH", str(path))
        for name, value in dotenv_values(path).items():
            if value is not None and name not in os.environ:
                monkeypatch.setenv(name, value)
        return path
    return write


def problems(exc: pytest.ExceptionInfo[SettingsNameError]) -> list[str]:
    return [line[4:] for line in str(exc.value).splitlines() if line.startswith("  - ")]


# --- the coordinator refuses to start -------------------------------------------------

@pytest.mark.parametrize("typo, meant", [
    ("POINTS_TABLES=demo:sha256=1,llm:generate=10", "POINTS_TABLE"),
    (f"COORDINATOR_HANDOVER_PUBLIC_KY={KEY}", "COORDINATOR_HANDOVER_PUBLIC_KEY"),
    ("TIEBREAK_DECIDE=established-only", "TIEBREAK_DECIDES"),
    ("REWARD_SCORE=sim-points-v2-forfeit", "REWARD_SCORING"),
    ("auditor_pick=trusted-first", "AUDITOR_PICK"),
    ("RECHECK_DELAY_MAX=0", "RECHECK_DELAY_MAX_SECONDS"),
    ("TRUSTED_PROXY=127.0.0.1", "TRUSTED_PROXIES"),
    ("OPERATOR_TOKN=" + "x" * 40, "OPERATOR_TOKEN"),
    (f"BNH_COORDINATOR_KY={KEY}", "BNH_COORDINATOR_KEY"),
    ("DISK_RESERVE=500", "DISK_RESERVE_MB"),
    # Too short for a close spelling, but a known name with its last words cut off.
    ("LEASE=90", "LEASE_SECONDS"),
    ("PUBLIC_SETTLE=0", "PUBLIC_SETTLE_DELAY_SECONDS"),
])
def test_a_typo_in_env_stops_the_coordinator(dotenv, typo: str, meant: str) -> None:
    dotenv(f"LEASE_SECONDS=60\n{typo}\n")
    with pytest.raises(SettingsNameError) as exc:
        get_settings()
    [problem] = problems(exc)
    assert f"did you mean {meant}?" in problem and "(line 2)" in problem


def test_a_name_written_twice_stops_the_coordinator(dotenv) -> None:
    # The old code kept the LAST line: the limit the owner wrote first was switched off.
    dotenv("RATE_LIMIT_PER_MINUTE=60\nLEASE_SECONDS=60\n\n# later\nRATE_LIMIT_PER_MINUTE=0\n")
    with pytest.raises(SettingsNameError) as exc:
        get_settings()
    assert problems(exc) == ["RATE_LIMIT_PER_MINUTE is written 2 times in .env (lines 1, 5); "
                             "only the last one would count. Keep one."]


def test_a_line_dotenv_cannot_read_stops_the_coordinator(dotenv) -> None:
    dotenv("LEASE_SECONDS=60\nTRUSTED PROXIES=127.0.0.1\n")
    with pytest.raises(SettingsNameError) as exc:
        get_settings()
    assert problems(exc) == [".env line 2 can't be read, so it would be skipped (write it as "
                             "NAME=value, the name without spaces)"]


def test_every_problem_is_listed_at_once(dotenv) -> None:
    dotenv("POINTS_TABLES=x\nLEASE_SECONDS=5\nLEASE_SECONDS=6\nBAD LINE=1\n")
    with pytest.raises(SettingsNameError) as exc:
        get_settings()
    assert len(problems(exc)) == 3


def test_messages_never_show_values(dotenv) -> None:
    secret = "s3cret-" + "z" * 40
    dotenv(f"OPERATOR_TOKN={secret}\nOPERATOR_TOKEN={secret}\nOPERATOR_TOKEN={secret}\n")
    with pytest.raises(SettingsNameError) as exc:
        get_settings()
    assert "s3cret" not in str(exc.value)


def test_hostile_names_are_shown_as_plain_ascii(dotenv) -> None:
    dotenv("POINTS_TABL‮E=1\nPOINTS_TABLE\u009b=2\n")
    with pytest.raises(SettingsNameError) as exc:
        get_settings()
    text = str(exc.value)
    assert all(" " <= ch <= "~" or ch == "\n" for ch in text)
    assert len(problems(exc)) == 2


def test_errors_are_value_errors_like_other_bad_settings() -> None:
    assert issubclass(SettingsNameError, ValueError)


# --- what still starts ----------------------------------------------------------------

def test_the_example_file_starts_cleanly(dotenv) -> None:
    dotenv((PROTO / ".env.example").read_text(encoding="utf-8"))
    settings = get_settings()
    assert settings.settings_warnings == ()


def test_a_clean_env_with_comments_exports_and_driver_options_starts(dotenv) -> None:
    dotenv("# coordinator\nexport LEASE_SECONDS=90\nAUDITOR_PICK=trusted-first\n"
           "RADV_PERFTEST=sam\nGGML_VK_DISABLE_F16=1\nLLM_VK_DEVICE=0\n")
    settings = get_settings()
    assert settings.lease_seconds == 90 and settings.auditor_pick == "trusted-first"
    assert settings.settings_warnings == ()


def test_no_env_file_is_fine(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config, "_DOTENV_PATH", "")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "db.sqlite3"))
    assert isinstance(get_settings(), Settings)


def test_the_retired_secret_keeps_its_own_message(dotenv, caplog) -> None:
    dotenv("PROTOTYPE_SECRET=old\n")
    settings = get_settings()
    assert settings.settings_warnings == ()
    assert any("PROTOTYPE_SECRET is no longer used" in r.getMessage() for r in caplog.records)


# --- warnings: started, but told ------------------------------------------------------

def test_an_unknown_unrelated_name_is_a_warning(dotenv) -> None:
    dotenv("LEASE_SECONDS=60\nMY_NOTES=hello\n")
    settings = get_settings()
    assert settings.settings_warnings == (
        "MY_NOTES in .env (line 2) is not a setting any part of the prototype reads; it is "
        "ignored",)


def test_a_typo_in_the_environment_is_a_warning(dotenv, monkeypatch) -> None:
    # Other programs put their own names in the environment, so this can't refuse.
    dotenv("LEASE_SECONDS=60\n")
    monkeypatch.setenv("POINTS_TABLES", "demo:sha256=1,llm:generate=10")
    settings = get_settings()
    assert settings.settings_warnings == (
        "POINTS_TABLES in the environment is not a setting; did you mean POINTS_TABLE? It is "
        "ignored",)


def test_a_setting_the_environment_overrides_is_a_warning(dotenv, monkeypatch) -> None:
    # python-dotenv never replaces a value that is already set (e.g. by a systemd unit), so
    # editing .env did nothing and nobody said so.
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "0")
    dotenv("RATE_LIMIT_PER_MINUTE=60\n")
    settings = get_settings()
    assert settings.rate_limit_per_minute == 0
    [warning] = settings.settings_warnings
    assert warning.startswith("RATE_LIMIT_PER_MINUTE is set both in .env and in the "
                              "environment")
    assert "60" not in warning


def test_the_same_value_in_both_places_is_not_a_warning(dotenv, monkeypatch) -> None:
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "60")
    dotenv("RATE_LIMIT_PER_MINUTE=60\n")
    assert get_settings().settings_warnings == ()


def test_warnings_are_logged_and_on_the_operator_health_page(dotenv, caplog,
                                                             tmp_path: Path) -> None:
    dotenv("LEASE_SECONDS=60\nMY_NOTES=hello\n")
    settings = get_settings()
    assert any("MY_NOTES" in r.getMessage() for r in caplog.records if r.name == "bnh.config")
    settings = Settings(database_path=tmp_path / "h.sqlite3", operator_token=OPERATOR,
                        settings_warnings=settings.settings_warnings)
    body = TestClient(create_app(settings), base_url="http://127.0.0.1:8000").get("/v1/operator/health", headers=OP).json()
    assert any(w.startswith("setting name: MY_NOTES in .env") for w in body["warnings"])


# --- the worker -----------------------------------------------------------------------

@pytest.fixture
def worker_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # The worker loads .env into the real environment. Every known name starts out unset;
    # afterwards the whole environment is put back. Before 0.5.142 only the known names
    # were put back, so the misspelled BNH_COORDINATOR_KY a test wrote on purpose stayed
    # set for every later test in the process (`test-leaks-v1`, tests/conftest.py).
    saved = dict(os.environ)
    for name in KNOWN_SETTINGS | {"MY_NOTES"}:
        os.environ.pop(name, None)
    path = tmp_path / ".env"
    monkeypatch.setattr(demo_worker, "find_dotenv", lambda: str(path))

    def write(text: str) -> None:
        path.write_text(text, encoding="utf-8")
        path.chmod(0o600)  # `env-file-v1`
    yield write
    for name in [n for n in os.environ if n not in saved]:
        del os.environ[name]
    os.environ.update(saved)


def test_the_worker_stops_on_a_typo_before_trusting_any_key(worker_dotenv, monkeypatch,
                                                            capsys) -> None:
    # Old code: BNH_COORDINATOR_KY was ignored and the worker pinned whatever key it saw.
    worker_dotenv(f"BNH_COORDINATOR_KY={KEY}\n")
    contacted = []
    monkeypatch.setattr(demo_worker, "load_or_pin_coordinator_key",
                        lambda *a, **k: contacted.append(a))
    with pytest.raises(SystemExit) as exc:
        demo_worker._main(["--once"])
    assert "did you mean BNH_COORDINATOR_KEY?" in str(exc.value.code)
    assert str(exc.value.code).startswith("Stopped:")
    assert contacted == []
    assert KEY not in str(exc.value.code)


def test_the_worker_loads_a_clean_file_and_prints_notes(worker_dotenv, capsys) -> None:
    worker_dotenv(f"BNH_COORDINATOR_KEY={KEY}\nMY_NOTES=x\n")
    demo_worker.load_settings_file()
    err = capsys.readouterr().err
    assert "Note (settings-names-v1): MY_NOTES in .env" in err
    import os
    assert os.environ["BNH_COORDINATOR_KEY"] == KEY


# --- the list of names stays complete -------------------------------------------------

# Read from the environment but set by the system, not by the owner (sudo sets SUDO_USER),
# or read only to check it: `code_files` reads LD_LIBRARY_PATH to check the folders the
# system loader takes libraries from (`loaded-libs-v1`); it is never a project setting.
NOT_SETTINGS = {"SUDO_USER", "LD_LIBRARY_PATH"}


def _reads_environment(func: ast.expr) -> bool:
    """getenv(...), _int_env(...) and friends, or <environ>.get(...) (not any dict's .get)."""
    if isinstance(func, ast.Name):
        return func.id in {"getenv", "_int_env", "_rate_env", "_bool_env"}
    if not isinstance(func, ast.Attribute):
        return False
    if func.attr in {"getenv", "_int_setting"}:
        return True
    target = func.value
    named = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
    return func.attr == "get" and named in {"environ", "env"}


def _names_read_by_the_code() -> set[str]:
    names: set[str] = set()
    for path in [*sorted((PROTO / "app").glob("*.py")), PROTO / "demo_worker.py"]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            if not (_reads_environment(node.func)
                    or getattr(node.func, "id", "") == "_int_setting"):
                continue
            for arg in node.args:
                if (isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                        and re.fullmatch(r"[A-Z][A-Z0-9]*(_[A-Z0-9]+)+", arg.value)):
                    names.add(arg.value)
    return names


def test_every_name_the_code_reads_is_known() -> None:
    read = _names_read_by_the_code()
    assert {"POINTS_TABLE", "BNH_COORDINATOR_KEY", "LLM_VK_DEVICE", "LOG_FORMAT",
            "RECHECK_RELEASE_TICK_SECONDS"} <= read  # the scan itself works
    allowed = KNOWN_SETTINGS | settings_names.RETIRED_SETTINGS | settings_names.SYSTEM_NAMES
    missing = {n for n in read if n not in allowed | NOT_SETTINGS
               and not n.startswith(settings_names.SYSTEM_PREFIXES)}
    assert missing == set()


def test_every_name_in_the_example_file_is_known() -> None:
    text = (PROTO / ".env.example").read_text(encoding="utf-8")
    named = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", text, flags=re.MULTILINE))
    assert len(named) > 30
    assert named - KNOWN_SETTINGS == set()


def test_no_known_name_looks_like_another() -> None:
    # Otherwise a correct name could never be told from a typo of its neighbour.
    for name in KNOWN_SETTINGS:
        assert looks_like(name.lower()) == name


@pytest.mark.parametrize("name", [
    "PATH", "HOME", "LANG", "PWD", "SHELL", "USER", "TERM", "DATABASE_URL", "PYTHONPATH",
    "VIRTUAL_ENV", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE", "LOG", "MODEL", "DISK",
    "INVOCATION_ID", "JOURNAL_STREAM", "SSH_CONNECTION", "XDG_CONFIG_HOME", "TZ",
    # what GitHub Actions sets, where these tests run
    "CI", "GITHUB_TOKEN", "GITHUB_ACTIONS", "GITHUB_REF_NAME", "GITHUB_RUN_ATTEMPT",
    "GITHUB_STEP_SUMMARY", "GITHUB_WORKSPACE", "RUNNER_TEMP", "RUNNER_TOOL_CACHE",
    "RUNNER_DEBUG", "ImageOS", "pythonLocation", "Python_ROOT_DIR", "AGENT_TOOLSDIRECTORY",
])
def test_common_environment_names_are_not_typos(name: str) -> None:
    assert check(None, {name: "1"}).warnings == []
