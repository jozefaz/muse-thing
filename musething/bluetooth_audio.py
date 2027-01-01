"""Bluetooth A2DP speaker discovery and connection for Muse Thing.

Muse Thing sends reply PCM to a Bluetooth speaker or headphones.  The image
runs BlueALSA, which exposes a connected A2DP sink as an ALSA PCM named
``bluealsa:DEV=AA:BB:CC:DD:EE:FF,PROFILE=a2dp``.  This module talks to BlueZ
over the system D-Bus to list audio outputs, scan, pair, trust, and connect
them, forget paired speakers, and stop scans.  Pairing uses a short-lived
NoInputNoOutput agent for Just Works speakers.  The daemon keeps captions on
screen if Bluetooth is missing or a speaker fails.
"""

from __future__ import annotations

import logging
import re
import threading
import time

log = logging.getLogger("musething.bluetooth")

A2DP_SINK_UUID = "0000110b-0000-1000-8000-00805f9b34fb"
_MAC_RE = re.compile(r"^[0-9A-F]{2}(?::[0-9A-F]{2}){5}$")
_SERVICE_ERRORS = (
    "org.freedesktop.DBus.Error.ServiceUnknown",
    "org.freedesktop.DBus.Error.NameHasNoOwner",
    "org.freedesktop.DBus.Error.NoServer",
    "org.freedesktop.DBus.Error.Disconnected",
)


class BluetoothAudioError(Exception):
    """A Bluetooth audio action failed with a short user-facing reason."""


class BluetoothUnavailable(BluetoothAudioError):
    """Bluetooth or BlueZ is missing, so no Bluetooth action can run."""


# ---------------------------------------------------------------------------
# Output identifiers and ALSA PCM names
# ---------------------------------------------------------------------------


def normalize_mac(value: object) -> str | None:
    """Return an uppercase AA:BB:CC:DD:EE:FF address, or None."""
    if not isinstance(value, str):
        return None
    text = value.strip().upper()
    return text if _MAC_RE.fullmatch(text) else None


def bluetooth_output_id(mac: object) -> str:
    """Stable settings id for a Bluetooth audio output."""
    clean = normalize_mac(mac)
    if clean is None:
        raise ValueError("invalid Bluetooth address")
    return f"bt:{clean}"


def mac_from_output_id(value: object) -> str | None:
    """Extract the MAC address from a ``bt:`` output id."""
    if not isinstance(value, str) or not value.startswith("bt:"):
        return None
    return normalize_mac(value[3:])


def is_bluetooth_output(value: object) -> bool:
    return mac_from_output_id(value) is not None


def bluealsa_device(mac: object) -> str:
    """ALSA PCM name for BlueALSA playback to this A2DP sink."""
    clean = normalize_mac(mac)
    if clean is None:
        raise ValueError("invalid Bluetooth address")
    return f"bluealsa:DEV={clean},PROFILE=a2dp"


# ---------------------------------------------------------------------------
# BlueZ device properties (pure helpers)
# ---------------------------------------------------------------------------


def device_from_properties(path: object, props: dict) -> dict | None:
    """Normalize one BlueZ Device1 property map."""
    mac = normalize_mac(props.get("Address"))
    if mac is None:
        return None
    raw_uuids = props.get("UUIDs") or ()
    if isinstance(raw_uuids, str):
        raw_uuids = (raw_uuids,)
    uuids = sorted({str(uuid).lower() for uuid in raw_uuids})
    try:
        class_value = int(props.get("Class", 0) or 0)
    except (TypeError, ValueError):
        class_value = 0
    icon = str(props.get("Icon") or "").strip().lower()
    raw_name = props.get("Alias") or props.get("Name") or mac
    name = str(raw_name).strip() or mac
    return {
        "mac": mac,
        "name": name,
        "path": str(path),
        "paired": bool(props.get("Paired", False)),
        "trusted": bool(props.get("Trusted", False)),
        "connected": bool(props.get("Connected", False)),
        "uuids": uuids,
        "audio_sink": A2DP_SINK_UUID in uuids,
        "audio_class": ((class_value >> 8) & 0x1F) == 0x04,
        "icon": icon,
    }


def is_audio_output(info: dict) -> bool:
    """True when a data set can act as an A2DP audio output.

    Prefer the Audio Sink UUID.  Newly scanned speakers may not publish their
    UUIDs yet, so fall back to the Bluetooth audio device class or icon.
    """
    icon = str(info.get("icon") or "").lower()
    return bool(
        info.get("audio_sink")
        or info.get("audio_class")
        or icon.startswith("audio-")
    )


def audio_output_devices(devices: list[dict]) -> list[dict]:
    """Filter BlueZ devices to Bluetooth audio outputs and sort them."""
    outputs: list[dict] = []
    for info in devices:
        if not is_audio_output(info):
            continue
        mac = info["mac"]
        outputs.append({
            "id": bluetooth_output_id(mac),
            "mac": mac,
            "name": info["name"],
            "label": f"{info['name']} (Bluetooth)",
            "kind": "bluetooth",
            "paired": bool(info["paired"]),
            "trusted": bool(info["trusted"]),
            "connected": bool(info["connected"]),
        })
    outputs.sort(key=lambda d: (not d["connected"], not d["paired"], d["name"].lower()))
    return outputs


def paired_non_audio_count(devices: list[dict]) -> int:
    """Count paired devices that are not A2DP outputs, such as a phone."""
    return sum(
        1 for info in devices
        if info.get("paired") and not is_audio_output(info)
    )


# ---------------------------------------------------------------------------
# BlueZ D-Bus backend
# ---------------------------------------------------------------------------


class BlueZBackend:
    """Small BlueZ client using the system D-Bus and a short-lived agent."""

    BLUEZ = "org.bluez"
    OM_IFACE = "org.freedesktop.DBus.ObjectManager"
    PROPS_IFACE = "org.freedesktop.DBus.Properties"
    ADAPTER_IFACE = "org.bluez.Adapter1"
    DEVICE_IFACE = "org.bluez.Device1"
    AGENT_MANAGER_IFACE = "org.bluez.AgentManager1"
    AGENT_IFACE = "org.bluez.Agent1"
    AGENT_PATH = "/org/musething/bluetooth_agent"

    def __init__(self) -> None:
        self._init_lock = threading.Lock()
        self._pair_lock = threading.Lock()
        self._dbus = None
        self._GLib = None
        self._bus = None
        self._object_manager = None
        self._loop = None
        self._loop_thread: threading.Thread | None = None

    # -- setup ---------------------------------------------------------------
    def _ensure_bus(self) -> None:
        if self._bus is not None:
            return
        with self._init_lock:
            if self._bus is not None:
                return
            try:
                import dbus
                import dbus.mainloop.glib
                import dbus.service
                from gi.repository import GLib
            except Exception as exc:
                raise BluetoothUnavailable(
                    "Bluetooth control is missing (python3-dbus and PyGObject are needed)."
                ) from exc
            try:
                dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
                bus = dbus.SystemBus()
            except Exception as exc:
                raise BluetoothUnavailable(
                    "Bluetooth service (D-Bus) is not available."
                ) from exc
            self._dbus = dbus
            self._GLib = GLib
            self._bus = bus
            self._object_manager = dbus.Interface(
                bus.get_object(self.BLUEZ, "/"), self.OM_IFACE
            )

    def _ensure_loop(self) -> None:
        if self._loop is not None:
            return
        loop = self._GLib.MainLoop()
        thread = threading.Thread(
            target=loop.run, name="musething-bluez-loop", daemon=True
        )
        self._loop = loop
        self._loop_thread = thread
        thread.start()

    # -- error helpers -------------------------------------------------------
    @staticmethod
    def _error_name(exc: Exception) -> str:
        try:
            return str(exc.get_dbus_name() or "")
        except Exception:
            return ""

    def _wrap(self, action: str, exc: Exception) -> BluetoothAudioError:
        name = self._error_name(exc)
        if name in _SERVICE_ERRORS:
            return BluetoothUnavailable(
                "Bluetooth service is not running. Try again after Bluetooth starts."
            )
        if action == "pair":
            if name.startswith("org.bluez.Error.Authentication") or name in (
                "org.bluez.Error.Canceled",
                "org.bluez.Error.ConnectionAttemptFailed",
            ):
                return BluetoothAudioError(
                    "Pairing failed. Put the speaker in pairing mode, keep it nearby, and try again."
                )
            return BluetoothAudioError(
                "Pairing failed. Make sure the speaker is in pairing mode and try again."
            )
        if action == "trust":
            return BluetoothAudioError(
                "Could not save the speaker as trusted. Try again."
            )
        if action == "connect":
            if name == "org.bluez.Error.NotReady":
                return BluetoothAudioError("Bluetooth is not ready yet. Try again in a moment.")
            if name == "org.bluez.Error.InProgress":
                return BluetoothAudioError("The speaker is already connecting. Try again in a moment.")
            if name == "org.bluez.Error.Failed":
                return BluetoothAudioError(
                    "Could not connect to the speaker. Make sure it is on and nearby."
                )
            return BluetoothAudioError(
                "Could not connect to the speaker. Make sure it is on and nearby."
            )
        if action == "disconnect":
            if name == "org.bluez.Error.NotReady":
                return BluetoothAudioError("Bluetooth is not ready yet. Try again in a moment.")
            if name == "org.bluez.Error.Failed":
                return BluetoothAudioError(
                    "Could not disconnect from the speaker. Make sure it is not in use and try again."
                )
            return BluetoothAudioError(
                "Could not disconnect from the speaker. Try again in a moment."
            )
        if action == "forget":
            if name == "org.bluez.Error.NotReady":
                return BluetoothAudioError("Bluetooth is not ready yet. Try again in a moment.")
            return BluetoothAudioError(
                "Could not forget the speaker. Try again in a moment."
            )
        if action == "discover":
            if name == "org.bluez.Error.NotReady":
                return BluetoothAudioError("Bluetooth is not ready yet. Try again in a moment.")
            return BluetoothAudioError(
                "Could not scan for Bluetooth speakers. Make sure Bluetooth is on."
            )
        if action == "power":
            if name == "org.bluez.Error.NotReady":
                return BluetoothAudioError("Bluetooth is not ready yet. Try again in a moment.")
            return BluetoothAudioError("Could not turn on Bluetooth. Try again.")
        return BluetoothAudioError(
            f"Bluetooth action failed ({name or type(exc).__name__})."
        )

    # -- BlueZ queries -------------------------------------------------------
    def _managed_objects(self) -> dict:
        self._ensure_bus()
        try:
            return self._object_manager.GetManagedObjects(timeout=5)
        except Exception as exc:
            if self._error_name(exc) in _SERVICE_ERRORS:
                raise BluetoothUnavailable(
                    "Bluetooth service (bluez) is not running."
                ) from exc
            raise self._wrap("list", exc) from exc

    def _find_adapter(self, objects: dict) -> tuple[str, dict]:
        for path, interfaces in objects.items():
            if self.ADAPTER_IFACE in interfaces:
                return str(path), interfaces[self.ADAPTER_IFACE]
        raise BluetoothUnavailable("No Bluetooth adapter was found.")

    def _find_device(self, objects: dict, mac: str) -> tuple[str, dict] | None:
        for path, interfaces in objects.items():
            props = interfaces.get(self.DEVICE_IFACE)
            if not props:
                continue
            if normalize_mac(props.get("Address")) == mac:
                return str(path), props
        return None

    def _props_interface(self, path: str):
        return self._dbus.Interface(
            self._bus.get_object(self.BLUEZ, path), self.PROPS_IFACE
        )

    def _device_interface(self, path: str):
        return self._dbus.Interface(
            self._bus.get_object(self.BLUEZ, path), self.DEVICE_IFACE
        )

    def _ensure_powered(self, adapter_path: str, props: dict) -> None:
        if bool(props.get("Powered", False)):
            return
        try:
            self._props_interface(adapter_path).Set(
                self.ADAPTER_IFACE,
                "Powered",
                self._dbus.Boolean(True),
                timeout=8,
            )
        except Exception as exc:
            raise self._wrap("power", exc) from exc

    # -- public operations ---------------------------------------------------
    def list_devices(self) -> list[dict]:
        objects = self._managed_objects()
        self._find_adapter(objects)  # require a live controller
        devices = []
        for path, interfaces in objects.items():
            props = interfaces.get(self.DEVICE_IFACE)
            if not props:
                continue
            info = device_from_properties(path, props)
            if info is not None:
                devices.append(info)
        return devices

    def start_discovery(self) -> None:
        objects = self._managed_objects()
        adapter_path, props = self._find_adapter(objects)
        self._ensure_powered(adapter_path, props)
        adapter = self._dbus.Interface(
            self._bus.get_object(self.BLUEZ, adapter_path), self.ADAPTER_IFACE
        )
        try:
            adapter.StartDiscovery(timeout=8)
        except Exception as exc:
            if self._error_name(exc) == "org.bluez.Error.InProgress":
                return
            raise self._wrap("discover", exc) from exc

    def stop_discovery(self) -> None:
        objects = self._managed_objects()
        adapter_path, _props = self._find_adapter(objects)
        adapter = self._dbus.Interface(
            self._bus.get_object(self.BLUEZ, adapter_path), self.ADAPTER_IFACE
        )
        try:
            adapter.StopDiscovery(timeout=5)
        except Exception as exc:
            log.debug("could not stop Bluetooth discovery: %s", exc)

    def pair(self, mac: object) -> None:
        clean = normalize_mac(mac)
        if clean is None:
            raise BluetoothAudioError("That is not a valid Bluetooth address.")
        with self._pair_lock:
            objects = self._managed_objects()
            adapter_path, adapter_props = self._find_adapter(objects)
            self._ensure_powered(adapter_path, adapter_props)
            found = self._find_device(objects, clean)
            if found is None:
                raise BluetoothAudioError(
                    "The speaker is not in the Bluetooth list. Scan again."
                )
            device_path, device_props = found
            if bool(device_props.get("Paired", False)):
                return
            self._ensure_loop()
            dbus = self._dbus
            agent_iface = self.AGENT_IFACE
            target = device_path
            manager = dbus.Interface(
                self._bus.get_object(self.BLUEZ, "/org/bluez"),
                self.AGENT_MANAGER_IFACE,
            )

            class Agent(dbus.service.Object):
                def _allowed(self, device):
                    if str(device) != target:
                        raise dbus.exceptions.DBusException(
                            "Rejected", name="org.bluez.Error.Rejected"
                        )

                @dbus.service.method(agent_iface, in_signature="", out_signature="")
                def Release(self):
                    pass

                @dbus.service.method(agent_iface, in_signature="o", out_signature="s")
                def RequestPinCode(self, device):
                    self._allowed(device)
                    return "0000"

                @dbus.service.method(agent_iface, in_signature="os", out_signature="")
                def DisplayPinCode(self, device, pincode):
                    self._allowed(device)

                @dbus.service.method(agent_iface, in_signature="o", out_signature="u")
                def RequestPasskey(self, device):
                    self._allowed(device)
                    return dbus.UInt32(0)

                @dbus.service.method(agent_iface, in_signature="ouq", out_signature="")
                def DisplayPasskey(self, device, passkey, entered):
                    self._allowed(device)

                @dbus.service.method(agent_iface, in_signature="ou", out_signature="")
                def RequestConfirmation(self, device, passkey):
                    self._allowed(device)

                @dbus.service.method(agent_iface, in_signature="o", out_signature="")
                def RequestAuthorization(self, device):
                    self._allowed(device)

                @dbus.service.method(agent_iface, in_signature="os", out_signature="")
                def AuthorizeService(self, device, uuid):
                    self._allowed(device)

                @dbus.service.method(agent_iface, in_signature="", out_signature="")
                def Cancel(self):
                    pass

            agent = None
            registered = False
            try:
                agent = Agent(self._bus, self.AGENT_PATH)
                try:
                    manager.RegisterAgent(self.AGENT_PATH, "NoInputNoOutput", timeout=5)
                    registered = True
                except Exception as exc:
                    if self._error_name(exc) != "org.bluez.Error.AlreadyExists":
                        raise
                    try:
                        manager.UnregisterAgent(self.AGENT_PATH, timeout=5)
                    except Exception:
                        pass
                    manager.RegisterAgent(self.AGENT_PATH, "NoInputNoOutput", timeout=5)
                    registered = True
                try:
                    manager.RequestDefaultAgent(self.AGENT_PATH, timeout=5)
                except Exception as exc:
                    # The agent is still used for Pair calls from this process.
                    log.debug("could not request default Bluetooth agent: %s", exc)
                try:
                    self._device_interface(device_path).Pair(timeout=30)
                except Exception as exc:
                    if self._error_name(exc) != "org.bluez.Error.AlreadyExists":
                        raise
            except BluetoothAudioError:
                raise
            except Exception as exc:
                raise self._wrap("pair", exc) from exc
            finally:
                if registered:
                    try:
                        manager.UnregisterAgent(self.AGENT_PATH, timeout=5)
                    except Exception as exc:
                        log.debug("could not unregister Bluetooth agent: %s", exc)
                if agent is not None:
                    try:
                        agent.remove_from_connection()
                    except Exception:
                        pass

    def trust(self, mac: object) -> None:
        clean = normalize_mac(mac)
        if clean is None:
            raise BluetoothAudioError("That is not a valid Bluetooth address.")
        objects = self._managed_objects()
        found = self._find_device(objects, clean)
        if found is None:
            raise BluetoothAudioError(
                "The speaker is not in the Bluetooth list. Scan again."
            )
        device_path, props = found
        if bool(props.get("Trusted", False)):
            return
        try:
            self._props_interface(device_path).Set(
                self.DEVICE_IFACE,
                "Trusted",
                self._dbus.Boolean(True),
                timeout=5,
            )
        except Exception as exc:
            if self._error_name(exc) in _SERVICE_ERRORS:
                raise BluetoothUnavailable(
                    "Bluetooth service is not running. Try again after Bluetooth starts."
                ) from exc
            raise self._wrap("trust", exc) from exc

    def connect(self, mac: object) -> None:
        clean = normalize_mac(mac)
        if clean is None:
            raise BluetoothAudioError("That is not a valid Bluetooth address.")
        objects = self._managed_objects()
        adapter_path, adapter_props = self._find_adapter(objects)
        self._ensure_powered(adapter_path, adapter_props)
        found = self._find_device(objects, clean)
        if found is None:
            raise BluetoothAudioError(
                "The speaker is not in the Bluetooth list. Scan again."
            )
        device_path, props = found
        if bool(props.get("Connected", False)):
            return
        try:
            self._device_interface(device_path).Connect(timeout=25)
        except Exception as exc:
            name = self._error_name(exc)
            if name == "org.bluez.Error.AlreadyConnected":
                return
            if name in _SERVICE_ERRORS:
                raise BluetoothUnavailable(
                    "Bluetooth service is not running. Try again after Bluetooth starts."
                ) from exc
            raise self._wrap("connect", exc) from exc

    def disconnect(self, mac: object) -> None:
        clean = normalize_mac(mac)
        if clean is None:
            raise BluetoothAudioError("That is not a valid Bluetooth address.")
        objects = self._managed_objects()
        found = self._find_device(objects, clean)
        if found is None:
            raise BluetoothAudioError(
                "The speaker is not in the Bluetooth list. Scan again."
            )
        device_path, props = found
        if not bool(props.get("Connected", False)):
            return
        try:
            self._device_interface(device_path).Disconnect(timeout=10)
        except Exception as exc:
            name = self._error_name(exc)
            if name in (
                "org.bluez.Error.NotConnected",
                "org.bluez.Error.AlreadyDisconnected",
            ):
                return
            if name in _SERVICE_ERRORS:
                raise BluetoothUnavailable(
                    "Bluetooth service is not running. Try again after Bluetooth starts."
                ) from exc
            raise self._wrap("disconnect", exc) from exc

    def forget(self, mac: object) -> None:
        clean = normalize_mac(mac)
        if clean is None:
            raise BluetoothAudioError("That is not a valid Bluetooth address.")
        objects = self._managed_objects()
        adapter_path, _props = self._find_adapter(objects)
        found = self._find_device(objects, clean)
        if found is None:
            return
        device_path, _device_props = found
        adapter = self._dbus.Interface(
            self._bus.get_object(self.BLUEZ, adapter_path), self.ADAPTER_IFACE
        )
        try:
            adapter.RemoveDevice(self._dbus.ObjectPath(device_path), timeout=10)
        except Exception as exc:
            name = self._error_name(exc)
            if name == "org.bluez.Error.DoesNotExist":
                return
            if name in _SERVICE_ERRORS:
                raise BluetoothUnavailable(
                    "Bluetooth service is not running. Try again after Bluetooth starts."
                ) from exc
            raise self._wrap("forget", exc) from exc


# ---------------------------------------------------------------------------
# Background controller and UI snapshot
# ---------------------------------------------------------------------------


class BluetoothAudioController:
    """Runs Bluetooth audio work in worker threads and tracks public state."""

    def __init__(
        self,
        loop,
        on_change,
        *,
        sim: bool = False,
        backend=None,
        on_connected=None,
        on_disconnected=None,
        on_forgotten=None,
        scan_seconds: float = 8.0,
        connect_timeout_s: float = 4.0,
        connect_poll_s: float = 0.3,
    ) -> None:
        self.loop = loop
        self.on_change = on_change
        self.on_connected = on_connected
        self.on_disconnected = on_disconnected
        self.on_forgotten = on_forgotten
        self.sim = bool(sim)
        self.scan_seconds = float(scan_seconds)
        self.connect_timeout_s = float(connect_timeout_s)
        self.connect_poll_s = float(connect_poll_s)
        if self.sim:
            self.backend = None
        else:
            self.backend = backend if backend is not None else BlueZBackend()
        self._available = False
        self._problem = (
            "Simulator mode: Bluetooth audio is not available." if self.sim else None
        )
        self._devices: list[dict] = []
        self._other_paired = 0
        self._scan_cancel = threading.Event()
        self._busy = False
        self._scanning = False
        self._refreshing = False
        self._action: str | None = None
        self._pending_mac: str | None = None
        self._error: str | None = None
        self._last_message: str | None = None

    # -- helpers -------------------------------------------------------------
    def _schedule(self, func, *args) -> None:
        if self.loop.is_closed():
            return
        try:
            self.loop.call_soon_threadsafe(func, *args)
        except RuntimeError:
            pass

    def _changed(self) -> None:
        try:
            self.on_change()
        except Exception:
            log.exception("Bluetooth change callback raised")

    def snapshot(self) -> dict:
        return {
            "available": self._available,
            "problem": self._problem,
            "scanning": self._scanning,
            "busy": self._busy,
            "action": self._action,
            "pending_mac": self._pending_mac,
            "devices": [dict(device) for device in self._devices],
            "other_paired": self._other_paired,
            "error": self._error,
            "last_message": self._last_message,
            "simulated": self.sim,
        }

    def is_busy(self) -> bool:
        return self._busy or self._scanning

    @property
    def refreshing(self) -> bool:
        return self._refreshing

    def is_connecting(self) -> bool:
        return self._busy and self._action in ("connect", "disconnect", "forget")

    # -- passive refresh -----------------------------------------------------
    def refresh(self) -> bool:
        if self.sim or self.backend is None:
            return False
        if self._busy or self._scanning or self._refreshing:
            return False
        self._refreshing = True
        threading.Thread(
            target=self._refresh_worker, name="musething-bt-refresh", daemon=True
        ).start()
        return True

    def _list_outputs(self) -> list[dict]:
        return self._load_outputs()[0]

    def _load_outputs(self) -> tuple[list[dict], int]:
        devices = self.backend.list_devices()
        return audio_output_devices(devices), paired_non_audio_count(devices)

    def _list_outputs_safe(self) -> list[dict] | None:
        if self.backend is None:
            return None
        try:
            return self._list_outputs()
        except Exception:
            return None

    def _refresh_worker(self) -> None:
        try:
            outputs, other_paired = self._load_outputs()
            result = {
                "devices": [dict(d) for d in outputs],
                "other_paired": other_paired,
            }
        except BluetoothUnavailable as exc:
            result = {"devices": [], "error": str(exc), "unavailable": True}
        except BluetoothAudioError as exc:
            result = {"devices": [], "error": str(exc), "unavailable": False}
        except Exception as exc:
            log.exception("Bluetooth refresh failed")
            result = {
                "devices": [],
                "error": f"Could not read Bluetooth audio ({type(exc).__name__}).",
                "unavailable": False,
            }
        self._schedule(self._refresh_done, result)

    def _refresh_done(self, result: dict) -> None:
        self._refreshing = False
        before = (
            self._available,
            self._problem,
            self._devices,
            self._other_paired,
        )
        if result.get("error"):
            self._available = False
            self._problem = result["error"]
            self._devices = []
            self._other_paired = 0
        else:
            self._available = True
            self._problem = None
            self._devices = result.get("devices", [])
            self._other_paired = int(result.get("other_paired", 0))
        after = (self._available, self._problem, self._devices, self._other_paired)
        if before != after:
            self._changed()

    # -- scan ----------------------------------------------------------------
    def start_scan(self) -> tuple[bool, str | None]:
        if self.sim or self.backend is None:
            return False, "Bluetooth audio is simulated in demo mode."
        if self._busy or self._scanning or self._refreshing:
            return False, "Bluetooth is busy. Wait for the current action to finish."
        self._scan_cancel.clear()
        self._busy = True
        self._scanning = True
        self._action = "scan"
        self._pending_mac = None
        self._error = None
        self._last_message = "Scanning for Bluetooth speakers…"
        threading.Thread(
            target=self._scan_worker, name="musething-bt-scan", daemon=True
        ).start()
        return True, None

    def stop_scan(self) -> tuple[bool, str | None]:
        if self.sim or self.backend is None:
            return False, "Bluetooth audio is simulated in demo mode."
        if not self._scanning:
            return False, "No Bluetooth scan is running."
        if self._scan_cancel.is_set():
            return False, "The Bluetooth scan is already stopping."
        self._scan_cancel.set()
        self._last_message = "Stopping Bluetooth scan…"
        self._changed()
        return True, None

    def _scan_worker(self) -> None:
        problem: str | None = None
        unavailable = False
        outputs: list[dict] | None = None
        other_paired = 0
        cancelled = False
        try:
            self.backend.start_discovery()
            try:
                if self.scan_seconds > 0:
                    cancelled = self._scan_cancel.wait(self.scan_seconds)
            finally:
                try:
                    self.backend.stop_discovery()
                except Exception:
                    pass
            outputs, other_paired = self._load_outputs()
        except BluetoothUnavailable as exc:
            problem = str(exc)
            unavailable = True
        except BluetoothAudioError as exc:
            problem = str(exc)
        except Exception as exc:
            log.exception("Bluetooth scan failed")
            problem = f"Bluetooth scan failed ({type(exc).__name__})."
        self._schedule(
            self._scan_done, outputs, problem, unavailable, other_paired, cancelled
        )

    def _scan_done(
        self,
        devices: list[dict] | None,
        error: str | None,
        unavailable: bool,
        other_paired: int = 0,
        cancelled: bool = False,
    ) -> None:
        self._scan_cancel.clear()
        self._busy = False
        self._scanning = False
        self._action = None
        self._pending_mac = None
        if error:
            self._error = error
            self._last_message = None
            if unavailable:
                self._available = False
                self._problem = error
                self._devices = []
                self._other_paired = 0
        else:
            self._available = True
            self._problem = None
            self._error = None
            self._devices = list(devices or [])
            self._other_paired = int(other_paired)
            count = len(self._devices)
            if cancelled:
                if count == 0:
                    self._last_message = (
                        "Scan stopped. No Bluetooth speakers found yet."
                    )
                elif count == 1:
                    self._last_message = "Scan stopped. Found 1 Bluetooth speaker."
                else:
                    self._last_message = (
                        f"Scan stopped. Found {count} Bluetooth speakers."
                    )
            elif count == 0:
                self._last_message = (
                    "No Bluetooth speakers found. Put the speaker in pairing mode and try again."
                )
            elif count == 1:
                self._last_message = "Scan finished. Found 1 Bluetooth speaker."
            else:
                self._last_message = f"Scan finished. Found {count} Bluetooth speakers."
        self._changed()

    # -- connect / pair ------------------------------------------------------
    def connect(self, mac: object) -> tuple[bool, str | None]:
        clean = normalize_mac(mac)
        if clean is None:
            return False, "That is not a valid Bluetooth address."
        if self.sim or self.backend is None:
            return False, "Bluetooth audio is simulated in demo mode."
        if self._busy or self._scanning or self._refreshing:
            return False, "Bluetooth is busy. Wait for the current action to finish."
        self._busy = True
        self._action = "connect"
        self._pending_mac = clean
        self._error = None
        known = next((d for d in self._devices if d["mac"] == clean), None)
        label = known["name"] if known else clean
        self._last_message = f"Connecting to {label}…"
        threading.Thread(
            target=self._connect_worker,
            args=(clean,),
            name="musething-bt-connect",
            daemon=True,
        ).start()
        return True, None

    def _connect_worker(self, mac: str) -> None:
        error: str | None = None
        unavailable = False
        result: dict | None = None
        try:
            devices = self.backend.list_devices()
            info = next((d for d in devices if d["mac"] == mac), None)
            if info is None:
                raise BluetoothAudioError(
                    "That speaker is no longer in the Bluetooth list. Scan again."
                )
            if not info["paired"]:
                self.backend.pair(mac)
                devices = self.backend.list_devices()
                updated = next((d for d in devices if d["mac"] == mac), None)
                if updated is not None:
                    info = updated
            if not info["trusted"]:
                self.backend.trust(mac)
            if not info["connected"]:
                self.backend.connect(mac)
                deadline = time.monotonic() + self.connect_timeout_s
                while True:
                    devices = self.backend.list_devices()
                    info = next((d for d in devices if d["mac"] == mac), None)
                    if info and info["connected"]:
                        break
                    if time.monotonic() >= deadline:
                        raise BluetoothAudioError(
                            "The speaker did not connect. Make sure it is on and nearby, then try again."
                        )
                    time.sleep(self.connect_poll_s)
            fresh = self.backend.list_devices()
            fresh_info = next((d for d in fresh if d["mac"] == mac), None) or info
            name = fresh_info["name"]
            result = {
                "ok": True,
                "mac": mac,
                "name": name,
                "devices": audio_output_devices(fresh),
                "other_paired": paired_non_audio_count(fresh),
                "message": f"Connected to {name}.",
            }
        except BluetoothUnavailable as exc:
            error = str(exc)
            unavailable = True
        except BluetoothAudioError as exc:
            error = str(exc)
        except Exception as exc:
            log.exception("Bluetooth connect failed")
            error = f"Bluetooth speaker setup failed ({type(exc).__name__})."
        if result is None:
            result = {
                "ok": False,
                "mac": mac,
                "error": error or "Bluetooth connection failed.",
                "unavailable": unavailable,
                "devices": self._list_outputs_safe(),
            }
        self._schedule(self._connect_done, result)

    def _connect_done(self, result: dict) -> None:
        self._busy = False
        self._action = None
        self._pending_mac = None
        devices = result.get("devices")
        if devices is not None:
            self._devices = list(devices)
        if "other_paired" in result:
            self._other_paired = int(result["other_paired"])
        if result.get("ok"):
            self._available = True
            self._problem = None
            self._error = None
            self._last_message = result.get("message")
            if self.on_connected is not None:
                try:
                    self.on_connected(result["mac"], result.get("name") or result["mac"])
                except Exception:
                    log.exception("Bluetooth connected callback raised")
        else:
            if result.get("unavailable"):
                self._available = False
                self._problem = result.get("error")
            self._error = result.get("error") or "Bluetooth connection failed."
            self._last_message = None
        self._changed()

    # -- disconnect ----------------------------------------------------------
    def disconnect(self, mac: object) -> tuple[bool, str | None]:
        clean = normalize_mac(mac)
        if clean is None:
            return False, "That is not a valid Bluetooth address."
        if self.sim or self.backend is None:
            return False, "Bluetooth audio is simulated in demo mode."
        if self._busy or self._scanning or self._refreshing:
            return False, "Bluetooth is busy. Wait for the current action to finish."
        self._busy = True
        self._action = "disconnect"
        self._pending_mac = clean
        self._error = None
        known = next((d for d in self._devices if d["mac"] == clean), None)
        label = known["name"] if known else clean
        self._last_message = f"Disconnecting from {label}…"
        threading.Thread(
            target=self._disconnect_worker,
            args=(clean,),
            name="musething-bt-disconnect",
            daemon=True,
        ).start()
        return True, None

    def _disconnect_worker(self, mac: str) -> None:
        error: str | None = None
        unavailable = False
        result: dict | None = None
        try:
            devices = self.backend.list_devices()
            info = next((d for d in devices if d["mac"] == mac), None)
            if info is None:
                raise BluetoothAudioError(
                    "That speaker is no longer in the Bluetooth list. Scan again."
                )
            name = info["name"]
            if info["connected"]:
                self.backend.disconnect(mac)
                deadline = time.monotonic() + self.connect_timeout_s
                while True:
                    devices = self.backend.list_devices()
                    updated = next((d for d in devices if d["mac"] == mac), None)
                    if updated is None or not updated["connected"]:
                        if updated is not None:
                            name = updated["name"]
                        break
                    if time.monotonic() >= deadline:
                        raise BluetoothAudioError(
                            "The speaker did not disconnect. Try again in a moment."
                        )
                    time.sleep(self.connect_poll_s)
            fresh = self.backend.list_devices()
            fresh_info = next((d for d in fresh if d["mac"] == mac), None) or info
            name = fresh_info["name"]
            result = {
                "ok": True,
                "mac": mac,
                "name": name,
                "devices": audio_output_devices(fresh),
                "other_paired": paired_non_audio_count(fresh),
                "message": f"Disconnected from {name}. Captions stay on.",
            }
        except BluetoothUnavailable as exc:
            error = str(exc)
            unavailable = True
        except BluetoothAudioError as exc:
            error = str(exc)
        except Exception as exc:
            log.exception("Bluetooth disconnect failed")
            error = f"Bluetooth disconnect failed ({type(exc).__name__})."
        if result is None:
            result = {
                "ok": False,
                "mac": mac,
                "error": error or "Bluetooth disconnect failed.",
                "unavailable": unavailable,
                "devices": self._list_outputs_safe(),
            }
        self._schedule(self._disconnect_done, result)

    def _disconnect_done(self, result: dict) -> None:
        self._busy = False
        self._action = None
        self._pending_mac = None
        devices = result.get("devices")
        if devices is not None:
            self._devices = list(devices)
        if "other_paired" in result:
            self._other_paired = int(result["other_paired"])
        if result.get("ok"):
            self._available = True
            self._problem = None
            self._error = None
            self._last_message = result.get("message")
            if self.on_disconnected is not None:
                try:
                    self.on_disconnected(result["mac"], result.get("name") or result["mac"])
                except Exception:
                    log.exception("Bluetooth disconnected callback raised")
        else:
            if result.get("unavailable"):
                self._available = False
                self._problem = result.get("error")
            self._error = result.get("error") or "Bluetooth disconnect failed."
            self._last_message = None
        self._changed()

    # -- forget --------------------------------------------------------------
    def forget(self, mac: object) -> tuple[bool, str | None]:
        clean = normalize_mac(mac)
        if clean is None:
            return False, "That is not a valid Bluetooth address."
        if self.sim or self.backend is None:
            return False, "Bluetooth audio is simulated in demo mode."
        if self._busy or self._scanning or self._refreshing:
            return False, "Bluetooth is busy. Wait for the current action to finish."
        self._busy = True
        self._action = "forget"
        self._pending_mac = clean
        self._error = None
        known = next((d for d in self._devices if d["mac"] == clean), None)
        label = known["name"] if known else clean
        self._last_message = f"Forgetting {label}…"
        threading.Thread(
            target=self._forget_worker,
            args=(clean,),
            name="musething-bt-forget",
            daemon=True,
        ).start()
        return True, None

    def _forget_worker(self, mac: str) -> None:
        error: str | None = None
        unavailable = False
        result: dict | None = None
        try:
            devices = self.backend.list_devices()
            info = next((d for d in devices if d["mac"] == mac), None)
            if info is None:
                raise BluetoothAudioError(
                    "That speaker is no longer in the Bluetooth list. Tap Refresh devices, then try again."
                )
            name = info["name"]
            self.backend.forget(mac)
            fresh = self.backend.list_devices()
            result = {
                "ok": True,
                "mac": mac,
                "name": name,
                "devices": audio_output_devices(fresh),
                "other_paired": paired_non_audio_count(fresh),
                "message": f"Forgot {name}. Captions stay on.",
            }
        except BluetoothUnavailable as exc:
            error = str(exc)
            unavailable = True
        except BluetoothAudioError as exc:
            error = str(exc)
        except Exception as exc:
            log.exception("Bluetooth forget failed")
            error = f"Could not forget the Bluetooth speaker ({type(exc).__name__})."
        if result is None:
            result = {
                "ok": False,
                "mac": mac,
                "error": error or "Could not forget the Bluetooth speaker.",
                "unavailable": unavailable,
                "devices": self._list_outputs_safe(),
            }
        self._schedule(self._forget_done, result)

    def _forget_done(self, result: dict) -> None:
        self._busy = False
        self._action = None
        self._pending_mac = None
        devices = result.get("devices")
        if devices is not None:
            self._devices = list(devices)
        if "other_paired" in result:
            self._other_paired = int(result["other_paired"])
        if result.get("ok"):
            self._available = True
            self._problem = None
            self._error = None
            self._last_message = result.get("message")
            if self.on_forgotten is not None:
                try:
                    self.on_forgotten(result["mac"], result.get("name") or result["mac"])
                except Exception:
                    log.exception("Bluetooth forgotten callback raised")
        else:
            if result.get("unavailable"):
                self._available = False
                self._problem = result.get("error")
            self._error = result.get("error") or "Could not forget the Bluetooth speaker."
            self._last_message = None
        self._changed()
