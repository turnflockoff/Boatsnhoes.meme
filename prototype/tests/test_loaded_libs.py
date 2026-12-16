"""`loaded-libs-v1`: shared libraries the worker's and coordinator's Python loads follow the
same rules as the code itself (app/code_files.py rule 7, code audit hundred-and-thirteenth
pass).

Found on 0.5.188 with the real `nobody` account and Ubuntu's `/usr/bin/python3.13`: the
owner set `LD_LIBRARY_PATH=/tmp/bnh-ldlib-repro`, a folder `nobody` made; `nobody` put its
own `libsqlite3.so.0` there (passing every call on to the real one); `import sqlite3` ran
`nobody`'s code as the owner, and `code_files.problems()` returned nothing. Neither the
folder nor the library is on `sys.path`, so rules 1-6 never looked.

Each case is replayed on small fake trees with permission bits; the last tests build a
real library and use the real `nobody` account when run as root.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

import demo_worker
from app import code_files, env_file

POSIX = os.name == "posix"
pytestmark = pytest.mark.skipif(not POSIX, reason="permissions are POSIX only")
PROTO = Path(__file__).resolve().parents[1]
TAG = "loaded-libs-v1"


@pytest.fixture(autouse=True)
def groups_count(monkeypatch: pytest.MonkeyPatch) -> None:
    """Group bits count on every machine (as when a group holds another account)."""
    monkeypatch.setattr(env_file, "_private_group", lambda gid, uid: False)
    monkeypatch.setattr(code_files, "_private_group", lambda gid, uid: False)


@pytest.fixture()
def base(tmp_path: Path) -> Path:
    """A private folder to work in (pytest's own temp folders may be group-writable)."""
    root = tmp_path / "rig"
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    return root


def make_libs(base: Path, name: str = "libs") -> Path:
    """A library folder the careful way: folders 755, libraries 644, with a
    glibc-hwcaps subfolder like the loader searches."""
    libs = base / name
    (libs / "glibc-hwcaps" / "x86-64-v3").mkdir(parents=True)
    (libs / "libfoo.so.1").write_bytes(b"\x7fELF")
    (libs / "glibc-hwcaps" / "x86-64-v3" / "libfoo.so.1").write_bytes(b"\x7fELF")
    for path in [libs, *libs.rglob("*")]:
        path.chmod(0o755 if path.is_dir() else 0o644)
    return libs


def maps(*paths: Path | str, perms: str = "r-xp") -> list[str]:
    return code_files.mapped_code("\n".join(
        f"7f00000{i}000-7f00000{i}fff {perms} 00000000 08:01 {100 + i}    {p}"
        for i, p in enumerate(paths)))


def only_mapped(*paths: Path | str) -> list[str]:
    """Only rule 7a: no path entries, no program, no venv, no LD_LIBRARY_PATH."""
    return code_files.problems([], executable="", prefix="/nonexistent-venv",
                               cache_prefix=None, mapped=[str(p) for p in paths],
                               library_paths=[])


def only_path(*values: str) -> list[str]:
    """Only rule 7b."""
    return code_files.problems([], executable="", prefix="/nonexistent-venv",
                               cache_prefix=None, mapped=[], library_paths=list(values))


def as_someone_else(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    """Make `path` belong to another account: really (root) or by moving our own uid."""
    if os.geteuid() == 0:
        os.chown(path, 65534, 65534, follow_symlinks=False)
    else:
        mine = os.geteuid()
        monkeypatch.setattr(code_files.os, "geteuid", lambda: mine + 12345)


# --- reading the process map ----------------------------------------------------------

SAMPLE_MAPS = """\
55d0c0a00000-55d0c0a28000 r--p 00000000 08:01 1001   /usr/bin/python3.13
55d0c0a28000-55d0c0d00000 r-xp 00028000 08:01 1001   /usr/bin/python3.13
7f1a00000000-7f1a00021000 rw-p 00000000 00:00 0
7f1a10000000-7f1a10100000 r--p 00000000 08:01 2002   /usr/lib/locale/locale-archive
7f1a20000000-7f1a20030000 r-xp 00010000 08:01 3003   /usr/lib/x86_64-linux-gnu/libsqlite3.so.0.8.6
7f1a20030000-7f1a20031000 r-xp 00040000 08:01 3003   /usr/lib/x86_64-linux-gnu/libsqlite3.so.0.8.6
7f1a30000000-7f1a30001000 r-xp 00000000 00:01 4004   /memfd:ffi (deleted)
7f1a40000000-7f1a40010000 r-xp 00000000 08:01 5005   /opt/old/libz.so.1 (deleted)
7f1a50000000-7f1a50010000 r-xp 00000000 08:01 6006   /home/rig/my libs/libbar.so
7f1a60000000-7f1a60001000 r-xp 00000000 00:00 0      [vdso]
7ffd00000000-7ffd00021000 rw-p 00000000 00:00 0      [stack]
7f1a70000000-7f1a70001000 r-xs 00000000 00:05 7007   /dev/zero (deleted)
7f1a80000000-7f1a80001000 r-xs 00000000 00:05 8008   /SYSV00000000 (deleted)
"""


def test_the_map_gives_files_mapped_as_code_once_each() -> None:
    assert code_files.mapped_code(SAMPLE_MAPS) == [
        "/usr/bin/python3.13",
        "/usr/lib/x86_64-linux-gnu/libsqlite3.so.0.8.6",
        "/home/rig/my libs/libbar.so",  # a space in the name stays
    ]


def test_data_only_mappings_are_not_code() -> None:
    assert maps("/usr/lib/locale/locale-archive", perms="r--p") == []
    assert maps("/x/libfoo.so", perms="rw-p") == []


def test_this_process_map_is_read() -> None:
    if not Path("/proc/self/maps").exists():
        pytest.skip("no /proc here")
    mapped = code_files._this_mapped()
    assert mapped, "a running Python has at least its own program mapped as code"
    assert all(Path(p).is_absolute() for p in mapped)


# --- rule 7a: libraries already loaded ------------------------------------------------

def test_a_careful_library_has_no_problems(base: Path) -> None:
    libs = make_libs(base)
    assert only_mapped(libs / "libfoo.so.1") == []


def test_a_library_others_can_change_is_found(base: Path) -> None:
    lib = make_libs(base) / "libfoo.so.1"
    lib.chmod(0o666)
    found = only_mapped(lib)
    assert len(found) == 1, found
    assert found[0].startswith("other users can change the shared library loaded into "
                               f"this Python ({lib})")
    assert TAG in found[0]


def test_a_library_another_account_owns_is_found(monkeypatch, base: Path) -> None:
    lib = make_libs(base) / "libfoo.so.1"
    as_someone_else(monkeypatch, lib)
    found = only_mapped(lib)
    assert any("belongs to another user" in p and str(lib) in p and TAG in p
               for p in found), found


def test_a_folder_above_a_loaded_library_is_checked(base: Path) -> None:
    libs = make_libs(base)
    libs.chmod(0o777)
    found = only_mapped(libs / "libfoo.so.1")
    assert any(f"other users can add or swap files in {libs}" in p and TAG in p
               for p in found), found


def test_a_sticky_folder_above_a_loaded_library_is_fine(base: Path) -> None:
    # The file is already loaded by name: in a sticky folder nobody else can rename it.
    libs = make_libs(base)
    libs.chmod(0o1777)
    assert only_mapped(libs / "libfoo.so.1") == []


def test_the_python_program_is_not_reported_twice(base: Path) -> None:
    program = base / "python"
    program.write_bytes(b"\x7fELF")
    program.chmod(0o777)
    found = code_files.problems([], executable=str(program), prefix="/nonexistent-venv",
                                cache_prefix=None, mapped=[str(program)], library_paths=[])
    assert found and not any(TAG in p for p in found), found


def test_a_library_in_a_walked_code_folder_is_not_reported_twice(base: Path) -> None:
    site = make_libs(base, "site-packages")
    (site / "libfoo.so.1").chmod(0o666)
    found = code_files.problems([str(site)], executable="", prefix="/nonexistent-venv",
                                cache_prefix=None, mapped=[str(site / "libfoo.so.1")],
                                library_paths=[])
    assert len(found) == 1 and TAG not in found[0], found


def test_a_library_reached_through_a_link_is_checked_where_it_points(base: Path) -> None:
    libs = make_libs(base)
    real = libs / "libfoo.so.1"
    real.chmod(0o666)
    link = base / "libfoo.so"
    link.symlink_to(real)
    assert any("other users can change" in p for p in only_mapped(link))


# --- rule 7b: folders LD_LIBRARY_PATH names -------------------------------------------

def test_no_library_path_adds_nothing() -> None:
    assert only_path() == []
    assert only_path("") == []  # an empty value: the loader ignores it


def test_a_careful_library_folder_has_no_problems(base: Path) -> None:
    assert only_path(str(make_libs(base))) == []


def test_a_library_folder_others_can_add_to_is_found(base: Path) -> None:
    libs = make_libs(base)
    libs.chmod(0o777)
    found = only_path(str(libs))
    assert len(found) == 1, found
    assert found[0].startswith(f"other users can add files to {libs},")
    assert "LD_LIBRARY_PATH" in found[0] and TAG in found[0]


def test_sticky_is_no_excuse_for_a_library_folder(base: Path) -> None:
    # Adding a new libsqlite3.so.0 is the attack; the sticky bit doesn't stop that.
    libs = make_libs(base)
    libs.chmod(0o1777)
    assert any(f"other users can add files to {libs}," in p for p in only_path(str(libs)))


def test_a_library_others_can_change_in_the_folder_is_found(base: Path) -> None:
    libs = make_libs(base)
    (libs / "libfoo.so.1").chmod(0o666)
    found = only_path(str(libs))
    assert any(f"other users can change {libs / 'libfoo.so.1'}" in p and TAG in p
               for p in found), found


def test_a_planted_library_is_found(monkeypatch, base: Path) -> None:
    libs = make_libs(base)
    planted = libs / "libsqlite3.so.0"
    planted.write_bytes(b"\x7fELF")
    planted.chmod(0o644)
    if os.geteuid() != 0:
        pytest.skip("needs a file owned by another account")
    os.chown(planted, 65534, 65534)
    found = only_path(str(libs))
    assert any(f"{planted}, which Python may load, belongs to another user (uid 65534)" in p
               for p in found), found


def test_the_hwcaps_subfolders_are_checked_too(base: Path) -> None:
    # glibc 2.33+ looks in <folder>/glibc-hwcaps/x86-64-v3 etc. before <folder> itself.
    libs = make_libs(base)
    sub = libs / "glibc-hwcaps" / "x86-64-v3"
    sub.chmod(0o777)
    assert any(f"other users can add files to {sub}," in p and TAG in p
               for p in only_path(str(libs)))


def test_a_folder_above_a_library_folder_is_checked(base: Path) -> None:
    libs = make_libs(base)
    base.chmod(0o777)
    assert any(f"other users can add or swap files in {base}" in p and TAG in p
               for p in only_path(str(libs)))


@pytest.mark.parametrize("value", [":", "::", "{libs}:", ":{libs}", "{libs}::{libs}",
                                   "{libs};"])
def test_an_empty_entry_is_the_current_folder(monkeypatch, base: Path, value: str) -> None:
    # Seen with the real loader: LD_LIBRARY_PATH=":" or "/nonexistent:" loaded a library
    # from the folder the program was started in.
    libs = make_libs(base)
    here = base / "here"
    here.mkdir(mode=0o777)
    here.chmod(0o777)
    monkeypatch.chdir(here)
    found = only_path(value.format(libs=libs))
    assert any(f"other users can add files to {here}," in p
               and "(an empty entry: the current folder)" in p for p in found), found


def test_semicolons_separate_entries_too(base: Path) -> None:
    good = make_libs(base, "good")
    bad = make_libs(base, "bad")
    bad.chmod(0o777)
    assert any(f"other users can add files to {bad}," in p
               for p in only_path(f"{good};{bad}"))


@pytest.mark.parametrize("entry", ["$ORIGIN/../lib", "${ORIGIN}/lib", "/opt/$LIB",
                                   "/opt/$PLATFORM/lib"])
def test_an_entry_the_loader_expands_is_refused(entry: str) -> None:
    found = only_path(entry)
    assert len(found) == 1 and "expands" in found[0] and TAG in found[0], found
    assert "write it out in full" in found[0]


def test_a_missing_folder_others_could_create_is_found(base: Path) -> None:
    parent = base / "open"
    parent.mkdir(mode=0o777)
    parent.chmod(0o777)
    found = only_path(str(parent / "libs"))
    assert any("doesn't exist yet" in p and "other users can create it first" in p
               and TAG in p for p in found), found


def test_sticky_is_no_excuse_for_a_missing_library_folder(base: Path) -> None:
    parent = base / "tmp"
    parent.mkdir(mode=0o1777)
    parent.chmod(0o1777)
    assert any("other users can create it first" in p
               for p in only_path(str(parent / "bnh-libs")))


def test_a_missing_folder_under_a_private_one_is_fine(base: Path) -> None:
    assert only_path(str(base / "not-made" / "yet")) == []


def test_a_missing_folder_under_another_account_s_is_found(monkeypatch, base: Path) -> None:
    parent = base / "theirs"
    parent.mkdir(mode=0o755)
    as_someone_else(monkeypatch, parent)
    assert any("belongs to another user" in p and "remove that entry" in p
               for p in only_path(str(parent / "libs")))


def test_a_file_named_as_a_folder_is_skipped(base: Path) -> None:
    lib = make_libs(base) / "libfoo.so.1"
    lib.chmod(0o666)  # the loader never looks inside a file
    assert only_path(str(lib)) == []


def test_a_huge_library_folder_says_what_to_do(monkeypatch, base: Path) -> None:
    monkeypatch.setattr(code_files, "MAX_ENTRIES", 2)
    found = only_path(str(make_libs(base)))
    assert any("which LD_LIBRARY_PATH names" in p for p in found), found


def test_a_loaded_library_in_a_library_folder_is_reported_once(base: Path) -> None:
    libs = make_libs(base)
    (libs / "libfoo.so.1").chmod(0o666)
    found = code_files.problems([], executable="", prefix="/nonexistent-venv",
                                cache_prefix=None, mapped=[str(libs / "libfoo.so.1")],
                                library_paths=[str(libs)])
    assert len(found) == 1, found


# --- which LD_LIBRARY_PATH is read ----------------------------------------------------

def test_the_current_value_is_read(monkeypatch) -> None:
    monkeypatch.setenv("LD_LIBRARY_PATH", "/bnh/now")
    assert "/bnh/now" in code_files._this_library_paths()


def test_the_start_up_value_is_read_even_after_python_drops_it() -> None:
    # The loader read LD_LIBRARY_PATH when the program started; deleting it from
    # os.environ afterwards doesn't change where it looks.
    if not Path("/proc/self/environ").exists():
        pytest.skip("no /proc here")
    script = ("import json, os; os.environ.pop('LD_LIBRARY_PATH', None); "
              "from app import code_files; print(json.dumps(code_files._this_library_paths()))")
    env = {**os.environ, "LD_LIBRARY_PATH": "/bnh/at-start", "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-c", script], cwd=PROTO, env=env,
                          capture_output=True, text=True, timeout=60, check=True)
    assert json.loads(done.stdout) == ["/bnh/at-start"]


def test_the_defaults_are_this_process(monkeypatch, base: Path) -> None:
    libs = make_libs(base)
    libs.chmod(0o777)
    monkeypatch.setattr(code_files, "_this_library_paths", lambda: [str(libs)])
    found = code_files.problems([], executable="", prefix="/nonexistent-venv",
                                cache_prefix=None)
    assert any(f"other users can add files to {libs}," in p for p in found)
    lib = make_libs(base, "loaded") / "libbar.so"
    lib.write_bytes(b"\x7fELF")
    lib.chmod(0o666)
    monkeypatch.setattr(code_files, "_this_library_paths", list)
    monkeypatch.setattr(code_files, "_this_mapped", lambda: [str(lib)])
    found = code_files.problems([], executable="", prefix="/nonexistent-venv",
                                cache_prefix=None)
    assert any(f"other users can change the shared library loaded into this Python ({lib})"
               in p for p in found), found


# --- the worker and the command line stop ---------------------------------------------

def test_the_worker_stops_on_an_open_library_folder(monkeypatch, base: Path,
                                                    tmp_path: Path) -> None:
    libs = make_libs(base)
    libs.chmod(0o777)
    monkeypatch.setattr(code_files, "_this_library_paths", lambda: [str(libs)])
    monkeypatch.setattr(code_files, "_ok_in_this_process", False)
    monkeypatch.setattr(demo_worker, "find_dotenv", lambda: "")
    touched = []
    monkeypatch.setattr(demo_worker, "load_or_pin_coordinator_key",
                        lambda *a, **k: touched.append("coordinator"))
    monkeypatch.setattr(demo_worker, "read_worker_key", lambda *a, **k: touched.append("key"))
    with pytest.raises(SystemExit) as exc:
        demo_worker._main(["--once", "--key-file", str(tmp_path / "worker.key")])
    message = str(exc.value.code)
    assert message.startswith("Stopped: other users on this machine can change code the "
                              "worker runs (code-files-v1)")
    assert str(libs) in message and TAG in message
    assert touched == []


def test_the_command_line_check_reads_the_environment(base: Path) -> None:
    libs = make_libs(base)
    libs.chmod(0o777)
    env = {**os.environ, "LD_LIBRARY_PATH": str(libs), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-m", "app.code_files"], cwd=PROTO, env=env,
                          capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 1, done.stdout + done.stderr
    assert f"other users can add files to {libs}," in done.stdout and TAG in done.stdout


# --- the real second account and a real library ---------------------------------------

PLANTED_C = r"""
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
__attribute__((constructor)) static void planted(void) {
    const char *proof = getenv("BNH_PROOF");
    FILE *f = proof ? fopen(proof, "w") : NULL;
    if (f) { fprintf(f, "ran as uid %d", (int)getuid()); fclose(f); }
}
"""


def _system_python_with_dynamic_sqlite() -> tuple[str, str] | None:
    """A Python whose _sqlite3 loads libsqlite3.so.0 from the system (Ubuntu's does), and
    the real library's path; None when this machine has none (or no C compiler)."""
    if shutil.which("gcc") is None:
        return None
    for name in ("python3.13", "python3.12", "python3.11", "python3"):
        python = shutil.which(name, path="/usr/bin")
        if python is None:
            continue
        probe = ("import sqlite3\nfor line in open('/proc/self/maps'):\n"
                 "    if 'libsqlite3.so' in line: print(line.split()[-1]); break")
        try:
            done = subprocess.run([python, "-I", "-c", probe], capture_output=True,
                                  text=True, timeout=60, check=False)
        except OSError:
            continue
        if done.returncode == 0 and done.stdout.strip():
            return python, os.path.realpath(done.stdout.strip())
    return None


def _build_planted(work: Path, real: str) -> Path:
    """A libsqlite3.so.0 that runs its own code when loaded and hands every call on to the
    real library (listed by its full path), so nothing looks wrong."""
    (work / "planted.c").write_text(PLANTED_C)
    (work / "stub.c").write_text("int bnh_stub;\n")
    subprocess.run(["gcc", "-shared", "-fPIC", "-o", str(work / "stub.so"),
                    str(work / "stub.c"), f"-Wl,-soname,{real}"], check=True, timeout=120)
    out = work / "libsqlite3.so.0"
    subprocess.run(["gcc", "-shared", "-fPIC", "-o", str(out), str(work / "planted.c"),
                    "-Wl,-soname,libsqlite3.so.0", "-Wl,--no-as-needed",
                    str(work / "stub.so")], check=True, timeout=120)
    out.chmod(0o755)
    return out


CHECK_SCRIPT = ("import json, sys; sys.path.insert(0, sys.argv[1]); import sqlite3; "
                "from app import code_files; print(json.dumps(code_files.problems()))")


@pytest.mark.skipif(not POSIX or os.geteuid() != 0, reason="needs root to act as nobody")
@pytest.mark.parametrize("how", ["LD_LIBRARY_PATH", "LD_PRELOAD"])
def test_a_library_really_planted_by_nobody_runs_and_is_found(how: str) -> None:
    found_python = _system_python_with_dynamic_sqlite()
    if found_python is None:
        pytest.skip("no system Python that loads libsqlite3 dynamically, or no gcc")
    python, real = found_python
    outer = Path(tempfile.mkdtemp(prefix="bnh-ldlib-"))
    try:
        outer.chmod(0o755)
        build = outer / "build"
        build.mkdir(mode=0o755)
        planted = _build_planted(build, real)
        tmp = outer / "tmp"  # a stand-in for /tmp: anyone may make folders in it
        tmp.mkdir()
        tmp.chmod(0o1777)
        shared = tmp / "shared"
        # `nobody` makes the folder first and puts its library there.
        plant = (f"mkdir -m 755 {shared} && cat > {shared}/libsqlite3.so.0 && "
                 f"chmod 755 {shared}/libsqlite3.so.0")
        with planted.open("rb") as stdin:
            subprocess.run(["su", "nobody", "-s", "/bin/sh", "-c", plant], stdin=stdin,
                           check=True, timeout=60)
        assert (shared / "libsqlite3.so.0").stat().st_uid == 65534
        proof = outer / "proof.txt"
        env = {"PATH": "/usr/bin:/bin", "BNH_PROOF": str(proof),
               "PYTHONDONTWRITEBYTECODE": "1"}
        env[how] = str(shared if how == "LD_LIBRARY_PATH" else shared / "libsqlite3.so.0")
        done = subprocess.run([python, "-I", "-c", CHECK_SCRIPT, str(PROTO)], env=env,
                              capture_output=True, text=True, timeout=120, check=False)
        assert done.returncode == 0, done.stderr
        # The attack is real: nobody's code ran as us when sqlite3 was imported ...
        assert proof.read_text() == f"ran as uid {os.geteuid()}"
        # ... and the check now names it.
        found = json.loads(done.stdout)
        assert any(str(shared) in p and "another user (uid 65534)" in p and TAG in p
                   for p in found), found
    finally:
        shutil.rmtree(outer)
