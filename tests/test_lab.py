"""The board lab: the runner's job guard, the request checks, the workflow's triggers."""
import json
import os
import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
LAB = ROOT / "lab"
GUARD = LAB / "job-guard.sh"
WORKFLOW = LAB / "board-lab.workflow.yml"     # lives in the private lab repository

ALLOWED = {
    "GITHUB_REPOSITORY": "npuzoo/board-lab",
    "GITHUB_EVENT_NAME": "workflow_dispatch",
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_WORKFLOW_REF": "npuzoo/board-lab/.github/workflows/board-lab.yml@refs/heads/main",
    "GITHUB_ACTOR": "someone",
}


def guard(tmp_path, payload=None, **env):
    e = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}
    e.update(ALLOWED)
    e.update(env)
    for k in [k for k, v in e.items() if v is None]:
        del e[k]
    if payload is not None:
        p = tmp_path / "event.json"
        p.write_text(json.dumps(payload))
        e["GITHUB_EVENT_PATH"] = str(p)
    return subprocess.run(["bash", str(GUARD)], env=e, capture_output=True, text=True)


def test_guard_allows_dispatch_and_push_of_the_lab_workflow_on_main(tmp_path):
    assert guard(tmp_path).returncode == 0
    assert guard(tmp_path, GITHUB_EVENT_NAME="push").returncode == 0
    assert guard(tmp_path, payload={"repository": {"full_name": "npuzoo/board-lab"}, "ref": "refs/heads/main"}).returncode == 0


@pytest.mark.parametrize("env", [
    {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_REF": "refs/pull/7/merge", "GITHUB_HEAD_REF": "patch-1"},
    {"GITHUB_EVENT_NAME": "pull_request_target"},
    {"GITHUB_EVENT_NAME": "issue_comment"},
    {"GITHUB_EVENT_NAME": "schedule"},
    {"GITHUB_REF": "refs/heads/feature"},
    {"GITHUB_REF": "refs/pull/7/merge"},
    {"GITHUB_HEAD_REF": "patch-1"},
    {"GITHUB_WORKFLOW_REF": "npuzoo/board-lab/.github/workflows/other.yml@refs/heads/main"},
    {"GITHUB_WORKFLOW_REF": "evil/board-lab/.github/workflows/board-lab.yml@refs/heads/main"},
    {"GITHUB_WORKFLOW_REF": "npuzoo/board-lab/.github/workflows/board-lab.yml@refs/pull/7/merge"},
    {"GITHUB_REPOSITORY": "npuzoo/npuzoo",
     "GITHUB_WORKFLOW_REF": "npuzoo/npuzoo/.github/workflows/board-lab.yml@refs/heads/main"},
    {"GITHUB_REPOSITORY": "evil/board-lab"},
    {"GITHUB_WORKFLOW_REF": None},
    {"GITHUB_EVENT_NAME": None},
    {"GITHUB_REPOSITORY": None},
])
def test_guard_refuses_everything_else(tmp_path, env):
    p = guard(tmp_path, **env)
    assert p.returncode != 0
    assert "refused this job" in p.stderr


def test_guard_refuses_a_payload_that_carries_a_pull_request(tmp_path):
    p = guard(tmp_path, payload={"pull_request": {"number": 7}, "repository": {"full_name": "npuzoo/board-lab"}})
    assert p.returncode != 0
    p = guard(tmp_path, payload={"repository": {"full_name": "evil/board-lab"}})
    assert p.returncode != 0


def test_guard_names_the_path_the_template_is_installed_at():
    text = GUARD.read_text()
    assert re.search(r'WORKFLOW="\$REPO/\.github/workflows/board-lab\.yml@refs/heads/main"', text)
    assert "board-lab.yml" in WORKFLOW.read_text()


def test_setup_writes_the_lab_repository_into_the_guard(tmp_path):
    text = (LAB / "setup-board.sh").read_text()
    line = next(l for l in text.splitlines() if l.startswith('sed "s|^REPO='))
    out = tmp_path / "guard"
    cmd = line.replace('"$GUARD_DIR/job-guard.sh.tmp"', '"%s"' % out)
    subprocess.run(["bash", "-c", cmd], env={"REPO": "someone/lab", "HERE": str(LAB), "PATH": os.environ["PATH"]},
                   check=True)
    installed = out.read_text()
    assert installed.count('REPO="someone/lab"') == 1 and "npuzoo/board-lab" not in installed
    assert GUARD.read_text().count('\nREPO="') == 1


def test_public_repository_has_no_workflow_for_the_board():
    # the runner belongs to the private lab repository; nothing here may target it
    for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
        assert "self-hosted" not in wf.read_text() and "npuzoo-lab" not in wf.read_text(), wf.name


def test_lab_workflow_has_no_pull_request_trigger():
    text = WORKFLOW.read_text()
    on = text.split("\non:", 1)[1].split("\npermissions:", 1)[0]
    triggers = re.findall(r"^  ([a-z_]+):", on, re.M)
    assert sorted(triggers) == ["push", "workflow_dispatch"]
    assert "self-hosted" in text and "npuzoo-lab" in text
    assert "repository: npuzoo/npuzoo" in text and "ref: main" in text
    assert "REQUEST_FILE: ${{ github.event_name == 'push' && 'request.json' || '' }}" in text
    # inputs reach the script through env, never pasted into the shell line
    run_lines = [l for l in text.splitlines() if l.strip().startswith("run:")]
    assert run_lines and all("${{" not in l for l in run_lines)


def test_scripts_parse():
    for sh in LAB.glob("*.sh"):
        p = subprocess.run(["bash", "-n", str(sh)], capture_output=True, text=True)
        assert p.returncode == 0, (sh.name, p.stderr)


def board_test(env):
    e = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}
    e.update(env, DRY_RUN="1")
    return subprocess.run(["bash", str(LAB / "board-test.sh")], env=e, capture_output=True, text=True)


def test_request_file_is_valid_and_accepted():
    r = json.loads((LAB / "request.example.json").read_text())
    assert r["task"] in ("netcheck", "full")
    p = board_test({"GITHUB_EVENT_NAME": "push", "REQUEST_FILE": str(LAB / "request.example.json")})
    assert p.returncode == 0, p.stdout + p.stderr
    assert "task=%s runtime=%s model=%s" % (r["task"], r["runtime"], r["model"]) in p.stdout


@pytest.mark.parametrize("env", [
    {"TASK": "rm"}, {"RUNTIME": "1.2"}, {"RUNTIME": "1.2.3; id"}, {"MODEL": "$(id)"}, {"MODEL": "../x"},
    {"HF_ENDPOINT": "http://hf-mirror.com"}, {"HF_ENDPOINT": "https://x.com/a b"},
])
def test_board_test_refuses_bad_requests(env):
    p = board_test(env)
    assert p.returncode == 2 and "refused request" in p.stdout


def test_board_test_reads_a_request_file(tmp_path):
    f = tmp_path / "r.json"
    f.write_text(json.dumps({"task": "full", "runtime": "1.3.1", "model": "qwen3.5-0.8b",
                             "hf_endpoint": "https://huggingface.co/"}))
    p = board_test({"REQUEST_FILE": str(f)})
    assert p.returncode == 0
    assert "task=full runtime=1.3.1 model=qwen3.5-0.8b hf_endpoint=https://huggingface.co" in p.stdout
    f.write_text(json.dumps({"task": "full", "model": "x'; id; '"}))
    assert board_test({"REQUEST_FILE": str(f)}).returncode == 2


def _release_picker():
    text = (LAB / "setup-board.sh").read_text()
    return re.search(r"python3 -c '\n(.*?)\n'\)\"", text, re.S).group(1)


@pytest.mark.parametrize("release, sha", [
    ({"assets": [{"name": "actions-runner-linux-x64-2.330.0.tar.gz", "browser_download_url": "u-x64", "digest": "sha256:" + "1" * 64},
                 {"name": "actions-runner-linux-arm64-2.330.0.tar.gz", "browser_download_url": "u-arm64", "digest": "sha256:" + "a" * 64}]},
     "a" * 64),
    ({"body": "<!-- BEGIN SHA linux-arm64 -->%s<!-- END SHA linux-arm64 -->" % ("b" * 64),
      "assets": [{"name": "actions-runner-linux-arm64-2.330.0.tar.gz", "browser_download_url": "u-arm64"}]},
     "b" * 64),
    ({"assets": [{"name": "actions-runner-linux-arm64-2.330.0.tar.gz", "browser_download_url": "u-arm64"}]}, "-"),
])
def test_setup_picks_the_arm64_runner_and_its_sha256(release, sha):
    p = subprocess.run(["python3", "-c", _release_picker()], input=json.dumps(release), capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert p.stdout.split() == ["u-arm64", sha]
