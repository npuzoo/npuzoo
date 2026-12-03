#!/bin/bash
# npuzoo board lab: make a freshly flashed board a GitHub Actions runner for
# the private lab repository (npuzoo/board-lab), so the board test runs
# without anyone at the board.
#
#   sudo bash lab/setup-board.sh                 asks for the registration token
#   sudo bash lab/setup-board.sh --repo OWNER/NAME   another lab repository
#   sudo bash lab/setup-board.sh --runner-tar actions-runner-linux-arm64-X.tar.gz
#                                                use a runner package copied over by hand
#   sudo bash lab/setup-board.sh --status        is the runner service up?
#   sudo bash lab/setup-board.sh --uninstall     stop it and remove what this script added
#
# The token comes from github.com/npuzoo/board-lab -> Settings -> Actions ->
# Runners -> New self-hosted runner (the string after --token; it works for
# one hour). It is typed here and sent only to GitHub.
#
# What it does: installs curl, git, python3-venv; adds the account npuzoo-lab,
# which may use sudo without a password (the board test installs the RKLLM
# runtime and reads the NPU's load, both root-only); installs the job guard
# (lab/job-guard.sh: only the board-lab workflow on main may run here);
# downloads the runner (checking its SHA-256), registers it with the label
# npuzoo-lab, and starts it as a service that comes back after a reboot. On
# Wi-Fi it turns the adapter's power saving off, which drops idle links.
# Use a board that is only for testing.
set -euo pipefail

REPO="npuzoo/board-lab"
LAB_USER="npuzoo-lab"
LAB_HOME="/home/$LAB_USER"
RUNNER_DIR="$LAB_HOME/actions-runner"
GUARD_DIR="/usr/local/lib/npuzoo-lab"
SUDOERS="/etc/sudoers.d/npuzoo-lab"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

say()  { printf '%s\n' "$*"; }
warn() { printf '! %s\n' "$*"; }
die()  { printf '✗ %s\n' "$*" >&2; exit 1; }

TOKEN="${NPUZOO_RUNNER_TOKEN:-}"
TARBALL=""
NAME=""
MODE="install"
while [ $# -gt 0 ]; do
  case "$1" in
    --token) TOKEN="${2:-}"; shift 2;;
    --repo) REPO="${2:-}"; shift 2;;
    --runner-tar) TARBALL="${2:-}"; shift 2;;
    --name) NAME="${2:-}"; shift 2;;
    --status) MODE="status"; shift;;
    --uninstall) MODE="uninstall"; shift;;
    -h|--help) sed -n '2,26p' "$0"; exit 0;;
    *) die "unknown option: $1 (see --help)";;
  esac
done

[[ "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || die "--repo '$REPO': OWNER/NAME"
REPO_URL="https://github.com/$REPO"
[ "$(id -u)" = 0 ] || die "run it with sudo:  sudo bash $0"

svc() { (cd "$RUNNER_DIR" && ./svc.sh "$@"); }

if [ "$MODE" = "status" ]; then
  [ -x "$RUNNER_DIR/svc.sh" ] || die "no runner installed in $RUNNER_DIR"
  svc status | head -12
  exit 0
fi

if [ "$MODE" = "uninstall" ]; then
  if [ -x "$RUNNER_DIR/svc.sh" ]; then svc stop || true; svc uninstall || true; fi
  rm -f "$SUDOERS"
  rm -rf "$GUARD_DIR"
  say "✓ Stopped the runner service and removed the sudo rule and the guard."
  say "  The account $LAB_USER and $LAB_HOME are still here (models live in $LAB_HOME/.npuzoo):"
  say "    sudo userdel -r $LAB_USER"
  say "  On GitHub: Settings -> Actions -> Runners -> this runner -> Remove."
  exit 0
fi

# ------------------------------------------------------------ 1. the board
[ "$(uname -m)" = "aarch64" ] || die "this is $(uname -m); run it on the board (aarch64)"
CHIP="$(tr '\0' '\n' < /proc/device-tree/compatible 2>/dev/null | sed -n 's/^rockchip,\(rk[0-9a-z]*\)$/\1/p' | tail -1)"
MODEL_NAME="$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo unknown)"
say "Board: $MODEL_NAME (${CHIP:-chip unknown}), kernel $(uname -r)"
[ -n "$CHIP" ] || warn "no rockchip,<chip> entry in the device tree; is this the Rockchip board?"
case "$(uname -r)" in 5.10*|6.1*) ;; *) warn "kernel $(uname -r): the NPU driver usually comes with Rockchip's 5.10 or 6.1 vendor kernels";; esac
NAME="${NAME:-npuzoo-lab-${CHIP:-board}}"
[[ "$NAME" =~ ^[A-Za-z0-9._-]{1,64}$ ]] || die "runner name '$NAME': letters, digits, . _ - only"
if command -v timedatectl > /dev/null && [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" != "yes" ]; then
  warn "the clock is not synchronised yet ($(date -u '+%F %T') UTC); if GitHub refuses the connection, wait a minute and run this again"
fi

# ------------------------------------------------------------ 2. packages
say "Installing curl, git, python3-venv ..."
apt-get update -qq || warn "apt-get update failed; trying the install anyway"
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl ca-certificates git python3 python3-venv > /dev/null \
  || die "apt-get install failed (is the board online?)"

# ------------------------------------------------------------ 3. account and sudo
if ! id "$LAB_USER" > /dev/null 2>&1; then
  useradd --create-home --shell /bin/bash "$LAB_USER"
  say "Added the account $LAB_USER."
fi
for g in video render; do getent group "$g" > /dev/null && usermod -aG "$g" "$LAB_USER"; done
printf '%s ALL=(ALL) NOPASSWD:ALL\n' "$LAB_USER" > "$SUDOERS.tmp"
chmod 440 "$SUDOERS.tmp"
visudo -cf "$SUDOERS.tmp" > /dev/null || { rm -f "$SUDOERS.tmp"; die "the sudo rule did not validate"; }
mv "$SUDOERS.tmp" "$SUDOERS"

# ------------------------------------------------------------ 4. the guard
install -d -o root -g root -m 755 "$GUARD_DIR"
sed "s|^REPO=\".*\"\$|REPO=\"$REPO\"|" "$HERE/job-guard.sh" > "$GUARD_DIR/job-guard.sh.tmp"
grep -qx "REPO=\"$REPO\"" "$GUARD_DIR/job-guard.sh.tmp" || die "could not set the repository in the guard"
chown root:root "$GUARD_DIR/job-guard.sh.tmp"; chmod 755 "$GUARD_DIR/job-guard.sh.tmp"
mv "$GUARD_DIR/job-guard.sh.tmp" "$GUARD_DIR/job-guard.sh"

# ------------------------------------------------------------ 4b. Wi-Fi power saving off
if command -v nmcli > /dev/null; then
  nmcli -t -f NAME,TYPE connection show --active 2>/dev/null | while IFS= read -r line; do
    [ "${line##*:}" = "802-11-wireless" ] || continue
    con="${line%:*}"; con="${con//\\:/:}"
    nmcli connection modify "$con" 802-11-wireless.powersave 2 && say "Wi-Fi power saving is off (it drops idle connections)."
  done || true
fi

# ------------------------------------------------------------ 5. the runner package
if [ -f "$RUNNER_DIR/.runner" ]; then
  say "A runner is already registered in $RUNNER_DIR; keeping it."
else
  if [ -z "$TARBALL" ]; then
    say "Finding the newest runner release ..."
    rel="$(curl -fsSL --retry 3 --max-time 60 https://api.github.com/repos/actions/runner/releases/latest)" \
      || die "could not reach api.github.com. Download actions-runner-linux-arm64-*.tar.gz from
  https://github.com/actions/runner/releases/latest on a computer, copy it here, and run:
  sudo bash $0 --runner-tar <that file>"
    read -r URL SHA <<< "$(printf '%s' "$rel" | python3 -c '
import json, re, sys
r = json.load(sys.stdin)
for a in r.get("assets", []):
    if re.fullmatch(r"actions-runner-linux-arm64-[0-9.]+\.tar\.gz", a["name"]):
        d = a.get("digest") or ""
        if not d.startswith("sha256:"):
            m = re.search(r"<!-- BEGIN SHA linux-arm64 -->([0-9a-f]{64})<!-- END SHA linux-arm64 -->", r.get("body") or "")
            d = "sha256:" + m.group(1) if m else ""
        print(a["browser_download_url"], d[7:] or "-")
        break
')" || true
    [ -n "${URL:-}" ] || die "no linux-arm64 package in the latest runner release"
    TARBALL="/tmp/$(basename "$URL")"
    say "Downloading $(basename "$URL") ..."
    curl -fL --retry 3 -C - -o "$TARBALL" "$URL" \
      || die "the download failed. Download it on a computer instead:
  $URL
copy it here, and run:  sudo bash $0 --runner-tar <that file>"
    if [ "$SHA" != "-" ]; then
      echo "$SHA  $TARBALL" | sha256sum -c --quiet - || { rm -f "$TARBALL"; die "SHA-256 mismatch; deleted. Run this again."; }
      say "✓ SHA-256 matches the release."
    else
      warn "the release lists no SHA-256; not checked"
    fi
  fi
  [ -f "$TARBALL" ] || die "no such file: $TARBALL"
  install -d -o "$LAB_USER" -g "$LAB_USER" "$RUNNER_DIR"
  tar xzf "$TARBALL" -C "$RUNNER_DIR"
  chown -R "$LAB_USER:$LAB_USER" "$RUNNER_DIR"
  say "Installing the runner's own dependencies ..."
  "$RUNNER_DIR/bin/installdependencies.sh" > /dev/null || warn "installdependencies.sh reported a problem; carrying on"

  # ---------------------------------------------------------- 6. register
  if [ -z "$TOKEN" ]; then
    say ""
    say "Paste the registration token (github.com/npuzoo/npuzoo -> Settings -> Actions -> Runners ->"
    say "New self-hosted runner: the string after --token). It is not shown while you paste."
    read -rsp "Token: " TOKEN < /dev/tty; echo
  fi
  [ -n "$TOKEN" ] || die "no token"
  (cd "$RUNNER_DIR" && runuser -u "$LAB_USER" -- ./config.sh --unattended --url "$REPO_URL" --token "$TOKEN" \
      --name "$NAME" --labels "npuzoo-lab${CHIP:+,$CHIP}" --work _work --replace) \
    || die "registration failed: a token works for one hour and once; get a new one and run this again"
  unset TOKEN
fi

# ------------------------------------------------------------ 7. the hook, then the service
ENVF="$RUNNER_DIR/.env"
touch "$ENVF"
sed -i '/^ACTIONS_RUNNER_HOOK_JOB_STARTED=/d' "$ENVF"
echo "ACTIONS_RUNNER_HOOK_JOB_STARTED=$GUARD_DIR/job-guard.sh" >> "$ENVF"
chown root:root "$ENVF"; chmod 644 "$ENVF"      # the runner reads it; the job account cannot change it

if ! ls /etc/systemd/system/actions.runner.*.service > /dev/null 2>&1; then
  svc install "$LAB_USER" > /dev/null
fi
svc stop > /dev/null 2>&1 || true
svc start > /dev/null
sleep 3
svc status | grep -E "Active:" || true

say ""
say "✓ Done. The runner '$NAME' is connected to $REPO_URL and starts again after a reboot."
say "  Leave the board powered on and online. Nothing else to do at the board."
say "  Send this screen to whoever asked you to set it up."
