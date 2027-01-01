#!/bin/sh
# Check the host before building Muse Thing with kas-container.
# Usage: scripts/build-preflight.sh [--checks]
#   --checks  also run compileall, JS syntax check (if node exists), and tests.
set -u

cd "$(dirname "$0")/.." || exit 1

run_checks=0
for arg in "$@"; do
    case "$arg" in
        --checks) run_checks=1 ;;
        -h|--help)
            echo "Usage: $0 [--checks]"
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            echo "Usage: $0 [--checks]" >&2
            exit 2
            ;;
    esac
done

missing=0

have() {
    command -v "$1" >/dev/null 2>&1
}

if have docker; then
    echo "OK   container engine: docker"
elif have podman; then
    echo "OK   container engine: podman"
else
    echo "MISS container engine: install Docker or Podman"
    missing=1
fi

if have kas-container; then
    echo "OK   kas-container: $(command -v kas-container)"
else
    echo "MISS kas-container: install kas (https://kas.readthedocs.io/)"
    missing=1
fi

if have git; then
    echo "OK   git: $(git --version)"
else
    echo "MISS git: install git"
    missing=1
fi

if have python3; then
    echo "OK   python3: $(python3 --version 2>&1)"
else
    echo "MISS python3: install Python 3"
    missing=1
fi

if have node; then
    echo "OK   node (optional): $(node --version 2>&1)"
else
    echo "WARN node is optional; JS syntax check will be skipped"
fi

if have git && git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    branch=$(git symbolic-ref --short HEAD 2>/dev/null || echo "detached")
    echo "INFO git branch: $branch"
    if [ -n "$(git status --porcelain 2>/dev/null)" ]; then
        echo "WARN working tree has uncommitted changes; note the revision used for the image"
    else
        echo "OK   working tree is clean"
    fi
fi

echo
if [ "$missing" -ne 0 ]; then
    echo "Preflight FAILED: install the missing required tools above." >&2
    exit 1
fi

echo "Host setup ready: Docker or Podman and kas-container are on PATH."
echo "First build (python3-cryptography is the heaviest new native dependency):"
echo "  kas-container shell kas/musething.yml   # optional: bitbake python3-cryptography"
echo "  kas-container build kas/musething.yml"
echo "  # or: just build"
echo "Artifacts: build/tmp/deploy/images/superbird/"
echo "Runbook: docs/hardware-validation-runbook.md"

if [ "$run_checks" -eq 1 ]; then
    echo
    echo "Running fast host checks..."
    python3 -m compileall -q musething tests || exit 1
    echo "OK   python compileall"
    if have node; then
        node --check web/app.js || exit 1
        echo "OK   node --check web/app.js"
    fi
    python3 -m unittest discover -s tests || exit 1
    echo "OK   unit tests"
fi

echo
echo "Preflight passed."
