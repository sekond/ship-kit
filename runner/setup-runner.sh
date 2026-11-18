#!/usr/bin/env bash
# Sets up self-hosted GitHub Actions runners in WSL2 Ubuntu for one repository of the sekond
# account. Run as root inside the distribution, once per repository:
#
#   bash setup-runner.sh --repo sekond/NAME --area work|private [--instances N] [--docker]
#
# A personal GitHub account cannot register a runner for all its repositories at once, so each
# repository gets its own runner instances. The two areas never share a Linux user: work
# repositories run as `ghrunner`, private ones as `ghrunner-private`. Each user's home is 0750,
# so a job of one area cannot read another area's checkouts, tool caches or credentials.
# Neither user has sudo, interop is off and the Windows drives are readable by the owner only.
#
# Every workflow except Issue link (always ubuntu-latest) reads `runs-on: ${{ vars.RUNNER || 'ubuntu-latest' }}`, and the repository
# variable RUNNER is set to the area's label (`pc-work` or `pc-private`).
#
# The registration token is read from stdin when stdin is not a terminal (the Windows wrapper
# pipes it from `gh api`), otherwise from a hidden prompt. It is never written to disk.
#
# Idempotent: a second run skips what is in place, so it also repairs and updates.
set -euo pipefail

REPO="" AREA="" INSTANCES=1 DOCKER=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo) REPO="${2:-}"; shift 2 ;;
    --area) AREA="${2:-}"; shift 2 ;;
    --instances) INSTANCES="${2:-}"; shift 2 ;;
    --docker) DOCKER=1; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done
[[ "$REPO" =~ ^sekond/[A-Za-z0-9._-]+$ ]] || { echo "--repo sekond/NAME is required." >&2; exit 2; }
[[ "$INSTANCES" =~ ^[1-4]$ ]] || { echo "--instances must be 1 to 4." >&2; exit 2; }
case "$AREA" in
  work) RUNNER_USER="ghrunner" ;;
  private) RUNNER_USER="ghrunner-private" ;;
  *) echo "--area must be work or private." >&2; exit 2 ;;
esac
LABEL="pc-$AREA"
SLUG="$(printf '%s' "${REPO#*/}" | tr '[:upper:]' '[:lower:]' | tr -c 'a-z0-9-' '-')"
REPO_URL="https://github.com/$REPO"
# Pinned release and its SHA-256, from the release page of actions/runner. The runner updates
# itself after registering, so the pin only decides what the first start runs.
RUNNER_VERSION="2.338.0"
RUNNER_SHA256="af4b794c1bc41d73d40535e3fe092a39f9679cd8d965954c2aca25a05ca41d32"
# Node for actions that call npx (FirebaseExtended/action-hosting-deploy): GitHub's images ship
# it, this runner did not. Version and SHA-256 from the release's SHASUMS256.txt on nodejs.org.
NODE_VERSION="24.22.1"
NODE_SHA256="6c172a9ab6718f7b801fb5a7bd486af2ee5e32758086a04b84fcce2aa77095e6"
BASE_MARK="/var/lib/pc-runner/base-v1"

say() { printf '\n== %s\n' "$*"; }

[[ $EUID -eq 0 ]] || { echo "Run this as root." >&2; exit 1; }
grep -qi microsoft /proc/version || { echo "This script is for WSL2 Ubuntu." >&2; exit 1; }

# The token is read first, while stdin still holds it: apt and the runner's own scripts read
# stdin too and would swallow it.
token=""
need_token=0
for i in $(seq 1 "$INSTANCES"); do
  [[ -f "/home/$RUNNER_USER/$SLUG-$i/.runner" ]] || need_token=1
done
if [[ $need_token -eq 1 ]]; then
  if [[ -t 0 ]]; then
    read -rsp "Registration token for $REPO (hidden): " token; echo
  else
    read -r token || true
  fi
  # A pipe from PowerShell ends the line with CRLF; the token itself is letters and digits only.
  token="${token//[^A-Za-z0-9]/}"
  [[ -n "$token" ]] || { echo "No registration token given." >&2; exit 1; }
fi
exec </dev/null

say "WSL settings (/etc/wsl.conf)"
want_conf=$'[boot]\nsystemd=true\n\n[interop]\nenabled=false\nappendWindowsPath=false\n\n[automount]\noptions="umask=077"\n'
# $(cat) drops the trailing newline, so compare without it, or every run rewrites the file.
if [[ "$(cat /etc/wsl.conf 2>/dev/null)" != "${want_conf%$'\n'}" ]]; then
  [[ -f /etc/wsl.conf ]] && cp /etc/wsl.conf "/etc/wsl.conf.bak.$(date +%Y%m%d%H%M%S)"
  printf '%s' "$want_conf" > /etc/wsl.conf
  echo "Written. In PowerShell run 'wsl --shutdown', then run this again."
  exit 0
fi
[[ -d /run/systemd/system ]] || { echo "systemd is not running: run 'wsl --shutdown' and try again." >&2; exit 1; }

export DEBIAN_FRONTEND=noninteractive
if [[ ! -f "$BASE_MARK" ]]; then
  say "Packages"
  apt-get update -q
  apt-get install -y -q ca-certificates curl git jq unzip zip build-essential python3-venv uidmap dbus-user-session
  if ! command -v gh >/dev/null; then
    curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
      -o /usr/share/keyrings/githubcli-archive-keyring.gpg
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
      > /etc/apt/sources.list.d/github-cli.list
    apt-get update -q
    apt-get install -y -q gh
  fi
  say "Chromium's system libraries (Playwright steps)"
  python3 -m venv /opt/wattlas-playwright
  /opt/wattlas-playwright/bin/pip install -q --upgrade playwright
  /opt/wattlas-playwright/bin/python -m playwright install-deps chromium
  install -d /var/lib/pc-runner && touch "$BASE_MARK"
else
  say "Packages and Chromium libraries: in place ($BASE_MARK)"
fi

# Checked on every run, outside the base mark, so a PC set up before Node was part of the base
# gets it too, and a new pin replaces the old version.
if [[ "$(/usr/local/bin/node --version 2>/dev/null || true)" != "v$NODE_VERSION" ]]; then
  say "Node $NODE_VERSION (actions that call npx)"
  install -d /var/cache/pc-runner
  node_tarball="/var/cache/pc-runner/node-v$NODE_VERSION-linux-x64.tar.xz"
  [[ -f "$node_tarball" ]] || curl -fsSL -o "$node_tarball" \
    "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-linux-x64.tar.xz"
  echo "$NODE_SHA256  $node_tarball" | sha256sum -c - || { rm -f "$node_tarball"; echo "Checksum mismatch; download removed." >&2; exit 1; }
  node_dir="node-v$NODE_VERSION-linux-x64"
  tar -xJf "$node_tarball" -C /usr/local --strip-components=1 --no-same-owner \
    "$node_dir/bin" "$node_dir/lib" "$node_dir/include" "$node_dir/share"
else
  say "Node $NODE_VERSION: in place"
fi

say "Runner user $RUNNER_USER (area $AREA)"
id "$RUNNER_USER" >/dev/null 2>&1 || useradd --create-home --shell /bin/bash "$RUNNER_USER"
home="/home/$RUNNER_USER"
chmod 0750 "$home"
uid="$(id -u "$RUNNER_USER")"

if [[ $DOCKER -eq 1 ]]; then
  say "Rootless Docker for $RUNNER_USER"
  # Rootless: the daemon runs as the runner user, so Docker access grants no root. The
  # `docker` group would be root-equivalent, and the runner users have no sudo on purpose.
  if ! command -v dockerd-rootless-setuptool.sh >/dev/null; then
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
      > /etc/apt/sources.list.d/docker.list
    apt-get update -q
    apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-ce-rootless-extras
  fi
  # No rootful daemon: nothing on this machine should hold a root Docker socket.
  systemctl disable --now docker.service docker.socket >/dev/null 2>&1 || true
  grep -q "^$RUNNER_USER:" /etc/subuid || usermod --add-subuids 200000-265535 "$RUNNER_USER"
  grep -q "^$RUNNER_USER:" /etc/subgid || usermod --add-subgids 200000-265535 "$RUNNER_USER"
  loginctl enable-linger "$RUNNER_USER"
  for _ in $(seq 1 20); do [[ -S "/run/user/$uid/bus" ]] && break; sleep 0.5; done
  as_user=(sudo -u "$RUNNER_USER" env "XDG_RUNTIME_DIR=/run/user/$uid" "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$uid/bus")
  if ! "${as_user[@]}" systemctl --user is-active --quiet docker 2>/dev/null; then
    "${as_user[@]}" dockerd-rootless-setuptool.sh install --skip-iptables
    "${as_user[@]}" systemctl --user enable --now docker
  fi
fi

say "Runner $RUNNER_VERSION"
tarball="$home/actions-runner-linux-x64-$RUNNER_VERSION.tar.gz"
[[ -f "$tarball" ]] || curl -fsSL -o "$tarball" \
  "https://github.com/actions/runner/releases/download/v$RUNNER_VERSION/actions-runner-linux-x64-$RUNNER_VERSION.tar.gz"
echo "$RUNNER_SHA256  $tarball" | sha256sum -c - || { rm -f "$tarball"; echo "Checksum mismatch; download removed." >&2; exit 1; }
chown "$RUNNER_USER:" "$tarball"

for i in $(seq 1 "$INSTANCES"); do
  dir="$home/$SLUG-$i"
  name="$SLUG-pc-$i"
  if [[ -f "$dir/.runner" ]]; then
    echo "$name is registered already."
  else
    install -d -o "$RUNNER_USER" -g "$RUNNER_USER" -m 0750 "$dir"
    sudo -u "$RUNNER_USER" tar -xzf "$tarball" -C "$dir"
    # Its package list lags Ubuntu (it asks for libicu80 first); the libraries it needs are
    # installed above, and it falls back on its own, so a failure here is not fatal.
    "$dir/bin/installdependencies.sh" >/dev/null 2>&1 || echo "installdependencies.sh reported a problem; continuing."
    (cd "$dir" && sudo -u "$RUNNER_USER" ./config.sh --unattended --replace \
      --url "$REPO_URL" --token "$token" --name "$name" --labels "$LABEL" --work _work)
  fi
  if [[ $DOCKER -eq 1 ]]; then
    # The runner passes its .env to every job: jobs reach the user's own Docker daemon.
    grep -q '^DOCKER_HOST=' "$dir/.env" 2>/dev/null || echo "DOCKER_HOST=unix:///run/user/$uid/docker.sock" >> "$dir/.env"
    chown "$RUNNER_USER:" "$dir/.env"
  fi
  if [[ -f "$dir/.service" ]]; then
    systemctl restart "$(cat "$dir/.service")"
  else
    (cd "$dir" && ./svc.sh install "$RUNNER_USER" >/dev/null && ./svc.sh start >/dev/null)
  fi
done
unset token

say "Status"
for i in $(seq 1 "$INSTANCES"); do
  echo "$SLUG-pc-$i ($RUNNER_USER, label $LABEL): $(systemctl is-active "$(cat "$home/$SLUG-$i/.service")" || true)"
done
echo
echo "Next: gh variable set RUNNER --body $LABEL --repo $REPO"
