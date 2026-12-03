#!/bin/bash
# npuzoo board lab: the board test. The lab board's runner runs it from the
# board-lab workflow (template: lab/board-lab.workflow.yml), which lives in a
# private repository and checks out npuzoo/npuzoo main. It is the 10-step
# manual check, without a person: board info, standalone doctor, RKLLM
# runtime, install, doctor/list/find, pull, run, bench, serve (OpenAI and
# Ollama APIs), driver/log/temperatures.
#
# What to run comes from the environment (a manual dispatch), or from the JSON
# file named by REQUEST_FILE (a push that changes it):
#   TASK         netcheck | full
#   RUNTIME      RKLLM runtime release to install, e.g. 1.2.3
#   MODEL        npuzoo model name, e.g. qwen3-1.7b
#   HF_ENDPOINT  Hugging Face endpoint for pull, e.g. https://hf-mirror.com
# DRY_RUN=1 prints the resolved request and stops.
#
# Everything goes to the job log and to lab-out/ for the artifact. Nothing
# here prints addresses or names of the board's network. Exit 0 when every
# required step passed.
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# ------------------------------------------------------------------ request
if [ -n "${REQUEST_FILE:-}" ]; then
  req="$REQUEST_FILE"
  vars="$(python3 - "$req" <<'PY'
import json, shlex, sys
r = json.load(open(sys.argv[1]))
for k in ("task", "runtime", "model", "hf_endpoint"):
    if k in r:
        print("%s=%s" % (k.upper(), shlex.quote(str(r[k]))))
PY
)" || { echo "✗ could not read $req"; exit 2; }
  eval "$vars"
fi
TASK="${TASK:-full}"
RUNTIME="${RUNTIME:-1.2.3}"
MODEL="${MODEL:-qwen3-1.7b}"
HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"

bad() { echo "✗ refused request: $1"; exit 2; }
case "$TASK" in netcheck|full) ;; *) bad "task '$TASK' (netcheck or full)";; esac
[[ "$RUNTIME" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || bad "runtime '$RUNTIME' (like 1.2.3)"
[[ "$MODEL" =~ ^[a-z0-9][a-z0-9.-]{0,63}$ ]] || bad "model '$MODEL' (an npuzoo model name)"
[[ "$HF_ENDPOINT" =~ ^https://[A-Za-z0-9.-]+/?$ ]] || bad "hf_endpoint '$HF_ENDPOINT' (https://host)"
HF_ENDPOINT="${HF_ENDPOINT%/}"

echo "npuzoo board lab: task=$TASK runtime=$RUNTIME model=$MODEL hf_endpoint=$HF_ENDPOINT"
NPUZOO_COMMIT="$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
echo "npuzoo commit $NPUZOO_COMMIT"
[ "${DRY_RUN:-0}" = "1" ] && exit 0

OUT="${OUT:-$PWD/lab-out}"
rm -rf "$OUT"; mkdir -p "$OUT"
CACHE="$HOME/lab-cache"; mkdir -p "$CACHE"
VENV="${RUNNER_TEMP:-/tmp}/npz-lab"
NPZ="$VENV/bin/npuzoo"
SUDO="sudo -n"
PORT=18080
export PYTHONUNBUFFERED=1

# a server left behind by a cancelled run (it runs as root, so the runner's own
# clean-up cannot stop it) would hold the NPU and the port
stop_server() { $SUDO pkill -INT -f "[n]puzoo serve .*--port $PORT" 2>/dev/null && sleep 3
                $SUDO pkill -KILL -f "[n]puzoo serve .*--port $PORT" 2>/dev/null; true; }
stop_server

# ------------------------------------------------------------------ steps
RESULTS=()          # "n|title|status|seconds|required"
step() {            # step N "title" required(yes/no) function
  local n="$1" title="$2" req="$3" fn="$4" t0 rc status
  echo; echo "================================================================"
  echo "=== step $n: $title"
  echo "================================================================"
  t0=$(date +%s)
  "$fn" 2>&1 | tee "$OUT/step$n.log"     # in a subshell: steps share files, not variables
  rc=${PIPESTATUS[0]}
  status=$([ $rc -eq 0 ] && echo pass || echo FAIL)
  echo "--- step $n: $status (exit $rc, $(( $(date +%s) - t0 )) s)"
  RESULTS+=("$n|$title|$status|$(( $(date +%s) - t0 ))|$req")
}

# show a JSON file in the log between markers, so the log alone has the data
show() { echo "----- BEGIN $(basename "$1") -----"; cat "$1"; echo; echo "----- END $(basename "$1") -----"; }

s1_board() {
  cat /proc/device-tree/model; echo
  tr '\0' '\n' < /proc/device-tree/compatible
  uname -r
  head -3 /etc/os-release
  free -h
  df -h "$HOME"
  python3 --version
  grep -q rockchip /proc/device-tree/compatible
}

s_netcheck() {
  bash "$ROOT/lab/netcheck.sh" "$OUT/netcheck.jsonl"
}

s2_doctor_standalone() {
  local d="$ROOT/standalone/npuzoo-doctor.py" rc=0
  python3 "$d" || rc=$?
  $SUDO python3 "$d" --json > "$OUT/doctor-standalone.json" || true
  show "$OUT/doctor-standalone.json"
  [ $rc -le 1 ] || { echo "✗ the standalone doctor exited $rc"; return 1; }
  python3 - "$OUT/doctor-standalone.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
st = {c["name"]: c["status"] for c in d["checks"]}
bad = [n for n in ("board", "npu-device") if st.get(n) != "OK"]
print("npu_driver: %s" % d["info"].get("npu_driver"))
if bad:
    print("✗ not OK: " + ", ".join(bad)); sys.exit(1)
PY
}

fetch_runtime() {   # to $CACHE/rkllm-$RUNTIME/librkllmrt.so; Rockchip's file, never re-hosted
  local dir="$CACHE/rkllm-$RUNTIME" path="rkllm-runtime/Linux/librkllm_api/aarch64/librkllmrt.so"
  mkdir -p "$dir"
  [ -s "$dir/librkllmrt.so" ] && return 0
  curl -fsSL --retry 2 --max-time 300 -o "$dir/librkllmrt.so.part" \
      "https://raw.githubusercontent.com/airockchip/rknn-llm/release-v$RUNTIME/$path" \
    && echo "fetched from raw.githubusercontent.com" \
    || { echo "raw.githubusercontent.com failed; trying api.github.com"
         curl -fsSL --retry 2 --max-time 300 -H "Accept: application/vnd.github.raw" -o "$dir/librkllmrt.so.part" \
           "https://api.github.com/repos/airockchip/rknn-llm/contents/$path?ref=release-v$RUNTIME" \
           && echo "fetched from api.github.com"; } || return 1
  mv "$dir/librkllmrt.so.part" "$dir/librkllmrt.so"
}

s3_runtime() {
  fetch_runtime || { echo "✗ could not download librkllmrt.so $RUNTIME"; return 1; }
  local lib="$CACHE/rkllm-$RUNTIME/librkllmrt.so"
  python3 - "$lib" "$RUNTIME" <<'PY' || return 1
import re, sys, hashlib
b = open(sys.argv[1], "rb").read()
m = re.search(rb"RKLLM SDK \(version:\s*([\w.]+)", b)
print("size %d  sha256 %s  version %s" % (len(b), hashlib.sha256(b).hexdigest(), m and m.group(1).decode()))
if b[:4] != b"\x7fELF" or not m or m.group(1).decode() != sys.argv[2]:
    print("✗ not the aarch64 librkllmrt %s" % sys.argv[2]); sys.exit(1)
PY
  if [ -f /usr/lib/librkllmrt.so ] && [ ! -f /usr/lib/librkllmrt.so.npuzoo-lab-orig ]; then
    $SUDO cp /usr/lib/librkllmrt.so /usr/lib/librkllmrt.so.npuzoo-lab-orig && echo "kept the board's own copy as /usr/lib/librkllmrt.so.npuzoo-lab-orig"
  fi
  $SUDO install -m 0644 "$lib" /usr/lib/librkllmrt.so && $SUDO ldconfig || return 1
  python3 "$ROOT/standalone/npuzoo-doctor.py" | grep -i rkllm | tee "$OUT/rkllm-line.txt"
  grep -q "(v$RUNTIME)" "$OUT/rkllm-line.txt"
}

s4_install() {
  python3 -m venv --clear "$VENV" || return 1
  "$VENV/bin/pip" install -q -U pip \
    || "$VENV/bin/pip" install -q -U pip -i https://pypi.tuna.tsinghua.edu.cn/simple || true
  # this commit, the same code main.zip would give
  "$VENV/bin/pip" install -q "$ROOT" \
    || { echo "PyPI did not answer for the build backend; trying the Tsinghua mirror"
         "$VENV/bin/pip" install -q "$ROOT" -i https://pypi.tuna.tsinghua.edu.cn/simple; } || return 1
  "$NPZ" --version
}

s5_doctor_list_find() {
  local rc=0
  "$NPZ" doctor || rc=$?
  "$NPZ" doctor --json > "$OUT/doctor.json" 2>/dev/null || true
  "$NPZ" list | tee "$OUT/list.txt"
  "$NPZ" find ${MODEL//-/ } | head -40
  [ $rc -le 1 ] || return 1
  grep -E "^$MODEL " "$OUT/list.txt" | grep -q toolkit || { echo "✗ list has no file for $MODEL on this board"; return 1; }
}

model_path() { ls "$HOME/.npuzoo/models/$MODEL/"*.rkllm 2>/dev/null | head -1; }

s6_pull() {
  export HF_ENDPOINT
  "$NPZ" pull "$MODEL" --dry-run || return 1
  # keep the last progress line, not one per 5 %
  local rc
  "$NPZ" pull "$MODEL" | tr '\r' '\n' | awk '/^ +[0-9]+%/{p=$0; next} {if (p) {print p; p=""} print}'
  rc=${PIPESTATUS[0]}
  if [ "$rc" -ne 0 ] && [ "$HF_ENDPOINT" != "https://huggingface.co" ]; then
    echo "pull through $HF_ENDPOINT failed; trying huggingface.co"
    HF_ENDPOINT=https://huggingface.co "$NPZ" pull "$MODEL" | tr '\r' '\n' | awk '/^ +[0-9]+%/{p=$0; next} {if (p) {print p; p=""} print}'
    rc=${PIPESTATUS[0]}
  fi
  local m; m="$(model_path)"
  echo "model file: ${m:-none}"
  [ "$rc" -eq 0 ] && [ -n "$m" ]
}

explain_if_needed() {   # $1: a log
  if grep -q "E rkllm" "$1"; then echo "--- npuzoo explain:"; "$NPZ" explain < "$1"; fi
  echo "--- dmesg (last 50 lines):"; $SUDO dmesg | tail -50
}

s7_run() {
  local M; M="$(model_path)"; [ -n "$M" ] || { echo "✗ no model file"; return 1; }
  $SUDO "$NPZ" run "$M" --prompt "用一句话介绍你自己" 2>&1 | tee "$OUT/run-zh.txt"
  local rc=${PIPESTATUS[0]}
  $SUDO "$NPZ" run "$M" --prompt "Explain what an NPU is in two sentences." --json > "$OUT/run.json" 2> "$OUT/run-json.err"
  [ $? -eq 0 ] && [ $rc -eq 0 ] || { cat "$OUT/run-json.err"; explain_if_needed "$OUT/run-zh.txt"; return 1; }
  show "$OUT/run.json"
  python3 - "$OUT/run.json" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))
load = r.get("npu_load") or {}
print("generate %s tok/s, prefill %s tok/s, NPU max %s%%" % (r.get("generate_tps"), r.get("prefill_tps"), load.get("npu_max")))
if not r.get("generate_tps"):
    print("✗ no generation speed"); sys.exit(1)
if "npu_max" in load and load["npu_max"] < 5:
    print("✗ the NPU stayed idle: this did not run on the NPU"); sys.exit(1)
PY
}

s8_bench() {
  local M; M="$(model_path)"; [ -n "$M" ] || { echo "✗ no model file"; return 1; }
  $SUDO "$NPZ" bench "$M" --out "$OUT/bench.json" 2>&1 | tee "$OUT/bench.txt"
  local rc=${PIPESTATUS[0]}
  [ -f "$OUT/bench.json" ] && $SUDO chown "$(id -u):$(id -g)" "$OUT/bench.json" && show "$OUT/bench.json"
  [ $rc -eq 0 ] && [ -f "$OUT/bench.json" ] || { explain_if_needed "$OUT/bench.txt"; return 1; }
}

s9_serve() {
  local M rc; M="$(model_path)"; [ -n "$M" ] || { echo "✗ no model file"; return 1; }
  $SUDO "$NPZ" serve "$M" --model-name "$MODEL" --port $PORT > "$OUT/serve.log" 2>&1 &
  s9_body $!
  rc=$?
  stop_server
  echo "--- server log:"; cat "$OUT/serve.log"
  [ $rc -eq 0 ] || explain_if_needed "$OUT/serve.log"
  return $rc
}

s9_body() {   # $1: pid of the server
  local up=0 i
  for i in $(seq 1 90); do
    curl -sf "http://127.0.0.1:$PORT/v1/models" > /dev/null && { up=1; break; }
    kill -0 "$1" 2>/dev/null || break
    sleep 2
  done
  [ $up -eq 1 ] || { echo "✗ the server did not come up"; return 1; }
  echo "--- GET /v1/models";            curl -s "http://127.0.0.1:$PORT/v1/models" | tee "$OUT/api-v1-models.json"; echo
  echo "--- POST /v1/chat/completions"; curl -s --max-time 300 "http://127.0.0.1:$PORT/v1/chat/completions" -H 'Content-Type: application/json' \
       -d "{\"model\":\"$MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"hello\"}]}" | tee "$OUT/api-v1-chat.json"; echo
  echo "--- GET /api/tags";             curl -s "http://127.0.0.1:$PORT/api/tags" | tee "$OUT/api-tags.json"; echo
  echo "--- POST /api/chat";            curl -s --max-time 300 "http://127.0.0.1:$PORT/api/chat" \
       -d "{\"model\":\"$MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"你好\"}],\"stream\":false}" | tee "$OUT/api-chat.json"; echo
  python3 - "$OUT" <<'PY'
import json, os, sys
out, bad = sys.argv[1], []
def load(name):
    try:
        return json.load(open(os.path.join(out, name)))
    except Exception:
        bad.append(name); return None
m, c, t, a = (load(n) for n in ("api-v1-models.json", "api-v1-chat.json", "api-tags.json", "api-chat.json"))
if c is not None and not (c.get("choices") or [{}])[0].get("message", {}).get("content"):
    bad.append("api-v1-chat.json: no answer")
if a is not None and not (a.get("message") or {}).get("content"):
    bad.append("api-chat.json: no answer")
if t is not None and not t.get("models"):
    bad.append("api-tags.json: no models")
print("✗ " + "; ".join(bad) if bad else "all four answered with JSON")
sys.exit(1 if bad else 0)
PY
}

s10_driver() {
  $SUDO cat /sys/kernel/debug/rknpu/version
  $SUDO dmesg | grep -i -E "rknpu|npu" | tail -20
  for z in /sys/class/thermal/thermal_zone*; do echo "$(cat "$z/type" 2>/dev/null) $(cat "$z/temp" 2>/dev/null)"; done
  true
}

# ------------------------------------------------------------------ run
step 1 "board info" yes s1_board
if [ "$TASK" = "netcheck" ]; then
  step 2 "which download sites answer" yes s_netcheck
else
  step 2 "standalone doctor" yes s2_doctor_standalone
  step 3 "RKLLM runtime $RUNTIME" yes s3_runtime
  step 4 "install npuzoo" yes s4_install
  step 5 "doctor, list, find" yes s5_doctor_list_find
  step 6 "pull $MODEL" yes s6_pull
  step 7 "run" yes s7_run
  step 8 "bench" yes s8_bench
  step 9 "serve: OpenAI and Ollama APIs" yes s9_serve
  step 10 "driver, kernel log, temperatures" no s10_driver
fi

echo; echo "================================================================"
echo "npuzoo board lab summary: task=$TASK runtime=$RUNTIME model=$MODEL"
failed=0
for r in "${RESULTS[@]}"; do
  IFS='|' read -r n title status secs req <<< "$r"
  printf "  step %-3s %-40s %-5s %5ss\n" "$n" "$title" "$status" "$secs"
  [ "$status" = "pass" ] || [ "$req" = "no" ] || failed=1
done
python3 - "$OUT/summary.json" "$TASK" "$RUNTIME" "$MODEL" "$HF_ENDPOINT" "$NPUZOO_COMMIT" "${RESULTS[@]}" <<'PY'
import json, os, sys
out, task, runtime, model, hf, commit = sys.argv[1:7]
steps = []
for r in sys.argv[7:]:
    n, title, status, secs, req = r.split("|")
    steps.append({"step": n, "title": title, "status": status, "seconds": int(secs), "required": req == "yes"})
run = None
if os.environ.get("GITHUB_RUN_ID"):
    run = "%s/%s/actions/runs/%s" % (os.environ.get("GITHUB_SERVER_URL", "https://github.com"),
                                     os.environ.get("GITHUB_REPOSITORY"), os.environ["GITHUB_RUN_ID"])
json.dump({"task": task, "runtime": runtime, "model": model, "hf_endpoint": hf,
           "npuzoo_commit": commit, "run": run, "steps": steps},
          open(out, "w"), ensure_ascii=False, indent=2)
PY
show "$OUT/summary.json"
stop_server
exit $failed
