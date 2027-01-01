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
import time
from pathlib import Path

TOKEN_RE = re.compile(r"^mgst_[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$")
DEFAULT_STATE_DIR = "/var/lib/musegadget"
DEFAULT_FLASH_DEVICE = "/dev/disk/by-partlabel/env"
FLASH_MAGIC = b"MUSETOK1"
FLASH_BLOCK_BYTES = 4096
FLASH_HEADER_BYTES = 16
FLASH_MAX_TOKEN_BYTES = 1024
FLASH_IMPORT_WAIT_SECONDS = 10.0


def state_dir() -> Path:
    return Path(os.environ.get("MUSEGADGET_STATE_DIR") or DEFAULT_STATE_DIR)


def flash_device() -> str:
    return os.environ.get("MUSEGADGET_FLASH_DEVICE") or DEFAULT_FLASH_DEVICE


def flash_import_wait() -> float:
    raw = os.environ.get("MUSEGADGET_FLASH_WAIT_S")
    if raw is None:
        return FLASH_IMPORT_WAIT_SECONDS
    try:
        return max(0.0, float(raw))
    except ValueError:
        return FLASH_IMPORT_WAIT_SECONDS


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


def _fnv1a(data: bytes) -> int:
    value = 0x811C9DC5
    for byte in data:
        value = ((value ^ byte) * 0x01000193) & 0xFFFFFFFF
    return value


def encode_token_block(token: str) -> bytes:
    """Build the 4 KiB block staged at the tail of the U-Boot env partition."""
    token = validate_token(token)
    payload = token.encode("ascii")
    if len(payload) > FLASH_MAX_TOKEN_BYTES:
        raise ValueError("SDK token is too long for the flash staging block")
    block = bytearray(FLASH_BLOCK_BYTES)
    block[: len(FLASH_MAGIC)] = FLASH_MAGIC
    block[8:12] = len(payload).to_bytes(4, "little")
    block[12:16] = _fnv1a(payload).to_bytes(4, "little")
    block[FLASH_HEADER_BYTES : FLASH_HEADER_BYTES + len(payload)] = payload
    return bytes(block)


def decode_token_block(block: bytes) -> str | None:
    """Return the staged token, or None when the block is absent or damaged."""
    if len(block) != FLASH_BLOCK_BYTES or block[: len(FLASH_MAGIC)] != FLASH_MAGIC:
        return None
    length = int.from_bytes(block[8:12], "little")
    checksum = int.from_bytes(block[12:16], "little")
    if length < 1 or length > FLASH_MAX_TOKEN_BYTES:
        return None
    end = FLASH_HEADER_BYTES + length
    if end > len(block):
        return None
    payload = block[FLASH_HEADER_BYTES:end]
    if any(block[end:]):
        return None
    if _fnv1a(payload) != checksum:
        return None
    try:
        return validate_token(payload.decode("ascii"))
    except (UnicodeDecodeError, ValueError):
        return None


def read_flash_block(device: str | None = None) -> bytes | None:
    """Read the staging block from the last 4 KiB of the env partition."""
    device = device or flash_device()
    try:
        with open(device, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            if size < FLASH_BLOCK_BYTES:
                return None
            handle.seek(size - FLASH_BLOCK_BYTES)
            block = handle.read(FLASH_BLOCK_BYTES)
    except FileNotFoundError:
        return None
    return block if len(block) == FLASH_BLOCK_BYTES else None


def write_flash_block(block: bytes, device: str | None = None) -> None:
    """Write the staging block at the last 4 KiB of the env partition."""
    if len(block) != FLASH_BLOCK_BYTES:
        raise ValueError("the flash staging block must be 4096 bytes")
    device = device or flash_device()
    with open(device, "r+b", buffering=0) as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        if size < FLASH_BLOCK_BYTES:
            raise OSError("the flash staging device is smaller than 4096 bytes")
        handle.seek(size - FLASH_BLOCK_BYTES)
        handle.write(block)
        os.fsync(handle.fileno())


def clear_flash_block(device: str | None = None) -> None:
    """Erase the staged block so the token does not stay in the env partition."""
    write_flash_block(b"\0" * FLASH_BLOCK_BYTES, device)


def import_flash_token(
    directory: Path | None = None,
    device: str | None = None,
    wait_s: float | None = None,
) -> str:
    """Save a token staged by the web flasher, then erase the staging block."""
    device = device or flash_device()
    wait = flash_import_wait() if wait_s is None else max(0.0, float(wait_s))
    deadline = time.monotonic() + wait
    while not os.path.exists(device):
        if time.monotonic() >= deadline:
            raise FileNotFoundError(
                f"flash staging device {device} is not available"
            )
        time.sleep(0.1)
    block = read_flash_block(device)
    if block is None or block[: len(FLASH_MAGIC)] != FLASH_MAGIC:
        return "missing"
    token = decode_token_block(block)
    if token is None:
        raise ValueError("the flash-staged SDK token block is damaged")
    # Erase first so a failed save cannot leave a stale block that overwrites a
    # later manual token on every boot.  Restore the block if the save fails.
    clear_flash_block(device)
    try:
        save_token(token, directory)
    except BaseException:
        try:
            write_flash_block(block, device)
        except OSError:
            pass
        raise
    return "imported"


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
    group.add_argument(
        "--import-flash-token",
        action="store_true",
        help="import a token staged by the web flasher, then erase the staging block",
    )
    parser.add_argument("--show", action="store_true", help="show token and pairing status")
    args = parser.parse_args(argv)
    directory = state_dir()

    if args.import_flash_token:
        try:
            result = import_flash_token(directory, wait_s=flash_import_wait())
        except OSError as exc:
            print(f"Could not import the flash-staged SDK token: {exc}", file=sys.stderr)
            return 1
        except ValueError as exc:
            print(f"Flash-staged SDK token not imported: {exc}", file=sys.stderr)
            return 2
        if result == "imported":
            print(f"SDK token imported to {directory / 'sdk_token'} (readable only by root).")
        else:
            print("No flash-staged SDK token found.")
        return 0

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
