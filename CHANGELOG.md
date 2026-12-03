# Changelog

## Unreleased

- Board runs on record: `index/verified.json` lists the model files that
  passed the board test on a real board (SHA-256, board, runtime, npuzoo
  commit, date). `tools/build_manifest.py` marks a build verified only from
  that file, so rebuilding the manifest no longer loses it. `npuzoo pull`
  says on which board and runtime a file ran; `npuzoo list` says "tested on a
  board" instead of "untested". No file is on record yet.
- `tools/collect_bench.py --source` takes a short note as well as a link,
  for the maintainers' own board runs, which have no public page.
- `npuzoo pull` no longer downloads a model again when the file is already
  there: when its size and SHA-256 match the manifest, it says so instead
  of downloading.
  A damaged file is downloaded again.
- Board lab (`lab/`): a real board runs the board test from GitHub Actions,
  with nobody at the board. `setup-board.sh` makes a board a self-hosted
  runner of a private lab repository, whose workflow
  (`board-lab.workflow.yml`) runs this repository's `main`; `board-test.sh`
  is the 10-step check (doctor, runtime, install, list/find, pull, run,
  bench, serve, driver); `netcheck.sh` says which download sites answer and
  how fast. The runner's own hook, `job-guard.sh`, takes only that workflow
  from the lab repository's `main`.

## 0.2.2 — 2026-12-02

- `npuzoo pull NAME` picks the one file that fits this board. It reads the
  chip from the device tree and the runtime from librkllmrt, and chooses from
  the release manifest (`index/manifest.json`, schema 2): builds keyed by
  chip, weight format and toolkit version. It never picks a file made by a
  newer toolkit than the runtime, prefers the runtime's own release line, says
  why when nothing fits (wrong chip, runtime too old for the model family or
  for every build), downloads from Hugging Face or ModelScope with resume,
  checks size and SHA-256, and runs inspect. `--board`, `--runtime`,
  `--source`, `--dry-run`. RK3588S boards get RK3588 builds.
- `npuzoo list` shows the manifest's models and which file fits this board.
- The manifest starts with 20 candidate models (`index/candidates.json`).
  Their licence, parameter count and architecture are fetched from the
  Hugging Face API in CI. Until our own conversions are published, a build
  may point at a community file whose name says it fits; those are marked
  `origin: community`, `verified: false`, and pull says so before
  downloading.
- Chip detection reads the `rockchip,<soc>` entry of the device tree's
  `compatible` list (also from `/sys/firmware/devicetree/base`). An RK3588S
  board was reported as RK3588 before. `doctor --json` shows the list.
- Fixed: the standalone doctor recursed until it crashed on any board where
  a runtime library was not in the usual folders — its command-line `_run`
  shadowed doctor's own. The bundler now checks its footer for clashes too,
  and CI runs the plain check, not only `--demo`.
- Fixed: the wheel did not include `src/npuzoo/data/*.json`, so a pip
  install had no runtime fingerprints.
- The doctor's advice for a missing librkllmrt no longer says pull installs
  it; it says where Rockchip ships it.
- Releases: a tag publishes a GitHub release with the standalone doctor
  attached (`releases/latest/download/npuzoo-doctor.py`, download counts
  visible), and builds the PyPI package. Uploading to PyPI waits for the
  maintainer to set up Trusted Publishing (`docs/releasing.md`).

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
