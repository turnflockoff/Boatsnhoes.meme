"""`record-tmp-v1` (0.5.187, code audit hundred-and-eleventh pass): a `gpu_run` recording checks
/tmp when a Mesa setting makes the driver write there under a fixed or worked-out name.

Some held-back settings a recording passes name no place at all, yet RADV writes in `/tmp`,
spelled out in its code: `RADV_DEBUG=pso_history` (`/tmp/radv_pso_history.log`),
`RADV_DEBUG=hang` (`/tmp/radv_bo_history.log`), `MESA_VK_TRACE` captures named after the
program and the time, Mesa 20.0's `RADV_SECURE_COMPILE_THREADS` (`/tmp/radv_server_<id>_<n>`).
Shown on 0.5.186 with `fs.protected_symlinks=0`, the real `gpu_run.run`, the real `nobody`
account and a stand-in llama-cli that opens `/tmp/radv_pso_history.log` for writing (as RADV
does at device start; there is no RADV device here): `nobody`'s link by that name made the
recording write over the owner's worker key. Now a shared /tmp needs the kernel's link
protections on, and a fixed name already there must be a plain file of yours.

The "GPU" is a fake sysfs tree, as in test_gpu_run.py; /tmp and /proc/sys/fs are stand-in
folders except where a test says it reads the real kernel's switches. Nothing here says an
RX 470 works.
"""
from __future__ import annotations

import json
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
SURVEY = json.loads((Path(__file__).parent / "mesa_survey" / "mesa_survey.json").read_text())
PRINT_ENV = child("""
    import json, os
    print(json.dumps(dict(os.environ), sort_keys=True))
""")
ON = {"protected_symlinks": "1", "protected_hardlinks": "1", "protected_regular": "2"}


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


def sysctl(base: Path, **values: str) -> Path:
    """A stand-in /proc/sys/fs holding these switches (missing ones can't be read)."""
    folder = base / "sysctl-fs"
    folder.mkdir(exist_ok=True)
    for name in gpu_files.TMP_GUARDS:
        (folder / name).unlink(missing_ok=True)
    for name, value in values.items():
        (folder / name).write_text(value + "\n")
    return folder


def shared_tmp(base: Path, mode: int = 0o1777) -> Path:
    """A stand-in /tmp: shared and sticky like the real one (root's when the tests are)."""
    tmp = base / "tmp"
    tmp.mkdir(exist_ok=True)
    tmp.chmod(mode)
    return tmp


@pytest.fixture
def machine(tmp_path: Path, monkeypatch) -> dict[str, Path]:
    """gpu_files reads the stand-in /tmp and /proc/sys/fs; the switches start on."""
    tmp = shared_tmp(tmp_path)
    fs = sysctl(tmp_path, **ON)
    monkeypatch.setattr(gpu_files, "TMP_ROOT", tmp)
    monkeypatch.setattr(gpu_files, "SYSCTL_FS", fs)
    # The stand-in is ours; root's only when the tests run as root (CI runs as a user).
    monkeypatch.setattr(gpu_files, "TMP_OWNER", os.geteuid())
    return {"tmp": tmp, "fs": fs, "base": tmp_path}


def problems(**env: str) -> list[str]:
    return gpu_files.tmp_problems(env)


def refused(command: list[str], rig: Path, **kw) -> str:
    with pytest.raises(gr.RunRefused) as caught:
        gr.run(command, card="card1", sysfs_root=rig, interval=FAST, **kw)
    text = str(caught.value)
    assert text.startswith("record-files-v1: ")
    assert "(record-tmp-v1)" in text
    assert text.endswith("Nothing was run or written.")
    return text


# --- what counts as writing in /tmp ------------------------------------------------------------

def test_nothing_set_writes_nothing_in_tmp() -> None:
    assert gpu_files.tmp_writers({}) == []
    assert gpu_files.tmp_writers({"RADV_DEBUG": "nodcc,zerovram", "MESA_LOG_FILE_AUTO": "1",
                                  "MESA_SPIRV_DUMP_PATH": "/x"}) == []


@pytest.mark.parametrize("name", sorted(gpu_files.TMP_SETTINGS))
def test_each_setting_counts_when_present_even_empty(name: str) -> None:
    assert gpu_files.tmp_writers({name: "rgp"}) == [(name, None)]
    assert gpu_files.tmp_writers({name: ""}) == [(name, None)]


@pytest.mark.parametrize(("value", "expected"), [
    ("pso_history", ["pso_history"]),
    ("nodcc,PSO_History", ["pso_history"]),
    ("nodcc;hang", ["hang"]),
    ("zerovram hang:pso_history", ["pso_history", "hang"]),
    ("ALL", ["pso_history", "hang"]),
    ("pso_historyx,xhang,nodcc", []),
])
def test_flags_are_read_like_the_worker_reads_them(value: str, expected: list[str]) -> None:
    found = gpu_files.tmp_writers({"RADV_DEBUG": value})
    assert [label.split("=", 1)[1] for label, _ in found] == expected
    names = gpu_files.TMP_FLAGS["RADV_DEBUG"]
    assert [fixed for _, fixed in found] == [names[flag] for flag in expected]


def test_every_tmp_name_in_the_surveyed_drivers_is_classified() -> None:
    """A new /tmp name in a Mesa release fails here until someone says what kind it is."""
    assert set(SURVEY["radv_tmp_names"]) == set(gpu_files.TMP_NAMES)
    kinds = {"fixed", "worked out", "random", "checked by Mesa"}
    for name, (kind, cause) in gpu_files.TMP_NAMES.items():
        assert kind in kinds, name
        if kind == "random":
            assert name.endswith(("XXXXXX", "XXXXXX.log")), name
        if kind in ("fixed", "worked out"):
            setting, _, flag = cause.partition("=")
            if flag:
                assert gpu_files.TMP_FLAGS[setting][flag] == name.removeprefix("/tmp/")
            else:
                assert setting in gpu_files.TMP_SETTINGS, name


def test_every_fixed_name_the_rule_checks_is_one_the_drivers_use() -> None:
    fixed = {name.removeprefix("/tmp/") for name, (kind, _) in gpu_files.TMP_NAMES.items()
             if kind == "fixed"}
    checked = {f for flags in gpu_files.TMP_FLAGS.values() for f in flags.values()}
    assert fixed == checked


def test_the_worker_never_passes_any_of_them() -> None:
    from app import llm_runner
    assert set(gpu_files.TMP_SETTINGS) <= gpu_files.HELD_BACK
    for name, flags in gpu_files.TMP_FLAGS.items():
        assert set(flags) <= gpu_files.WRITE_FLAGS[name]
    env = {**{name: "1" for name in gpu_files.TMP_SETTINGS}, "RADV_DEBUG": "pso_history"}
    passed = llm_runner.child_env(llm_runner.config_from_env({}), env)
    assert not set(env) & set(passed)


# --- the kernel's switches ---------------------------------------------------------------------

def test_all_three_switches_are_required() -> None:
    """Links (followed), second names (a hard link to your key) and another account's file
    (you write into it): each is its own switch, and each is needed."""
    assert gpu_files.TMP_GUARDS == {"protected_symlinks": 1, "protected_hardlinks": 1,
                                    "protected_regular": 1}


def test_nothing_to_check_when_no_setting_writes_in_tmp(machine) -> None:
    sysctl(machine["base"], protected_symlinks="0")
    assert problems(RADV_DEBUG="nodcc") == []


def test_a_shared_tmp_with_the_switches_on_passes(machine) -> None:
    assert problems(RADV_DEBUG="pso_history,hang", MESA_VK_TRACE="rgp") == []


@pytest.mark.parametrize("switch", sorted(gpu_files.TMP_GUARDS))
def test_each_switch_off_is_refused(machine, switch: str) -> None:
    sysctl(machine["base"], **{**ON, switch: "0"})
    found = problems(MESA_VK_TRACE="rgp")
    assert len(found) == 1
    assert f"fs.{switch}=0" in found[0]
    assert found[0].startswith("MESA_VK_TRACE makes Mesa write in ")
    assert "sudo sysctl -w fs.protected_symlinks=1" in found[0]
    assert found[0].endswith("or take out MESA_VK_TRACE (record-tmp-v1)")


@pytest.mark.parametrize("switch", sorted(gpu_files.TMP_GUARDS))
def test_a_switch_that_cant_be_read_counts_as_off(machine, switch: str) -> None:
    sysctl(machine["base"], **{k: v for k, v in ON.items() if k != switch})
    assert f"fs.{switch}=unreadable" in problems(RADV_DEBUG="hang")[0]
    (machine["fs"] / switch).write_text("on\n")
    assert f"fs.{switch}=unreadable" in problems(RADV_DEBUG="hang")[0]


def test_every_setting_that_writes_is_named(machine) -> None:
    sysctl(machine["base"])
    found = problems(RADV_SECURE_COMPILE_THREADS="4", RADV_DEBUG="all")
    assert found[0].startswith("RADV_SECURE_COMPILE_THREADS, RADV_DEBUG=pso_history, "
                               "RADV_DEBUG=hang make Mesa write in ")


def test_a_private_tmp_needs_no_switches(machine) -> None:
    sysctl(machine["base"])
    machine["tmp"].chmod(0o700)
    assert problems(RADV_DEBUG="pso_history", MESA_VK_TRACE="rgp") == []


def test_a_shared_tmp_without_the_sticky_bit_is_refused(machine) -> None:
    machine["tmp"].chmod(0o777)
    found = problems(RADV_DEBUG="pso_history")
    assert "not the usual root-owned sticky shared folder" in found[0]


@pytest.mark.skipif(not ROOT, reason="needs root to give the folder to another account")
def test_a_tmp_of_another_account_is_refused(machine) -> None:
    os.chown(machine["tmp"], 65534, 65534)
    found = problems(RADV_DEBUG="pso_history")
    assert "not the usual root-owned sticky shared folder" in found[0]


def test_the_usual_tmp_is_roots() -> None:
    assert gpu_files.TMP_OWNER == 0


def test_a_tmp_that_cant_be_checked_is_refused(machine, monkeypatch) -> None:
    monkeypatch.setattr(gpu_files, "TMP_ROOT", machine["base"] / "missing")
    assert "can't be checked" in problems(RADV_DEBUG="hang")[0]


# --- fixed names already there -----------------------------------------------------------------

def test_a_link_at_a_fixed_name_is_refused_even_with_the_switches_on(machine) -> None:
    (machine["tmp"] / "radv_pso_history.log").symlink_to(machine["base"] / "key.json")
    found = problems(RADV_DEBUG="pso_history")
    assert len(found) == 1
    assert "radv_pso_history.log (written by RADV_DEBUG=pso_history) is already a link" in found[0]


def test_only_the_names_the_flags_write_are_checked(machine) -> None:
    (machine["tmp"] / "radv_bo_history.log").symlink_to(machine["base"] / "key.json")
    assert problems(RADV_DEBUG="pso_history") == []
    assert "radv_bo_history.log" in problems(RADV_DEBUG="hang")[0]


def test_your_own_plain_file_at_a_fixed_name_passes(machine) -> None:
    (machine["tmp"] / "radv_pso_history.log").write_text("last run's log\n")
    assert problems(RADV_DEBUG="pso_history") == []


def test_a_fixed_name_with_a_second_name_is_refused(machine) -> None:
    key = machine["tmp"] / "keep.json"
    key.write_text("{}")
    os.link(key, machine["tmp"] / "radv_pso_history.log")
    assert "has 2 names (hard links)" in problems(RADV_DEBUG="pso_history")[0]


def test_a_folder_at_a_fixed_name_is_refused(machine) -> None:
    (machine["tmp"] / "radv_bo_history.log").mkdir()
    assert "is not a plain file" in problems(RADV_DEBUG="hang")[0]


@pytest.mark.skipif(not ROOT, reason="needs root to give the file to another account")
def test_a_fixed_name_belonging_to_another_account_is_refused(machine) -> None:
    planted = machine["tmp"] / "radv_pso_history.log"
    planted.write_text("")
    planted.chmod(0o666)
    os.chown(planted, 65534, 65534)
    found = problems(RADV_DEBUG="pso_history")
    assert "belongs to another user (uid 65534), who would read what Mesa writes" in found[0]


def test_switches_off_and_a_planted_link_are_both_named(machine) -> None:
    sysctl(machine["base"], protected_symlinks="0", protected_hardlinks="1",
           protected_regular="0")
    (machine["tmp"] / "radv_pso_history.log").symlink_to("/nowhere")
    found = problems(RADV_DEBUG="pso_history")
    assert len(found) == 2
    assert "fs.protected_symlinks=0, fs.protected_regular=0" in found[0]
    assert "is already a link" in found[1]


# --- in a recording ----------------------------------------------------------------------------

def test_a_recording_with_the_switches_off_is_refused(tmp_path, rig, home, machine) -> None:
    sysctl(machine["base"], protected_symlinks="0", protected_hardlinks="1",
           protected_regular="1")
    marker = tmp_path / "ran"
    text = refused(child(f"open({str(marker)!r}, 'w').write('ran')"), rig,
                   ambient=env_for(home, RADV_DEBUG="pso_history"))
    assert "RADV_DEBUG=pso_history makes Mesa write in" in text
    assert "fs.protected_symlinks=0" in text
    assert not marker.exists()


def test_a_setting_given_with_env_is_checked_too(rig, home, machine) -> None:
    sysctl(machine["base"])
    text = refused(PRINT_ENV, rig, ambient=env_for(home), env={"MESA_VK_TRACE": "rgp"})
    assert "MESA_VK_TRACE makes Mesa write in" in text


def test_nothing_is_locked_before_the_check(rig, home, machine, monkeypatch) -> None:
    def never(*a, **kw):
        raise AssertionError("a card was locked before the /tmp check")
    monkeypatch.setattr(card_lock, "take", never)
    sysctl(machine["base"])
    refused(PRINT_ENV, rig, ambient=env_for(home, RADV_DEBUG="hang"))


def test_with_the_switches_on_it_records_and_the_report_says_so(rig, home, machine) -> None:
    r = gr.run(PRINT_ENV, card="card1", sysfs_root=rig, interval=FAST,
               ambient=env_for(home, RADV_DEBUG="pso_history", MESA_VK_TRACE="rgp"))
    assert r["evidence"]["exit_ok"] is True
    assert r["command"]["tmp_rule"] == "record-tmp-v1"
    assert r["command"]["inherited_settings"]["RADV_DEBUG"] == "pso_history"


def test_a_recording_without_such_settings_never_reads_the_switches(rig, home, machine,
                                                                     monkeypatch) -> None:
    def never(*a, **kw):
        raise AssertionError("the kernel's switches were read for nothing")
    monkeypatch.setattr(gpu_files, "_sysctl", never)
    r = gr.run(PRINT_ENV, card="card1", sysfs_root=rig, interval=FAST,
               ambient=env_for(home, RADV_DEBUG="nodcc"))
    assert r["evidence"]["exit_ok"] is True


def test_the_command_line_refuses_and_writes_no_report(tmp_path, rig, home, machine,
                                                       monkeypatch, capsys) -> None:
    sysctl(machine["base"], protected_symlinks="0")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("RADV_DEBUG", "pso_history")
    out = tmp_path / "run.json"
    code = gr.main(["--card", "card1", "--out", str(out), "--", *PRINT_ENV], sysfs_root=rig,
                   min_interval=FAST)
    assert code == 2
    assert not out.exists()
    err = capsys.readouterr().err
    assert err.startswith("refused: record-files-v1: ") and "(record-tmp-v1)" in err


def test_the_help_text_names_the_rule(capsys) -> None:
    assert "record-tmp-v1" in (gr.__doc__ or "")
    assert "record-tmp-v1" in (gpu_files.__doc__ or "")
    with pytest.raises(SystemExit):
        gr.main(["--help"])
    assert "record-tmp-v1" in re.sub(r"-\s+", "-", capsys.readouterr().out)


# --- with the real `nobody` account ------------------------------------------------------------

WRITER = '''#!{python}
"""Opens a name in the given /tmp for writing, as RADV does with pso_history at device start."""
import os
path = os.path.join({tmp!r}, {name!r})
try:
    with open(path, "w") as fh:
        fh.write("PSO history: pipeline 0x1234\\n")
    print("wrote")
except OSError as exc:
    print("refused by the kernel:", exc.strerror)
'''


@pytest.fixture
def owner() -> Iterator[dict[str, Path]]:
    if not (ROOT and shutil.which("su")):
        pytest.skip("needs root and su")
    base = Path(tempfile.mkdtemp(prefix="bnh-tmp-", dir="/tmp"))
    try:
        base.chmod(0o755)
        home = base / "home"
        home.mkdir(mode=0o700)
        keys = base / "keys"
        keys.mkdir(mode=0o700)
        key = keys / "worker_key.json"
        key.write_text('{"worker_key": "the owner key"}\n')
        key.chmod(0o600)
        yield {"base": base, "home": home, "key": key, "tmp": shared_tmp(base)}
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _as_nobody(command: str) -> None:
    subprocess.run(["su", "nobody", "-s", "/bin/sh", "-c", command], check=True)


def _writer(r: dict[str, Path], name: str) -> list[str]:
    cli = r["base"] / "llama-cli"
    cli.write_text(WRITER.format(python=sys.executable, tmp=str(r["tmp"]), name=name))
    cli.chmod(0o755)
    return [str(cli)]


def test_the_old_hole_replayed_with_nobody(owner, rig, monkeypatch) -> None:
    """With the check unwired and the kernel's switches off (0.5.186 here), the recording
    wrote through `nobody`'s link over the owner's key."""
    r = owner
    if (Path("/proc/sys/fs/protected_symlinks").read_text().strip() != "0"):
        pytest.skip("the kernel follows no other account's link in a sticky folder here")
    _as_nobody(f"ln -s {r['key']} {r['tmp']}/radv_pso_history.log")
    monkeypatch.setattr(gpu_files, "tmp_problems", lambda *a, **kw: [])
    report = gr.run(_writer(r, "radv_pso_history.log"), card="card1", sysfs_root=rig,
                    interval=FAST, ambient=env_for(r["home"], RADV_DEBUG="pso_history"))
    assert report["output"]["stdout_tail"].strip() == "wrote"
    assert r["key"].read_text().startswith("PSO history")


def test_nobodys_link_at_the_fixed_name_is_refused(owner, rig, monkeypatch) -> None:
    r = owner
    monkeypatch.setattr(gpu_files, "TMP_ROOT", r["tmp"])
    monkeypatch.setattr(gpu_files, "SYSCTL_FS", sysctl(r["base"], **ON))
    _as_nobody(f"ln -s {r['key']} {r['tmp']}/radv_pso_history.log")
    with pytest.raises(gr.RunRefused, match=r"is already a link, made by uid 65534"):
        gr.run(_writer(r, "radv_pso_history.log"), card="card1", sysfs_root=rig,
               interval=FAST, ambient=env_for(r["home"], RADV_DEBUG="pso_history"))
    assert "the owner key" in r["key"].read_text()


def test_the_rule_agrees_with_the_real_kernel(owner, rig, monkeypatch) -> None:
    """A capture name can't be checked ahead (it is made from the time), so the kernel must
    stop `nobody`'s link. With the real switches: off -> refused; on -> it records and the
    kernel refuses the write. Either way the key is intact."""
    r = owner
    monkeypatch.setattr(gpu_files, "TMP_ROOT", r["tmp"])
    name = "llama-cli_2026.12.13_09.00.00.rgp"
    _as_nobody(f"ln -s {r['key']} {r['tmp']}/{name}")
    command = _writer(r, name)
    env = env_for(r["home"], MESA_VK_TRACE="rgp")
    if gpu_files.tmp_problems(env):
        with pytest.raises(gr.RunRefused, match="kernel switches"):
            gr.run(command, card="card1", sysfs_root=rig, interval=FAST, ambient=env)
    else:
        report = gr.run(command, card="card1", sysfs_root=rig, interval=FAST, ambient=env)
        assert report["output"]["stdout_tail"].startswith("refused by the kernel")
    assert "the owner key" in r["key"].read_text()
