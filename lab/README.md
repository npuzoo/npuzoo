# Board lab

A real board that runs the board test on request, with nobody at the board:
a GitHub Actions self-hosted runner on the board, labelled `npuzoo-lab`.

- `board-test.sh`: the 10-step check people would otherwise type by hand.
  Board info, the standalone doctor, the RKLLM runtime, install, `doctor`,
  `list`, `find`, `pull`, `run`, `bench`, `serve` (OpenAI and Ollama APIs),
  then the NPU driver, kernel log and temperatures. The job log has every
  output and the JSON files; `lab-out/` is kept as the run's artifact.
- `netcheck.sh`: which download sites the board can reach, and how fast.
- `setup-board.sh`: run once on a freshly flashed board, with sudo, to make it
  a runner. It asks for a registration token (Settings, Actions, Runners,
  New self-hosted runner).
- `job-guard.sh`: the runner's job-started hook. The board takes only the
  `board lab` workflow from `main` started by a push or a manual dispatch.
  Any other job fails before its first step, a pull request from a fork
  above all. GitHub
  [advises against](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/add-runners)
  self-hosted runners on public repositories because of such pull requests.
  This hook is how this one stays safe: it lives outside the runner's folder,
  owned by root, so a job cannot change it.

## Run it

Actions, `board lab`, Run workflow: choose `full` or `netcheck`, the runtime
release (`1.2.3`), the model (`qwen3-1.7b`) and the Hugging Face endpoint.
Or change `lab/request.json` on `main`.

The runner account may use sudo: the test installs the runtime into
`/usr/lib` and reads the NPU's load, which only root can. Use a board that is
only for testing. The logs are public, so the scripts print no addresses.
