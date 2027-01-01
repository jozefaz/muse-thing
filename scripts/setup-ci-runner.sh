#!/usr/bin/env bash
# Check or prepare a Debian/Ubuntu host for the self-hosted release runner.
# Usage: scripts/setup-ci-runner.sh          # check only
#        sudo scripts/setup-ci-runner.sh --install
set -euo pipefail

install=0
for arg in "$@"; do
  case "$arg" in
    --install) install=1 ;;
    -h|--help)
      echo "Usage: $0 [--install]"
      echo "  --install  install missing apt packages and Node.js 22 when Node 20+ is missing"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      echo "Usage: $0 [--install]" >&2
      exit 2
      ;;
  esac
done

required=(git python3 curl gh unzip)
missing=()
node_major=0
node_version=""
node_ok=0
engine=""

have_tool() {
  command -v "$1" >/dev/null 2>&1
}

read_node() {
  node_version=""
  node_major=0
  node_ok=0
  if have_tool node; then
    node_version=$(node --version 2>/dev/null || true)
    node_major=$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)
    case "$node_major" in
      ''|*[!0-9]*) node_major=0 ;;
    esac
    if [ "$node_major" -ge 20 ]; then node_ok=1; fi
  fi
}

find_engine() {
  engine=""
  if have_tool docker; then
    engine=docker
  elif have_tool podman; then
    engine=podman
  fi
}

for tool in "${required[@]}"; do
  if ! have_tool "$tool"; then missing+=("$tool"); fi
done
read_node
find_engine

if [ "$install" -eq 1 ]; then
  packages=()
  if [ "${#missing[@]}" -gt 0 ]; then packages+=("${missing[@]}"); fi
  if [ -z "$engine" ]; then packages+=(docker.io); fi
  if [ "${#packages[@]}" -gt 0 ] || [ "$node_ok" -ne 1 ]; then
    if [ "$(id -u)" -ne 0 ]; then
      echo "Run with sudo for --install." >&2
      exit 1
    fi
    if ! command -v apt-get >/dev/null 2>&1; then
      echo "This helper supports Debian and Ubuntu with apt-get." >&2
      exit 1
    fi
    apt-get update
    apt-get install -y ca-certificates curl gnupg
    if [ "${#packages[@]}" -gt 0 ]; then
      echo "Installing: ${packages[*]}"
      apt-get install -y "${packages[@]}"
    fi
    if [ "$node_ok" -ne 1 ]; then
      echo "Installing Node.js 22 from NodeSource"
      curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
      apt-get install -y nodejs
    fi
    missing=()
    for tool in "${required[@]}"; do
      if ! have_tool "$tool"; then missing+=("$tool"); fi
    done
    read_node
    find_engine
  fi
  if have_tool docker && command -v systemctl >/dev/null 2>&1; then
    systemctl enable --now docker || true
  fi
fi

echo "Self-hosted runner requirements"
failed=0
if [ "${#missing[@]}" -gt 0 ]; then
  echo "MISS tools: ${missing[*]}"
  echo "     install them with: sudo $0 --install"
  failed=1
else
  echo "OK   tools: git python3 curl gh unzip"
fi
if [ "$node_ok" -eq 1 ]; then
  echo "OK   node: $node_version (20 or newer)"
else
  echo "MISS node: ${node_version:-not installed}; Node.js 20 or newer is required."
  echo "     install it with: sudo $0 --install"
  failed=1
fi
if [ -z "$engine" ]; then
  echo "MISS container engine: install Docker or Podman."
  echo "     install it with: sudo $0 --install"
  failed=1
elif "$engine" info >/dev/null 2>&1; then
  echo "OK   container engine: $engine"
else
  echo "MISS container engine: $engine is installed but not reachable as this user. Start it or fix permissions."
  failed=1
fi

avail_kb=$(df -Pk . | awk 'NR == 2 {print $4}')
avail_gib=$((avail_kb / 1024 / 1024))
if [ "$avail_gib" -lt 50 ]; then
  echo "MISS free disk: ${avail_gib} GiB free here; the clean build needs about 50 GiB."
  failed=1
else
  echo "OK   free disk: ${avail_gib} GiB"
fi

mem_mb=$(awk '/^MemTotal:/ {print int($2 / 1024)}' /proc/meminfo 2>/dev/null || true)
if [ -n "$mem_mb" ] && [ "$mem_mb" -lt 15000 ]; then
  echo "WARN RAM: ${mem_mb} MiB; 16 GB is recommended."
else
  echo "OK   RAM: ${mem_mb:-unknown} MiB"
fi

echo
echo "Next steps for a GitHub self-hosted runner:"
echo "  1. Download and extract the latest linux-x64 runner from https://github.com/actions/runner/releases"
echo "  2. In the extracted folder run:"
echo "       ./config.sh --url https://github.com/OWNER/REPO --token <runner-registration-token> --labels musething-yocto"
echo "       sudo ./svc.sh install"
echo "       sudo ./svc.sh start"
echo "  3. In GitHub: Settings -> Secrets and variables -> Actions -> Variables"
echo "       MUSETHING_BUILD_RUNNER = musething-yocto"
echo "       Optional shared cache: MUSETHING_SSTATE_DIR and MUSETHING_DL_DIR (absolute paths)"
echo "  4. Run Actions -> Build images and publish release -> Run workflow."
echo
echo "The runner needs at least 50 GiB free disk, 16 GB RAM, Node.js 20 or newer, Docker or Podman, and the tools above."
echo "Never put the registration token or other secrets in a file or a workflow."

if [ "$failed" -ne 0 ]; then
  exit 1
fi
