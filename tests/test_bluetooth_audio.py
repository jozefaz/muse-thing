"""Bluetooth audio helpers, BlueZ filtering, and controller tests (no hardware)."""

from __future__ import annotations

import asyncio
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from musething.bluetooth_audio import (  # noqa: E402
    A2DP_SINK_UUID,
    BluetoothAudioController,
    BluetoothAudioError,
    BluetoothUnavailable,
    audio_output_devices,
    bluealsa_device,
    bluetooth_output_id,
    device_from_properties,
    is_audio_output,
    is_bluetooth_output,
    mac_from_output_id,
    normalize_mac,
)

MAC = "AA:BB:CC:DD:EE:FF"
MAC2 = "11:22:33:44:55:66"


def raw_device(
    mac=MAC,
    *,
    name="Living Room",
    paired=False,
    trusted=False,
    connected=False,
    uuids=(A2DP_SINK_UUID,),
    class_value=0x240404,
    icon="audio-card",
):
    return {
        "mac": mac,
        "name": name,
        "path": f"/org/bluez/hci0/dev_{mac.replace(':', '_')}",
        "paired": paired,
        "trusted": trusted,
        "connected": connected,
        "uuids": sorted(u.lower() for u in uuids),
        "audio_sink": A2DP_SINK_UUID in {u.lower() for u in uuids},
        "audio_class": ((class_value >> 8) & 0x1F) == 0x04,
        "icon": icon,
    }


class FakeBackend:
    """Thread-safe stand-in for BlueZBackend."""

    def __init__(self, devices=None, discovered=None):
        self.devices = [dict(device) for device in (devices or [])]
        self.discovered = [dict(device) for device in (discovered or [])]
        self.calls: list[str] = []
        self.paired_macs: list[str] = []
        self.trusted_macs: list[str] = []
        self.connect_macs: list[str] = []
        self.list_error: Exception | None = None
        self.start_discovery_error: Exception | None = None
        self.pair_error: Exception | None = None
        self.trust_error: Exception | None = None
        self.connect_error: Exception | None = None
        self.connect_ignored = False
        self.disconnect_macs: list[str] = []
        self.disconnect_error: Exception | None = None
        self.disconnect_ignored = False
        self.connect_gate: threading.Event | None = None
        self.connect_entered = threading.Event()
        self.stopped_discovery = False
        self._lock = threading.Lock()

    def _find(self, mac):
        for device in self.devices:
            if device["mac"] == mac:
                return device
        return None

    def list_devices(self):
        with self._lock:
            self.calls.append("list_devices")
            if self.list_error is not None:
                raise self.list_error
            return [dict(device) for device in self.devices]

    def start_discovery(self):
        with self._lock:
            self.calls.append("start_discovery")
            if self.start_discovery_error is not None:
                raise self.start_discovery_error
            self.devices = [dict(device) for device in self.discovered] or self.devices

    def stop_discovery(self):
        with self._lock:
            self.calls.append("stop_discovery")
            self.stopped_discovery = True

    def pair(self, mac):
        with self._lock:
            self.paired_macs.append(mac)
            if self.pair_error is not None:
                raise self.pair_error
            device = self._find(mac)
            if device is not None:
                device["paired"] = True

    def trust(self, mac):
        with self._lock:
            self.trusted_macs.append(mac)
            if self.trust_error is not None:
                raise self.trust_error
            device = self._find(mac)
            if device is not None:
                device["trusted"] = True

    def connect(self, mac):
        with self._lock:
            self.connect_macs.append(mac)
            gate = self.connect_gate
        if gate is not None:
            self.connect_entered.set()
            gate.wait(2.0)
        with self._lock:
            if self.connect_error is not None:
                raise self.connect_error
            device = self._find(mac)
            if device is not None and not self.connect_ignored:
                device["connected"] = True

    def disconnect(self, mac):
        with self._lock:
            self.disconnect_macs.append(mac)
            if self.disconnect_error is not None:
                raise self.disconnect_error
            device = self._find(mac)
            if device is not None and not self.disconnect_ignored:
                device["connected"] = False


async def wait_until(predicate, timeout=2.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        if predicate():
            return
        if loop.time() >= deadline:
            raise AssertionError("timed out waiting for Bluetooth state")
        await asyncio.sleep(0.005)


class HelperTests(unittest.TestCase):
    def test_mac_normalization_and_output_ids(self):
        self.assertEqual(normalize_mac(" aa:bb:cc:dd:ee:ff "), MAC)
        self.assertEqual(normalize_mac("AA-BB-CC-DD-EE-FF"), None)
        self.assertIsNone(normalize_mac(None))
        self.assertIsNone(normalize_mac("AA:BB:CC:DD:EE"))
        self.assertEqual(bluetooth_output_id("aa:bb:cc:dd:ee:ff"), "bt:" + MAC)
        self.assertEqual(mac_from_output_id("bt:" + MAC), MAC)
        self.assertEqual(mac_from_output_id("BT:" + MAC), None)
        self.assertIsNone(mac_from_output_id("plughw:1,0"))
        self.assertTrue(is_bluetooth_output("bt:" + MAC))
        self.assertFalse(is_bluetooth_output("bt:not-a-mac"))
        self.assertFalse(is_bluetooth_output("auto"))
        self.assertEqual(
            bluealsa_device("aa:bb:cc:dd:ee:ff"),
            "bluealsa:DEV=AA:BB:CC:DD:EE:FF,PROFILE=a2dp",
        )
        with self.assertRaises(ValueError):
            bluetooth_output_id("nope")
        with self.assertRaises(ValueError):
            bluealsa_device("nope")

    def test_device_from_properties_and_audio_filter(self):
        info = device_from_properties(
            "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF",
            {
                "Address": "aa:bb:cc:dd:ee:ff",
                "Alias": " Kitchen Speaker ",
                "Paired": True,
                "Connected": True,
                "Trusted": False,
                "Class": 0x240414,
                "UUIDs": [A2DP_SINK_UUID.upper()],
                "Icon": "audio-card",
            },
        )
        self.assertEqual(info["mac"], MAC)
        self.assertEqual(info["name"], "Kitchen Speaker")
        self.assertTrue(info["paired"])
        self.assertTrue(info["connected"])
        self.assertTrue(info["audio_sink"])
        self.assertTrue(info["audio_class"])
        self.assertTrue(is_audio_output(info))
        self.assertIsNone(device_from_properties("/x", {"Address": "bad"}))

        phone = device_from_properties(
            "/org/bluez/hci0/dev_11_22_33_44_55_66",
            {
                "Address": MAC2,
                "Name": "Phone",
                "Class": 0x5A020C,
                "UUIDs": ["0000111e-0000-1000-8000-00805f9b34fb"],
                "Icon": "phone",
            },
        )
        self.assertFalse(is_audio_output(phone))
        self.assertFalse(is_audio_output(raw_device(uuids=(), class_value=0, icon="")))

    def test_audio_output_devices_filter_and_sort(self):
        devices = [
            raw_device(MAC2, name="Zebra", paired=True, connected=False),
            raw_device(MAC, name="Alpha", paired=False, connected=False),
            raw_device("22:22:22:22:22:22", name="Wired Phone", uuids=(), class_value=0x5A020C, icon="phone"),
        ]
        outputs = audio_output_devices(devices)
        self.assertEqual([d["mac"] for d in outputs], [MAC2, MAC])
        self.assertEqual(outputs[0]["id"], "bt:" + MAC2)
        self.assertEqual(outputs[0]["label"], "Zebra (Bluetooth)")
        self.assertEqual(outputs[0]["kind"], "bluetooth")
        headphones = audio_output_devices([raw_device(icon="audio-headphones", uuids=(), class_value=0)])
        self.assertEqual(len(headphones), 1)
        self.assertEqual(headphones[0]["mac"], MAC)


class ControllerTestCase(unittest.IsolatedAsyncioTestCase):
    def make_controller(self, backend=None, *, sim=False):
        self.changes = []
        self.connected = []
        self.disconnected = []
        controller = BluetoothAudioController(
            asyncio.get_running_loop(),
            lambda: self.changes.append(1),
            sim=sim,
            backend=backend,
            on_connected=lambda mac, name: self.connected.append((mac, name)),
            on_disconnected=lambda mac, name: self.disconnected.append((mac, name)),
            scan_seconds=0.01,
            connect_timeout_s=0.2,
            connect_poll_s=0.005,
        )
        return controller

    async def test_sim_controller_is_unavailable_and_safe(self):
        controller = self.make_controller(sim=True)
        snapshot = controller.snapshot()
        self.assertTrue(snapshot["simulated"])
        self.assertFalse(snapshot["available"])
        self.assertIn("Simulator", snapshot["problem"])
        self.assertEqual(snapshot["devices"], [])
        self.assertFalse(controller.refresh())
        ok, message = controller.start_scan()
        self.assertFalse(ok)
        self.assertIn("simulated", message)
        ok, message = controller.connect(MAC)
        self.assertFalse(ok)
        self.assertIn("simulated", message)
        self.assertFalse(controller.is_busy())
        self.assertFalse(controller.is_connecting())

    async def test_refresh_lists_audio_outputs_and_reports_changes(self):
        backend = FakeBackend([
            raw_device(MAC, name="Speaker", paired=True),
            raw_device(MAC2, name="Phone", uuids=(), class_value=0x5A020C, icon="phone"),
        ])
        controller = self.make_controller(backend)
        self.assertTrue(controller.refresh())
        await wait_until(lambda: controller.snapshot()["available"])
        snapshot = controller.snapshot()
        self.assertTrue(snapshot["available"])
        self.assertIsNone(snapshot["problem"])
        self.assertEqual([d["mac"] for d in snapshot["devices"]], [MAC])
        self.assertTrue(self.changes)
        self.assertEqual(backend.calls.count("list_devices"), 1)

    async def test_refresh_unavailable_reports_problem(self):
        backend = FakeBackend()
        backend.list_error = BluetoothUnavailable("Bluetooth service is not running.")
        controller = self.make_controller(backend)
        self.assertTrue(controller.refresh())
        await wait_until(lambda: controller.snapshot()["problem"] is not None)
        snapshot = controller.snapshot()
        self.assertFalse(snapshot["available"])
        self.assertIn("not running", snapshot["problem"])
        self.assertEqual(snapshot["devices"], [])
        self.assertTrue(self.changes)

    async def test_scan_finds_outputs_and_stops_discovery(self):
        backend = FakeBackend(
            discovered=[raw_device(MAC, name="Kitchen Speaker", paired=False)],
        )
        controller = self.make_controller(backend)
        ok, message = controller.start_scan()
        self.assertEqual((ok, message), (True, None))
        busy = controller.snapshot()
        self.assertTrue(busy["scanning"])
        self.assertTrue(busy["busy"])
        self.assertTrue(controller.is_busy())
        self.assertFalse(controller.refresh())
        self.assertFalse(controller.start_scan()[0])
        self.assertFalse(controller.connect(MAC)[0])

        await wait_until(lambda: not controller.is_busy())
        snapshot = controller.snapshot()
        self.assertFalse(snapshot["scanning"])
        self.assertTrue(snapshot["available"])
        self.assertIsNone(snapshot["error"])
        self.assertEqual([d["mac"] for d in snapshot["devices"]], [MAC])
        self.assertIn("Found 1", snapshot["last_message"])
        self.assertIn("start_discovery", backend.calls)
        self.assertIn("stop_discovery", backend.calls)
        self.assertTrue(backend.stopped_discovery)

    async def test_scan_empty_and_scan_error(self):
        backend = FakeBackend(discovered=[])
        controller = self.make_controller(backend)
        self.assertTrue(controller.start_scan()[0])
        await wait_until(lambda: not controller.is_busy())
        self.assertEqual(controller.snapshot()["devices"], [])
        self.assertIn("No Bluetooth speakers found", controller.snapshot()["last_message"])

        backend.start_discovery_error = BluetoothAudioError("Could not scan.")
        self.assertTrue(controller.start_scan()[0])
        await wait_until(lambda: not controller.is_busy())
        snapshot = controller.snapshot()
        self.assertEqual(snapshot["error"], "Could not scan.")
        self.assertIsNone(snapshot["last_message"])
        self.assertTrue(snapshot["available"])

    async def test_connect_pairs_trusts_and_connects_new_speaker(self):
        backend = FakeBackend([raw_device(MAC, name="Living Room", paired=False, trusted=False, connected=False)])
        controller = self.make_controller(backend)
        controller.refresh()
        await wait_until(lambda: controller.snapshot()["available"])
        ok, message = controller.connect(MAC.lower())
        self.assertEqual((ok, message), (True, None))
        await wait_until(lambda: self.connected and not controller.is_busy())
        self.assertEqual(self.connected, [(MAC, "Living Room")])
        self.assertEqual(backend.paired_macs, [MAC])
        self.assertEqual(backend.trusted_macs, [MAC])
        self.assertEqual(backend.connect_macs, [MAC])
        snapshot = controller.snapshot()
        self.assertTrue(snapshot["devices"][0]["connected"])
        self.assertTrue(snapshot["devices"][0]["paired"])
        self.assertTrue(snapshot["devices"][0]["trusted"])
        self.assertIn("Connected to Living Room", snapshot["last_message"])
        self.assertIsNone(snapshot["error"])

    async def test_connect_paired_speaker_skips_pairing(self):
        backend = FakeBackend([raw_device(MAC, name="Car Speaker", paired=True, trusted=True, connected=False)])
        controller = self.make_controller(backend)
        self.assertTrue(controller.connect(MAC)[0])
        await wait_until(lambda: self.connected and not controller.is_busy())
        self.assertEqual(backend.paired_macs, [])
        self.assertEqual(backend.trusted_macs, [])
        self.assertEqual(backend.connect_macs, [MAC])
        self.assertEqual(self.connected, [(MAC, "Car Speaker")])

    async def test_connect_already_connected_is_idempotent(self):
        backend = FakeBackend([raw_device(MAC, name="Desk", paired=True, trusted=True, connected=True)])
        controller = self.make_controller(backend)
        self.assertTrue(controller.connect(MAC)[0])
        await wait_until(lambda: self.connected and not controller.is_busy())
        self.assertEqual(backend.paired_macs, [])
        self.assertEqual(backend.connect_macs, [])
        self.assertEqual(self.connected, [(MAC, "Desk")])

    async def test_connect_reports_failure_and_timeout(self):
        backend = FakeBackend([raw_device(MAC, name="Bad Speaker", paired=True, trusted=True)])
        backend.connect_error = BluetoothAudioError("Connection refused by speaker.")
        controller = self.make_controller(backend)
        self.assertTrue(controller.connect(MAC)[0])
        await wait_until(lambda: not controller.is_busy())
        snapshot = controller.snapshot()
        self.assertEqual(snapshot["error"], "Connection refused by speaker.")
        self.assertIsNone(snapshot["last_message"])
        self.assertEqual(self.connected, [])

        backend.connect_error = None
        backend.connect_ignored = True
        controller.connect_timeout_s = 0.03
        self.assertTrue(controller.connect(MAC)[0])
        await wait_until(lambda: not controller.is_busy())
        snapshot = controller.snapshot()
        self.assertIn("did not connect", snapshot["error"])
        self.assertEqual(self.connected, [])

    async def test_connect_busy_guard_and_state(self):
        backend = FakeBackend([raw_device(MAC, name="Slow Speaker", paired=True, trusted=True)])
        backend.connect_gate = threading.Event()
        controller = self.make_controller(backend)
        self.assertTrue(controller.connect(MAC)[0])
        await wait_until(backend.connect_entered.is_set)
        snapshot = controller.snapshot()
        self.assertTrue(snapshot["busy"])
        self.assertEqual(snapshot["action"], "connect")
        self.assertEqual(snapshot["pending_mac"], MAC)
        self.assertTrue(controller.is_busy())
        self.assertTrue(controller.is_connecting())
        self.assertFalse(controller.refresh())
        ok, message = controller.connect(MAC)
        self.assertFalse(ok)
        self.assertIn("busy", message)
        self.assertFalse(controller.start_scan()[0])
        backend.connect_gate.set()
        await wait_until(lambda: not controller.is_busy())
        self.assertEqual(self.connected, [(MAC, "Slow Speaker")])
        self.assertFalse(controller.is_connecting())

    async def test_connect_unknown_invalid_and_unavailable(self):
        backend = FakeBackend([])
        controller = self.make_controller(backend)
        self.assertEqual(controller.connect("bad")[0], False)
        self.assertTrue(controller.connect(MAC)[0])
        await wait_until(lambda: not controller.is_busy())
        self.assertIn("no longer in the Bluetooth list", controller.snapshot()["error"])

        backend.list_error = BluetoothUnavailable("Bluetooth service is not running.")
        self.assertTrue(controller.connect(MAC)[0])
        await wait_until(lambda: not controller.is_busy())
        snapshot = controller.snapshot()
        self.assertFalse(snapshot["available"])
        self.assertIn("not running", snapshot["problem"])
        self.assertIn("not running", snapshot["error"])

    async def test_disconnect_updates_state_and_callback(self):
        backend = FakeBackend([raw_device(MAC, name="Kitchen", paired=True, trusted=True, connected=True)])
        controller = self.make_controller(backend)
        controller.refresh()
        await wait_until(lambda: controller.snapshot()["available"])
        ok, message = controller.disconnect(MAC.lower())
        self.assertEqual((ok, message), (True, None))
        busy = controller.snapshot()
        self.assertTrue(busy["busy"])
        self.assertEqual((busy["action"], busy["pending_mac"]), ("disconnect", MAC))
        self.assertTrue(controller.is_connecting())
        await wait_until(lambda: not controller.is_busy())
        snapshot = controller.snapshot()
        self.assertTrue(snapshot["available"])
        self.assertIsNone(snapshot["error"])
        self.assertFalse(snapshot["devices"][0]["connected"])
        self.assertIn("Disconnected from Kitchen", snapshot["last_message"])
        self.assertEqual(self.disconnected, [(MAC, "Kitchen")])
        self.assertEqual(backend.disconnect_macs, [MAC])
        self.assertFalse(controller.is_connecting())

    async def test_disconnect_failure_busy_and_unavailable(self):
        controller = self.make_controller(sim=True)
        ok, message = controller.disconnect(MAC)
        self.assertFalse(ok)
        self.assertIn("simulated", message)
        self.assertFalse(controller.disconnect("bad")[0])

        backend = FakeBackend([raw_device(MAC, name="Bad", paired=True, trusted=True, connected=True)])
        controller = self.make_controller(backend)
        self.assertEqual(controller.disconnect("bad")[0], False)
        backend.disconnect_error = BluetoothAudioError("Disconnect refused.")
        self.assertTrue(controller.disconnect(MAC)[0])
        await wait_until(lambda: not controller.is_busy())
        snapshot = controller.snapshot()
        self.assertEqual(snapshot["error"], "Disconnect refused.")
        self.assertEqual(self.disconnected, [])
        self.assertTrue(snapshot["devices"][0]["connected"])

        backend.disconnect_error = None
        self.assertTrue(controller.start_scan()[0])
        ok, message = controller.disconnect(MAC)
        self.assertFalse(ok)
        self.assertIn("busy", message)
        await wait_until(lambda: not controller.is_busy())

        backend.disconnect_ignored = True
        controller.connect_timeout_s = 0.03
        self.assertTrue(controller.disconnect(MAC)[0])
        await wait_until(lambda: not controller.is_busy())
        self.assertIn("did not disconnect", controller.snapshot()["error"])
        self.assertEqual(self.disconnected, [])

        backend.list_error = BluetoothUnavailable("Bluetooth service is not running.")
        self.assertTrue(controller.disconnect(MAC)[0])
        await wait_until(lambda: not controller.is_busy())
        snapshot = controller.snapshot()
        self.assertFalse(snapshot["available"])
        self.assertIn("not running", snapshot["problem"])
        self.assertIn("not running", snapshot["error"])

    async def test_pair_failure_and_trust_failure_stop_before_connect(self):
        backend = FakeBackend([raw_device(MAC, name="Stubborn", paired=False, trusted=False)])
        backend.pair_error = BluetoothAudioError("Pairing failed.")
        controller = self.make_controller(backend)
        self.assertTrue(controller.connect(MAC)[0])
        await wait_until(lambda: not controller.is_busy())
        self.assertEqual(backend.trusted_macs, [])
        self.assertEqual(backend.connect_macs, [])
        self.assertEqual(controller.snapshot()["error"], "Pairing failed.")

        backend.pair_error = None
        backend.trust_error = BluetoothAudioError("Trust failed.")
        self.assertTrue(controller.connect(MAC)[0])
        await wait_until(lambda: not controller.is_busy())
        self.assertEqual(backend.connect_macs, [])
        self.assertEqual(controller.snapshot()["error"], "Trust failed.")


if __name__ == "__main__":
    unittest.main()
