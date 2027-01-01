"""Device self-check for Muse Thing hardware bring-up.

Run on the device as ``musething-doctor`` or from the repo as
``python3 -m musething.doctor``.

Each check returns one of four statuses:
- ``pass``: the check succeeded.
- ``warn``: something optional is missing or unreadable. Exit stays 0.
- ``fail``: a required runtime check failed. Exit is 1.
- ``skip``: the probe could not inspect the item in this environment.

All hardware and service probes are injectable so tests can run without a
device. Pass ``--json`` for machine-readable output.
"""

from __future__ import annotations

import argparse
import gzip
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .audio import list_playback_devices

IMPORT_NAMES = ("musegadget", "cryptography", "websockets", "dbus", "gi")
REQUIRED_EXECUTABLES = ("aplay", "arecord", "systemctl")
OPTIONAL_EXECUTABLES = ("bluetoothctl",)
REQUIRED_SERVICES = ("musethingd",)
OPTIONAL_SERVICES = ("bluetooth", "bluealsa")
KERNEL_OPTIONS = ("CONFIG_SND_USB_AUDIO", "CONFIG_USB_DWC2_DUAL_ROLE")
INPUT_DEVICES = ("gpio-keys", "rotary")


@dataclass(frozen=True)
class DoctorPaths:
    settings_file: Path = Path("/var/lib/musething/settings.json")
    musegadget_dir: Path = Path("/var/lib/musegadget")
    api_url: str = "http://127.0.0.1:8787/api/health"


def default_paths() -> DoctorPaths:
    state_dir = os.environ.get("MUSETHING_STATE_DIR")
    settings_file = (
        Path(state_dir) / "settings.json"
        if state_dir else DoctorPaths.settings_file
    )
    gadget_dir = os.environ.get("MUSEGADGET_STATE_DIR")
    musegadget_dir = Path(gadget_dir) if gadget_dir else DoctorPaths.musegadget_dir
    api_base = os.environ.get("MUSETHING_URL")
    api_url = (
        api_base.rstrip("/") + "/api/health"
        if api_base else DoctorPaths.api_url
    )
    return DoctorPaths(settings_file=settings_file, musegadget_dir=musegadget_dir, api_url=api_url)


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------
def parse_kernel_config(text: str) -> dict[str, str]:
    """Parse ``CONFIG_X=y`` and ``# CONFIG_X is not set`` lines."""
    config: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        match = re.match(r"^(CONFIG_[A-Za-z0-9_]+)=(.+)$", line)
        if match:
            config[match.group(1)] = match.group(2).strip()
            continue
        disabled = re.match(r"^#\s*(CONFIG_[A-Za-z0-9_]+) is not set$", line)
        if disabled:
            config[disabled.group(1)] = "n"
    return config


def bluealsa_pcms(aplay_list: str) -> list[str]:
    """Return the BlueALSA PCM names from ``aplay -L`` output."""
    return [
        line.strip()
        for line in aplay_list.splitlines()
        if line and not line[0].isspace() and line.lower().startswith("bluealsa")
    ]


# ---------------------------------------------------------------------------
# Default probes (touch real system only when used without overrides)
# ---------------------------------------------------------------------------
def import_available(name: str) -> bool:
    try:
        importlib.import_module(name)
        return True
    except Exception:
        return False


def executable_path(name: str) -> str | None:
    return shutil.which(name)


def service_active(name: str) -> bool | None:
    try:
        result = subprocess.run(
            ["systemctl", "is-active", name],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.returncode == 0


def read_kernel_config() -> dict[str, str] | None:
    sources = [Path("/proc/config.gz"), Path("/boot") / f"config-{os.uname().release}"]
    for path in sources:
        try:
            if path.suffix == ".gz":
                with gzip.open(path, "rt", encoding="utf-8", errors="replace") as handle:
                    return parse_kernel_config(handle.read())
            return parse_kernel_config(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return None


def input_device_names() -> list[str] | None:
    root = Path("/dev/input")
    if not root.is_dir():
        return None
    names: list[str] = []
    for path in sorted(root.glob("event*/device/name")):
        try:
            name = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if name:
            names.append(name)
    return names


def wakeword_library_path() -> str | None:
    override = os.environ.get("MUSE_WAKEWORD_LIBRARY")
    if override:
        candidate = Path(override).expanduser()
        return str(candidate) if candidate.is_file() else None
    candidate = Path(sys.prefix) / "lib" / "musegadget" / "libmuse_wakeword.so"
    return str(candidate) if candidate.is_file() else None


def aplay_list_text() -> str:
    try:
        result = subprocess.run(
            ["aplay", "-L"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def path_mode(path: str | Path) -> int | None:
    try:
        return os.stat(path).st_mode & 0o777
    except OSError:
        return None


def http_health(url: str) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(url, timeout=2.0) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    if not isinstance(data, dict) or not data.get("ok"):
        return False, "health response did not report ok"
    mode = data.get("mode")
    return True, f"ok ({mode})" if mode else "ok"


def default_probes() -> dict:
    return {
        "imports": import_available,
        "executables": executable_path,
        "services": service_active,
        "kernel_config": read_kernel_config,
        "input_names": input_device_names,
        "playback_devices": list_playback_devices,
        "wakeword_library": wakeword_library_path,
        "aplay_list": aplay_list_text,
        "file_mode": path_mode,
        "api_health": http_health,
    }


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------
def _probe_value(probes: dict, key: str, arg=None):
    probe = probes[key]
    if isinstance(probe, dict):
        return probe if arg is None else probe.get(arg)
    if callable(probe):
        try:
            return probe() if arg is None else probe(arg)
        except Exception as exc:
            return exc
    return probe


def _check(check_id: str, name: str, status: str, detail: str, required: bool = True) -> dict:
    return {
        "id": check_id,
        "name": name,
        "status": status,
        "detail": detail,
        "required": required,
    }


def _state_permission_check(check_id: str, name: str, path: Path, mode, expected: int) -> dict:
    expected_text = f"{expected:o}"
    if isinstance(mode, Exception) or mode is None:
        return _check(check_id, name, "warn", f"{path} not created yet", required=False)
    if mode != expected:
        return _check(check_id, name, "fail", f"{path} mode is {mode:o}; expected {expected_text}")
    return _check(check_id, name, "pass", f"{path} mode {expected_text}")


def run_checks(probes: dict | None = None, paths: DoctorPaths | None = None) -> list[dict]:
    merged = {**default_probes(), **(probes or {})}
    paths = paths or default_paths()
    checks: list[dict] = []

    # Python runtime imports.
    missing_imports = []
    for name in IMPORT_NAMES:
        value = _probe_value(merged, "imports", name)
        if value is not True:
            missing_imports.append(name)
    checks.append(_check(
        "python-imports",
        "Python imports",
        "fail" if missing_imports else "pass",
        "missing: " + ", ".join(missing_imports) if missing_imports else ", ".join(IMPORT_NAMES),
    ))

    # Required and optional executables.
    for name in REQUIRED_EXECUTABLES:
        value = _probe_value(merged, "executables", name)
        ok = bool(value)
        checks.append(_check(
            f"exe-{name}",
            f"Executable {name}",
            "pass" if ok else "fail",
            str(value) if ok else "not found on PATH",
        ))
    for name in OPTIONAL_EXECUTABLES:
        value = _probe_value(merged, "executables", name)
        ok = bool(value)
        checks.append(_check(
            f"exe-{name}",
            f"Executable {name}",
            "pass" if ok else "warn",
            str(value) if ok else "not found on PATH; Bluetooth controls unavailable",
            required=False,
        ))

    # systemd services.
    for name in REQUIRED_SERVICES + OPTIONAL_SERVICES:
        required = name in REQUIRED_SERVICES
        value = _probe_value(merged, "services", name)
        if value is None:
            status = "fail" if required else "warn"
            detail = "service status unavailable (systemctl failed)"
        elif value:
            status = "pass"
            detail = "active"
        else:
            status = "fail" if required else "warn"
            detail = "not active; check systemctl status " + name
        checks.append(_check(f"service-{name}", f"Service {name}", status, detail, required))

    # Kernel options for USB DAC and dual-role USB.
    kernel = _probe_value(merged, "kernel_config")
    if isinstance(kernel, Exception) or kernel is None:
        checks.append(_check(
            "kernel-options",
            "Kernel options",
            "warn",
            "kernel config not readable (/proc/config.gz or /boot/config-*)",
            required=False,
        ))
    else:
        missing = [opt for opt in KERNEL_OPTIONS if kernel.get(opt) != "y"]
        checks.append(_check(
            "kernel-options",
            "Kernel options",
            "warn" if missing else "pass",
            "missing: " + ", ".join(missing) if missing else ", ".join(KERNEL_OPTIONS) + "=y",
            required=False,
        ))

    # Input devices.
    names = _probe_value(merged, "input_names")
    if isinstance(names, Exception) or names is None:
        checks.append(_check(
            "input-devices",
            "Input devices",
            "skip",
            "/dev/input is not available",
            required=False,
        ))
    else:
        lower = [str(name).lower() for name in names]
        missing = [
            wanted for wanted in INPUT_DEVICES
            if not any(wanted in name for name in lower)
        ]
        checks.append(_check(
            "input-devices",
            "Input devices",
            "warn" if missing else "pass",
            "missing: " + ", ".join(missing) if missing else ", ".join(names),
            required=False,
        ))

    # ALSA playback devices.
    devices = _probe_value(merged, "playback_devices")
    if isinstance(devices, Exception) or not devices:
        checks.append(_check(
            "alsa-playback",
            "ALSA playback devices",
            "warn",
            "none found; replies use captions only",
            required=False,
        ))
    else:
        labels = [str(d.get("label") or d.get("id") or d) for d in devices]
        checks.append(_check(
            "alsa-playback",
            "ALSA playback devices",
            "pass",
            ", ".join(labels),
        ))

    # Optional native Hey Muse wake-word library.
    wake_lib = _probe_value(merged, "wakeword_library")
    if isinstance(wake_lib, Exception):
        checks.append(_check(
            "wakeword-library",
            "Wake word library",
            "warn",
            f"check failed: {type(wake_lib).__name__}: {wake_lib}",
            required=False,
        ))
    elif wake_lib:
        checks.append(_check(
            "wakeword-library",
            "Wake word library",
            "pass",
            str(wake_lib),
            required=False,
        ))
    else:
        checks.append(_check(
            "wakeword-library",
            "Wake word library",
            "warn",
            "libmuse_wakeword.so not found; Hey Muse wake word unavailable",
            required=False,
        ))

    # BlueALSA PCM exposed by aplay -L.
    aplay_list = _probe_value(merged, "aplay_list")
    if isinstance(aplay_list, Exception):
        aplay_list = ""
    pcm_lines = bluealsa_pcms(str(aplay_list or ""))
    checks.append(_check(
        "bluealsa-pcm",
        "BlueALSA PCM",
        "pass" if pcm_lines else "warn",
        pcm_lines[0] if pcm_lines else "no bluealsa PCM in aplay -L; Bluetooth audio needs BlueALSA",
        required=False,
    ))

    # State directory permissions.
    checks.append(_state_permission_check(
        "state-settings",
        "State settings.json",
        paths.settings_file,
        _probe_value(merged, "file_mode", str(paths.settings_file)),
        0o600,
    ))
    checks.append(_state_permission_check(
        "state-musegadget",
        "State musegadget dir",
        paths.musegadget_dir,
        _probe_value(merged, "file_mode", str(paths.musegadget_dir)),
        0o700,
    ))

    # Daemon API health.
    health = _probe_value(merged, "api_health", paths.api_url)
    if isinstance(health, Exception):
        ok, detail = False, f"{type(health).__name__}: {health}"
    else:
        ok, detail = health
    checks.append(_check(
        "api-health",
        "Daemon API",
        "pass" if ok else "fail",
        f"{paths.api_url}: {detail}" if ok else f"{paths.api_url} unreachable: {detail}",
    ))
    return checks


def format_text(checks: list[dict]) -> str:
    lines = [f"[{item['status'].upper()}] {item['name']}: {item['detail']}" for item in checks]
    counts = {status: 0 for status in ("pass", "warn", "fail", "skip")}
    for item in checks:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    lines.append(
        f"Summary: {counts['pass']} passed, {counts['warn']} warnings, "
        f"{counts['fail']} failed, {counts['skip']} skipped"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None, *, probes: dict | None = None, paths: DoctorPaths | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="musething-doctor",
        description="Check Muse Thing runtime, services, audio, state, and API health.",
    )
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args(argv)
    checks = run_checks(probes=probes, paths=paths)
    failed = any(item["status"] == "fail" for item in checks)
    if args.json:
        print(json.dumps({"ok": not failed, "checks": checks}, indent=2))
    else:
        print(format_text(checks))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
