"""Car Thing physical controls: gpio-keys buttons and the rotary wheel.

The daemon opens the ``gpio-keys`` and ``rotary`` evdev devices and grabs them
with EVIOCGRAB, so Weston and Chromium never see these events.  Touchscreen
input stays with Chromium.  Parsing uses only the standard library.
"""

from __future__ import annotations

import asyncio
import fcntl
import glob
import logging
import os
import select
import struct
import threading
import time

log = logging.getLogger("musething.input")

EV_SYN = 0x00
EV_KEY = 0x01
EV_REL = 0x02

REL_HWHEEL = 0x06

KEY_ESC = 1
KEY_1 = 2
KEY_2 = 3
KEY_3 = 4
KEY_4 = 5
KEY_ENTER = 28
KEY_M = 50

KEY_ACTIONS = {
    KEY_ESC: ("back", 0),
    KEY_1: ("preset", 1),
    KEY_2: ("preset", 2),
    KEY_3: ("preset", 3),
    KEY_4: ("preset", 4),
    KEY_ENTER: ("select", 0),
    KEY_M: ("mute", 0),
}

# struct input_event: struct timeval (two longs) + u16 type + u16 code + s32 value
_LONG_SIZE = struct.calcsize("l")
EVENT_STRUCT = struct.Struct("@llHHi" if _LONG_SIZE == 8 else "@iiHHi")
EVENT_SIZE = EVENT_STRUCT.size


def _ioc(direction: int, kind: str, number: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (ord(kind) << 8) | number


def eviocgname(length: int = 256) -> int:
    return _ioc(2, "E", 0x06, length)  # _IOC_READ, EVIOCGNAME(len)


EVIOCGRAB = _ioc(1, "E", 0x90, 4)  # _IOW('E', 0x90, int)


def parse_input_events(data: bytes):
    """Yield (type, code, value) tuples from raw evdev bytes."""
    usable = len(data) - (len(data) % EVENT_SIZE)
    for offset in range(0, usable, EVENT_SIZE):
        _sec, _usec, ev_type, code, value = EVENT_STRUCT.unpack_from(data, offset)
        yield ev_type, code, value


def decode_input_event(ev_type: int, code: int, value: int) -> dict | None:
    """Turn one evdev event into a daemon input action, or None to ignore."""
    if ev_type == EV_KEY and value in (0, 1):
        # value 1 is key down, value 0 is key up. Repeated key-down events
        # (value 2) are ignored so one physical press is one gesture.
        action = KEY_ACTIONS.get(code)
        if action is None:
            return None
        name, extra = action
        event = {"type": "key", "name": name, "phase": "down" if value == 1 else "up"}
        if extra:
            event["value"] = extra
        return event
    if ev_type == EV_REL and code == REL_HWHEEL and value != 0:
        return {"type": "wheel", "delta": max(-4, min(4, int(value)))}
    return None


def _device_name(fd: int) -> str:
    buf = bytearray(256)
    try:
        fcntl.ioctl(fd, eviocgname(len(buf)), buf)
    except OSError:
        return ""
    return bytes(buf).split(b"\0", 1)[0].decode("utf-8", "replace").strip()


class EvdevInput:
    """Background reader for the two Car Thing control devices."""

    def __init__(self, on_event, loop: asyncio.AbstractEventLoop, device_dir: str = "/dev/input"):
        self.on_event = on_event
        self.loop = loop
        self.device_dir = device_dir
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._devices: dict[str, dict] = {}  # path -> {fd, name, grabbed}
        self._snapshot: list[dict] = []

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="musething-input", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        self._thread = None

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [dict(item) for item in self._snapshot]

    def _publish_snapshot(self) -> None:
        snap = [
            {"path": path, "name": info["name"], "grabbed": info["grabbed"]}
            for path, info in sorted(self._devices.items())
        ]
        with self._lock:
            self._snapshot = snap

    def _scan(self) -> None:
        paths = sorted(glob.glob(os.path.join(self.device_dir, "event*")))
        for path in paths:
            if path in self._devices:
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            name = _device_name(fd)
            lowered = name.lower()
            wanted = "gpio-keys" in lowered or "rotary" in lowered
            if not wanted:
                os.close(fd)
                continue
            grabbed = False
            try:
                fcntl.ioctl(fd, EVIOCGRAB, 1)
                grabbed = True
            except OSError as exc:
                log.warning("could not grab %s (%s): %s", path, name, exc)
            log.info("input device %s: %s (grabbed=%s)", path, name, grabbed)
            self._devices[path] = {"fd": fd, "name": name, "grabbed": grabbed}
        self._publish_snapshot()

    def _drop(self, path: str) -> None:
        info = self._devices.pop(path, None)
        if info is None:
            return
        try:
            os.close(info["fd"])
        except OSError:
            pass
        log.info("input device removed: %s (%s)", path, info["name"])
        self._publish_snapshot()

    def _dispatch(self, action: dict) -> None:
        if self.loop.is_closed():
            return
        try:
            self.loop.call_soon_threadsafe(self.on_event, action)
        except RuntimeError:
            pass

    def _run(self) -> None:
        last_scan = 0.0
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                if now - last_scan >= 1.5:
                    last_scan = now
                    self._scan()
                fds = {info["fd"]: path for path, info in self._devices.items()}
                if not fds:
                    self._stop.wait(0.25)
                    continue
                try:
                    ready, _, _ = select.select(list(fds), [], [], 0.2)
                except (OSError, ValueError):
                    # A descriptor went bad; rescan on the next pass.
                    for path in list(self._devices):
                        self._drop(path)
                    continue
                for fd in ready:
                    path = fds.get(fd)
                    if path is None:
                        continue
                    try:
                        data = os.read(fd, EVENT_SIZE * 64)
                    except BlockingIOError:
                        continue
                    except OSError as exc:
                        log.info("input read failed on %s: %s", path, exc)
                        self._drop(path)
                        continue
                    if not data:
                        self._drop(path)
                        continue
                    for ev_type, code, value in parse_input_events(data):
                        action = decode_input_event(ev_type, code, value)
                        if action is not None:
                            if action.get("type") == "key":
                                action["at"] = round(time.monotonic(), 4)
                            self._dispatch(action)
        finally:
            for path in list(self._devices):
                self._drop(path)
