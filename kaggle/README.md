# Kaggle GPU test

`boatsnhoes-gpu-test.ipynb` runs the project's own code on Kaggle's free NVIDIA GPU with one
Run All: GPU and internet check, the test suite, the hardware inventory, a CUDA build of
llama.cpp (b6000, fetched by its exact commit `4762ad7316dcdec20016ab5985fb46a27902204d`
and checked before building, so a moved tag can't change what gets built), the pinned
Qwen2.5 0.5B model (hash-checked and pinned through `app.model_registry`), the repeat check (10 runs of one `llm:generate` job through the worker's
code) and `llama-bench`. It ends by printing one results block to copy and send back
(also saved as `results-summary.json` in the Output panel).

It says nothing about the RX 470s or Vulkan; that still needs the real rig.

## Run it

1. kaggle.com → **Create** → **New Notebook** → **File** → **Import Notebook** → **Link**, and paste
   `https://github.com/turnflockoff/Boatsnhoes.meme/blob/main/kaggle/boatsnhoes-gpu-test.ipynb`
2. Right-hand panel → **Settings** → **Accelerator** → **GPU T4 x2**, and **Internet** → **On**
   (Kaggle asks you to verify a phone number first).
3. **Run All**, wait about 25 minutes, then copy the block between the `=====` lines.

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
