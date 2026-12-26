"""Who else can change the GPU driver code and shader cache llama-cli loads (`gpu-files-v1`,
code audit ninety-ninth pass).

`run-files-v1` (0.5.137) checks the llama-cli program and the model file. But llama-cli
(llama.cpp's Vulkan build) also loads a **GPU driver** into itself, and `llm-run-v1` passes it
the settings that choose which one: `VK_DRIVER_FILES` and its older name `VK_ICD_FILENAMES`.
Each names driver *manifests* (small JSON files) or folders of them, and each manifest names a
driver library (`library_path`) that the Vulkan loader opens inside llama-cli. A library's
code runs the moment it is opened, as the rig's owner, in the process holding the prompt.

Shown on 0.5.174 on this cloud machine with the real Vulkan loader (libvulkan 1.3.275), a
stand-in llama-cli that starts Vulkan the way llama.cpp does, and the real `nobody` account:

    VK_DRIVER_FILES=/tmp/bnh-gpu-repro/icd.d   (a shared drivers folder: chmod 777, no sticky)
    nobody: cp evil.so icd.d/libvk_fast.so; write icd.d/fast_icd.json -> "./libvk_fast.so"
    run_files.check(llama-cli, model) -> []      (nothing wrong as far as it could see)
    llm_runner.run(..., "the REAL hidden-test prompt")
      -> /tmp/bnh-gpu-repro/stolen.txt: "uid=0 read prompt: the REAL hidden-test prompt"

The same planted code could just as well change the answer, so an honest rig fails its
checks. Mesa's shader cache (`MESA_SHADER_CACHE_DIR`, older Mesa: `MESA_GLSL_CACHE_DIR`) is
the same kind of hole one step removed: the compiled GPU programs in it are loaded back
without being rebuilt, so someone who can write there can change what the card computes.

The rules, checked before every AI job and when the worker starts (a problem then means the
rig doesn't offer AI jobs and says why, like `run-files-v1`):

  1. Every entry in `VK_DRIVER_FILES` / `VK_ICD_FILENAMES` (colon-separated) is a full path
     (llama-cli runs inside a private folder, so a relative one would point at nothing) to
     a manifest or a folder of them that exists.
  2. A manifest passes `run-files-v1` (yours or root's, nobody else can change it, no folder
     above it others can swap files in) and is a driver manifest whose `library_path` the
     loader can be shown to mean: a bare file name is looked up in the system's library
     folders (llama-cli gets no `LD_LIBRARY_PATH`), anything with a `/` is a file that must
     pass `run-files-v1` too (a relative one is read next to the manifest, as the loader does).
  3. A drivers folder is yours or root's and **nobody else can add files to it, sticky bit
     or not**: the loader opens every `.json` in it, so a new file is as bad as a changed one.
  4. A shader cache folder named by `MESA_SHADER_CACHE_DIR` / `MESA_GLSL_CACHE_DIR` is a full
     path that exists, is yours or root's, nobody else can add files to it (sticky or not:
     cache entries are new files with names anyone can work out), the same for its
     `mesa_shader_cache*` entries (and none is a link), and no folder above it lets others
     swap it.

Mesa and RADV settings that make the driver *read* files the project can't vet one by one
(shader replacement folders, read-only shader databases, counter and rate config files) are
held back: `llm_runner.child_env` never passes them to llama-cli. They are debugging knobs a
compute run doesn't need. See `HELD_BACK`.

**What the loader and Mesa find through HOME** (`gpu-home-v1`, 0.5.176, code audit hundredth
pass). llama-cli gets `HOME` but no `XDG_*` settings, so with no driver setting at all the
loader still searches `$HOME/.config/vulkan/` and `$HOME/.local/share/vulkan/` for drivers
(`icd.d`) and layers (`implicit_layer.d`, `explicit_layer.d`), and Mesa keeps its shader cache
in `$HOME/.cache/` (`mesa_shader_cache*`). An *implicit* layer is loaded into every Vulkan
program without being asked for. Shown on 0.5.175 with the real loader (libvulkan 1.3.275),
real Mesa 25.2.8 drivers and the real `nobody` account, with `HOME` naming a folder others can
write: `nobody` made `.local/share/vulkan/implicit_layer.d/` (and, in a second run,
`icd.d/`) with a manifest and a library; `gpu_files.problems` and `run_files` saw nothing,
and the planted code read the hidden-test prompt inside llama-cli. Rules 5-7:

  5. A `HOME` llama-cli gets is a full path to a folder that exists, is yours or root's,
     nobody else can add files to it (sticky or not: missing `.config`, `.local` or `.cache`
     could be made by them) and no folder above it lets others swap it.
  6. Every folder from there down to each loader search folder that exists passes the same
     rule, and every `.json` in a search folder that exists is checked like rule 2 (a layer
     manifest's `library_path` too; a meta-layer without one is fine). `icd.d` only matters,
     and is only checked, when neither driver setting is set.
  7. Unless `MESA_SHADER_CACHE_DIR` names the cache (rule 4) or `MESA_SHADER_CACHE_DISABLE`
     switches it off, `$HOME/.cache` (or, with no `HOME`, the account's home folder from the
     system's user list, as Mesa does) and its `mesa_shader_cache*` entries follow rule 4.
     `MESA_GLSL_CACHE_DIR` alone doesn't count: newer Mesa ignores it and uses the default.

**The loader's settings file** (`gpu-settings-v1`, 0.5.177, code audit hundred-and-first
pass). Since loader 1.3.2xx a settings file, `vk_loader_settings.json` (written by the Vulkan
Configurator, vkconfig), can switch layers on and name *where* each layer's manifest is. The
loader reads `$HOME/.local/share/vulkan/loader_settings.d/vk_loader_settings.json`, or, when
there is none, `/etc/vulkan/loader_settings.d/vk_loader_settings.json`. Shown on 0.5.176 with
the real loader (libvulkan 1.3.275), real Mesa 25.2.8 drivers and the real `nobody` account:
HOME was safe (root's, 0700) and the settings file was the owner's own, but it switched on a
layer whose manifest sat in a shared folder (chmod 777); `nobody` put a manifest and a library
there, `gpu_files.problems` and `run_files` saw nothing, and the planted code read the
hidden-test prompt inside llama-cli. A settings folder others can write was a second way in:
rule 6 only walked to the layer and driver folders. Rule 8:

  8. If `loader_settings.d` exists under HOME it passes the folder rule, and a settings file
     in it is yours or root's, nobody else can change it (a link is followed and where it
     leads is checked), and it is valid JSON of at most 64 KiB in either shape the loader reads (`settings` or `settings_array`). Every
     layer it doesn't switch `off` and every `additional_drivers` entry that has a `path`
     names a full path to a manifest that exists and passes rule 2 (layer or driver). With
     no settings file under HOME, the system one's entries are checked the same way.

**Mesa's own settings file in HOME** (`gpu-drirc-v1`, 0.5.178, code audit hundred-and-second
pass). Mesa's Vulkan drivers (RADV, the RX 470's, among them) read driver settings ("driconf")
from `/usr/share/drirc.d/`, `/etc/drirc` and `$HOME/.drirc` every time Vulkan starts. Those
settings change how the driver builds GPU programs for llama-cli (RADV's `radv_split_fma`,
`radv_zero_vram`, `radv_invariant_geom`, `radv_app_layer`...), so whoever can change them
can make an honest rig's answers differ from everyone else's. Rules 5-8 only made sure nobody
else can *add* a file to HOME: a `.drirc` that was already there, but that others could change
(a `chmod 666`, or a link to a file in a shared folder), was never looked at. Shown on 0.5.177
with the real loader (libvulkan 1.3.275), real Mesa 25.2.8 drivers (no AMD card: RADV reads the
file when Vulkan starts, before it looks for one) and the real `nobody` account:

    HOME=/tmp/bnh-drirc-repro/home   (root's own, chmod 700: safe)
    home/.drirc -> /tmp/bnh-drirc-repro/shared/drirc   (shared = chmod 777)
    nobody: writes <option name="radv_split_fma" value="true"/> for every program
    gpu_files.problems: []
    llm_runner.run(...) -> strace inside llama-cli:
      openat(".../home/.drirc") = 3; read(3, "<driconf><device driver=\"radv\">...") = 166

  9. If `$HOME/.drirc` exists (HOME llama-cli gets, which passed rule 5), it is yours or
     root's and nobody else can change it, a link is followed and where it leads is checked
     the same way (no folder above it others can swap files in), and a link to nothing is
     refused (another account could make what it points at). Mesa reads no `.drirc` when
     there is no HOME, and `DRIRC_CONFIGDIR` (which moves `/usr/share/drirc.d`) is never
     passed to llama-cli. A problem with HOME itself is left to `gpu-home-v1`.

**Settings that make Mesa write files** (`gpu-writes-v1`, 0.5.179, code audit
hundred-and-third pass). Some Mesa and RADV debugging settings make the driver *write* files
inside llama-cli, as the rig's owner, to a place the setting names: `MESA_SPIRV_DUMP_PATH`
saves every GPU program it builds as `<folder>/spirv-<n>.spirv`, opened for writing with
links followed and the old contents thrown away. Shown on 0.5.178 with the real loader
(libvulkan 1.3.275), real Mesa 25.2.8 drivers (lavapipe, on the CPU) and the real `nobody`
account, with a stand-in llama-cli that builds one compute pipeline, as llama.cpp does:

    MESA_SPIRV_DUMP_PATH=/tmp/bnh-writes-repro/shared   (chmod 777, no sticky bit)
    nobody: ln -s .../keys/worker_key.json shared/spirv-0.spirv   (keys/ is the owner's, 0700)
    gpu_files.problems: []
    llm_runner.run(...) -> answered normally; strace: openat(".../shared/spirv-0.spirv",
      O_WRONLY|O_CREAT|O_TRUNC) and worker_key.json is now 280 bytes of SPIR-V (03022307...)

Another account can't read the file this way, but it can wreck any file the owner can write
(the worker's key, a ledger, a report). The same kind of setting: `MESA_SPIRV_FAIL_DUMP_PATH`
(the same dump when a program fails to build), `MESA_LOG_FILE` (Mesa's log, opened with
`fopen(..., "w")`) and the capture settings `MESA_VK_TRACE`, `MESA_VK_TRACE_FRAME`,
`MESA_VK_TRACE_PER_SUBMIT` (captures written to `/tmp` under names made from the time, which
also show the size and timing of every job to anyone who can read them) and
`MESA_VK_TRACE_TRIGGER` (a file the driver watches and deletes). RADV's trap handler
(`RADV_TRAP_HANDLER`, `RADV_TRAP_HANDLER_EXCP`, the RX 470's GFX8 only) writes a log and stops
the program on a GPU fault. Rule:

 10. These settings (`WRITES_FILES`) are held back like the reading ones: never passed to
     llama-cli, and named in a note at worker start and by `python -m app.gpu_files`. They
     are debugging knobs a compute run doesn't need; use them with `gpu_run` instead.

Which names a driver reads depends on the Mesa release on the rig, not the one on the machine
that wrote this list (`mesa-names-v1`, 0.5.180). The list above was made from Mesa 25.2.8,
but Ubuntu 22.04 shipped 22.0.1 (now 23.2.1), 24.04 shipped 24.0.5 and newer Ubuntu has
26.x. Those spell the capture switch and its trigger file `RADV_THREAD_TRACE` /
`RADV_THREAD_TRACE_TRIGGER` (21.2 to 24.0, "could not remove thread trace trigger file" right
beside it), name a hang report file in `RADV_TRACE_FILE` (20.0, 21.2), use
`/tmp/radv_server_<id>_<n>` names for `RADV_SECURE_COMPILE_THREADS` (20.0), and add
`RADV_BVH_STATS_FILE`, `MESA_LOG_FILE_AUTO` (`/tmp/mesa_<name>_<pid>_XXXXXX.log`) and
`MESA_GPU_TRACES` / `MESA_GPU_TRACEFILE` (RADV 26.2; other drivers since 23.2). On 0.5.179
every one of them reached llama-cli. They are held back under rule 10 too, and
`tests/mesa_survey/mesa_survey.json` records every `MESA_*` / `RADV_*` name in the Vulkan
drivers of eight Ubuntu Mesa releases (20.0.4 to 26.2.8, package hashes included); a test
fails until each name in it is held back, checked, or reviewed as harmless with a reason.

**Settings that change which card is which** (`device-order-v1`, 0.5.181, code audit
hundred-and-fifth pass). A worker pinned with `LLM_VK_DEVICE=N` locks `card-N` (`card-lock-v1`)
and gives llama-cli `GGML_VK_VISIBLE_DEVICES=N`, which counts in the list Vulkan hands out. That
only names one physical card if every process on the rig sees the same list. Mesa's
device-select layer (installed with Mesa, switched on for every Vulkan program) changes the
list from two settings llama-cli used to receive: `MESA_VK_DEVICE_SELECT=vid:did` moves that
card to the front (every other card moves down one), and
`MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE=1` hides every card but the first. Shown on
0.5.180 with the real loader (libvulkan 1.3.275), the real device-select layer and two Mesa
25.2.8 lavapipe devices (CPU), through `llm_runner.run` with `LLM_VK_DEVICE=1`:

    (no device setting)                           -> llama-cli sees 2 cards, asked for card 1
    MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE=1   -> llama-cli sees 1 card,  asked for card 1
    MESA_VK_DEVICE_SELECT=10005:0                  -> reached llama-cli

Without a setting the layer puts the card the screen is plugged into (`boot_vga`) first; with
`MESA_VK_DEVICE_SELECT` it puts the first card matching the id first. On two identical RX 470s
with the screen on the second one, that swaps them. So one worker's `.env` with a select
setting (copied from a desktop guide, say) can make its card 0 the other worker's card 1: both
run on one card while each holds a different card's lock, which is what `card-lock-v1` exists
to stop. Rule:

 11. These settings (`CHANGES_ORDER`) are held back like the file ones: never passed to
     llama-cli, named in the start-up note and by `python -m app.gpu_files`. `LLM_VK_DEVICE`
     picks the card. `DRI_PRIME`, `NODEVICE_SELECT` and the loader's `VK_LOADER_*` settings
     (which can also reorder, filter or switch off drivers and layers) were never passed.
     `MESA_VK_DEVICE_SELECT_DEBUG` only prints the list, so it still passes.

**Debug flags that write files** (`debug-flags-v1`, 0.5.182, code audit hundred-and-sixth
pass). `RADV_DEBUG` is a list of flags (`nodcc,zerovram`...), mostly workarounds, so it was
reviewed as harmless and passed. But some flags in it make RADV write files, and the survey's
driver text says where (`tests/mesa_survey/mesa_survey.json`, `evidence`):

    pso_history        /tmp/radv_pso_history.log          25.2.8 (Ubuntu 24.04 today), 26.2.8
    hang               /tmp/radv_bo_history.log           26.2.8 (BO log, at device start)
                       <HOME>/radv_dumps_<pid>_<time>/    21.2.6 to 26.2.8 (hang reports)
    dump_trap_handler  (a dump; where not confirmed)      25.0.3 to 26.2.8
    dumpibs            (a dump; where not confirmed)      26.2.8

`/tmp/radv_pso_history.log` is a fixed name in a folder every account can write: another
account makes it a link to the worker's key (or a ledger) before llama-cli starts, and the
driver's write wrecks that file, the `gpu-writes-v1` hole again. Linux's
`fs.protected_symlinks` / `fs.protected_regular` (on in Ubuntu's defaults, off in many
containers, this cloud machine included) block that in `/tmp`, but a rig shouldn't depend on
them. The dump folder under HOME is safe on its own (HOME is checked, `gpu-home-v1`; with no
HOME it lands in llama-cli's private working folder), but `hang` also switches on the 26.2
BO log in `/tmp`. Rule:

 12. A flag list (`WRITE_FLAGS`: today `RADV_DEBUG`) that names a flag which writes files, or
     `all`, is held back whole: never passed to llama-cli, named in the start-up note and by
     `python -m app.gpu_files` with the flags to take out. Flags are read the way Mesa reads
     them (split on commas and spaces) and, to be safe, also split on `;`, `:` and tabs and
     compared ignoring case: a spelling Mesa ignores is held back too, never one it obeys let
     through. A list without such a flag still passes untouched; nothing is rewritten.

**Mesa 26.2's own folder in /tmp** (`tmp-folder-v1`, 0.5.183, code audit hundred-and-seventh
pass): looked at, no change here. Every 26.2 driver has `/tmp/xdg-runtime-mesa-<uid>`, a fixed
name another account could make first. Read from RADV's machine code
(`get_or_create_user_temp_dir` and the one place that calls it): Mesa makes a shared-memory
file with `memfd_create` and only if that fails uses `$XDG_RUNTIME_DIR`, else that folder.
It `stat`s the folder, makes it (mode 700) if missing, and refuses it ("exists but has wrong
owner" / "is not a directory") unless it is a folder owned by the account running llama-cli;
the file is `mkostemp`'s (fresh random name, owner-only) and is unlinked at once. So a planted
folder only stops that fallback; it can't read or redirect anything. `stat` follows links, so
a planted link to one of the worker's own folders passes the check; the random file is then
made and removed there, which overwrites nothing (and `fs.protected_symlinks`, on in Ubuntu,
stops Mesa following another account's link in /tmp at all). Releases before 26.2 never
read `XDG_RUNTIME_DIR` in RADV (memfd only, 22.0+). The survey records the check's messages
and `test_gpu_files.py` fails for any release, or a rig's Mesa, with the folder but not the
check. `XDG_RUNTIME_DIR` itself was still passed untouched then; see the next note.

**The runtime folder must be private** (`runtime-dir-v1`, 0.5.184, code audit hundred-and-
eighth pass). Mesa makes its random-named file in `$XDG_RUNTIME_DIR` without checking that
folder at all. Shown on 0.5.183 on this cloud machine with a real Mesa 26.0.8 driver (the
lavapipe build in `/opt/lavapipe`, which has the same fallback; lavapipe makes such a file at
device start-up and for every exportable allocation), `memfd_create` made to fail with an
`LD_PRELOAD` stand-in (as on a kernel or sandbox without it), the environment the real
`llm_runner.child_env` built, and the real `nobody` account renaming every `mesa-shared-*`
file it saw in a shared (0777) `XDG_RUNTIME_DIR`:

    XDG_RUNTIME_DIR handed to llama-cli: /home/claude/xdg-demo/shared    start-up note: []
    100 runs -> 20 of Mesa's GPU memory files left behind under names `nobody` chose

Each such file holds the driver's copy of GPU memory (for llama-cli: model buffers and the
prompt's tokens), owner-only, so `nobody` can't read it, but it stays on disk in a folder
another account controls after llama-cli ends, where the worker's clean-up never looks. Rule
13, from the XDG Base Directory spec itself ("MUST be owned by the user ... the only one
having read and write access ... Its Unix access mode MUST be 0700"): `XDG_RUNTIME_DIR` is
passed to llama-cli only when it is a full path to a folder owned by the account running the
worker, with no access for group or others (an access list can't add any: with no group bits
its mask is empty), in folders above it nobody else can swap. Otherwise it is **held back,
not refused**: AI jobs still run, the start-up note and `python -m app.gpu_files` say why,
and Mesa falls back to memfd or its own `/tmp/xdg-runtime-mesa-<uid>`, which it checks. The
system's usual `/run/user/<uid>` (made 0700 by systemd-logind) passes unchanged.

**The places held-back settings name, in a recording** (`record-paths-v1`, 0.5.186, code
audit hundred-and-tenth pass). The worker never passes the held-back settings, but
`python -m app.gpu_run` (the one-run recorder, `record-files-v1`) does: they are debugging
knobs, and the recorder is the debugging tool. Shown on 0.5.185 with a real Mesa 26.0.8 driver
(lavapipe), a stand-in llama-cli that builds one compute pipeline, the real `gpu_run.run` and
the real `nobody` account:

    MESA_SPIRV_DUMP_PATH=<shared folder, 0777>
    nobody: ln -s <owner's keys/worker_key.json> shared/0xe3fa4e...1594.comp
    gpu_run.run(...) -> exit 0; recorded: {'MESA_SPIRV_DUMP_PATH': ...}
    worker key now: 03022307 (140 bytes) -> OVERWRITTEN with SPIR-V
    MESA_SPIRV_READ_PATH=<same folder>, nobody's file at that name -> "pipeline failed -4"

Mesa 26 names each dump or replacement after the shader's hash (25.2: `spirv-<n>`), which
anyone can work out from llama.cpp's own shaders, so the first is the `gpu-writes-v1` hole and
the second lets another account choose the GPU program the recording runs. Rule (from the
Mesa 25.2.8 and 26.2.8 sources: `vtn_dump_shader`, `MESA_SPIRV_READ_PATH`'s
`"%s/0x%s.%s"`, `mesa_log_init_once`, `u_trace`, `radv_rra`, `radv_spm`, the VRS notifier,
`wsi_common`'s trigger `unlink`, `fossilize_db`'s `create_foz_db_filenames`):

 14. In a recording, each held-back setting that names a place is checked first, relative
     names from the working folder. A folder (`PLACE_FOLDERS`) exists and passes rule 3
     (yours or root's, nobody else can add files, sticky or not, safe folders above); in a
     folder Mesa *reads* from, every file passes `run-files-v1`. A file (`PLACE_FILES`) sits
     in a folder that passes rule 3, and if it exists it passes `run-files-v1` (a device or
     pipe Mesa only writes to is fine). Database names (`MESA_DISK_CACHE_READ_ONLY_FOZ_DBS`,
     and each line of the `..._DYNAMIC_LIST` file) are read inside the shader cache folder
     (rules 4 and 7) and may not leave it with `..`. Any problem refuses the recording.
     Every held-back name is either one of these or in `NOT_PLACES` with what it is.

**Fixed and worked-out names in /tmp, in a recording** (`record-tmp-v1`, 0.5.187, code audit
hundred-and-eleventh pass). Some settings a recording passes name no place at all, yet make
Mesa write in `/tmp`, spelled out in its code: `RADV_DEBUG=pso_history`
(`/tmp/radv_pso_history.log`), `RADV_DEBUG=hang` (`/tmp/radv_bo_history.log`, 26.2),
`MESA_VK_TRACE` and the older `RADV_THREAD_TRACE` / `..._TRIGGER` (captures named
`/tmp/<program>_<date>_<time>.rgp` and so on) and Mesa 20.0's `RADV_SECURE_COMPILE_THREADS`
(`/tmp/radv_server_<id>_<n>`). Shown on 0.5.186 on this cloud machine
(`fs.protected_symlinks=0`), with the real `gpu_run.run`, the real `nobody` account and a
stand-in llama-cli that opens `/tmp/radv_pso_history.log` for writing when `RADV_DEBUG` names
`pso_history`, as RADV does at device start (no RADV device here to do it for real):

    nobody: ln -s <owner's keys/worker_key.json> /tmp/radv_pso_history.log
    gpu_run.run(..., RADV_DEBUG=pso_history) -> exit_ok True; recorded: {'RADV_DEBUG': ...}
    worker key now: 'PSO history: ...' -> OVERWRITTEN
    the same with fs.protected_symlinks=1 -> the open fails, key intact

Rule:

 15. In a recording, when a setting in `TMP_SETTINGS` is present, or a flag list names a flag
     in `TMP_FLAGS` (or `all`), `/tmp` is checked. If nobody else can add files to it, fine.
     If others can, it must be the usual root-owned sticky folder (1777) and the kernel's
     `fs.protected_symlinks`, `fs.protected_hardlinks` and `fs.protected_regular` must be on
     (Ubuntu's defaults), so another account's link, second name or file there is never
     used; read from `/proc/sys/fs`, unreadable counts as off. A fixed name already there
     must be a plain file of yours (or root's) with one name. Otherwise the recording is
     refused, naming the switches to turn on or the settings to take out. `TMP_NAMES` lists
     every `/tmp` name in the surveyed drivers and what kind it is; a test fails for a new one.

**Read every manifest and settings file the way the loader reads it** (`loader-json-v1`,
0.5.227, code audit hundred-and-thirty-first pass). The checks above read a manifest with
Python's `json.loads`, which keeps the *last* copy of a key written twice; the Vulkan loader's
own JSON reader (cJSON) keeps the *first*. Shown on 0.5.226 on this machine with the real
loader (libvulkan 1.3.275) and a stand-in llama-cli: a manifest of the owner's own, in a safe
folder, with `"library_path": "/tmp/shared/libvk_fast.so"` above `"library_path":
"libvulkan_radeon.so"` (a new line pasted above the old instead of replacing it) passed every
check (`problems` -> `[]`); the loader opened the first one, planted by another account, and
its code read the hidden-test prompt. From the loader's own source: since 2024 it also matches
keys **without regard to case** (`"Path"` is `"path"`, `"Layers"` is `"layers"`; 1.3.275 still
matched case exactly), a `\\u0000` escape is dropped (1.3.275) or ends the text (newer), and a
manifest with one `"layer"` (not `"layers"`) has every key *after* it read as another layer.

 16. Every driver manifest, layer manifest and loader settings file is read with one reader:
     a key that appears twice in one object, **compared the way newer loaders compare keys
     (ASCII letters without regard to case)**, is refused, so first-copy and last-copy
     readers can't disagree; a `\\u0000` or a lone `\\ud800`-`\\udfff` escape in any key or
     text is refused (no real manifest has one). Keys are then looked up without regard to
     case, so `"Path"` is checked like `"path"`. In a single-`"layer"` manifest, every
     object after `"layer"` that names a `library_path` is checked as a layer too.

Honest limits: this guards against *other accounts* on the rig, not against root or
programs running as the rig's owner. A bare `library_path`, the default driver list and the
system's own layer folders (`/etc/vulkan`, `/usr/share/vulkan`...) are root's files, which this
doesn't re-check. Files *inside* a cache folder are not checked one by one. Mesa's default
cache place comes from its documentation and the names in its driver library; no cache was
seen being made here (that needs a compiled GPU program). Tested with the real Vulkan loader,
real Mesa drivers (CPU only) and planted libraries; no GPU ran here. Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Mapping
from pathlib import Path

from . import run_files
from .env_file import _others, _ours, _shown

RULE = "gpu-files-v1"
HOME_RULE = "gpu-home-v1"
SETTINGS_RULE = "gpu-settings-v1"
DRIRC_RULE = "gpu-drirc-v1"
WRITES_RULE = "gpu-writes-v1"
ORDER_RULE = "device-order-v1"
FLAGS_RULE = "debug-flags-v1"
RUNTIME_RULE = "runtime-dir-v1"
LOADER_JSON_RULE = "loader-json-v1"

# runtime-dir-v1: passed to llama-cli only when it names a private folder of this account.
RUNTIME_VAR = "XDG_RUNTIME_DIR"

# record-paths-v1 (0.5.186): `gpu_run` (the debugging recorder) still passes the held-back
# settings, but first checks the place each one names, by what Mesa does there. Read from the
# Mesa 25.2.8 and 26.2.8 sources (21.2.6 for the RADV_THREAD_TRACE* names); see the module notes.
PATHS_RULE = "record-paths-v1"
# A folder Mesa reads or writes files in, under names anyone can work out (25.2:
# `spirv-<n>.spirv`, `fail-<n>.spirv`; 26: `0x<shader hash>.<stage>`, `0xfail.<stage>`).
PLACE_FOLDERS: dict[str, str] = {
    "MESA_SPIRV_DUMP_PATH": "writes", "MESA_SPIRV_FAIL_DUMP_PATH": "writes",
    "MESA_SPIRV_READ_PATH": "reads", "MESA_SHADER_READ_PATH": "reads",
}
# One file, opened by the name as given (links followed).
PLACE_FILES: dict[str, str] = {
    "MESA_LOG_FILE": "writes", "MESA_GPU_TRACEFILE": "writes", "RADV_BVH_STATS_FILE": "writes",
    "RADV_TRACE_FILE": "writes",
    "MESA_VK_TRACE_TRIGGER": "deletes", "RADV_THREAD_TRACE_TRIGGER": "deletes",
    "RADV_FORCE_VRS_CONFIG_FILE": "reads", "RADV_SPM_COUNTERS_CONFIG": "reads",
    "MESA_DISK_CACHE_READ_ONLY_FOZ_DBS_DYNAMIC_LIST": "reads",
}
# Comma-separated database names that Mesa reads as `<shader cache>/<name>.foz` (and
# `<name>_idx.foz`); so does each line of the DYNAMIC_LIST file. The cache is checked already.
CACHE_NAME_LISTS = ("MESA_DISK_CACHE_READ_ONLY_FOZ_DBS",)
LIST_FILE = "MESA_DISK_CACHE_READ_ONLY_FOZ_DBS_DYNAMIC_LIST"
# The other held-back settings name no place: a switch, a number, a list of trace kinds or a
# card id. Some make Mesa write in /tmp under fixed or time-made names (see the limits).
NOT_PLACES: dict[str, str] = {
    "MESA_VK_TRACE": "a list of trace kinds; captures go to /tmp under names made from the time "
                     "(record-tmp-v1)",
    "MESA_VK_TRACE_FRAME": "a frame number",
    "MESA_VK_TRACE_PER_SUBMIT": "a switch",
    "RADV_TRAP_HANDLER": "a switch; its log goes to a dump folder under HOME (checked)",
    "RADV_TRAP_HANDLER_EXCP": "a list of exception kinds",
    "RADV_THREAD_TRACE": "a switch or frame number; captures go to /tmp (record-tmp-v1)",
    "RADV_THREAD_TRACE_PIPELINE": "a switch",
    "RADV_SECURE_COMPILE_THREADS": "a number; Mesa 20.0 makes /tmp/radv_server_<id>_<n> "
                                   "(record-tmp-v1)",
    "MESA_LOG_FILE_AUTO": "a switch; the log gets a random name in /tmp (mkstemp)",
    "MESA_GPU_TRACES": "a list of trace kinds",
    "MESA_VK_DEVICE_SELECT": "a card id",
    "MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE": "a switch",
}
MAX_PLACE_ENTRIES = 256      # files checked one by one in a folder Mesa reads from
MAX_LIST_BYTES = 64 * 1024   # the DYNAMIC_LIST file read to check its names

# record-tmp-v1 (0.5.187): some held-back settings name no place but make Mesa write in /tmp
# under a fixed name or one anyone can work out. Mesa's code spells "/tmp" out (TMPDIR is not
# read for these), so that folder is checked. Where other accounts can add files to it, the
# recording needs the kernel switches that stop their links and files there being used.
TMP_RULE = "record-tmp-v1"
TMP_ROOT = Path("/tmp")
TMP_OWNER = 0  # the usual /tmp is root's: the kernel follows links its owner made there
SYSCTL_FS = Path("/proc/sys/fs")
TMP_GUARDS: dict[str, int] = {
    "protected_symlinks": 1,   # another account's link in a shared sticky folder isn't followed
    "protected_hardlinks": 1,  # nobody can make a second name for a file they can't write
    "protected_regular": 1,    # nor make you write into their file there (O_CREAT)
}
# Present at all (Mesa reads some as numbers, where an empty value means 0, i.e. on).
TMP_SETTINGS: dict[str, str] = {
    "MESA_VK_TRACE": "captures named /tmp/<program>_<date>_<time>.rgp/.rmv/.rra/.ctxroll/.gamma",
    "RADV_THREAD_TRACE": "captures named /tmp/<program>_<date>_<time>.rgp (Mesa 21.2 to 24.0)",
    "RADV_THREAD_TRACE_TRIGGER": "the same captures, started by a trigger file (Mesa 21.2 to 24.0)",
    "RADV_SECURE_COMPILE_THREADS": "/tmp/radv_server_<id>_<n> and /tmp/radv_client_<id>_<n> "
                                   "(Mesa 20.0)",
}
# Flags in a flag list that make RADV write one fixed name in /tmp (`all` counts as each).
TMP_FLAGS: dict[str, dict[str, str]] = {
    "RADV_DEBUG": {"pso_history": "radv_pso_history.log", "hang": "radv_bo_history.log"},
}
# Every /tmp name in the Vulkan drivers of the surveyed Ubuntu Mesa releases
# (tests/mesa_survey/mesa_survey.json, `radv_tmp_names`), what kind of name it is and what
# makes Mesa use it. "fixed" and "worked out" ones are this rule's; "random" ones come from
# mkstemp (a fresh name, owner-only, never an existing file); "checked by Mesa" is
# `tmp-folder-v1`'s folder.
TMP_NAMES: dict[str, tuple[str, str]] = {
    "/tmp/%s_%04d.%02d.%02d_%02d.%02d.%02d%s.rgp": ("worked out", "MESA_VK_TRACE"),
    "/tmp/%s_%04d.%02d.%02d_%02d.%02d.%02d.ctxroll": ("worked out", "MESA_VK_TRACE"),
    "/tmp/%s_%04d.%02d.%02d_%02d.%02d.%02d.gamma": ("worked out", "MESA_VK_TRACE"),
    "/tmp/%s_%04d.%02d.%02d_%02d.%02d.%02d.rgp": ("worked out", "MESA_VK_TRACE"),
    "/tmp/%s_%04d.%02d.%02d_%02d.%02d.%02d.rmv": ("worked out", "MESA_VK_TRACE"),
    "/tmp/%s_%04d.%02d.%02d_%02d.%02d.%02d.rra": ("worked out", "MESA_VK_TRACE"),
    "/tmp/radv_pso_history.log": ("fixed", "RADV_DEBUG=pso_history"),
    "/tmp/radv_bo_history.log": ("fixed", "RADV_DEBUG=hang"),
    "/tmp/radv_server_%s_%u": ("worked out", "RADV_SECURE_COMPILE_THREADS"),
    "/tmp/radv_client_%s_%u": ("worked out", "RADV_SECURE_COMPILE_THREADS"),
    "/tmp/fileXXXXXX": ("random", "mkstemp"),
    "/tmp/mesa_%s_%d_XXXXXX.log": ("random", "MESA_LOG_FILE_AUTO (mkstemp)"),
    "/tmp/xdg-runtime-mesa-%ld": ("checked by Mesa", "tmp-folder-v1"),
}

# The settings llm_runner passes that name driver manifests (the loader reads the first that
# is set; both are checked so switching between them can't skip a check).
DRIVER_VARS = ("VK_DRIVER_FILES", "VK_ICD_FILENAMES")
# Shader cache folders (the second is the name older Mesa releases read).
CACHE_VARS = ("MESA_SHADER_CACHE_DIR", "MESA_GLSL_CACHE_DIR")
# Never passed to llama-cli: each makes the driver read files from a place named in it.
READS_FILES = frozenset({
    "MESA_SHADER_READ_PATH", "MESA_SPIRV_READ_PATH",
    "MESA_DISK_CACHE_READ_ONLY_FOZ_DBS", "MESA_DISK_CACHE_READ_ONLY_FOZ_DBS_DYNAMIC_LIST",
    "RADV_SPM_COUNTERS_CONFIG", "RADV_FORCE_VRS_CONFIG_FILE",
})
# gpu-writes-v1: never passed either: each makes the driver write (or delete) files, links
# followed, in a place named in it or under a name anyone can work out.
WRITES_FILES = frozenset({
    "MESA_SPIRV_DUMP_PATH", "MESA_SPIRV_FAIL_DUMP_PATH", "MESA_LOG_FILE",
    "MESA_VK_TRACE", "MESA_VK_TRACE_FRAME", "MESA_VK_TRACE_PER_SUBMIT", "MESA_VK_TRACE_TRIGGER",
    "RADV_TRAP_HANDLER", "RADV_TRAP_HANDLER_EXCP",
    # mesa-names-v1 (0.5.180): the same jobs under the names of other Mesa releases Ubuntu
    # ships (see tests/mesa_survey/mesa_survey.json). Older RADV (21.2-24.0) spells the capture
    # settings RADV_THREAD_TRACE*, its trigger file deleted after use; RADV_TRACE_FILE (20.0,
    # 21.2) names a hang report file; RADV_SECURE_COMPILE_THREADS (20.0) makes
    # /tmp/radv_server_<id>_<n>; Mesa 26.2 adds RADV_BVH_STATS_FILE, MESA_LOG_FILE_AUTO
    # (a log in /tmp) and, with 23.2+ RADV, MESA_GPU_TRACES / MESA_GPU_TRACEFILE (traces).
    "RADV_THREAD_TRACE", "RADV_THREAD_TRACE_TRIGGER", "RADV_THREAD_TRACE_PIPELINE",
    "RADV_TRACE_FILE", "RADV_SECURE_COMPILE_THREADS", "RADV_BVH_STATS_FILE",
    "MESA_LOG_FILE_AUTO", "MESA_GPU_TRACES", "MESA_GPU_TRACEFILE",
})
# device-order-v1: never passed either: each changes which card a Vulkan device number names
# (moves a card to the front, or hides all but one), so llama-cli's card N could be another
# worker's card N while each holds its own card lock.
CHANGES_ORDER = frozenset({
    "MESA_VK_DEVICE_SELECT", "MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE",
})
HELD_BACK = READS_FILES | WRITES_FILES | CHANGES_ORDER

# debug-flags-v1: flag lists llama-cli would get, and the flags in each that make the driver
# write files (see the module notes for where). A list naming one of them, or `all`, is held
# back whole; any other list passes as it is.
WRITE_FLAGS: dict[str, frozenset[str]] = {
    "RADV_DEBUG": frozenset({"hang", "pso_history", "dump_trap_handler", "dumpibs"}),
}
ALL_FLAGS = "all"
# Mesa splits on commas and spaces; tabs, `;` and `:` too here, so nothing Mesa obeys slips by.
_FLAG_SPLIT = re.compile(r"[\s,;:]+")

# gpu-home-v1: the loader's own folders under HOME (llama-cli gets no XDG_CONFIG_HOME or
# XDG_DATA_HOME, so these defaults are what it searches), and the kinds of manifest in each.
HOME_BASES = (".config", ".local/share")
LAYER_FOLDERS = ("implicit_layer.d", "explicit_layer.d")
DRIVER_FOLDER = "icd.d"
CACHE_OFF_VAR = "MESA_SHADER_CACHE_DISABLE"
_MESA_TRUE = frozenset({"1", "true", "y", "yes"})

# gpu-settings-v1: the loader's settings file (the one under HOME wins; the system one is read
# only when there is none). llama-cli gets no XDG_DATA_HOME, so this is the HOME place.
SETTINGS_PARENT = ".local/share/vulkan"
SETTINGS_FOLDER = "loader_settings.d"
SETTINGS_NAME = "vk_loader_settings.json"
SYSTEM_SETTINGS = Path("/etc/vulkan") / SETTINGS_FOLDER / SETTINGS_NAME

# gpu-drirc-v1: Mesa's per-account driver settings file (read only through HOME).
DRIRC_NAME = ".drirc"

MAX_MANIFEST_BYTES = 64 * 1024
MAX_FOLDER_MANIFESTS = 64

_POSIX = os.name == "posix"


def write_flags(name: str, value: str) -> list[str]:
    """`debug-flags-v1`: the flags in `value` (the flag list `name`) that make the driver write
    files, sorted; `all` counts as every one of them. Empty for any other setting."""
    risky = WRITE_FLAGS.get(name)
    if not risky:
        return []
    found: set[str] = set()
    for flag in _FLAG_SPLIT.split(value.casefold()):
        if flag == ALL_FLAGS:
            found |= risky
        elif flag in risky:
            found.add(flag)
    return sorted(found)


def runtime_dir_problem(value: str) -> str | None:
    """`runtime-dir-v1`: why `value` is not the private folder the XDG Base Directory spec says
    `XDG_RUNTIME_DIR` must be (a full path to a folder owned by this account, mode 700, in
    folders nobody else can swap), or None when it is. Short, for the start-up note."""
    if not value.strip():
        return "it is empty"
    path = Path(value)
    if not path.is_absolute():
        return f"{_shown(value)} is not a full path"
    try:
        info = os.stat(path)  # follows a link: the folder Mesa would really write in
    except OSError as exc:
        return f"{_shown(path)} can't be checked ({exc.strerror or 'error'})"
    if not stat.S_ISDIR(info.st_mode):
        return f"{_shown(path)} is not a folder"
    if not _POSIX:
        return None
    if info.st_uid != os.geteuid():
        return (f"{_shown(path)} belongs to another account (uid {info.st_uid}); it must be "
                f"a folder of your own")
    if info.st_mode & 0o077:
        return (f"{_shown(path)} is open to other accounts (mode "
                f"{stat.S_IMODE(info.st_mode):o}); it must be mode 700")
    for above in run_files._folders(path):
        problem = run_files._folder_problem(above, "runtime folder")
        if problem is not None:
            return problem
    return None


def _runtime_held(env: Mapping[str, str]) -> bool:
    """`runtime-dir-v1`: True when XDG_RUNTIME_DIR is set to something llama-cli mustn't get."""
    value = env.get(RUNTIME_VAR)
    return value is not None and runtime_dir_problem(value) is not None


def held_back(environ: Mapping[str, str] | None = None) -> list[str]:
    """The settings set (non-empty) here that llama-cli never gets, sorted: the HELD_BACK
    names, flag lists naming a flag that writes files (`debug-flags-v1`) and a runtime
    folder that isn't private (`runtime-dir-v1`)."""
    env = os.environ if environ is None else environ
    held = {name for name in HELD_BACK if env.get(name, "").strip()}
    held |= {name for name in WRITE_FLAGS if write_flags(name, env.get(name, ""))}
    if env.get(RUNTIME_VAR, "").strip() and _runtime_held(env):
        held.add(RUNTIME_VAR)
    return sorted(held)


def withheld(environ: Mapping[str, str]) -> frozenset[str]:
    """Every name `llm_runner.child_env` leaves out for these settings: all of HELD_BACK (set or
    not), the flag lists `held_back` names, and XDG_RUNTIME_DIR when it isn't private (an
    empty one too, quietly: it names no folder, and Mesa 26.0 treats it as unset)."""
    names = HELD_BACK | {name for name in WRITE_FLAGS if write_flags(name, environ.get(name, ""))}
    return names | {RUNTIME_VAR} if _runtime_held(environ) else names


def held_back_rule(name: str, environ: Mapping[str, str] | None = None) -> str:
    """The rule that holds this setting back: `gpu-writes-v1` for the ones that write files,
    `device-order-v1` for the ones that change which card is which, for a flag list
    `debug-flags-v1` plus the flags to take out, and for the runtime folder `runtime-dir-v1`
    plus what is wrong with it."""
    env = os.environ if environ is None else environ
    if name == RUNTIME_VAR:
        problem = runtime_dir_problem(env.get(name, ""))
        return f"{RUNTIME_RULE}: {problem}" if problem else RUNTIME_RULE
    if name in WRITE_FLAGS:
        flags = write_flags(name, env.get(name, ""))
        if not flags:
            return FLAGS_RULE
        verb = "writes" if len(flags) == 1 else "write"
        return f"{FLAGS_RULE}: {', '.join(flags)} {verb} files"
    if name in WRITES_FILES:
        return WRITES_RULE
    return ORDER_RULE if name in CHANGES_ORDER else RULE


def _strict_folder(folder: Path, what: str) -> list[str]:
    """Rule 3/4: the folder itself is yours or root's and nobody else can add files to it
    (the sticky bit doesn't help: new files are the danger), then every folder above it."""
    try:
        info = os.stat(folder)
    except OSError as exc:
        return [f"the {what} ({_shown(folder)}) can't be checked ({exc.strerror or 'error'})"]
    if not stat.S_ISDIR(info.st_mode):
        return [f"the {what} ({_shown(folder)}) is not a folder"]
    if not _POSIX:
        return []
    found: list[str] = []
    if not _ours(info):
        found.append(f"the {what} ({_shown(folder)}) belongs to another user (uid "
                     f"{info.st_uid}), who can put files in it; use a folder of your own")
    elif _others(info, 0o222, folder) and info.st_mode & stat.S_ISVTX:
        found.append(f"the {what} ({_shown(folder)}) is a shared folder (like /tmp) where "
                     f"anyone can add files; use a folder of your own (mkdir -m 700)")
    elif _others(info, 0o222, folder):
        found.append(f"other users can add files to the {what} ({_shown(folder)}); run: "
                     f"chmod go-w {_shown(folder.resolve())}, then check every file in it is "
                     f"yours")
    for above in run_files._folders(folder):
        problem = run_files._folder_problem(above, what)
        if problem is not None:
            found.append(problem)
    return found


_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
_LONE_HALF = re.compile("[\ud800-\udfff]")


class _LoaderJsonError(ValueError):
    pass


def _loader_name(text: str) -> str:
    """A key or text for a message: at most 40 characters, nothing that can't be printed."""
    shown = "".join(c if c.isprintable() and not _LONE_HALF.match(c) else "?" for c in text)
    return shown if len(shown) <= 40 else shown[:37] + "..."


def _loader_text(text: str, where: str) -> None:
    if "\x00" in text:
        raise _LoaderJsonError(f"{where} has a \\u0000 in it, which the Vulkan loader drops or "
                               f"stops at, so it would read something else there")
    half = _LONE_HALF.search(text)
    if half:
        raise _LoaderJsonError(f"{where} has a \\u{ord(half.group()):04x} escape on its own (half "
                               f"of a character pair), which the Vulkan loader drops or refuses")


def _loader_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """`loader-json-v1`: one JSON object as the Vulkan loader would see it. A key twice (ASCII
    letters compared without regard to case, as newer loaders match them) is refused: the
    loader uses the first copy, Python the last. Keys come back lower-cased, so every lookup
    after this matches whatever case the file used."""
    out: dict[str, object] = {}
    spelled: dict[str, str] = {}
    for key, value in pairs:
        _loader_text(key, f'the key "{_loader_name(key)}"')
        folded = key.translate(_ASCII_LOWER)
        if folded in spelled:
            first = spelled[folded]
            also = "" if first == key else f' (once as "{_loader_name(first)}")'
            raise _LoaderJsonError(
                f'the key "{_loader_name(key)}" appears twice in one object{also}; the Vulkan '
                f"loader uses the first copy and this check would read the last, so keep only "
                f"the one you mean")
        if isinstance(value, str):
            _loader_text(value, f'the value of "{_loader_name(key)}"')
        spelled[folded] = key
        out[folded] = value
    return out


def _loader_json(raw: bytes, what: str, place: Path) -> object:
    """Parse a driver/layer manifest or loader settings file (`loader-json-v1`). Raises
    _LoaderJsonError with a one-line reason naming the file."""
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_loader_pairs)
    except _LoaderJsonError as exc:
        raise _LoaderJsonError(f"the {what} ({_shown(place)}): {exc} ({LOADER_JSON_RULE})") \
            from None
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise _LoaderJsonError(f"the {what} ({_shown(place)}) is not valid JSON") from None


def _library_problems(manifest: Path, library_path: object,
                      what: str = "Vulkan driver library") -> list[str]:
    """Rule 2, second half: where the loader will look for the driver (or layer) library."""
    if not isinstance(library_path, str) or not library_path or "\x00" in library_path:
        return [f"the Vulkan manifest {_shown(manifest)} has no usable library_path"]
    if "/" not in library_path:
        return []  # looked up in the system's library folders (llama-cli gets no LD_LIBRARY_PATH)
    if os.path.isabs(library_path):
        places = [Path(library_path)]
    else:  # relative to the manifest's folder, as the loader opens it (and its real folder)
        places = [manifest.absolute().parent / library_path,
                  manifest.resolve().parent / library_path]
    found: list[str] = []
    for place in dict.fromkeys(places):
        found.extend(run_files.problems(place, f"{what} named by {_shown(manifest)}"))
    return found


def _layer_libraries(data: object) -> list[object] | None:
    """The `library_path` of every layer a layer manifest describes (`layer`, or `layers` in
    format 1.0.1+); None when it isn't one. A meta-layer (`component_layers`) has no library."""
    entries: list[object] = []
    if isinstance(data, dict):
        if isinstance(data.get("layer"), dict):
            entries.append(data["layer"])
            if "layers" not in data:
                # `loader-json-v1`: with one "layer" (no "layers"), the loader reads every key
                # after it as another layer, whatever its name. Those that name a library
                # are checked too; anything else gives the loader no library to open.
                keys = list(data)
                for later in keys[keys.index("layer") + 1:]:
                    value = data[later]
                    if isinstance(value, dict) and "library_path" in value:
                        entries.append(value)
        if isinstance(data.get("layers"), list):
            entries.extend(data["layers"])
    if not entries:
        return None
    libraries: list[object] = []
    for entry in entries:
        if not isinstance(entry, dict):
            return None
        if "library_path" in entry:
            libraries.append(entry["library_path"])
        elif not isinstance(entry.get("component_layers"), list):
            return None
    return libraries


def _manifest_problems(manifest: Path, kind: str = "driver", named_by: str = "") -> list[str]:
    """Rule 2 for a driver manifest (`kind="driver"`) or, `gpu-home-v1`, a layer manifest.
    `named_by` (`gpu-settings-v1`) says which settings file pointed at it."""
    what = f"Vulkan {kind} manifest" + (f" named by {named_by}" if named_by else "")
    found = run_files.problems(manifest, what)
    if found:
        return found  # not safe to read, or can't be read: nothing more to learn from it
    try:
        with open(manifest, "rb") as fh:
            raw = fh.read(MAX_MANIFEST_BYTES + 1)
    except OSError as exc:
        return [f"the {what} ({_shown(manifest)}) can't be read ({exc.strerror or 'error'})"]
    if len(raw) > MAX_MANIFEST_BYTES:
        return [(f"the {what} ({_shown(manifest)}) is larger than "
                 f"{MAX_MANIFEST_BYTES // 1024} KiB")]
    try:
        data = _loader_json(raw, what, manifest)
    except _LoaderJsonError as exc:
        return [str(exc)]
    if kind == "layer":
        libraries = _layer_libraries(data)
        if libraries is None:
            return [f"{_shown(manifest)} is not a Vulkan layer manifest (no usable \"layer\")"]
        out: list[str] = []
        for library in libraries:
            out.extend(_library_problems(manifest, library, "Vulkan layer library"))
        return out
    icd = data.get("icd") if isinstance(data, dict) else None  # keys come lower-cased
    if not isinstance(icd, dict):
        return [f"{_shown(manifest)} is not a Vulkan driver manifest (no \"ICD\" section)"]
    return _library_problems(manifest, icd.get("library_path"))


def _folder_manifests(path: Path, kind: str) -> list[str]:
    """Every `.json` the loader would open in a folder that already passed the folder rule."""
    try:
        manifests = sorted(p for p in path.iterdir() if p.name.endswith(".json"))
    except OSError as exc:
        return [(f"the Vulkan {kind}s folder {_shown(path)} can't be listed "
                 f"({exc.strerror or 'error'})")]
    if len(manifests) > MAX_FOLDER_MANIFESTS:
        return [(f"the Vulkan {kind}s folder {_shown(path)} holds more than "
                 f"{MAX_FOLDER_MANIFESTS} manifests")]
    out: list[str] = []
    for manifest in manifests:
        out.extend(_manifest_problems(manifest, kind))
    return out


def _entry_problems(name: str, entry: str) -> list[str]:
    if not os.path.isabs(entry):
        return [(f"{name} entry {_shown(entry)} is not a full path (llama-cli runs in a private "
                 f"folder, so it would point at nothing)")]
    path = Path(entry)
    if path.is_dir():
        found = _strict_folder(path, f"Vulkan drivers folder named by {name}")
        if found:
            return found
        return _folder_manifests(path, "driver")
    if not os.path.lexists(path):
        return [f"{name} names {_shown(path)}, which doesn't exist; fix or unset {name}"]
    return _manifest_problems(path)


def _cache_problems(name: str, value: str) -> list[str]:
    what = f"shader cache folder named by {name}"
    if not os.path.isabs(value):
        return [f"{name} ({_shown(value)}) is not a full path"]
    folder = Path(value)
    if not folder.exists():
        return [(f"the {what} ({_shown(folder)}) doesn't exist yet, so another account "
                 f"could make it first; run: mkdir -p -m 700 {_shown(folder)}")]
    found = _strict_folder(folder, what)
    if found or not folder.is_dir():
        return found
    return _cache_entries(folder, what)


def _cache_entries(folder: Path, what: str) -> list[str]:
    """Rule 4, second half: Mesa's `mesa_shader_cache*` entries in a cache folder."""
    found: list[str] = []
    try:
        subs = sorted(p for p in folder.iterdir() if p.name.startswith("mesa_shader_cache"))
    except OSError as exc:
        return [f"the {what} ({_shown(folder)}) can't be listed ({exc.strerror or 'error'})"]
    for sub in subs:
        if sub.is_symlink():
            found.append(f"{_shown(sub)} is a link, which Mesa would follow to another place; "
                         f"remove it (Mesa rebuilds the cache)")
            continue
        try:
            info = os.stat(sub)
        except OSError as exc:
            found.append(f"the shader cache {_shown(sub)} can't be checked "
                         f"({exc.strerror or 'error'})")
            continue
        if not _POSIX:
            continue
        if not _ours(info):
            found.append(f"the shader cache {_shown(sub)} belongs to another user (uid "
                         f"{info.st_uid}); remove it (Mesa rebuilds it)")
        elif _others(info, 0o222, sub):
            found.append(f"other users can add files to the shader cache {_shown(sub)}; "
                         f"remove it (Mesa rebuilds it) or run: chmod -R go-w {_shown(sub)}")
    return found


def _account_home() -> Path | None:
    """The home folder the system's user list gives this account (Mesa's fallback when
    there is no HOME)."""
    try:
        import pwd
        home = pwd.getpwuid(os.geteuid()).pw_dir
    except (ImportError, KeyError, OSError):
        return None
    return Path(home) if home and os.path.isabs(home) else None


def _home_chain(home: Path, relative: str, what: str) -> tuple[list[str], Path | None]:
    """Rule 5/6: HOME and every folder below it on the way to `relative` that exists. Returns
    the problems and the deepest folder reached when the whole way exists (else None)."""
    found = _strict_folder(home, "home folder llama-cli is given (HOME)")
    place = home
    for part in Path(relative).parts:
        if found:  # the first unsafe folder on the way is the one to fix; deeper ones follow it
            return found, None
        place = place / part
        if not os.path.lexists(place):
            return found, None
        found = _strict_folder(place, what)
    return found, (None if found else place)


def home_problems(environ: Mapping[str, str] | None = None) -> list[str]:
    """`gpu-home-v1`, rules 5-7: the driver, layer and shader cache folders the loader and
    Mesa find through HOME in the environment llama-cli gets."""
    env = os.environ if environ is None else environ
    raw = env.get("HOME", "")
    found: list[str] = []
    loader_home: Path | None = None
    if raw:
        if not os.path.isabs(raw):
            return [(f"HOME ({_shown(raw)}) is not a full path; set it to your own home "
                     f"folder ({HOME_RULE})")]
        loader_home = Path(raw)
        if not os.path.isdir(loader_home):
            return [(f"HOME ({_shown(raw)}) is not an existing folder, so another account "
                     f"could make it first; set it to your own home folder ({HOME_RULE})")]
        drivers_set = any(env.get(name, "") for name in DRIVER_VARS)
        for base in HOME_BASES:
            kinds = [(sub, "layer") for sub in LAYER_FOLDERS]
            if not drivers_set:
                kinds.append((DRIVER_FOLDER, "driver"))
            for sub, kind in kinds:
                chain, folder = _home_chain(loader_home, f"{base}/vulkan/{sub}",
                                            "folder the Vulkan loader searches under HOME")
                found.extend(chain)
                if folder is not None and not chain:
                    found.extend(_folder_manifests(folder, kind))
    cache_named = bool(env.get("MESA_SHADER_CACHE_DIR", ""))
    cache_off = env.get(CACHE_OFF_VAR, "").strip().lower() in _MESA_TRUE
    mesa_home = loader_home if loader_home is not None else (None if raw else _account_home())
    if not cache_named and not cache_off and mesa_home is not None and mesa_home.is_dir():
        what = "shader cache folder Mesa uses under HOME"
        chain, folder = _home_chain(mesa_home, ".cache", what)
        found.extend(chain)
        if folder is not None and not chain and folder.is_dir():
            found.extend(_cache_entries(folder, what))
    return [f"{problem} ({HOME_RULE})" for problem in dict.fromkeys(found)]


def _settings_entries(data: object) -> list[tuple[str, object]] | None:
    """(kind, path) for every layer a loader settings file doesn't switch off and every
    additional driver it names, in both shapes the loader reads; None when it isn't one."""
    if not isinstance(data, dict):
        return None
    blocks: list[object] = []
    if isinstance(data.get("settings"), dict):
        blocks.append(data["settings"])
    if isinstance(data.get("settings_array"), list):
        blocks.extend(data["settings_array"])
    if not blocks:
        return None
    entries: list[tuple[str, object]] = []
    for block in blocks:
        if not isinstance(block, dict):
            return None
        for key, kind in (("layers", "layer"), ("additional_drivers", "driver")):
            items = block.get(key, [])
            if not isinstance(items, list):
                return None
            for item in items:
                if not isinstance(item, dict):
                    return None
                if "path" in item and not (kind == "layer" and item.get("control") == "off"):
                    entries.append((kind, item["path"]))
    return entries


def _settings_file_problems(settings: Path) -> list[str]:
    """Rule 8: the settings file itself, then every manifest it names."""
    what = "Vulkan loader settings file"
    found = run_files.problems(settings, what)
    if found:
        return found
    try:
        with open(settings, "rb") as fh:
            raw = fh.read(MAX_MANIFEST_BYTES + 1)
    except OSError as exc:
        return [f"the {what} ({_shown(settings)}) can't be read ({exc.strerror or 'error'})"]
    if len(raw) > MAX_MANIFEST_BYTES:
        return [f"the {what} ({_shown(settings)}) is larger than {MAX_MANIFEST_BYTES // 1024} KiB"]
    try:
        entries = _settings_entries(_loader_json(raw, what, settings))
    except _LoaderJsonError as exc:
        return [str(exc)]
    if entries is None:
        return [(f"{_shown(settings)} is not a Vulkan loader settings file (no usable "
                 f"\"settings\" or \"settings_array\")")]
    out: list[str] = []
    for kind, path in entries:
        if not isinstance(path, str) or not path or "\x00" in path:
            out.append(f"the {what} {_shown(settings)} has a {kind} entry with no usable path")
        elif not os.path.isabs(path):
            out.append(f"the {what} {_shown(settings)} names the {kind} manifest "
                        f"{_shown(path)}, which is not a full path (the loader would read it "
                        f"from llama-cli's working folder)")
        elif not os.path.lexists(path):
            out.append(f"the {what} {_shown(settings)} names the {kind} manifest "
                        f"{_shown(path)}, which doesn't exist, so another account could make "
                        f"it; fix or remove that entry")
        else:
            out.extend(_manifest_problems(Path(path), kind, _shown(settings)))
    return out


def settings_problems(environ: Mapping[str, str] | None = None) -> list[str]:
    """`gpu-settings-v1`, rule 8: the loader settings file llama-cli's loader would read and
    every layer and driver manifest it names. A problem with HOME or the folders above
    `loader_settings.d` is left to `home_problems`, which already reports it."""
    env = os.environ if environ is None else environ
    raw = env.get("HOME", "")
    found: list[str] = []
    settings: Path | None = SYSTEM_SETTINGS
    if raw and os.path.isabs(raw) and os.path.isdir(raw):
        chain, parent = _home_chain(Path(raw), SETTINGS_PARENT,
                                    "folder the Vulkan loader searches under HOME")
        if chain:
            return []  # home_problems names the folder to fix
        folder = parent / SETTINGS_FOLDER if parent is not None else None
        if folder is not None and os.path.lexists(folder):
            found = _strict_folder(folder, "folder the Vulkan loader reads its settings from")
            if found:
                return [f"{problem} ({SETTINGS_RULE})" for problem in dict.fromkeys(found)]
            if os.path.lexists(folder / SETTINGS_NAME):
                settings = folder / SETTINGS_NAME  # the loader then ignores the system one
    if settings is not None and os.path.lexists(settings):
        found = _settings_file_problems(settings)
    return [f"{problem} ({SETTINGS_RULE})" for problem in dict.fromkeys(found)]


def drirc_problems(environ: Mapping[str, str] | None = None) -> list[str]:
    """`gpu-drirc-v1`, rule 9: the `.drirc` Mesa reads from the HOME llama-cli gets. Nothing
    without HOME (Mesa then reads none); a problem with HOME itself is `home_problems`'."""
    env = os.environ if environ is None else environ
    raw = env.get("HOME", "")
    if not raw or not os.path.isabs(raw) or not os.path.isdir(raw):
        return []
    home = Path(raw)
    if _strict_folder(home, "home folder llama-cli is given (HOME)"):
        return []  # home_problems names it: anyone could add a .drirc there
    drirc = home / DRIRC_NAME
    what = "Mesa driver settings file in HOME (.drirc)"
    if not os.path.lexists(drirc):
        return []
    if drirc.is_symlink() and not drirc.exists():
        found = [(f"the {what} ({_shown(drirc)}) is a link to {_shown(os.readlink(drirc))}, "
                  f"which doesn't exist, so another account could make it; remove the link "
                  f"or point it at a file of your own")]
    else:
        found = run_files.problems(drirc, what)
    return [f"{problem} ({DRIRC_RULE})" for problem in dict.fromkeys(found)]


def problems(environ: Mapping[str, str] | None = None) -> list[str]:
    """Every rule-1..9 problem with the driver, layer and shader cache settings and folders
    llama-cli would get (empty when none is set, or all are safe)."""
    env = os.environ if environ is None else environ
    found: list[str] = []
    for name in DRIVER_VARS:
        for entry in env.get(name, "").split(":"):
            if entry:
                found.extend(_entry_problems(name, entry))
    for name in CACHE_VARS:
        value = env.get(name, "")
        if value:
            found.extend(_cache_problems(name, value))
    found.extend(home_problems(env))
    found.extend(settings_problems(env))
    found.extend(drirc_problems(env))
    return list(dict.fromkeys(found))


def _full(value: str, cwd: Path) -> Path:
    """Where Mesa would look for `value`: as given when it is a full path, else from the
    program's working folder (no `~`, links not followed: Mesa does neither)."""
    path = Path(value)
    return path if path.is_absolute() else cwd / path


def _place_folder_problems(name: str, value: str, cwd: Path) -> list[str]:
    """Rule 14, folders: Mesa makes `<value>/<file>` names anyone can work out, so nobody
    else may add files to the folder (sticky or not), and a folder it reads from holds only
    files nobody else can change."""
    verb = PLACE_FOLDERS[name]
    folder = _full(value, cwd) if value else Path("/")  # "" gives Mesa "/<file>"
    what = f"folder named by {name}"
    if not folder.exists():
        return [(f"the {what} ({_shown(folder)}) doesn't exist, so another account could make "
                f"it first (Mesa {verb} files there under names anyone can work out); run: "
                f"mkdir -p -m 700 {_shown(folder)}")]
    found = _strict_folder(folder, what)
    if found or verb != "reads" or not folder.is_dir():
        return found
    try:
        entries = sorted(folder.iterdir())
    except OSError as exc:
        return [f"the {what} ({_shown(folder)}) can't be listed ({exc.strerror or 'error'})"]
    if len(entries) > MAX_PLACE_ENTRIES:
        return [(f"the {what} ({_shown(folder)}) holds more than {MAX_PLACE_ENTRIES} entries to "
                f"check; keep only the files you mean Mesa to read there")]
    for entry in entries:
        try:
            if stat.S_ISDIR(os.lstat(entry).st_mode):
                continue  # Mesa reads `0x<hash>.<stage>` files, never a folder's contents
        except OSError:
            continue
        found.extend(run_files.problems(entry, f"file Mesa reads from the {what}"))
    return found


def _place_file_problems(name: str, value: str, cwd: Path) -> list[str]:
    """Rule 14, files: nobody else may add files to the folder holding it (they could make
    the name first, or a link by that name), and an existing file is yours or root's and
    nobody else can change it. A device or pipe Mesa only writes to (`/dev/stderr`) is fine."""
    if not value:
        return []  # Mesa opens nothing for an empty name
    verb = PLACE_FILES[name]
    path = _full(value, cwd)
    what = f"file named by {name}"
    found = _strict_folder(path.parent, f"folder holding the {what} (Mesa {verb} it)")
    if not os.path.lexists(path):
        return found
    if verb == "writes":
        try:
            mode = os.stat(path).st_mode
        except OSError:
            mode = 0
        if stat.S_ISCHR(mode) or stat.S_ISFIFO(mode):
            return found
    return found + run_files.problems(path, what)


def _cache_name_problems(source: str, names: list[str]) -> list[str]:
    """Rule 14, database names: each is read inside the shader cache folder (checked by
    rules 4 and 7) unless a `..` takes it out."""
    return [f"{source} names a database outside the shader cache folder ({_shown(n)}): Mesa "
            f"reads <cache folder>/<name>.foz and only the cache folder is checked; use a name "
            f"without '..'" for n in names if ".." in Path(n).parts]


def _list_file_problems(name: str, value: str, cwd: Path) -> list[str]:
    """Rule 14, the DYNAMIC_LIST file (already found safe): its database names, one per
    line as Mesa reads them, follow the database-name rule."""
    try:
        with open(_full(value, cwd), "rb") as fh:
            data = fh.read(MAX_LIST_BYTES + 1)
    except FileNotFoundError:
        return []  # Mesa reads no names; nobody else can make it (its folder passed)
    except OSError as exc:
        return [f"the file named by {name} can't be read ({exc.strerror or 'error'})"]
    if len(data) > MAX_LIST_BYTES:
        return [(f"the file named by {name} is over {MAX_LIST_BYTES // 1024} KiB, too large "
                f"to check")]
    lines = data.decode("utf-8", "surrogateescape").split("\n")
    return _cache_name_problems(f"the file named by {name}", lines)


def place_problems(environ: Mapping[str, str], cwd: str | os.PathLike[str] | None = None
                   ) -> list[str]:
    """`record-paths-v1` (rule 14): for `gpu_run`, which passes the held-back settings, every
    way another account could change what Mesa reads, or what it writes over, through the
    place one of them names (`PLACE_FOLDERS`, `PLACE_FILES`, `CACHE_NAME_LISTS`). `cwd` is
    the program's working folder (default: this one). Empty when none is set, or all are
    safe."""
    base = Path(os.getcwd() if cwd is None else cwd)
    found: list[str] = []
    for name in PLACE_FOLDERS:
        if name in environ:
            found.extend(_place_folder_problems(name, environ[name], base))
    for name in PLACE_FILES:
        if name in environ:
            found.extend(_place_file_problems(name, environ[name], base))
    for name in CACHE_NAME_LISTS:
        if environ.get(name):
            found.extend(_cache_name_problems(name, environ[name].split(",")))
    listed = environ.get(LIST_FILE, "")
    if listed and not _place_file_problems(LIST_FILE, listed, base):
        found.extend(_list_file_problems(LIST_FILE, listed, base))
    return [f"{problem} ({PATHS_RULE})" for problem in dict.fromkeys(found)]


def tmp_writers(environ: Mapping[str, str]) -> list[tuple[str, str | None]]:
    """`record-tmp-v1`: the settings here that make Mesa write in /tmp under a fixed name or
    one anyone can work out, as (what to show, the fixed file name or None), in a set order.
    A flag list is read as `debug-flags-v1` reads it (Mesa's spellings and stricter ones)."""
    found: list[tuple[str, str | None]] = [(name, None) for name in TMP_SETTINGS
                                           if name in environ]
    for name, flags in TMP_FLAGS.items():
        words = set(_FLAG_SPLIT.split(environ.get(name, "").casefold()))
        for flag, fixed in flags.items():
            if flag in words or ALL_FLAGS in words:
                found.append((f"{name}={flag}", fixed))
    return found


def _sysctl(folder: Path, name: str) -> int | None:
    """A kernel switch under /proc/sys/fs as a number, or None when it can't be read."""
    try:
        return int((folder / name).read_text(encoding="ascii").strip())
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _fixed_name_problem(path: Path, shown: str) -> str | None:
    """A fixed name Mesa opens for writing (links followed, emptied first): nothing there yet,
    or a plain file of yours (or root's) with no other names."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        return f"{_shown(path)} ({shown}) can't be checked ({exc.strerror or 'error'})"
    if stat.S_ISLNK(info.st_mode):
        return (f"{_shown(path)} ({shown}) is already a link, made by uid {info.st_uid}; Mesa "
                f"would write wherever it points. Remove it (and find out who made it)")
    if not stat.S_ISREG(info.st_mode):
        return f"{_shown(path)} ({shown}) is already there and is not a plain file; remove it"
    if _POSIX and not _ours(info):
        return (f"{_shown(path)} ({shown}) already exists and belongs to another user (uid "
                f"{info.st_uid}), who would read what Mesa writes there; have it removed")
    if info.st_nlink > 1:
        return (f"{_shown(path)} ({shown}) has {info.st_nlink} names (hard links); Mesa would "
                f"empty the file behind all of them. Remove it")
    return None


def tmp_problems(environ: Mapping[str, str], *, tmp: Path | None = None,
                 sysctl: Path | None = None) -> list[str]:
    """`record-tmp-v1` (rule 15): for `gpu_run`, which passes the held-back settings. When one
    makes Mesa write in /tmp under a fixed or worked-out name (`tmp_writers`): a /tmp nobody
    else can add files to is fine; a shared one must be the usual root-owned sticky folder
    with the kernel's link protections on (`TMP_GUARDS`); and a fixed name already there must
    be a plain file of yours. Empty when nothing such is set, or all is safe."""
    writers = tmp_writers(environ)
    if not writers:
        return []
    tmp = TMP_ROOT if tmp is None else tmp
    sysctl = SYSCTL_FS if sysctl is None else sysctl
    shown = ", ".join(label for label, _ in writers)
    verb = "makes" if len(writers) == 1 else "make"
    found: list[str] = []
    try:
        info = os.stat(tmp)
    except OSError as exc:
        return [(f"{_shown(tmp)}, where {shown} {verb} Mesa write, can't be checked "
                 f"({exc.strerror or 'error'}) ({TMP_RULE})")]
    shared = _POSIX and (not _ours(info) or bool(_others(info, 0o222, tmp)))
    if shared:
        usual = (stat.S_ISDIR(info.st_mode) and info.st_uid == TMP_OWNER
                 and info.st_mode & stat.S_ISVTX and info.st_mode & stat.S_IWOTH)
        off = [f"fs.{key}={'unreadable' if value is None else value}"
               for key, need in TMP_GUARDS.items()
               if (value := _sysctl(sysctl, key)) is None or value < need]
        if not usual:
            found.append(
                f"{shown} {verb} Mesa write in {_shown(tmp)} under names anyone can work out, "
                f"and other accounts can add files there but it is not the usual root-owned "
                f"sticky shared folder, which the kernel's link protections cover; fix "
                f"{_shown(tmp)} (chmod 1777, owned by root) or take out {shown}")
        elif off:
            found.append(
                f"{shown} {verb} Mesa write in {_shown(tmp)} under names anyone can work out "
                f"(links followed), and the kernel switches that stop another account's link "
                f"or file there being used are off ({', '.join(off)}); turn them on (sudo "
                f"sysctl -w fs.protected_symlinks=1 fs.protected_hardlinks=1 "
                f"fs.protected_regular=2; Ubuntu has them on unless something changed them) "
                f"or take out {shown}")
    for label, fixed in writers:
        if fixed is not None:
            problem = _fixed_name_problem(tmp / fixed, f"written by {label}")
            if problem is not None:
                found.append(problem)
    return [f"{problem} ({TMP_RULE})" for problem in dict.fromkeys(found)]


def reason(found: list[str]) -> str:
    """One paragraph for the worker's screen: the rule, every problem, the way out."""
    return (f"{RULE}: " + "; ".join(found) + ". llama-cli loads GPU driver code and compiled "
            "shaders from these places as you, with the prompt in hand. Fix them, or unset "
            f"{', '.join(DRIVER_VARS + CACHE_VARS)} to use the system's own drivers (and "
            "give the worker your own HOME).")


def main(argv: list[str] | None = None) -> int:
    """`python -m app.gpu_files`: check this shell's GPU driver and shader cache settings."""
    import argparse
    parser = argparse.ArgumentParser(
        prog="python -m app.gpu_files",
        description=f"Check that no other account on this machine can change the GPU driver "
                    f"files, Vulkan layers and shader cache llama-cli would load "
                    f"({', '.join(DRIVER_VARS)}, {', '.join(CACHE_VARS)} and the folders "
                    f"under HOME, the loader's settings file and Mesa's .drirc; {RULE}, "
                    f"{HOME_RULE}, {SETTINGS_RULE}, {DRIRC_RULE}). Driver settings that "
                    f"make the driver read or write files elsewhere, or change which card "
                    f"is which, and debug flag lists naming a flag that writes files, are "
                    f"never passed to llama-cli and are listed as notes "
                    f"({RULE}, {WRITES_RULE}, {ORDER_RULE}, {FLAGS_RULE}), and so is "
                    f"{RUNTIME_VAR} unless it is a private folder of yours, mode 700 "
                    f"({RUNTIME_RULE}).")
    parser.parse_args(argv)
    found = problems()
    for name in held_back():
        print(f"note ({held_back_rule(name)}): {name} is set but is never passed to "
              "llama-cli.")
    if found:
        print(f"{len(found)} problem(s) ({RULE}):\n{reason(found)}")
        return 1
    print(f"OK ({RULE}, {HOME_RULE}, {SETTINGS_RULE}, {DRIRC_RULE}): no other account can "
          f"change the GPU driver files, Vulkan layers, loader settings, Mesa driver settings "
          f"or shader cache llama-cli would use.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
