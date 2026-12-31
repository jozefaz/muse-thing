#!/bin/sh
# Build the pinned Muse Gadget SDK in a host venv and run the contract tests.
# Uses the same cryptography and websockets versions as the pinned BSP.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"

SDK_REV="bbded79c94d50ed3dfe5b0e4bce882c88d849507"
BASE=".run/sdk-check"
SDK_DIR="$BASE/muse-gadget-sdk"
VENV="$BASE/venv"

if [ ! -d "$SDK_DIR/.git" ]; then
    mkdir -p "$SDK_DIR"
    git -C "$SDK_DIR" init -q
    git -C "$SDK_DIR" remote add origin https://github.com/facebookincubator/muse-gadget-sdk.git
    git -C "$SDK_DIR" fetch -q --depth=1 origin "$SDK_REV"
    git -C "$SDK_DIR" checkout -q FETCH_HEAD
fi

if [ ! -x "$VENV/bin/python" ]; then
    python3 -m venv "$VENV"
fi
"$VENV/bin/python" -m pip install -q --disable-pip-version-check \
    'cryptography==46.0.5' 'websockets==16.0'
"$VENV/bin/python" -m pip install -q --disable-pip-version-check --no-deps \
    "$SDK_DIR/linux"

echo "Muse SDK $SDK_REV; venv $($VENV/bin/python --version)"
"$VENV/bin/python" -m unittest tests.test_sdk_contract -v
