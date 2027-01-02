# Kaggle GPU test

`boatsnhoes-gpu-test.ipynb` runs the project's own code on Kaggle's free NVIDIA GPU with one
Run All: GPU and internet check, the test suite, the hardware inventory, a CUDA build of
llama.cpp (b6000, fetched by its exact commit `4762ad7316dcdec20016ab5985fb46a27902204d`
and checked before building, so a moved tag can't change what gets built), the pinned
Qwen2.5 0.5B model (hash-checked and pinned through `app.model_registry`), a device check
(`app.llm_device_check`: llama-cli run once exactly as the worker runs it, reading where
llama.cpp itself says the model went, GPU or CPU), the repeat check (10 runs of one
`llm:generate` job through the worker's code, tagged with the device check's answer) and
`llama-bench`. It ends by printing one results block to copy and send back
(also saved as `results-summary.json` in the Output panel).

It says nothing about the RX 470s or Vulkan; that still needs the real rig.

## Run it

1. kaggle.com → **Create** → **New Notebook** → **File** → **Import Notebook** → **Link**, and paste
   `https://github.com/turnflockoff/Boatsnhoes.meme/blob/main/kaggle/boatsnhoes-gpu-test.ipynb`
2. Right-hand panel → **Settings** → **Accelerator** → **GPU T4 x2**, and **Internet** → **On**
   (Kaggle asks you to verify a phone number first).
3. **Run All**, wait about 25 minutes, then copy the block between the `=====` lines.

## Read the results

Save the copied block (both `=====` lines included) as `results.txt` and run, from `prototype/`:

    python -m app.kaggle_results results.txt

Each step gets `ok`, `failed`, `missing` or `problem`, then four claims are ticked only when
the steps behind them hold, e.g. "the worker's own llama-cli run used the GPU" needs
`device_check` to say `gpu`, whatever `llama_bench` shows. The last line, about the RX 470s,
is never ticked from Kaggle. A block cut short while copying is refused rather than judged,
and so is a paste holding two blocks (save only the one from your latest Run All; since
0.5.348). Repeat-check numbers that contradict each other (the rule "holds" next to three
different answers, say) are a `problem`, never a tick.

Copying through a phone, chat app, email reply or Windows shell often swaps characters
(non-breaking spaces, curly quotes, a `> ` on every line, a UTF-16 file). The notebook prints
plain ASCII, so the checker undoes those and says how many at the top (since 0.5.219). Any
other change is refused with its line and column; then download `results-summary.json` from
the notebook's **Output** panel and read that file instead, since it never goes through a
clipboard.

If the GPU or the internet is off, the first cell stops with a plain message.

## Build check without a GPU

`prototype/tools/cuda_build_check.sh --yes` compiles the same llama.cpp commit with the
notebook's CMake flags against NVIDIA's CUDA 13.0 compiler (hash-pinned wheels from PyPI) on
any x86-64 Linux machine, no GPU needed. On 2026-12-18 (0.5.212), on a 2-core cloud machine
with nvcc 13.0.88 and CMake 3.28: the old v5 flags stopped at `ggml-cuda/CMakeLists.txt:116`
(`CUDA::cuda_driver` not found), the same error Kaggle showed, and the v6 flags built
`llama-cli` and `llama-bench` for the T4 (compute 7.5) in 681 s. That says the build should get
past the CMake step on Kaggle now. It says nothing about running the model, speed, or Kaggle's
driver; only the next Kaggle run shows those.

## GPU or CPU? (v7, 0.5.213)

llama.cpp runs on the CPU without an error when CUDA can't start: a CUDA 13 build on a driver
that only supports CUDA 12 does exactly that. So v7 records `driver_cuda` (the CUDA version the
driver supports, from `nvidia-smi`), lists each toolkit with its version (marked
`newer than the driver` when it is) and builds with one the driver can run first, then
`device_check` says `gpu`, `partial` or `cpu` with the reason, and `repeat_check_ran_on`
repeats that verdict. If it says `cpu`, the repeat check and its answers are CPU results.
`llama-bench` runs llama.cpp directly with Kaggle's full environment, so its numbers can be on
the GPU even when the worker's run isn't; `device_check` is the one that speaks for the worker.

## Running it again in the same session (v8, 0.5.217)

Kaggle keeps `/kaggle/working` between Run Alls in one session, and the project's tools never
write over a file. v7 could therefore report an earlier run as this one: `repeat_check compare`
refused to replace the old `repeat-check.json`, and the cell read the old report back, tagged
with the new device check's verdict; the project code from the first run was kept, so a pull
request merged in between never reached Kaggle; the old hardware report made the inventory step
fail. v8 starts every Run All clean: cell 2 downloads `main` again (a failed download is
`FAILED`, not a commit line), the inventory and repeat-check reports are deleted before their
tools run, and the model file already downloaded is kept but hash-checked again when pinned
(`model` then says `already here, hash matched, pinned`). The build cell writes which CUDA
toolkit built llama-cli next to the build (`llama_built_with`); a build kept from an earlier run
without that note, or for another card, is built again. `app.kaggle_results` (v2) judges that
toolkit, not the first one tried, against the driver.

## Time limits that really stop things (v9, 0.5.222)

Every program the notebook starts now runs in its own process group with a time limit. When a
step goes over its limit (or you press Stop), everything it started is stopped too: the other
side of `pytest | tail`, make's compilers under `cmake --build`, git's download helper. On v8
only the shell was stopped, so a hung build could keep compiling through the next cells and an
orphaned llama-cli could hold the card while llama-bench measured it. The step is then written
as `FAILED: TimeoutError: stopped after N s, its time limit, with everything it started: ...`,
with what it printed so far shown above it, and Run All carries on. Output that isn't UTF-8 no
longer fails a step.

`nvidia-smi` and `nvcc` in the build cell get 60 seconds each (nvidia-smi can hang when a driver
is stuck; v8 had no limit there, so Run All could sit until Kaggle's session limit, using GPU
hours). No card now says how to turn the GPU on instead of `IndexError`. The internet check and
the Hugging Face file list must arrive whole within 30 and 60 seconds (urllib's own timeout only
limits each read); the file list is read up to 2 MB, and the model's sha256 is used only if it
is exactly 64 lowercase hex characters, because it goes into a shell command.

A Stop pressed at the very moment a program is starting (0.5.296, `kaggle-stop-v1`): before,
for about the first fifth of a millisecond, the Stop could land after the program had started
but before the notebook had a handle on it, so the Stop ended the cell and left the program
running (21 of 300 Stops sent at random moments in the first 4 ms did that; 0 now). The
notebook now holds a Stop for that instant and honours it as soon as the program has started,
stopping everything it started. The notebook is still called v9: what it writes into the
results is unchanged, so a v9 results block from before reads the same. Since 0.5.297 (`kaggle-stop-v2`) a
Stop landing the instant after that hold ends is caught too, and a Ctrl-C you set to be ignored
stays ignored.
