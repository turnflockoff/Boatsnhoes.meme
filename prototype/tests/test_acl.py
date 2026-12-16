"""`acl-v1`: extra access lists (POSIX ACLs) count as "other accounts can change (or read)"
(app/acl.py, code audit seventy-fifth pass).

Found on 0.5.138 with real accounts (`rigowner` with a private group, and `nobody`):
`setfacl -m u:nobody:...` on the llama-cli folder, the model file and `.env` let `nobody`
plant a file, change the model and add a setting, and env-file-v1, run-files-v1 and
code-files-v1 all said "no problems". A folder's *default* list also made the `.pyc` files
Python wrote there changeable by `nobody`, whatever the umask.

Most tests below feed decoded lists in directly, so they run anywhere. The `real_*` tests
use `setfacl` on this machine's disk and are skipped where it is missing or unsupported.
"""
from __future__ import annotations

import errno
import os
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from app import acl, code_files, env_file, run_files

POSIX = os.name == "posix"
pytestmark = pytest.mark.skipif(not POSIX, reason="permissions are POSIX only")

STRANGER = 65534  # nobody


def raw(*entries: tuple[int, int, int], version: int = 2) -> bytes:
    return struct.pack("<I", version) + b"".join(struct.pack("<HHI", *e) for e in entries)


def access(*named: tuple[int, int, int], mask: int = 7) -> list[acl.Entry]:
    """An access list: owner rw, group r, the `named` entries, mask, other r."""
    return [acl.Entry(acl.USER_OBJ, 6, 0xFFFFFFFF), acl.Entry(acl.GROUP_OBJ, 4, 0xFFFFFFFF),
            *(acl.Entry(*n) for n in named), acl.Entry(acl.MASK, mask, 0xFFFFFFFF),
            acl.Entry(acl.OTHER, 4, 0xFFFFFFFF)]


@pytest.fixture(autouse=True)
def private_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every group is a private one (Debian/Ubuntu default): the case the bypass used."""
    monkeypatch.setattr(env_file, "_private_group", lambda gid, uid: gid == uid or gid == 0)
    monkeypatch.setattr(code_files, "_private_group", lambda gid, uid: gid == uid or gid == 0)


def lists(monkeypatch: pytest.MonkeyPatch, access_list=None, default_list=None,
          error: Exception | None = None) -> list:
    """Make acl.read return these lists; returns the calls made."""
    calls: list = []

    def fake(where, name=acl.ACCESS):
        calls.append((str(where), name))
        if error is not None:
            raise error
        return access_list if name == acl.ACCESS else default_list
    monkeypatch.setattr(acl, "read", fake)
    return calls


def own_file(tmp_path: Path, mode: int = 0o664, name: str = "f") -> Path:
    path = tmp_path / name
    path.write_text("x")
    path.chmod(mode)
    return path


# --- decoding -------------------------------------------------------------------------

def test_parse_decodes_the_kernel_format() -> None:
    entries = acl.parse(raw((acl.USER_OBJ, 6, 0xFFFFFFFF), (acl.USER, 6, STRANGER),
                            (acl.MASK, 6, 0xFFFFFFFF)))
    assert entries[1] == acl.Entry(acl.USER, 6, STRANGER)
    assert len(entries) == 3


@pytest.mark.parametrize("data", [b"", b"\x02\x00\x00", raw((1, 6, 0))[:-1],
                                  raw((1, 6, 0), version=1)])
def test_parse_refuses_bytes_that_dont_decode(data: bytes) -> None:
    with pytest.raises(acl.AclError):
        acl.parse(data)


def test_parse_refuses_absurdly_long_lists() -> None:
    with pytest.raises(acl.AclError):
        acl.parse(raw(*[(acl.USER, 6, i) for i in range(acl.MAX_ENTRIES + 1)]))


def test_read_returns_none_without_a_list(tmp_path: Path, monkeypatch) -> None:
    def no_list(where, name):
        raise OSError(errno.ENODATA, "No data available")
    monkeypatch.setattr(acl.os, "getxattr", no_list, raising=False)
    assert acl.read(tmp_path) is None


def test_read_raises_other_errors(tmp_path: Path, monkeypatch) -> None:
    def denied(where, name):
        raise OSError(errno.EACCES, "Permission denied")
    monkeypatch.setattr(acl.os, "getxattr", denied, raising=False)
    with pytest.raises(OSError):
        acl.read(tmp_path)


def test_the_mask_limits_named_entries() -> None:
    entries = access((acl.USER, 6, STRANGER), mask=4)
    assert acl.granted(entries, acl.WRITE) == []
    assert acl.granted(entries, acl.READ) == [acl.Entry(acl.USER, 6, STRANGER)]


def test_access_lists_leave_owner_group_and_other_to_the_mode_bits() -> None:
    entries = [acl.Entry(acl.USER_OBJ, 7, 0), acl.Entry(acl.GROUP_OBJ, 7, 0),
               acl.Entry(acl.MASK, 7, 0), acl.Entry(acl.OTHER, 7, 0)]
    assert acl.granted(entries, acl.WRITE) == []
    assert {e.tag for e in acl.granted(entries, acl.WRITE, default=True)} == {
        acl.GROUP_OBJ, acl.OTHER}


# --- who counts as another account ----------------------------------------------------

def test_a_named_stranger_who_can_write_counts(tmp_path: Path, monkeypatch) -> None:
    path = own_file(tmp_path)
    lists(monkeypatch, access((acl.USER, 6, STRANGER)))
    assert env_file._others(os.stat(path), 0o222, path)


@pytest.mark.parametrize("who", ["owner", "me", "root"])
def test_the_owner_this_user_and_root_dont_count(tmp_path: Path, monkeypatch, who) -> None:
    path = own_file(tmp_path)
    info = os.stat(path)
    ident = {"owner": info.st_uid, "me": os.geteuid(), "root": 0}[who]
    lists(monkeypatch, access((acl.USER, 6, ident)))
    assert not env_file._others(info, 0o222, path)


def test_a_named_group_with_others_in_it_counts(tmp_path: Path, monkeypatch) -> None:
    path = own_file(tmp_path)
    lists(monkeypatch, access((acl.GROUP, 6, 4242)))
    assert env_file._others(os.stat(path), 0o222, path)


def test_a_named_private_group_of_the_owner_doesnt_count(tmp_path: Path, monkeypatch) -> None:
    path = own_file(tmp_path)
    info = os.stat(path)
    lists(monkeypatch, access((acl.GROUP, 6, info.st_uid)))
    assert not env_file._others(info, 0o222, path)


def test_reading_counts_for_the_read_check(tmp_path: Path, monkeypatch) -> None:
    path = own_file(tmp_path, 0o640)
    lists(monkeypatch, access((acl.USER, 4, STRANGER), mask=4))
    assert env_file._others(os.stat(path), 0o444, path)
    assert not env_file._others(os.stat(path), 0o222, path)


def test_a_list_that_cant_be_read_counts(tmp_path: Path, monkeypatch) -> None:
    path = own_file(tmp_path)
    lists(monkeypatch, error=OSError(errno.EIO, "I/O error"))
    assert env_file._others(os.stat(path), 0o222, path)
    lists(monkeypatch, error=acl.AclError("bad"))
    assert env_file._others(os.stat(path), 0o222, path)


def test_no_list_means_the_private_group_rule_stands(tmp_path: Path, monkeypatch) -> None:
    path = own_file(tmp_path)
    lists(monkeypatch, None)
    assert not env_file._others(os.stat(path), 0o222, path)


def test_the_list_is_only_read_when_the_group_bits_could_hide_it(tmp_path: Path,
                                                               monkeypatch) -> None:
    path = own_file(tmp_path, 0o644)  # mask without write: no named entry can write
    calls = lists(monkeypatch, error=AssertionError("must not be read"))
    assert not env_file._others(os.stat(path), 0o222, path)
    assert calls == []


# --- each of the three checks ---------------------------------------------------------

def test_env_file_change_and_read_are_found(tmp_path: Path, monkeypatch) -> None:
    env = own_file(tmp_path, 0o660, ".env")
    env.write_text("OPERATOR_TOKEN=abc\n")
    tmp_path.chmod(0o755)
    lists(monkeypatch, access((acl.USER, 6, STRANGER)))
    found = env_file.read(env)
    assert any("other users can change .env" in e for e in found.errors)
    assert env_file.secret_problems(env, found, ["OPERATOR_TOKEN"])


def test_run_files_folder_and_model_are_found(tmp_path: Path, monkeypatch) -> None:
    tmp_path.chmod(0o755)
    folder = tmp_path / "bin"
    folder.mkdir()
    folder.chmod(0o775)
    model = own_file(folder, 0o664, "tiny.gguf")
    target = {str(folder), str(model)}

    def fake(where, name=acl.ACCESS):
        return access((acl.USER, 7, STRANGER)) if str(where) in target else None
    monkeypatch.setattr(acl, "read", fake)
    found = run_files.problems(model, "model file")
    assert any("other users can change the model file" in p for p in found)
    assert any(f"files in {folder}, above the model file" in p for p in found)


def test_code_files_file_and_default_list_are_found(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    (proj / "app").mkdir(parents=True)
    for path in (tmp_path, proj, proj / "app"):
        path.chmod(0o755)
    screen = own_file(proj / "app", 0o664, "screen.py")

    def fake(where, name=acl.ACCESS):
        if name == acl.ACCESS and str(where) == str(screen):
            return access((acl.USER, 6, STRANGER))
        if name == acl.DEFAULT and str(where) == str(proj / "app"):
            return access((acl.USER, 7, STRANGER))
        return None
    monkeypatch.setattr(acl, "read", fake)
    found = code_files.problems([str(proj)], executable="", prefix=str(tmp_path / "none"),
                                mapped=[], library_paths=[])
    assert any(p.startswith(f"other users can change {screen}") for p in found)
    assert any(p.startswith(f"new files made in {proj / 'app'}") and "setfacl -k" in p
               for p in found)


def test_many_default_lists_fold_into_one_line(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    for i in range(5):
        (proj / f"pkg{i}").mkdir(parents=True)
    for path in (tmp_path, proj, *proj.iterdir()):
        path.chmod(0o755)
    monkeypatch.setattr(acl, "read", lambda where, name=acl.ACCESS:
                        access((acl.USER, 7, STRANGER)) if name == acl.DEFAULT else None)
    found = code_files.problems([str(proj)], executable="", prefix=str(tmp_path / "none"),
                                mapped=[], library_paths=[])
    folded = [p for p in found if "setfacl -R -k" in p]
    assert len(folded) == 1 and "6 folders" in folded[0]
    assert not any("setfacl -k " in p for p in found)


def test_a_default_list_others_get_through_group_or_other_counts(tmp_path: Path,
                                                                 monkeypatch) -> None:
    folder = tmp_path / "d"
    folder.mkdir()
    info = os.stat(folder)
    open_other = [acl.Entry(acl.USER_OBJ, 7, 0), acl.Entry(acl.GROUP_OBJ, 5, 0),
                  acl.Entry(acl.OTHER, 7, 0)]
    lists(monkeypatch, default_list=open_other)
    assert code_files._new_files_open(folder, info)
    closed = [acl.Entry(acl.USER_OBJ, 7, 0), acl.Entry(acl.GROUP_OBJ, 7, 0),
              acl.Entry(acl.OTHER, 5, 0)]
    lists(monkeypatch, default_list=closed)  # group is private (fixture): fine
    assert not code_files._new_files_open(folder, info)


# --- on this machine's disk -----------------------------------------------------------

def _setfacl(*args: str) -> None:
    if shutil.which("setfacl") is None:
        pytest.skip("setfacl is not installed")
    done = subprocess.run(["setfacl", *args], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        pytest.skip(f"this file system keeps no access lists ({done.stderr.strip()})")


def test_real_access_list_on_a_model_file_is_found(tmp_path: Path) -> None:
    tmp_path.chmod(0o755)
    model = own_file(tmp_path, 0o644, "tiny.gguf")
    assert run_files.problems(model, "model file") == []
    _setfacl("-m", f"u:{STRANGER}:rw", str(model))
    assert os.stat(model).st_mode & 0o777 == 0o664  # only the group bits show it
    assert any("other users can change the model file" in p
               for p in run_files.problems(model, "model file"))
    os.chmod(model, 0o644)  # the printed fix (chmod go-w) lowers the mask
    assert run_files.problems(model, "model file") == []


def test_real_default_list_on_a_code_folder_is_found(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    tmp_path.chmod(0o755)
    proj.chmod(0o755)
    assert code_files.problems([str(proj)], executable="", prefix=str(tmp_path / "x"),
                               mapped=[], library_paths=[]) == []
    _setfacl("-d", "-m", f"u:{STRANGER}:rwx", str(proj))
    found = code_files.problems([str(proj)], executable="", prefix=str(tmp_path / "x"),
                                mapped=[], library_paths=[])
    assert any(p.startswith(f"new files made in {proj}") for p in found)
    _setfacl("-k", str(proj))  # the printed fix
    assert code_files.problems([str(proj)], executable="", prefix=str(tmp_path / "x"),
                               mapped=[], library_paths=[]) == []
