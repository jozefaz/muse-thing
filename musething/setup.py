"""Muse Thing setup helper: store the Muse SDK token safely.

Run on the device:
    musething-setup --sdk-token 'mgst_...'
    musething-setup --sdk-token-file /tmp/token
    musething-setup
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import tempfile
from pathlib import Path

TOKEN_RE = re.compile(r"^mgst_[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$")
DEFAULT_STATE_DIR = "/var/lib/musegadget"


def state_dir() -> Path:
    return Path(os.environ.get("MUSEGADGET_STATE_DIR") or DEFAULT_STATE_DIR)


def validate_token(token: str) -> str:
    token = token.strip()
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("that does not look like a Muse SDK token (mgst_...)")
    return token


def save_token(token: str, directory: Path | None = None) -> Path:
    token = validate_token(token)
    directory = Path(directory) if directory is not None else state_dir()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    path = directory / "sdk_token"
    fd, tmp = tempfile.mkstemp(prefix=".sdk_token-", dir=str(directory))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def token_summary(directory: Path | None = None) -> tuple[str, str | None]:
    """Return (present/invalid/missing, safe description)."""
    directory = Path(directory) if directory is not None else state_dir()
    try:
        raw = (directory / "sdk_token").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return "missing", None
    except OSError as exc:
        return "invalid", f"could not read the token file ({type(exc).__name__})"
    if not raw:
        return "missing", None
    try:
        token = validate_token(raw)
    except ValueError:
        return "invalid", "the stored token is not a valid Muse SDK token"
    digest = hashlib.sha256(token.encode()).hexdigest()[:8]
    return "present", f"{len(token)} characters, sha256 {digest}"


def pairing_summary(directory: Path | None = None) -> str:
    directory = Path(directory) if directory is not None else state_dir()
    pairing = directory / "pairing.json"
    if pairing.exists():
        return "saved pairing found"
    return "not paired"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="musething-setup",
        description="Store the Muse SDK token and show pairing status.",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--sdk-token", metavar="TOKEN", help="SDK token from gadgets.muse.ai")
    group.add_argument("--sdk-token-file", metavar="PATH", help="read the SDK token from a file")
    parser.add_argument("--show", action="store_true", help="show token and pairing status")
    args = parser.parse_args(argv)
    directory = state_dir()

    if args.sdk_token or args.sdk_token_file:
        try:
            if args.sdk_token:
                token = args.sdk_token
            else:
                token = Path(args.sdk_token_file).read_text(encoding="utf-8")
            path = save_token(token, directory)
        except OSError as exc:
            print(f"Could not save the SDK token: {exc}", file=sys.stderr)
            return 1
        except ValueError as exc:
            print(f"SDK token not saved: {exc}", file=sys.stderr)
            return 2
        print(f"SDK token saved to {path} (readable only by root).")
        print("Next: open Settings > Muse pairing on the Car Thing and tap Pair with Muse.")
        return 0

    status, detail = token_summary(directory)
    pairing = pairing_summary(directory)
    print("Muse Thing setup")
    print(f"  SDK token: {status}" + (f" ({detail})" if detail else ""))
    print(f"  Pairing:   {pairing}")
    if status != "present":
        print()
        print("Add a token from gadgets.muse.ai over SSH:")
        print("  musething-setup --sdk-token 'mgst_...'")
        print("Then open Settings > Muse pairing and tap Pair with Muse.")
    elif pairing == "not paired":
        print()
        print("Open Settings > Muse pairing on the Car Thing and tap Pair with Muse.")
    return 0 if status == "present" else 1


if __name__ == "__main__":
    raise SystemExit(main())
