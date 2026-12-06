"""`env-file-v1` (code audit seventy-second pass): who else can read or change `.env`.

Shown on 0.5.135 with a real second account (`nobody`) on the machine:

  * the Quick start's `cp .env.example .env` + `echo OPERATOR_TOKEN=... >> .env` left the
    file 0644; `nobody` printed the operator token, and the coordinator started anyway;
  * with `.env` 0666, `nobody` rewrote `TIEBREAK=false` and every `AUDIT_RATE*` to 0, and
    the next start switched off re-checks and tie-breakers without a word;
  * with no `prototype/.env`, python-dotenv's `find_dotenv` loaded a `.env` that `nobody`
    had dropped in a shared folder above the clone (the same four lines).

These tests go through the real `config.get_settings()` and the real worker start-up, with
real files. Ownership is faked by moving `os.geteuid` when the tests don't run as root
(they can't chown); the real second-account test runs only as root.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from dotenv import dotenv_values

import demo_worker
from app import config, env_file, settings_names
from app.config import Settings, get_settings
from app.settings_names import KNOWN_SETTINGS, SettingsNameError, looks_like

PROTO = Path(__file__).resolve().parents[1]
TOKEN = "tok-" + "Q" * 44
CODE = "bnhe_" + "C" * 43

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
pytestmark = posix_only


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch):
    """Only the file (and what a test sets) counts. The worker's start-up loads `.env` into
    the real environment before it checks it; setenv-then-delenv makes monkeypatch put
    every name back as it was afterwards, so nothing leaks into later tests."""
    for name in list(os.environ):
        if name in KNOWN_SETTINGS or looks_like(name) or name.startswith("MY_"):
            monkeypatch.delenv(name, raising=False)
    for name in KNOWN_SETTINGS | {"MY_NOTES", "MY_API_TOKEN"}:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """An owner-only folder like a fresh clone in one's home (pytest's is 0700 too)."""
    folder = tmp_path / "prototype"
    folder.mkdir(mode=0o755)
    folder.chmod(0o755)
    return folder


@pytest.fixture
def private_groups(monkeypatch: pytest.MonkeyPatch):
    """Pin the "is my group only me?" answer so group bits behave the same on every machine."""
    def pin(answer: bool) -> None:
        monkeypatch.setattr(env_file, "_private_group", lambda gid, uid: answer)
    pin(False)
    return pin


def write_env(monkeypatch: pytest.MonkeyPatch, path: Path, text: str, mode: int) -> Path:
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    monkeypatch.setattr(config, "_DOTENV_PATH", str(path))
    for name, value in dotenv_values(path).items():
        if value is not None and name not in os.environ:
            monkeypatch.setenv(name, value)
    return path


def problems(exc: pytest.ExceptionInfo[SettingsNameError]) -> list[str]:
    return [line[4:] for line in str(exc.value).splitlines() if line.startswith("  - ")]


def refused(monkeypatch, path: Path, text: str, mode: int) -> list[str]:
    write_env(monkeypatch, path, text, mode)
    with pytest.raises(SettingsNameError) as exc:
        get_settings()
    assert TOKEN not in str(exc.value) and CODE not in str(exc.value), "never a value"
    assert "env-file-v1" in str(exc.value).splitlines()[0]
    return problems(exc)


def as_someone_else(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    """Make `path` belong to another account: really (root) or by moving our own uid."""
    if os.geteuid() == 0:
        os.chown(path, 65534, 65534)
    else:
        mine = os.geteuid()
        monkeypatch.setattr(env_file.os, "geteuid", lambda: mine + 12345)


# --- 1. a token other users can read --------------------------------------------------

def test_the_old_quick_start_file_0644_with_a_token_stops_the_coordinator(
        monkeypatch, home, private_groups) -> None:
    # Old code: started without a word; `nobody` printed the token.
    [problem] = refused(monkeypatch, home / ".env", f"LEASE_SECONDS=60\nOPERATOR_TOKEN={TOKEN}\n",
                        0o644)
    assert "holds OPERATOR_TOKEN and other users on this machine can read it" in problem
    assert f"chmod 600 {home / '.env'}" in problem
    assert "make a new OPERATOR_TOKEN" in problem


@pytest.mark.parametrize("mode", [0o604, 0o640], ids=oct)
def test_read_by_group_or_others_both_count(monkeypatch, home, private_groups, mode) -> None:
    [problem] = refused(monkeypatch, home / ".env", f"SUBMITTER_TOKEN={TOKEN}\n", mode)
    assert "holds SUBMITTER_TOKEN" in problem


def test_every_secret_is_named_and_none_shown(monkeypatch, home, private_groups) -> None:
    [problem] = refused(monkeypatch, home / ".env",
                        f"OPERATOR_TOKEN={TOKEN}\nSUBMITTER_TOKEN={TOKEN}x\n"
                        f"BNH_ENROLLMENT_CODE={CODE}\nMY_API_TOKEN=abc\n", 0o644)
    assert "BNH_ENROLLMENT_CODE, MY_API_TOKEN, OPERATOR_TOKEN, SUBMITTER_TOKEN" in problem
    assert "abc" not in problem


def test_owner_only_file_with_a_token_starts(monkeypatch, home) -> None:
    write_env(monkeypatch, home / ".env", f"OPERATOR_TOKEN={TOKEN}\n", 0o600)
    settings = get_settings()
    assert settings.operator_token == TOKEN and settings.settings_warnings == ()


def test_a_readable_file_without_secrets_still_starts(monkeypatch, home, private_groups) -> None:
    # The example file copied as is: empty token lines, public keys, a non-secret AUTH_ name.
    text = (PROTO / ".env.example").read_text(encoding="utf-8")
    text += "MY_NOTES=me\nCOORDINATOR_SIGNING_KEY_FILE=./k.key\n"  # not secrets
    write_env(monkeypatch, home / ".env", text, 0o644)
    assert isinstance(get_settings(), Settings)


def test_which_names_are_secret() -> None:
    is_secret = settings_names.is_secret
    for name in ("OPERATOR_TOKEN", "SUBMITTER_TOKEN", "BNH_ENROLLMENT_CODE", "PROTOTYPE_SECRET",
                 "MY_API_TOKEN", "DB_PASSWORD", "GITHUB_TOKEN", "some_auth_cookie"):
        assert is_secret(name), name
    for name in ("COORDINATOR_HANDOVER_PUBLIC_KEY", "BNH_COORDINATOR_KEY", "BNH_HANDOVER_KEY",
                 "COORDINATOR_SIGNING_KEY_FILE", "AUTH_FAILURE_LIMIT", "LEASE_SECONDS",
                 "MY_NOTES"):
        assert not is_secret(name), name


def test_empty_token_lines_are_not_secrets(monkeypatch, home, private_groups) -> None:
    # `.env.example` style: the names are there, the values not yet.
    write_env(monkeypatch, home / ".env", "OPERATOR_TOKEN=\nSUBMITTER_TOKEN=\nLEASE_SECONDS=60\n",
              0o644)
    assert get_settings().operator_token is None


# --- 2. a file other users can change -------------------------------------------------

@pytest.mark.parametrize("mode", [0o666, 0o646, 0o602], ids=oct)
def test_a_file_others_can_change_stops_the_coordinator(monkeypatch, home, private_groups,
                                                         mode) -> None:
    # Old code: `nobody` set TIEBREAK=false and every AUDIT_RATE* to 0; it started.
    found = refused(monkeypatch, home / ".env",
                    "TIEBREAK=false\nAUDIT_RATE=0\nAUDIT_RATE_NEW=0\nAUDIT_RATE_SUSPECT=0\n", mode)
    assert any(p.startswith("other users can change .env") and "chmod 600" in p
               for p in found), found


def test_group_bits_count_when_someone_else_is_in_the_group(monkeypatch, home,
                                                             private_groups) -> None:
    found = refused(monkeypatch, home / ".env", f"OPERATOR_TOKEN={TOKEN}\n", 0o660)
    assert len(found) == 2  # the group can change it and read the token


def test_a_private_group_of_ones_own_is_fine(monkeypatch, home, private_groups) -> None:
    # Debian/Ubuntu: umask 002 and a group holding only the owner; a clone is 0775.
    private_groups(True)
    home.chmod(0o775)
    write_env(monkeypatch, home / ".env", f"OPERATOR_TOKEN={TOKEN}\n", 0o660)
    assert get_settings().operator_token == TOKEN


def test_private_group_detection_on_this_machine(home) -> None:
    import grp
    import pwd
    info = os.stat(home)
    group = grp.getgrgid(info.st_gid)
    others_in_it = [m for m in group.gr_mem if m != pwd.getpwuid(info.st_uid).pw_name]
    others_in_it += [p.pw_name for p in pwd.getpwall()
                     if p.pw_gid == info.st_gid and p.pw_uid != info.st_uid]
    assert env_file._private_group(info.st_gid, info.st_uid) is (not others_in_it)
    assert env_file._private_group(2 ** 31 - 7, info.st_uid) is False  # unknown group


@pytest.mark.parametrize("members, primary_of_others, private", [
    ([], [], True),
    (["alice"], [], True),
    (["alice", "bob"], [], False),       # bob was added to alice's group
    ([], [("bob", 1001, 1000)], False),  # bob's own primary group is alice's
])
def test_private_group_rules(monkeypatch, members, primary_of_others, private) -> None:
    import grp
    import pwd
    from types import SimpleNamespace as NS
    alice = NS(pw_name="alice", pw_uid=1000, pw_gid=1000)
    others = [NS(pw_name=n, pw_uid=u, pw_gid=g) for n, u, g in primary_of_others]
    monkeypatch.setattr(grp, "getgrgid", lambda gid: NS(gr_mem=members))
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: alice)
    monkeypatch.setattr(pwd, "getpwall", lambda: [alice, *others])
    assert env_file._private_group(1000, 1000) is private


# --- 3. a file someone else put there -------------------------------------------------

def test_a_file_another_account_made_stops_the_coordinator(monkeypatch, tmp_path,
                                                            private_groups) -> None:
    # Old code: find_dotenv found a `.env` in a shared folder above the clone and used it.
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o1777)
    path = write_env(monkeypatch, shared / ".env",
                     "TIEBREAK=false\nAUDIT_RATE=0\nAUDIT_RATE_NEW=0\nAUDIT_RATE_SUSPECT=0\n", 0o644)
    as_someone_else(monkeypatch, path)
    with pytest.raises(SettingsNameError) as exc:
        get_settings()
    # (Not as root, the folder is "someone else's" too: moving our uid moves both.)
    assert any("belongs to another user" in p and "if you didn't put it there, delete it" in p
               for p in problems(exc)), problems(exc)


def test_root_owned_file_is_accepted(monkeypatch, home) -> None:
    # A file root made (e.g. by a provisioning script) can't be changed by other accounts.
    write_env(monkeypatch, home / ".env", "LEASE_SECONDS=90\n", 0o644)
    real_fstat, mine = os.fstat, os.geteuid()
    monkeypatch.setattr(env_file.os, "fstat", lambda fd: _with_uid(real_fstat(fd), 0))
    monkeypatch.setattr(env_file.os, "geteuid", lambda: mine + 12345)
    home.chmod(0o755)
    monkeypatch.setattr(env_file, "_folders", lambda path: [])  # the folder is ours, not root's
    assert get_settings().lease_seconds == 90


def _with_uid(info: os.stat_result, uid: int) -> os.stat_result:
    fields = list(info)
    fields[stat.ST_UID] = uid
    return os.stat_result(fields)


# --- 5. the folder --------------------------------------------------------------------

def test_a_folder_others_can_write_stops_the_coordinator(monkeypatch, home,
                                                          private_groups) -> None:
    home.chmod(0o777)
    found = refused(monkeypatch, home / ".env", f"OPERATOR_TOKEN={TOKEN}\n", 0o600)
    want = f"other users can add or swap files in the folder of .env ({home}); run: chmod go-w"
    assert found == [f"{want} {home}"]


def test_a_sticky_shared_folder_is_fine_for_ones_own_file(monkeypatch, home) -> None:
    home.chmod(0o1777)
    write_env(monkeypatch, home / ".env", f"OPERATOR_TOKEN={TOKEN}\n", 0o600)
    assert get_settings().operator_token == TOKEN


def test_a_link_checks_the_real_files_folder_too(monkeypatch, home, tmp_path,
                                                  private_groups) -> None:
    open_folder = tmp_path / "open"
    open_folder.mkdir()
    real = open_folder / "settings.env"
    real.write_text(f"OPERATOR_TOKEN={TOKEN}\n")
    real.chmod(0o600)
    open_folder.chmod(0o777)
    (home / ".env").symlink_to(real)
    monkeypatch.setattr(config, "_DOTENV_PATH", str(home / ".env"))
    with pytest.raises(SettingsNameError) as exc:
        get_settings()
    want = f"other users can add or swap files in the folder of .env ({open_folder})"
    assert problems(exc) == [f"{want}; run: chmod go-w {open_folder}"]


# --- 1 (again): not a plain file ------------------------------------------------------

def test_a_named_pipe_is_refused_without_hanging(home) -> None:
    pipe = home / ".env"
    os.mkfifo(pipe)
    result: list[settings_names.Findings] = []
    worker = threading.Thread(target=lambda: result.append(settings_names.check(pipe, {})),
                              daemon=True)
    worker.start()
    worker.join(10)
    assert result, "the check hung on a named pipe"
    assert result[0].errors == [f".env ({pipe}) is not a regular file; make it a plain text file"]


def test_an_oversized_file_is_refused(home) -> None:
    path = home / ".env"
    path.write_bytes(b"# x\n" * (env_file.MAX_ENV_BYTES // 4 + 1))
    path.chmod(0o600)
    assert "too big for a settings file" in settings_names.check(path, {}).errors[0]


def test_missing_and_unreadable_files_stay_warnings(home) -> None:
    assert settings_names.check(home / "nothing-here", {}).errors == []


# --- every problem at once, with the name problems ------------------------------------

def test_name_problems_and_file_problems_are_listed_together(monkeypatch, home,
                                                              private_groups) -> None:
    found = refused(monkeypatch, home / ".env",
                    f"OPERATOR_TOKEN={TOKEN}\nPOINTS_TABLES=x\nLEASE_SECONDS=5\nLEASE_SECONDS=6\n",
                    0o666)
    assert len(found) == 4, found


# --- the worker -----------------------------------------------------------------------

def test_the_worker_stops_on_a_readable_enrollment_code_before_contacting_anyone(
        monkeypatch, home, private_groups) -> None:
    path = home / ".env"
    path.write_text(f"BNH_ENROLLMENT_CODE={CODE}\n")
    path.chmod(0o644)
    monkeypatch.setattr(demo_worker, "find_dotenv", lambda: str(path))
    contacted = []
    monkeypatch.setattr(demo_worker, "load_or_pin_coordinator_key",
                        lambda *a, **k: contacted.append(a))
    with pytest.raises(SystemExit) as exc:
        demo_worker._main(["--once"])
    message = str(exc.value.code)
    assert message.startswith("Stopped:") and "holds BNH_ENROLLMENT_CODE" in message
    assert CODE not in message and contacted == []


def test_the_worker_refuses_a_coordinator_key_planted_by_someone_else(
        monkeypatch, tmp_path, private_groups) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o1777)
    path = shared / ".env"
    path.write_text("BNH_COORDINATOR_KEY=" + "cd" * 32 + "\n")
    path.chmod(0o644)
    as_someone_else(monkeypatch, path)
    monkeypatch.setattr(demo_worker, "find_dotenv", lambda: str(path))
    with pytest.raises(SystemExit) as exc:
        demo_worker.load_settings_file()
    assert "belongs to another user" in str(exc.value.code)


# --- the Quick start makes a safe file -------------------------------------------------

def test_the_quick_start_copies_env_owner_only() -> None:
    text = (PROTO / "README.md").read_text(encoding="utf-8")
    start = text.index("## Quick start (Ubuntu)")
    section = text[start:text.index("\n## ", start + 1)]
    assert "    install -m 600 .env.example .env" in section
    assert "    cp .env.example .env" not in section


@pytest.mark.skipif(shutil.which("install") is None, reason="coreutils install")
def test_install_m_600_really_makes_an_owner_only_copy(tmp_path: Path) -> None:
    src = tmp_path / ".env.example"
    src.write_text("OPERATOR_TOKEN=\n")
    src.chmod(0o644)
    subprocess.run(["install", "-m", "600", str(src), str(tmp_path / ".env")], check=True)
    assert stat.S_IMODE((tmp_path / ".env").stat().st_mode) == 0o600


# --- with a real second account (root only, like the demo in the build log) ------------

@pytest.mark.skipif(os.geteuid() != 0 or shutil.which("setpriv") is None,
                    reason="needs root and setpriv to act as a second account")
def test_a_real_second_account_cannot_plant_settings(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o1777)
    clone = shared / "bnh" / "prototype"
    shutil.copytree(PROTO / "app", clone / "app", ignore=shutil.ignore_patterns("__pycache__"))
    as_nobody = ["setpriv", "--reuid=65534", "--regid=65534", "--clear-groups", "sh", "-c",
                 "printf 'TIEBREAK=false\\nAUDIT_RATE=0\\n' > .env"]
    subprocess.run(as_nobody, check=True, cwd=shared)  # (pytest's folders above are 0700)
    assert shared.joinpath(".env").stat().st_uid == 65534
    env = {k: v for k, v in os.environ.items()
           if k not in KNOWN_SETTINGS and not looks_like(k)}
    env["DATABASE_PATH"] = str(tmp_path / "db" / "x.sqlite3")
    script = "from app.config import get_settings, _DOTENV_PATH\nprint(_DOTENV_PATH)\nget_settings()"
    run = subprocess.run([sys.executable, "-c", script], cwd=clone, env=env,
                         capture_output=True, text=True, timeout=60, check=False)
    assert run.stdout.strip() == str(shared / ".env"), "python-dotenv looks in folders above"
    assert run.returncode != 0
    assert "belongs to another user (uid 65534)" in run.stderr
