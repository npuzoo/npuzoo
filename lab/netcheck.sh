#!/bin/bash
# npuzoo board lab: which download sites this board can reach, and how fast.
# Prints a table and writes JSON lines to $1 (default netcheck.jsonl).
# Only site names, HTTP codes, timings and speeds -- no addresses of this board.
set -u
OUT="${1:-netcheck.jsonl}"
: > "$OUT"
MODEL_REPO="GatekeeperZA/Qwen3-1.7B-RKLLM-v1.2.3"
MODEL_FILE="Qwen3-1.7B-w8a8-rk3588.rkllm"

check() {   # name, url, [range bytes for a speed test]
  local name="$1" url="$2" range="${3:-}" args=(-sS -L -o /dev/null --connect-timeout 10 --max-time 40
        -A "npuzoo-lab-netcheck" -w '%{http_code} %{time_total} %{speed_download} %{size_download}')
  [ -n "$range" ] && args+=(-r "0-$((range - 1))")
  local res err
  res=$(curl "${args[@]}" "$url" 2>/tmp/npuzoo-netcheck.err) ; err=$(head -c 160 /tmp/npuzoo-netcheck.err | tr '\n"' '  ')
  read -r code t speed size <<< "${res:-000 0 0 0}"
  local ok="no"; case "$code" in 2??) ok="yes";; esac
  local mbps; mbps=$(awk -v s="$speed" 'BEGIN{printf "%.2f", s/1048576}')
  printf "  %-4s %-26s HTTP %s  %6.1fs  %7s MB/s  %s\n" "$([ $ok = yes ] && echo ✓ || echo ✗)" "$name" "$code" "$t" \
    "$([ -n "$range" ] && echo "$mbps" || echo -)" "$([ $ok = yes ] || echo "$err")"
  printf '{"name":"%s","host":"%s","ok":%s,"http":"%s","seconds":%s,"mb_per_s":%s,"bytes":%s,"error":"%s"}\n' \
    "$name" "$(echo "$url" | awk -F/ '{print $3}')" "$([ $ok = yes ] && echo true || echo false)" "$code" "$t" \
    "$([ -n "$range" ] && echo "$mbps" || echo null)" "$size" "$([ $ok = yes ] || echo "$err")" >> "$OUT"
}

echo "npuzoo lab netcheck  (✓ reachable; speed only for the download tests)"
check "github.com"               "https://github.com/"
check "api.github.com"           "https://api.github.com/repos/npuzoo/npuzoo"
check "codeload (main.zip)"      "https://github.com/npuzoo/npuzoo/archive/refs/heads/main.zip"
check "raw.githubusercontent"    "https://raw.githubusercontent.com/npuzoo/npuzoo/main/index/manifest.json"
check "rknn-llm via api.github"  "https://api.github.com/repos/airockchip/rknn-llm/contents/rkllm-runtime/Linux/librkllm_api/aarch64?ref=release-v1.2.3"
check "huggingface.co api"       "https://huggingface.co/api/models/$MODEL_REPO"
check "huggingface.co 16 MB"     "https://huggingface.co/$MODEL_REPO/resolve/main/$MODEL_FILE" 16777216
check "hf-mirror.com api"        "https://hf-mirror.com/api/models/$MODEL_REPO"
check "hf-mirror.com 16 MB"      "https://hf-mirror.com/$MODEL_REPO/resolve/main/$MODEL_FILE" 16777216
check "modelscope.cn"            "https://www.modelscope.cn/"
check "pypi.org"                 "https://pypi.org/simple/setuptools/"
check "pypi tuna mirror"         "https://pypi.tuna.tsinghua.edu.cn/simple/setuptools/"
check "cdn.jsdelivr.net"         "https://cdn.jsdelivr.net/gh/npuzoo/npuzoo@main/index/manifest.json"
rm -f /tmp/npuzoo-netcheck.err
exit 0
