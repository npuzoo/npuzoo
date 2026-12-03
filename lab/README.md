# Board lab

A real board that runs the board test on request, with nobody at the board:
a GitHub Actions self-hosted runner on the board, labelled `npuzoo-lab`. It
belongs to a private lab repository (`npuzoo/board-lab`), whose workflow
checks out this repository's `main` and runs `lab/board-test.sh`. The test
logs stay private; the scripts live here.

- `board-test.sh`: the 10-step check people would otherwise type by hand.
  Board info, the standalone doctor, the RKLLM runtime, install, `doctor`,
  `list`, `find`, `pull`, `run`, `bench`, `serve` (OpenAI and Ollama APIs),
  then the NPU driver, kernel log and temperatures. The job log has every
  output and the JSON files; `lab-out/` is kept as the run's artifact.
- `netcheck.sh`: which download sites the board can reach, and how fast.
- `board-lab.workflow.yml`: the lab repository's workflow
  (`.github/workflows/board-lab.yml` there), with `request.example.json`
  as its `request.json`.
- `setup-board.sh`: run once on a freshly flashed board, with sudo, to make it
  a runner of the lab repository. It asks for a registration token (the lab
  repository's Settings, Actions, Runners, New self-hosted runner).
- `job-guard.sh`: the runner's job-started hook. The board takes only the
  `board lab` workflow from `main` of the lab repository, started by a push
  or a manual dispatch. Any other job fails before its first step. GitHub
  [advises](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/add-runners)
  self-hosted runners only for private repositories, because a pull request
  from a fork of a public one could run code on the machine; the hook holds
  even if the lab repository were made public. It lives outside the runner's
  folder, owned by root, so a job cannot change it.

## Run it

In the lab repository: Actions, `board lab`, Run workflow. Choose `full` or
`netcheck`, the runtime release (`1.2.3`), the model (`qwen3-1.7b`) and the
Hugging Face endpoint. Or change `request.json` on its `main`.

The runner account may use sudo: the test installs the runtime into
`/usr/lib` and reads the NPU's load, which only root can. Use a board that is
only for testing. The scripts print no addresses of the board's network.
