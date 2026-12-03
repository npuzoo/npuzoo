#!/bin/bash
# npuzoo board lab: the runner's job-started hook (ACTIONS_RUNNER_HOOK_JOB_STARTED).
#
# The runner's account may use sudo, so the board takes jobs from one place
# only: the board-lab workflow, on main of the lab repository, started by a
# push or a manual dispatch (both need write access). Any other job -- a pull
# request from a fork above all -- fails before its first step. The lab
# repository is private; this hook holds even if that ever changes.
#
# setup-board.sh copies this file to /usr/local/lib/npuzoo-lab/ (root-owned, so
# the runner account cannot change it), writes the lab repository into the
# REPO line (--repo), and points the runner's .env at it. The hook reads no
# setting from the environment: a workflow can set environment variables.

REPO="npuzoo/board-lab"
WORKFLOW="$REPO/.github/workflows/board-lab.yml@refs/heads/main"

deny() {
  echo "npuzoo-lab guard: refused this job: $1" >&2
  echo "npuzoo-lab guard: only $WORKFLOW (push or workflow_dispatch) may run on this board." >&2
  exit 1
}

[ "${GITHUB_REPOSITORY:-}" = "$REPO" ] || deny "repository is '${GITHUB_REPOSITORY:-unset}'"
case "${GITHUB_EVENT_NAME:-}" in
  push|workflow_dispatch) ;;
  *) deny "event is '${GITHUB_EVENT_NAME:-unset}'" ;;
esac
[ "${GITHUB_REF:-}" = "refs/heads/main" ] || deny "ref is '${GITHUB_REF:-unset}'"
[ "${GITHUB_WORKFLOW_REF:-}" = "$WORKFLOW" ] || deny "workflow is '${GITHUB_WORKFLOW_REF:-unset}'"
[ -z "${GITHUB_HEAD_REF:-}" ] || deny "it comes from a pull request (head ref '${GITHUB_HEAD_REF}')"

# the event payload, when there is one, must agree: no pull_request in it, same repository
if [ -n "${GITHUB_EVENT_PATH:-}" ] && [ -r "${GITHUB_EVENT_PATH}" ]; then
  verdict=$(python3 - "$GITHUB_EVENT_PATH" "$REPO" <<'PY' 2>/dev/null
import json, sys
try:
    ev = json.load(open(sys.argv[1]))
except Exception:
    print("unreadable"); sys.exit()
if "pull_request" in ev:
    print("pull_request in payload")
elif (ev.get("repository") or {}).get("full_name", sys.argv[2]) != sys.argv[2]:
    print("payload repository differs")
else:
    print("ok")
PY
)
  [ "$verdict" = "ok" ] || deny "event payload: ${verdict:-could not be read}"
fi

echo "npuzoo-lab guard: allowed ($GITHUB_EVENT_NAME on $GITHUB_REF by ${GITHUB_ACTOR:-?})"
exit 0
