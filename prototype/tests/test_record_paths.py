"""`record-paths-v1` (0.5.186, code audit hundred-and-tenth pass): a `gpu_run` recording checks
the places the Mesa debugging settings name before it passes them.

The worker never passes the held-back Mesa settings (`gpu-files-v1`, `gpu-writes-v1` and the
rules after them), but `python -m app.gpu_run` does: they are debugging knobs and the
recorder is the debugging tool. Before 0.5.186 it only *recorded* them. Shown on 0.5.185 with
a real Mesa 26.0.8 driver (lavapipe, on the CPU), a stand-in llama-cli that builds one compute
pipeline and the real `nobody` account: `MESA_SPIRV_DUMP_PATH` naming a shared folder let
`nobody` plant a link named like Mesa's dump file, and the recording wrote the GPU program
over the owner's worker key; `MESA_SPIRV_READ_PATH` naming it let `nobody` choose the GPU
program the recording built. Now the recording is refused before any card is locked or
anything is started.

The "GPU" is a fake sysfs tree, as in test_gpu_run.py; the last tests use a real Mesa driver
on the CPU when one is installed. Nothing here says an RX 470 works.
"""
from __future__ import annotations

import ctypes.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from app import card_lock, gpu_files
from app import gpu_run as gr
from tests.test_gpu_run import FAST, child
from tests.test_gpu_sensors import make_card

ROOT = os.geteuid() == 0
PRINT_ENV = child("""
    import json, os
    print(json.dumps(dict(os.environ), sort_keys=True))
""")


@pytest.fixture
def rig(tmp_path: Path) -> Path:
    make_card(tmp_path, 0, slot="0000:01:00.0", busy=0)
    return make_card(tmp_path, 1, slot="0000:02:00.0", busy=0)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    return home


def env_for(home: Path, **extra: str) -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home),
            "MESA_SHADER_CACHE_DISABLE": "true", **extra}


def folder(path: Path, mode: int) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(mode)
    return path


def put(path: Path, text: str = "x", mode: int = 0o644) -> Path:
    path.write_text(text)
    path.chmod(mode)
    return path


def problems(base: Path, **env: str) -> list[str]:
    return gpu_files.place_problems(env, cwd=base)


def refused(command: list[str], rig: Path, **kw) -> str:
    with pytest.raises(gr.RunRefused) as caught:
        gr.run(command, card="card1", sysfs_root=rig, interval=FAST, **kw)
    text = str(caught.value)
    assert text.startswith("record-files-v1: ")
    assert "(record-paths-v1)" in text
    assert text.endswith("Nothing was run or written.")
    return text


# --- every held-back setting has been looked at -----------------------------------------------

def test_every_held_back_setting_is_a_place_or_says_what_it_is() -> None:
    kinds = [set(gpu_files.PLACE_FOLDERS), set(gpu_files.PLACE_FILES),
             set(gpu_files.CACHE_NAME_LISTS), set(gpu_files.NOT_PLACES)]
    for i, a in enumerate(kinds):
        for b in kinds[i + 1:]:
            assert not a & b, f"listed twice: {a & b}"
    assert set().union(*kinds) == set(gpu_files.HELD_BACK)
    assert all(gpu_files.NOT_PLACES.values())
    assert set(gpu_files.PLACE_FOLDERS.values()) <= {"reads", "writes"}
    assert set(gpu_files.PLACE_FILES.values()) <= {"reads", "writes", "deletes"}


def test_nothing_set_means_nothing_to_check(tmp_path: Path) -> None:
    assert problems(tmp_path) == []
    assert problems(tmp_path, MESA_VK_TRACE="rgp", RADV_TRAP_HANDLER="1") == []


# --- folders Mesa writes or reads files in ---------------------------------------------------

@pytest.mark.parametrize("name", sorted(gpu_files.PLACE_FOLDERS))
def test_a_folder_others_can_add_files_to_is_refused(tmp_path: Path, name: str) -> None:
    shared = folder(tmp_path / "shared", 0o777)
    found = problems(tmp_path, **{name: str(shared)})
    assert found and all(p.endswith("(record-paths-v1)") for p in found)
    assert f"other users can add files to the folder named by {name}" in found[0]


def test_a_sticky_shared_folder_is_refused_too(tmp_path: Path) -> None:
    """Mesa's names can be worked out, so a new file (a link) is the danger, sticky or not."""
    sticky = folder(tmp_path / "sticky", 0o1777)
    found = problems(tmp_path, MESA_SPIRV_DUMP_PATH=str(sticky))
    assert "shared folder (like /tmp)" in found[0]


def test_a_folder_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    found = problems(tmp_path, MESA_SPIRV_DUMP_PATH=str(tmp_path / "dumps"))
    assert "doesn't exist, so another account could make it first" in found[0]
    assert "mkdir -p -m 700" in found[0]


def test_a_folder_above_others_can_swap_is_refused(tmp_path: Path) -> None:
    dumps = folder(folder(tmp_path / "open", 0o777) / "dumps", 0o700)
    found = problems(tmp_path, MESA_SPIRV_DUMP_PATH=str(dumps))
    assert any("above the folder named by MESA_SPIRV_DUMP_PATH" in p for p in found)


@pytest.mark.skipif(not ROOT, reason="needs root to give a folder to another account")
def test_a_folder_of_another_account_is_refused(tmp_path: Path) -> None:
    theirs = folder(tmp_path / "theirs", 0o755)
    os.chown(theirs, 65534, 65534)
    found = problems(tmp_path, MESA_SPIRV_READ_PATH=str(theirs))
    assert "belongs to another user (uid 65534)" in found[0]


def test_your_own_folder_passes(tmp_path: Path) -> None:
    own = folder(tmp_path / "dumps", 0o700)
    put(own / "spirv-0.spirv", mode=0o666)  # Mesa writes over its own dumps; not checked
    assert problems(tmp_path, MESA_SPIRV_DUMP_PATH=str(own), MESA_SPIRV_FAIL_DUMP_PATH=str(own)) == []


def test_a_relative_folder_is_read_from_the_working_folder(tmp_path: Path) -> None:
    folder(tmp_path / "dumps", 0o777)
    assert problems(tmp_path, MESA_SPIRV_DUMP_PATH="dumps")
    (tmp_path / "dumps").chmod(0o700)
    assert problems(tmp_path, MESA_SPIRV_DUMP_PATH="dumps") == []


def test_an_empty_folder_setting_means_the_root_folder(tmp_path: Path) -> None:
    """Mesa builds "<value>/<file>", so "" means files in /, root's own folder."""
    assert problems(tmp_path, MESA_SPIRV_DUMP_PATH="") == []


def test_a_file_others_can_change_in_a_read_folder_is_refused(tmp_path: Path) -> None:
    reads = folder(tmp_path / "replace", 0o700)
    put(reads / "0xabc.comp", mode=0o666)
    found = problems(tmp_path, MESA_SPIRV_READ_PATH=str(reads))
    assert "other users can change the file Mesa reads from the folder named by " \
           "MESA_SPIRV_READ_PATH" in found[0]


def test_a_link_in_a_read_folder_to_a_shared_folder_is_refused(tmp_path: Path) -> None:
    reads = folder(tmp_path / "replace", 0o700)
    target = put(folder(tmp_path / "shared", 0o777) / "shader.comp")
    (reads / "0xabc.comp").symlink_to(target)
    found = problems(tmp_path, MESA_SPIRV_READ_PATH=str(reads))
    assert any("can add or swap files in" in p and "shared" in p for p in found)


def test_safe_files_and_subfolders_in_a_read_folder_pass(tmp_path: Path) -> None:
    reads = folder(tmp_path / "replace", 0o700)
    put(reads / "0xabc.comp")
    folder(reads / "old", 0o777)  # Mesa never reads inside a subfolder
    assert problems(tmp_path, MESA_SPIRV_READ_PATH=str(reads)) == []


def test_a_read_folder_with_too_many_files_is_refused(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(gpu_files, "MAX_PLACE_ENTRIES", 2)
    reads = folder(tmp_path / "replace", 0o700)
    for i in range(3):
        put(reads / f"0x{i}.comp")
    assert "holds more than 2 entries" in problems(tmp_path, MESA_SPIRV_READ_PATH=str(reads))[0]


# --- single files ------------------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(gpu_files.PLACE_FILES))
def test_a_file_in_a_shared_folder_is_refused(tmp_path: Path, name: str) -> None:
    """Missing or not, another account could make the name first (a link, for a write)."""
    shared = folder(tmp_path / "shared", 0o1777)
    found = problems(tmp_path, **{name: str(shared / "the-file")})
    assert f"folder holding the file named by {name}" in found[0]


def test_a_new_file_in_your_own_folder_passes(tmp_path: Path) -> None:
    own = folder(tmp_path / "logs", 0o700)
    assert problems(tmp_path, MESA_LOG_FILE=str(own / "mesa.log"),
                    MESA_VK_TRACE_TRIGGER=str(own / "trigger")) == []


def test_an_existing_file_others_can_change_is_refused(tmp_path: Path) -> None:
    vrs = put(folder(tmp_path / "cfg", 0o700) / "vrs.txt", "2x2", mode=0o666)
    found = problems(tmp_path, RADV_FORCE_VRS_CONFIG_FILE=str(vrs))
    assert "other users can change the file named by RADV_FORCE_VRS_CONFIG_FILE" in found[0]


def test_a_link_to_a_file_in_a_shared_folder_is_refused(tmp_path: Path) -> None:
    target = put(folder(tmp_path / "shared", 0o777) / "mesa.log")
    log = folder(tmp_path / "logs", 0o700) / "mesa.log"
    log.symlink_to(target)
    assert problems(tmp_path, MESA_LOG_FILE=str(log))


def test_a_relative_file_is_read_from_the_working_folder(tmp_path: Path) -> None:
    folder(tmp_path / "logs", 0o777)
    assert problems(tmp_path, MESA_LOG_FILE="logs/mesa.log")
    (tmp_path / "logs").chmod(0o700)
    assert problems(tmp_path, MESA_LOG_FILE="logs/mesa.log") == []


def test_an_empty_file_setting_names_nothing(tmp_path: Path) -> None:
    assert problems(tmp_path, MESA_LOG_FILE="", RADV_FORCE_VRS_CONFIG_FILE="") == []


def test_writing_to_a_device_is_fine_but_reading_one_is_not(tmp_path: Path) -> None:
    assert problems(tmp_path, MESA_LOG_FILE="/dev/null") == []
    assert "is not a regular file" in problems(tmp_path, RADV_SPM_COUNTERS_CONFIG="/dev/null")[0]


# --- database names inside the shader cache ----------------------------------------------------

def test_database_names_stay_inside_the_shader_cache(tmp_path: Path) -> None:
    assert problems(tmp_path, MESA_DISK_CACHE_READ_ONLY_FOZ_DBS="a,sub/b,/abs/c") == []
    found = problems(tmp_path, MESA_DISK_CACHE_READ_ONLY_FOZ_DBS="ok,../../tmp/x,a/../../b")
    assert len(found) == 2
    assert "names a database outside the shader cache folder" in found[0]


def test_the_dynamic_list_file_follows_the_file_rule_and_its_names_the_name_rule(
        tmp_path: Path) -> None:
    own = folder(tmp_path / "lists", 0o700)
    listing = put(own / "dbs.txt", "fine\nalso/fine\n")
    assert problems(tmp_path, MESA_DISK_CACHE_READ_ONLY_FOZ_DBS_DYNAMIC_LIST=str(listing)) == []
    listing.write_text("fine\n../../../tmp/planted\n")
    found = problems(tmp_path, MESA_DISK_CACHE_READ_ONLY_FOZ_DBS_DYNAMIC_LIST=str(listing))
    assert "the file named by MESA_DISK_CACHE_READ_ONLY_FOZ_DBS_DYNAMIC_LIST names a database " \
           "outside the shader cache folder" in found[0]
    shared = put(folder(tmp_path / "shared", 0o777) / "dbs.txt", "../x\n")
    found = problems(tmp_path, MESA_DISK_CACHE_READ_ONLY_FOZ_DBS_DYNAMIC_LIST=str(shared))
    assert "folder holding the file" in found[0]
    assert not any("outside the shader cache" in p for p in found)  # names not read then


def test_a_missing_or_huge_dynamic_list(tmp_path: Path, monkeypatch) -> None:
    own = folder(tmp_path / "lists", 0o700)
    assert problems(tmp_path, MESA_DISK_CACHE_READ_ONLY_FOZ_DBS_DYNAMIC_LIST=str(own / "no")) == []
    monkeypatch.setattr(gpu_files, "MAX_LIST_BYTES", 8)
    big = put(own / "dbs.txt", "a\n" * 10)
    assert "too large to check" in problems(
        tmp_path, MESA_DISK_CACHE_READ_ONLY_FOZ_DBS_DYNAMIC_LIST=str(big))[0]


# --- in a recording ----------------------------------------------------------------------------

def test_a_recording_with_a_shared_dump_folder_is_refused(tmp_path, rig, home) -> None:
    shared = folder(tmp_path / "shared", 0o777)
    marker = tmp_path / "ran"
    text = refused(child(f"open({str(marker)!r}, 'w').write('ran')"), rig,
                   ambient=env_for(home, MESA_SPIRV_DUMP_PATH=str(shared)))
    assert "folder named by MESA_SPIRV_DUMP_PATH" in text
    assert not marker.exists()


def test_a_setting_given_with_env_is_checked_too(tmp_path, rig, home) -> None:
    shared = folder(tmp_path / "shared", 0o1777)
    text = refused(PRINT_ENV, rig, ambient=env_for(home),
                   env={"MESA_LOG_FILE": str(shared / "mesa.log")})
    assert "MESA_LOG_FILE" in text


def test_nothing_is_locked_before_the_check(tmp_path, rig, home, monkeypatch) -> None:
    def never(*a, **kw):
        raise AssertionError("a card was locked before the place check")
    monkeypatch.setattr(card_lock, "take", never)
    refused(PRINT_ENV, rig, ambient=env_for(home, MESA_SPIRV_READ_PATH=str(
        folder(tmp_path / "shared", 0o777))))


def test_relative_places_are_read_from_where_the_recording_runs(tmp_path, rig, home,
                                                                monkeypatch) -> None:
    monkeypatch.chdir(folder(tmp_path / "work", 0o700))
    folder(tmp_path / "work" / "dumps", 0o777)
    refused(PRINT_ENV, rig, ambient=env_for(home, MESA_SPIRV_DUMP_PATH="dumps"))


def test_your_own_places_still_record_and_the_report_says_they_were_checked(
        tmp_path, rig, home) -> None:
    own = folder(tmp_path / "dumps", 0o700)
    r = gr.run(PRINT_ENV, card="card1", sysfs_root=rig, interval=FAST,
               ambient=env_for(home, MESA_SPIRV_DUMP_PATH=str(own),
                               MESA_LOG_FILE=str(own / "mesa.log")))
    assert r["evidence"]["exit_ok"] is True
    assert r["command"]["paths_rule"] == "record-paths-v1"
    assert r["command"]["inherited_settings"]["MESA_SPIRV_DUMP_PATH"] == str(own)


def test_the_command_line_refuses_and_writes_no_report(tmp_path, rig, home, monkeypatch,
                                                       capsys) -> None:
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("MESA_SPIRV_DUMP_PATH", str(folder(tmp_path / "shared", 0o777)))
    out = tmp_path / "run.json"
    code = gr.main(["--card", "card1", "--out", str(out), "--", *PRINT_ENV], sysfs_root=rig,
                   min_interval=FAST)
    assert code == 2
    assert not out.exists()
    err = capsys.readouterr().err
    assert err.startswith("refused: record-files-v1: ") and "(record-paths-v1)" in err


def test_the_help_text_names_the_rule(capsys) -> None:
    assert "record-paths-v1" in (gr.__doc__ or "")
    assert "record-paths-v1" in (gpu_files.__doc__ or "")
    with pytest.raises(SystemExit):
        gr.main(["--help"])
    assert "record-paths-v1" in re.sub(r"-\s+", "-", capsys.readouterr().out)


def test_the_worker_still_never_passes_them() -> None:
    """The recording checks these places; llama-cli still never gets the settings."""
    from app import llm_runner
    env = {name: "/somewhere" for name in [*gpu_files.PLACE_FOLDERS, *gpu_files.PLACE_FILES,
                                           *gpu_files.CACHE_NAME_LISTS]}
    passed = llm_runner.child_env(llm_runner.config_from_env({}), env)
    assert not set(env) & set(passed)


# --- with a real Mesa driver and the real `nobody` account -------------------------------------

STAND_IN_PIPELINE = '''#!{python}
"""Starts Vulkan and builds one compute pipeline, as llama.cpp does."""
import ctypes, struct
vk = ctypes.CDLL("libvulkan.so.1")
P, U32, U64 = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint64
def st(fields):
    return type("S", (ctypes.Structure,), {{"_fields_": fields}})
Inst = st([("t", ctypes.c_int), ("n", P), ("f", U32), ("a", P), ("nl", U32), ("l", P),
           ("ne", U32), ("e", P)])
Queue = st([("t", ctypes.c_int), ("n", P), ("f", U32), ("fam", U32), ("c", U32),
            ("prio", ctypes.POINTER(ctypes.c_float))])
Dev = st([("t", ctypes.c_int), ("n", P), ("f", U32), ("nq", U32), ("q", P), ("nl", U32),
          ("l", P), ("ne", U32), ("e", P), ("feat", P)])
Mod = st([("t", ctypes.c_int), ("n", P), ("f", U32), ("size", ctypes.c_size_t), ("code", P)])
Lay = st([("t", ctypes.c_int), ("n", P), ("f", U32), ("ns", U32), ("s", P), ("np", U32),
          ("p", P)])
Stage = st([("t", ctypes.c_int), ("n", P), ("f", U32), ("stage", U32), ("module", U64),
            ("name", ctypes.c_char_p), ("spec", P)])
Pipe = st([("t", ctypes.c_int), ("n", P), ("f", U32), ("stage", Stage), ("layout", U64),
           ("base", U64), ("bi", ctypes.c_int32)])
words = [0x07230203, 0x00010000, 0, 5, 0, (2 << 16) | 17, 1, (3 << 16) | 14, 0, 1,
         (5 << 16) | 15, 5, 1, 0x6E69616D, 0, (6 << 16) | 16, 1, 17, 1, 1, 1,
         (2 << 16) | 19, 2, (3 << 16) | 33, 3, 2, (5 << 16) | 54, 2, 1, 0, 3,
         (2 << 16) | 248, 4, (1 << 16) | 253, (1 << 16) | 56]
code = struct.pack("<%dI" % len(words), *words)
buf = ctypes.create_string_buffer(code, len(code))
inst, phys, dev = P(), P(), P()
assert vk.vkCreateInstance(ctypes.byref(Inst(1, None, 0, None, 0, None, 0, None)), None,
                           ctypes.byref(inst)) == 0
vk.vkEnumeratePhysicalDevices(inst, ctypes.byref(U32(1)), ctypes.byref(phys))
prio = ctypes.c_float(1.0)
q = Queue(2, None, 0, 0, 1, ctypes.pointer(prio))
assert vk.vkCreateDevice(phys, ctypes.byref(Dev(3, None, 0, 1, ctypes.cast(ctypes.pointer(q), P),
                         0, None, 0, None, None)), None, ctypes.byref(dev)) == 0
mod, lay, pipe = U64(), U64(), U64()
vk.vkCreateShaderModule(dev, ctypes.byref(Mod(16, None, 0, len(code), ctypes.cast(buf, P))),
                        None, ctypes.byref(mod))
vk.vkCreatePipelineLayout(dev, ctypes.byref(Lay(30, None, 0, 0, None, 0, None)), None,
                          ctypes.byref(lay))
info = Pipe(29, None, 0, Stage(18, None, 0, 0x20, mod.value, b"main", None), lay.value, 0, -1)
r = vk.vkCreateComputePipelines(dev, U64(0), 1, ctypes.byref(info), None, ctypes.byref(pipe))
print("pipeline built" if r == 0 else "pipeline failed %d" % r)
'''
# Mesa 26 names the dump after the shader's hash; 25.2 counted from 0.
_DUMP_NAMES = ("0xe3fa4e20d69d5834a1fb5eb25004de6069dc90fa6a6d9b1a369153bc42691594.comp",
               "spirv-0.spirv")
_LAVAPIPE = next((p for p in (Path("/usr/share/vulkan/icd.d/lvp_icd.json"),
                              Path("/opt/lavapipe/lvp_icd.json")) if p.is_file()), None)


@pytest.fixture
def mesa_rig() -> Iterator[dict[str, Path]]:
    if not (ROOT and shutil.which("su") and ctypes.util.find_library("vulkan") and _LAVAPIPE):
        pytest.skip("needs root, su, the Vulkan loader and Mesa's lavapipe driver")
    base = Path(tempfile.mkdtemp(prefix="bnh-paths-", dir="/tmp"))
    try:
        base.chmod(0o755)
        home = folder(base / "home", 0o700)
        keys = folder(base / "keys", 0o700)
        key = put(keys / "worker_key.json", '{"worker_key": "the owner key"}\n', 0o600)
        shared = folder(base / "shared", 0o777)
        cli = base / "llama-cli"
        cli.write_text(STAND_IN_PIPELINE.format(python=sys.executable))
        cli.chmod(0o755)
        yield {"base": base, "home": home, "key": key, "shared": shared, "cli": cli}
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _as_nobody(command: str) -> None:
    subprocess.run(["su", "nobody", "-s", "/bin/sh", "-c", command], check=True)


def _record(r: dict[str, Path], rig: Path, **settings: str) -> dict:
    return gr.run([str(r["cli"])], card="card1", sysfs_root=rig, interval=FAST,
                  ambient=env_for(r["home"], VK_ICD_FILENAMES=str(_LAVAPIPE), **settings))


def test_the_old_dump_hole_replayed_with_the_real_driver(mesa_rig, rig, monkeypatch) -> None:
    """With the check unwired (0.5.185), Mesa wrote the GPU program over the owner's key."""
    r = mesa_rig
    for name in _DUMP_NAMES:
        _as_nobody(f"ln -s {r['key']} {r['shared']}/{name}")
    monkeypatch.setattr(gpu_files, "place_problems", lambda *a, **kw: [])
    report = _record(r, rig, MESA_SPIRV_DUMP_PATH=str(r["shared"]))
    assert report["output"]["stdout_tail"].strip() == "pipeline built"
    assert r["key"].read_bytes()[:4] == bytes.fromhex("03022307")  # SPIR-V, key gone


def test_the_real_driver_dump_attack_is_refused(mesa_rig, rig) -> None:
    r = mesa_rig
    for name in _DUMP_NAMES:
        _as_nobody(f"ln -s {r['key']} {r['shared']}/{name}")
    with pytest.raises(gr.RunRefused, match="MESA_SPIRV_DUMP_PATH"):
        _record(r, rig, MESA_SPIRV_DUMP_PATH=str(r["shared"]))
    assert b"the owner key" in r["key"].read_bytes()


def test_the_real_driver_replacement_attack_is_refused(mesa_rig, rig, monkeypatch) -> None:
    """`nobody`'s file at the shader's name decides what Mesa builds (here: nothing); refused
    in the shared folder and, after `chmod go-w`, for the file it left behind."""
    r = mesa_rig
    _as_nobody(f"printf not-spirv > {r['shared']}/{_DUMP_NAMES[0]}")
    with monkeypatch.context() as m:
        m.setattr(gpu_files, "place_problems", lambda *a, **kw: [])
        old = _record(r, rig, MESA_SPIRV_READ_PATH=str(r["shared"]))
    if old["output"]["stdout_tail"].strip() == "pipeline built":
        pytest.skip("this Mesa has no MESA_SPIRV_READ_PATH (added in 26.0)")
    assert old["output"]["stdout_tail"].startswith("pipeline failed")
    with pytest.raises(gr.RunRefused, match="other users can add files"):
        _record(r, rig, MESA_SPIRV_READ_PATH=str(r["shared"]))
    r["shared"].chmod(0o755)
    with pytest.raises(gr.RunRefused, match=r"belongs to another user \(uid 65534\)"):
        _record(r, rig, MESA_SPIRV_READ_PATH=str(r["shared"]))


def test_a_private_dump_folder_still_gets_its_dump(mesa_rig, rig) -> None:
    r = mesa_rig
    own = folder(r["base"] / "dumps", 0o700)
    report = _record(r, rig, MESA_SPIRV_DUMP_PATH=str(own))
    assert report["output"]["stdout_tail"].strip() == "pipeline built"
    assert any((own / name).is_file() for name in _DUMP_NAMES)
