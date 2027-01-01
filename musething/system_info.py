"""Host and network telemetry for the Muse Thing dashboard."""

from __future__ import annotations

import asyncio
import fcntl
import json
import logging
import os
import platform
import socket
import struct
import time
from pathlib import Path

log = logging.getLogger("musething.system")

SIOCGIFADDR = 0x8915
DEFAULT_BUILD_INFO_PATH = Path("/etc/musething-build.json")
BUILD_INFO_FIELDS = (
    "source",
    "tag",
    "commit",
    "ref",
    "release_set",
    "built_at",
    "workflow_run_url",
)


def read_build_info(path: Path | str | None = None) -> dict:
    """Read the non-secret build identity installed in the image."""
    if path is None:
        path = Path(os.environ.get("MUSETHING_BUILD_INFO", str(DEFAULT_BUILD_INFO_PATH)))
    else:
        path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    info: dict = {}
    if isinstance(data.get("schema"), int) and not isinstance(data.get("schema"), bool):
        info["schema"] = data["schema"]
    for field in BUILD_INFO_FIELDS:
        value = data.get(field)
        if isinstance(value, str) and value.strip():
            info[field] = value.strip()[:500]
    return info


def read_meminfo(text: str | None = None) -> dict:
    if text is None:
        try:
            text = Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return {"total_mb": None, "used_pct": None}
    values: dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        parts = rest.strip().split()
        if parts and parts[0].isdigit():
            values[key] = int(parts[0])  # KiB
    total = values.get("MemTotal")
    available = values.get("MemAvailable")
    if available is None and "MemFree" in values:
        available = values["MemFree"] + values.get("Buffers", 0) + values.get("Cached", 0)
    if not total:
        return {"total_mb": None, "used_pct": None}
    available = min(available or 0, total)
    used_pct = round(100.0 * (total - available) / total, 1)
    return {"total_mb": round(total / 1024.0), "used_pct": used_pct}


def read_temp_c() -> float | None:
    temps: list[float] = []
    for zone in sorted(Path("/sys/class/thermal").glob("thermal_zone*")):
        try:
            raw = (zone / "temp").read_text(encoding="utf-8").strip()
            value = float(raw)
        except (OSError, ValueError):
            continue
        if value > 1000.0:
            value /= 1000.0
        if -40.0 < value < 150.0:
            temps.append(value)
    if not temps:
        return None
    return round(max(temps), 1)


def _read_uptime() -> float | None:
    try:
        return float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return None


def _read_load1() -> float | None:
    try:
        return float(Path("/proc/loadavg").read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return None


def read_system() -> dict:
    mem = read_meminfo()
    model = "Car Thing"
    try:
        compat = Path("/proc/device-tree/compatible").read_bytes().split(b"\0")
        joined = " ".join(part.decode("ascii", "replace") for part in compat if part)
        if "superbird" in joined or "amlogic" in joined:
            model = "Car Thing"
        elif joined:
            model = platform.node() or "Linux"
    except OSError:
        model = "Simulator" if not Path("/proc/device-tree").exists() else "Car Thing"
    return {
        "model": model,
        "temp_c": read_temp_c(),
        "mem_total_mb": mem["total_mb"],
        "mem_used_pct": mem["used_pct"],
        "load1": _read_load1(),
        "uptime_s": _read_uptime(),
        "kernel": platform.release(),
        "python": platform.python_version(),
        "build": read_build_info(),
    }


def parse_default_route(text: str) -> str | None:
    for line in text.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 4:
            continue
        iface, destination, _gateway, flags = fields[0], fields[1], fields[2], fields[3]
        if destination != "00000000":
            continue
        try:
            flag_bits = int(flags, 16)
        except ValueError:
            continue
        if flag_bits & 0x1:  # RTF_UP
            return iface
    return None


def interface_ipv4(iface: str) -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            request = struct.pack("256s", iface.encode("utf-8")[:15])
            reply = fcntl.ioctl(sock.fileno(), SIOCGIFADDR, request)
            return socket.inet_ntoa(reply[20:24])
    except OSError:
        return None


def _probe_online(iface: str | None) -> bool:
    if not iface:
        return False
    try:
        with socket.create_connection(("1.1.1.1", 443), timeout=1.2):
            return True
    except OSError:
        return False


class NetworkMonitor:
    """Periodically reports the default route, its IPv4 address and reachability."""

    def __init__(self, interval_s: float = 8.0) -> None:
        self.interval_s = interval_s
        self._task: asyncio.Task | None = None
        self._state = {
            "online": None,
            "iface": None,
            "ip": None,
            "usb": False,
            "usb_ip": None,
            "checked_at": None,
        }

    def snapshot(self) -> dict:
        return dict(self._state)

    def _probe(self) -> dict:
        iface = None
        try:
            route = Path("/proc/net/route").read_text(encoding="utf-8", errors="replace")
            iface = parse_default_route(route)
        except OSError:
            pass
        ip = interface_ipv4(iface) if iface else None
        usb_ip = interface_ipv4("usb0") or interface_ipv4("usb1")
        online = _probe_online(iface)
        return {
            "online": online,
            "iface": iface,
            "ip": ip or usb_ip,
            "usb": bool(iface and iface.startswith("usb")) or usb_ip is not None,
            "usb_ip": usb_ip,
            "checked_at": time.time(),
        }

    async def _run(self) -> None:
        while True:
            try:
                self._state = await asyncio.to_thread(self._probe)
            except Exception as exc:  # keep the monitor alive
                log.warning("network probe failed: %s", exc)
            await asyncio.sleep(self.interval_s)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="musething-network")

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

