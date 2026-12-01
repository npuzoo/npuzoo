# Changelog

## 0.2.1 — 2026-12-01

- Is it really running on the NPU? `npuzoo bench` and `npuzoo run` sample the
  NPU driver's own per-core load counter (`/sys/kernel/debug/rknpu/load`)
  while the model generates, and the CPU's busy time over the same moments.
  A run that leaves the NPU below 5% the whole time is flagged as not having
  run on the NPU. The counter is root-only on most images; without root the
  report says the load was not recorded instead of guessing. Bench reports
  carry the numbers, and docs/benchmarks.md shows them in an "NPU busy"
  column. Not yet run on a board.
- The same sampler records the hottest reading of every SoC thermal zone
  (`/sys/class/thermal`, no root needed) during each run; bench reports and
  the benchmark page show the peak temperature next to the speed.

## 0.2.0 — 2026-11-17

Everything here works without a board except where it says otherwise.

- `npuzoo inspect FILE` — checks a downloaded `.rkllm` before it is copied to the
  board: Git LFS pointers, saved error pages, GGUF, a third-party format that
  reuses the extension, wrong chip or weight format, toolkit newer than the
  runtime, size and SHA-256.
- `npuzoo find` / `npuzoo get` — a weekly index of every public `.rkllm` on
  Hugging Face (and ModelScope), judged against your board and runtime from
  what the file names claim; `get` downloads from the author's repo, resumes,
  verifies, and inspects.
- `npuzoo support NAME` — which RKLLM release added a model family or chip,
  from Rockchip's changelog. `inspect`, `find` and `explain` use the same table.
- `npuzoo doctor --pc` — the x86 machine that converts models: toolkit,
  Python, dependency pins, `pkg_resources`, pyarrow, memory.
- `npuzoo convert MODEL --chip rk3588` — the conversion the matrix runs, for
  one model: refuses up front when the toolkit predates the model family or
  memory will run out, writes a calibration set, spells chip, format and
  algorithm the way the installed toolkit release expects, names the output
  so `inspect` and `find` can read it, and sends a failed run's log through
  `explain`.
- `npuzoo run`, `npuzoo serve`, `npuzoo bench` — chat, a server that speaks
  both the OpenAI and the Ollama API (so Home Assistant's Ollama integration
  and Open WebUI connect as they would to Ollama; tool calls, so Home
  Assistant can control the house; reasoning returned apart from the
  answer — see `docs/home-assistant.md`), and a fixed benchmark, through a ctypes binding to librkllmrt for
  runtimes 1.2.1–1.3.1. Struct layouts are checked against Rockchip's headers
  for aarch64 in CI. **Not yet run on a board.**
- Shared benchmark reports: a maintainer labels a benchmark issue
  `bench-accepted` and a workflow adds it to `bench/results.json` and
  `docs/benchmarks.md` — raw rows, unranked, with the clock governors beside
  each.
- `explain` — 25 failure signatures, including two toolkit install failures
  found by the conversion matrix.
- Conversion matrix — rkllm-toolkit releases × models × chip formats,
  converted on GitHub's CPU runners: `docs/conversion-matrix.md`.
- The standalone script gained `--inspect` and `--pc`.
- Docs: `licensing.md` (what Rockchip's licences allow), `next-chips.md`
  (AXERA, CIX, Houmo), a Chinese README, issue forms for board reports,
  failing logs and benchmark results.

## 0.1.0 — 2026-11-14

- `npuzoo doctor`, `npuzoo explain` (with runtime dating from version-less
  logs), the standalone one-file doctor, the registry format and `pull`.
