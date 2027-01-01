"""HTTP API, static faceplate, and SSE tests against a real local server."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from musething.audio import SimMic  # noqa: E402
from musething.daemon import MuseThingDaemon  # noqa: E402
from musething.server import HttpServer  # noqa: E402
from test_daemon import FakeBluetooth, FakeOutput, ManualBackend, bt_device, wait_until  # noqa: E402


class SseReader:
    def __init__(self, reader: asyncio.StreamReader):
        self.reader = reader
        self.buf = b""

    async def chunk(self):
        while b"\r\n" not in self.buf:
            more = await asyncio.wait_for(self.reader.read(65536), 3.0)
            if not more:
                return None
            self.buf += more
        line, rest = self.buf.split(b"\r\n", 1)
        try:
            size = int(line.strip(), 16)
        except ValueError:
            self.buf = rest
            return b""
        if size == 0:
            return None
        while len(rest) < size + 2:
            more = await asyncio.wait_for(self.reader.read(65536), 3.0)
            if not more:
                return None
            rest += more
        data = rest[:size]
        self.buf = rest[size + 2:]
        return data

    async def until(self, predicate, timeout=4.0):
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise AssertionError("timed out waiting for SSE message")
            chunk = await self.chunk()
            if chunk is None:
                raise AssertionError("SSE stream ended")
            for line in chunk.decode("utf-8", "replace").splitlines():
                if not line.startswith("data: "):
                    continue
                message = json.loads(line[6:])
                if predicate(message):
                    return message


class ServerTestCase(unittest.IsolatedAsyncioTestCase):
    async def start_server(self, *, sim=True, backend=None, mic=None, bluetooth=None, output_factory=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        daemon = MuseThingDaemon(
            sim=sim, state_dir=Path(tmp.name), enable_probes=False, backend=backend, mic=mic,
            bluetooth=bluetooth, output_factory=output_factory,
        )
        await daemon.start()
        self.addAsyncCleanup(daemon.stop)
        server = HttpServer(daemon, "127.0.0.1", 0)
        await server.start()
        self.addAsyncCleanup(server.close)
        return daemon, server.port

    async def request(self, port, method, path, body=None, raw=None):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        data = b""
        headers = [f"{method} {path} HTTP/1.1", "Host: localhost", "Connection: close"]
        if raw is not None:
            data = raw
            headers += ["Content-Type: application/json", f"Content-Length: {len(data)}"]
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            headers += ["Content-Type: application/json", f"Content-Length: {len(data)}"]
        writer.write(("\r\n".join(headers) + "\r\n\r\n").encode("latin-1") + data)
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), 5.0)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        head, _, payload = response.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        status = int(lines[0].split(" ")[1])
        parsed = {}
        for line in lines[1:]:
            if ":" in line:
                key, value = line.split(":", 1)
                parsed[key.strip().lower()] = value.strip()
        return status, parsed, payload

    async def get_json(self, port, path):
        status, headers, payload = await self.request(port, "GET", path)
        self.assertEqual(status, 200, payload[:200])
        return json.loads(payload)

    async def post_json(self, port, path, body):
        status, headers, payload = await self.request(port, "POST", path, body=body)
        return status, json.loads(payload) if payload.startswith(b"{") else payload

    async def test_static_files_and_health(self):
        daemon, port = await self.start_server()
        health = await self.get_json(port, "/api/health")
        self.assertEqual(health["service"], "musething")
        self.assertEqual(health["mode"], "sim")
        self.assertTrue(health["ok"])

        status, headers, payload = await self.request(port, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn(b"MUSE", payload)
        self.assertIn(b"/app.js", payload)
        self.assertIn(b'id="avatar-caption"', payload)
        self.assertIn(b'id="hero-caption"', payload)
        self.assertIn(b'id="bt-card"', payload)
        self.assertIn(b'id="bt-scan-btn"', payload)
        self.assertIn(b'data-action="scan-bluetooth"', payload)
        self.assertIn(b'id="overlay-layer"', payload)
        self.assertIn(b'data-overlay-panel="quick-settings"', payload)
        self.assertIn(b'data-focus-id="set-mute-btn"', payload)
        self.assertIn(b'id="legend-tab-buttons"', payload)
        self.assertIn(b'id="legend-panel-status"', payload)
        self.assertIn(b'data-overlay-panel="setup"', payload)
        self.assertIn(b'data-setup-step="tour"', payload)
        self.assertIn(b'id="setup-primary"', payload)
        self.assertIn(b'id="setup-start-btn"', payload)
        self.assertIn(b'id="controls-legend-btn"', payload)
        self.assertIn(b'id="out-test"', payload)
        self.assertIn(b'id="out-scan"', payload)
        self.assertIn(b'id="out-refresh"', payload)
        self.assertIn(b'id="set-vol-down"', payload)
        self.assertIn(b'id="set-vol-up"', payload)
        self.assertIn(b'id="qs-vol-down"', payload)
        self.assertIn(b'id="qs-vol-up"', payload)
        self.assertIn(b'id="qa-test"', payload)
        self.assertIn(b'id="set-out-picker-btn"', payload)
        self.assertIn(b'id="set-test-btn"', payload)
        self.assertIn(b'id="dash-out-card"', payload)
        self.assertNotIn(b"Bluetooth audio comes later", payload)

        status, headers, payload = await self.request(port, "GET", "/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers["content-type"])
        self.assertIn(b"/api/events", payload)
        self.assertIn(b"scan_bluetooth", payload)
        self.assertIn(b"connect_bluetooth", payload)
        self.assertIn(b"connect-bluetooth", payload)
        self.assertIn(b"open_overlay", payload)
        self.assertIn(b"set_focus", payload)
        self.assertIn(b"setup_next", payload)
        self.assertIn(b"setup_start", payload)
        self.assertIn(b"legend-tab", payload)
        self.assertIn(b"test_speaker", payload)
        self.assertIn(b"test-speaker", payload)
        self.assertIn(b"disconnect_bluetooth", payload)
        self.assertIn(b"refresh_devices", payload)
        self.assertIn(b"step-volume", payload)
        self.assertIn(b"output_volume", payload)
        self.assertIn(b"captions fallback", payload)
        self.assertIn(b'phase: "down"', payload)
        self.assertIn(b'phase: "up"', payload)

        status, headers, payload = await self.request(port, "GET", "/style.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", headers["content-type"])

        status, headers, payload = await self.request(port, "GET", "/favicon.svg")
        self.assertEqual(status, 200)
        self.assertIn("image/svg+xml", headers["content-type"])

        status, _, payload = await self.request(port, "GET", "/nope")
        self.assertEqual(status, 404)
        self.assertFalse(json.loads(payload)["ok"])
        status, _, _ = await self.request(port, "DELETE", "/api/state")
        self.assertEqual(status, 405)

    async def test_state_and_actions(self):
        daemon, port = await self.start_server()
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["mode"], "sim")
        self.assertEqual(state["tab"], "home")
        self.assertTrue(state["muse"]["paired"])
        self.assertEqual(state["call"]["phase"], "idle")
        self.assertEqual(state["audio"]["mic"]["device"], "Simulator")
        for key in ("muse", "pairing", "bluetooth", "audio", "input", "network", "system", "settings", "choices", "transcript", "caption", "onboarding", "ui"):
            self.assertIn(key, state)
        self.assertTrue(state["bluetooth"]["simulated"])
        self.assertFalse(state["bluetooth"]["available"])
        self.assertIn("Simulator", state["bluetooth"]["problem"])
        self.assertEqual(state["bluetooth"]["devices"], [])
        self.assertEqual(state["audio"]["output"]["kind"], "sim")
        self.assertTrue(state["audio"]["output"]["text_only"])
        out = state["audio"]["output"]
        self.assertIsNone(out["volume"])
        self.assertIsNone(out["volume_class"])
        self.assertEqual(out["volumes"], {"bluetooth": 70, "device": 70})
        self.assertEqual(out["test"]["status"], "idle")
        self.assertEqual(state["settings"]["volume_bluetooth"], 70)
        self.assertEqual(state["settings"]["volume_device"], 70)
        self.assertIn(40, state["choices"]["output_volume"])
        self.assertNotIn("access_token", json.dumps(state))

        status, data = await self.post_json(port, "/api/action", {"action": "set_tab", "tab": "settings"})
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertEqual((await self.get_json(port, "/api/state"))["tab"], "settings")

        status, data = await self.post_json(port, "/api/action", {"action": "set_tab", "tab": "bogus"})
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])

        status, data = await self.post_json(port, "/api/action", {"action": "set_mute", "muted": "yes"})
        self.assertEqual(status, 400)

        status, data = await self.post_json(port, "/api/action", {"action": "set_mute", "muted": True})
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertTrue((await self.get_json(port, "/api/state"))["audio"]["muted"])

        status, data = await self.post_json(port, "/api/action", {
            "action": "set_setting", "key": "mic_gain_db", "value": 6.0,
        })
        self.assertEqual((status, data["ok"], data["value"]), (200, True, 6.0))
        self.assertEqual(daemon.mic.gain_db, 6.0)
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["settings"]["mic_gain_db"], 6.0)

        status, data = await self.post_json(port, "/api/action", {
            "action": "set_setting", "key": "mic_gain_db", "value": 999,
        })
        self.assertEqual(status, 400)

        status, data = await self.post_json(port, "/api/action", {
            "action": "set_setting", "key": "output_device", "value": "none",
        })
        self.assertEqual((status, data["ok"]), (200, True))

        status, data = await self.post_json(port, "/api/action", {
            "action": "set_setting", "key": "output_device", "value": "bt:aa:bb:cc:dd:ee:ff",
        })
        self.assertEqual((status, data["ok"], data["value"]), (200, True, "bt:AA:BB:CC:DD:EE:FF"))
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["settings"]["output_device"], "bt:AA:BB:CC:DD:EE:FF")

        status, data = await self.post_json(port, "/api/action", {
            "action": "set_setting", "key": "output_device", "value": "bt:nope",
        })
        self.assertEqual(status, 400)

        status, data = await self.post_json(port, "/api/action", {"action": "scan_bluetooth"})
        self.assertEqual((status, data["ok"]), (200, False))
        self.assertIn("simulated", data["error"].lower())

        status, data = await self.post_json(port, "/api/action", {
            "action": "connect_bluetooth", "mac": "AA:BB:CC:DD:EE:FF",
        })
        self.assertEqual((status, data["ok"]), (200, False))
        self.assertIn("simulated", data["error"].lower())

        for bad in (None, "nope", "AA:BB:CC:DD:EE", 123):
            with self.subTest(bad=bad):
                status, data = await self.post_json(port, "/api/action", {
                    "action": "connect_bluetooth", "mac": bad,
                })
                self.assertEqual(status, 400)
                self.assertFalse(data["ok"])

        status, data = await self.post_json(port, "/api/action", {"action": "refresh"})
        self.assertEqual((status, data["ok"]), (200, True))

        status, data = await self.post_json(port, "/api/action", {"action": "explode"})
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])

        status, data = await self.post_json(port, "/api/action", {"action": "start_pairing"})
        self.assertEqual(status, 200)
        self.assertFalse(data["ok"])
        self.assertIn("simulated", data["error"].lower())

        status, headers, payload = await self.request(port, "POST", "/api/action", raw=b"{bad json")
        self.assertEqual(status, 400)

    async def test_sim_output_picker_volume_and_speaker_test(self):
        daemon, port = await self.start_server()
        status, data = await self.post_json(port, "/api/action", {"action": "open_overlay", "overlay": "output"})
        self.assertEqual((status, data["ok"]), (200, True))
        state = await self.get_json(port, "/api/state")
        self.assertEqual((state["ui"]["overlay"], state["ui"]["focus"]), ("output", "out-auto"))

        status, data = await self.post_json(port, "/api/action", {"action": "test_speaker"})
        self.assertEqual(status, 200)
        self.assertEqual((data["ok"], data["started"], data["status"]), (True, False, "captions"))
        self.assertEqual(data["message"], "Captions only — connect a speaker.")
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["audio"]["output"]["test"]["status"], "captions")
        self.assertEqual(state["audio"]["output"]["test"]["message"], "Captions only — connect a speaker.")

        status, data = await self.post_json(port, "/api/action", {
            "action": "set_setting", "key": "output_volume", "value": 40,
        })
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])
        self.assertIn("speaker", data["error"].lower())

        status, data = await self.post_json(port, "/api/action", {"action": "refresh_devices"})
        self.assertEqual((status, data["ok"]), (200, True))
        status, data = await self.post_json(port, "/api/action", {
            "action": "disconnect_bluetooth", "mac": "AA:BB:CC:DD:EE:FF",
        })
        self.assertEqual(status, 200)
        self.assertFalse(data["ok"])
        self.assertIn("simulated", data["error"].lower())

    async def test_device_output_volume_disconnect_and_speaker_test(self):
        mac = "AA:BB:CC:DD:EE:FF"
        fake = FakeBluetooth([bt_device(mac, paired=True, connected=True)])
        made = []

        def factory(choice):
            out = FakeOutput()
            made.append((choice, out))
            return out

        daemon, port = await self.start_server(
            sim=False, backend=ManualBackend(), mic=SimMic(), bluetooth=fake,
            output_factory=factory,
        )
        daemon._devices = []
        daemon.speaker_test_seconds = 0.04
        fake.on_disconnected = daemon._bluetooth_disconnected
        state = await self.get_json(port, "/api/state")
        out = state["audio"]["output"]
        self.assertEqual((out["kind"], out["volume_class"], out["volume"]), ("bluetooth", "bluetooth", 70))

        status, data = await self.post_json(port, "/api/action", {
            "action": "set_setting", "key": "output_volume", "value": 40,
        })
        self.assertEqual((status, data["ok"], data["value"]), (200, True, 40))
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["audio"]["output"]["volume"], 40)
        self.assertEqual(state["settings"]["volume_bluetooth"], 40)
        status, data = await self.post_json(port, "/api/action", {
            "action": "set_setting", "key": "output_volume", "value": 55,
        })
        self.assertEqual(status, 400)

        status, data = await self.post_json(port, "/api/action", {"action": "test_speaker"})
        self.assertEqual(status, 200)
        self.assertEqual((data["ok"], data["started"]), (True, True))
        await wait_until(lambda: daemon._speaker_test_task is None or daemon._speaker_test_task.done())
        state = await self.get_json(port, "/api/state")
        result = state["audio"]["output"]["test"]
        self.assertEqual(result["status"], "ok")
        self.assertIn("Speaker ready on Kitchen Speaker", result["message"])
        self.assertIn("40%", result["message"])
        self.assertEqual(len(made), 1)
        self.assertTrue(made[0][1].started)
        self.assertTrue(made[0][1].closed)
        self.assertGreater(len(b"".join(made[0][1].chunks)), 0)

        # Select the Bluetooth speaker, then disconnect it: saved selection is
        # offline, never active, and captions fall back.
        status, data = await self.post_json(port, "/api/action", {
            "action": "set_setting", "key": "output_device", "value": "bt:" + mac,
        })
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertEqual(fake.connect_calls, [])
        status, data = await self.post_json(port, "/api/action", {
            "action": "disconnect_bluetooth", "mac": mac.lower(),
        })
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertEqual(fake.disconnect_calls, [mac])
        state = await self.get_json(port, "/api/state")
        self.assertFalse(state["bluetooth"]["devices"][0]["connected"])
        out = state["audio"]["output"]
        self.assertEqual(out["selected"], "bt:" + mac)
        self.assertEqual(
            (out["kind"], out["connected"], out["offline"], out["offline_kind"], out["text_only"]),
            ("bluetooth", False, True, "bluetooth", True),
        )
        self.assertEqual(out["label"], "Text only")
        self.assertEqual(state["settings"]["output_device"], "bt:" + mac)

        status, data = await self.post_json(port, "/api/action", {"action": "test_speaker"})
        self.assertEqual(status, 200)
        self.assertEqual((data["ok"], data["started"], data["status"]), (True, False, "captions"))
        self.assertEqual(data["message"], "Captions only — connect a speaker.")
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["audio"]["output"]["test"]["status"], "captions")

        status, data = await self.post_json(port, "/api/action", {"action": "refresh_devices"})
        self.assertEqual((status, data["ok"]), (200, True))
        for bad in ("bad", 42, None):
            with self.subTest(bad=bad):
                status, data = await self.post_json(port, "/api/action", {
                    "action": "disconnect_bluetooth", "mac": bad,
                })
                self.assertEqual(status, 400)
                self.assertFalse(data["ok"])

    async def test_device_bluetooth_scan_connect_and_routing(self):
        mac = "AA:BB:CC:DD:EE:FF"
        fake = FakeBluetooth([bt_device(mac, paired=False, connected=False)])
        daemon, port = await self.start_server(
            sim=False, backend=ManualBackend(), mic=SimMic(), bluetooth=fake
        )
        daemon._devices = []
        fake.on_connected = daemon._bluetooth_connected
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["mode"], "device")
        self.assertTrue(state["bluetooth"]["available"])
        self.assertEqual([d["mac"] for d in state["bluetooth"]["devices"]], [mac])
        out = state["audio"]["output"]
        self.assertEqual((out["kind"], out["text_only"]), ("none", True))

        status, data = await self.post_json(port, "/api/action", {"action": "scan_bluetooth"})
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertEqual(fake.scans, 1)

        status, data = await self.post_json(port, "/api/action", {
            "action": "connect_bluetooth", "mac": mac.lower(),
        })
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertEqual(fake.connect_calls, [mac])

        state = await self.get_json(port, "/api/state")
        out = state["audio"]["output"]
        self.assertEqual((out["kind"], out["resolved"], out["connected"], out["text_only"]),
                         ("bluetooth", "bt:" + mac, True, False))
        self.assertEqual(state["settings"]["output_device"], "bt:" + mac)

        status, data = await self.post_json(port, "/api/action", {
            "action": "connect_bluetooth", "mac": "bad",
        })
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])

        status, data = await self.post_json(port, "/api/action", {"action": "refresh"})
        self.assertEqual((status, data["ok"]), (200, True))

    async def test_bluetooth_extras_over_http(self):
        mac = "AA:BB:CC:DD:EE:FF"
        fake = FakeBluetooth([bt_device(mac, connected=True)])
        fake.other_paired = 1
        daemon, port = await self.start_server(
            sim=False, backend=ManualBackend(), mic=SimMic(), bluetooth=fake
        )
        daemon._devices = []
        fake.on_forgotten = daemon._bluetooth_forgotten
        fake.on_connected = daemon._bluetooth_connected

        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["bluetooth"]["other_paired"], 1)

        status, data = await self.post_json(port, "/api/action", {
            "action": "rename_bluetooth", "mac": mac.lower(), "name": "  Desk Speaker ",
        })
        self.assertEqual((status, data), (200, {"ok": True, "name": "Desk Speaker"}))
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["bluetooth"]["devices"][0]["name"], "Desk Speaker")
        self.assertEqual(state["settings"]["bluetooth_aliases"], {mac: "Desk Speaker"})

        status, data = await self.post_json(port, "/api/action", {
            "action": "rename_bluetooth", "mac": mac, "name": "   ",
        })
        self.assertEqual((status, data), (200, {"ok": True, "name": ""}))
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["settings"]["bluetooth_aliases"], {})

        for bad in ({"action": "rename_bluetooth", "mac": "bad", "name": "X"},
                    {"action": "rename_bluetooth", "mac": mac},
                    {"action": "rename_bluetooth", "mac": mac, "name": 5},
                    {"action": "forget_bluetooth", "mac": "bad"}):
            with self.subTest(bad=bad):
                status, data = await self.post_json(port, "/api/action", bad)
                self.assertEqual(status, 400)
                self.assertFalse(data["ok"])

        status, data = await self.post_json(port, "/api/action", {"action": "stop_bluetooth_scan"})
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertEqual(fake.stop_scans, 1)

        status, data = await self.post_json(port, "/api/action", {
            "action": "forget_bluetooth", "mac": mac.lower(),
        })
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertEqual(fake.forget_calls, [mac])
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["bluetooth"]["devices"], [])
        self.assertEqual(state["settings"]["output_device"], "auto")

        status, data = await self.post_json(port, "/api/action", {
            "action": "open_overlay", "overlay": "diagnostics",
        })
        self.assertEqual((status, data["ok"]), (200, True))
        state = await self.get_json(port, "/api/state")
        self.assertEqual((state["ui"]["overlay"], state["ui"]["focus"]), ("diagnostics", "diag-close"))

    async def test_simulated_input_and_presets(self):
        daemon, port = await self.start_server()
        status, data = await self.post_json(port, "/api/input", {"type": "key", "name": "preset", "value": 2})
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertEqual((await self.get_json(port, "/api/state"))["tab"], "chat")

        status, data = await self.post_json(port, "/api/input", {"type": "key", "name": "preset", "value": 4})
        self.assertEqual((await self.get_json(port, "/api/state"))["tab"], "settings")

        status, data = await self.post_json(port, "/api/input", {"type": "key", "name": "mute"})
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertTrue((await self.get_json(port, "/api/state"))["audio"]["muted"])

        status, data = await self.post_json(port, "/api/input", {"type": "key", "name": "back"})
        self.assertEqual((await self.get_json(port, "/api/state"))["tab"], "home")

        status, data = await self.post_json(port, "/api/input", {"type": "wheel", "delta": 1})
        self.assertEqual((status, data["ok"]), (200, True))

        for bad in (
            {"type": "wheel", "delta": "x"},
            {"type": "key", "name": "preset", "value": 5},
            {"type": "key", "name": "explode"},
            {"type": "key", "name": "select", "phase": "sideways"},
            {"type": "key", "name": "select", "phase": "repeat"},
            {"type": "tap"},
            [],
        ):
            with self.subTest(bad=bad):
                status, data = await self.post_json(port, "/api/input", bad)
                self.assertEqual(status, 400)
                self.assertFalse(data["ok"])

    async def test_overlay_actions_and_key_phases(self):
        daemon, port = await self.start_server()
        daemon.long_press_s = 0.04

        # Short press: down records the hold, up runs the preset.
        status, data = await self.post_json(port, "/api/input", {
            "type": "key", "name": "preset", "value": 3, "phase": "down",
        })
        self.assertEqual((status, data["ok"]), (200, True))
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["tab"], "home")
        self.assertEqual(state["input"]["held"], ["preset:3"])
        status, data = await self.post_json(port, "/api/input", {
            "type": "key", "name": "preset", "value": 3, "phase": "up",
        })
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["tab"], "face")
        self.assertEqual(state["input"]["last_gesture"]["gesture"], "short")
        self.assertEqual(state["input"]["held"], [])

        # Long press: holding Preset 4 opens Quick Settings before release.
        status, _ = await self.post_json(port, "/api/input", {
            "type": "key", "name": "preset", "value": 4, "phase": "down",
        })
        self.assertEqual(status, 200)
        await asyncio.sleep(0.07)
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["ui"]["overlay"], "quick-settings")
        self.assertEqual(state["ui"]["focus"], "qs-mute")
        status, _ = await self.post_json(port, "/api/input", {
            "type": "key", "name": "preset", "value": 4, "phase": "up",
        })
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["ui"]["overlay"], "quick-settings")
        self.assertEqual(state["tab"], "face")
        self.assertEqual(state["input"]["last_gesture"]["gesture"], "long")

        status, data = await self.post_json(port, "/api/action", {
            "action": "set_focus", "id": "qs-legend",
        })
        self.assertEqual((status, data["ok"], data["id"]), (200, True, "qs-legend"))
        self.assertEqual((await self.get_json(port, "/api/state"))["ui"]["focus"], "qs-legend")

        status, data = await self.post_json(port, "/api/action", {"action": "close_overlay"})
        self.assertEqual((status, data["ok"]), (200, True))
        state = await self.get_json(port, "/api/state")
        self.assertIsNone(state["ui"]["overlay"])
        self.assertIsNone(state["ui"]["focus"])

        status, data = await self.post_json(port, "/api/action", {
            "action": "open_overlay", "overlay": "output",
        })
        self.assertEqual((status, data["ok"]), (200, True))
        self.assertEqual((await self.get_json(port, "/api/state"))["ui"]["overlay"], "output")

        for bad in (
            {"action": "open_overlay", "overlay": "bogus"},
            {"action": "open_overlay"},
            {"action": "set_focus", "id": "bad focus"},
            {"action": "set_focus", "id": 42},
        ):
            with self.subTest(bad=bad):
                status, data = await self.post_json(port, "/api/action", bad)
                self.assertEqual(status, 400)
                self.assertFalse(data["ok"])

    async def test_setup_wizard_actions_over_http(self):
        daemon, port = await self.start_server()
        state = await self.get_json(port, "/api/state")
        self.assertFalse(state["onboarding"]["complete"])
        self.assertTrue(state["onboarding"]["active"])
        self.assertEqual(state["onboarding"]["step"], "welcome")
        self.assertEqual(state["ui"]["overlay"], "setup")
        self.assertEqual(state["ui"]["focus"], "setup-primary")

        for expected in ("network", "token", "pairing", "speaker", "tour"):
            status, data = await self.post_json(port, "/api/action", {"action": "setup_next"})
            self.assertEqual((status, data["ok"]), (200, True))
            state = await self.get_json(port, "/api/state")
            self.assertEqual(state["onboarding"]["step"], expected)
            self.assertTrue(state["onboarding"]["active"])
            self.assertEqual(state["ui"]["overlay"], "setup")

        status, data = await self.post_json(port, "/api/action", {"action": "setup_next"})
        self.assertEqual((status, data["ok"]), (200, True))
        state = await self.get_json(port, "/api/state")
        self.assertTrue(state["onboarding"]["complete"])
        self.assertFalse(state["onboarding"]["active"])
        self.assertEqual(state["onboarding"]["step"], "welcome")
        self.assertIsNone(state["ui"]["overlay"])
        self.assertEqual(state["tab"], "home")

        status, data = await self.post_json(port, "/api/action", {
            "action": "setup_start", "step": "tour",
        })
        self.assertEqual((status, data["ok"], data["step"]), (200, True, "tour"))
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["onboarding"]["step"], "tour")
        self.assertTrue(state["onboarding"]["active"])
        self.assertTrue(state["onboarding"]["complete"])

        status, data = await self.post_json(port, "/api/action", {"action": "setup_skip"})
        self.assertEqual((status, data["ok"]), (200, True))
        state = await self.get_json(port, "/api/state")
        self.assertIsNone(state["ui"]["overlay"])
        self.assertTrue(state["onboarding"]["complete"])
        self.assertIn("tour", state["onboarding"]["skipped_steps"])

        status, data = await self.post_json(port, "/api/action", {"action": "setup_start"})
        self.assertEqual((status, data["ok"], data["step"]), (200, True, "welcome"))
        await self.post_json(port, "/api/action", {"action": "setup_next"})
        await self.post_json(port, "/api/action", {"action": "setup_skip"})
        state = await self.get_json(port, "/api/state")
        self.assertEqual(state["onboarding"]["step"], "token")
        self.assertIn("network", state["onboarding"]["skipped_steps"])
        await self.post_json(port, "/api/action", {"action": "setup_prev"})
        self.assertEqual((await self.get_json(port, "/api/state"))["onboarding"]["step"], "network")
        await self.post_json(port, "/api/action", {"action": "close_overlay"})
        state = await self.get_json(port, "/api/state")
        self.assertIsNone(state["ui"]["overlay"])
        self.assertFalse(state["onboarding"]["active"])
        self.assertEqual(state["onboarding"]["step"], "network")

        for bad in (
            {"action": "setup_start", "step": "bogus"},
            {"action": "setup_start", "step": 5},
        ):
            with self.subTest(bad=bad):
                status, data = await self.post_json(port, "/api/action", bad)
                self.assertEqual(status, 400)
                self.assertFalse(data["ok"])

    async def test_sse_streams_state_meter_and_wheel(self):
        daemon, port = await self.start_server()
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            writer.write(b"GET /api/events HTTP/1.1\r\nHost: localhost\r\nAccept: text/event-stream\r\n\r\n")
            await writer.drain()
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 3.0)
            self.assertIn(b"200 OK", head)
            self.assertIn(b"text/event-stream", head)
            self.assertIn(b"Transfer-Encoding: chunked", head)
            stream = SseReader(reader)
            initial = await stream.until(lambda m: m["type"] == "state", 2.0)
            self.assertEqual(initial["state"]["mode"], "sim")

            status, data = await self.post_json(port, "/api/action", {"action": "set_mute", "muted": True})
            self.assertEqual(status, 200)
            muted_state = None
            muted_meter = None
            while muted_state is None or muted_meter is None:
                message = await stream.until(lambda m: m["type"] in ("state", "meter"), 3.0)
                if message["type"] == "state" and message["state"]["audio"]["muted"] is True:
                    muted_state = message
                elif message["type"] == "meter" and message["muted"] is True:
                    muted_meter = message
            self.assertTrue(muted_state["state"]["audio"]["muted"])
            self.assertEqual(muted_meter["level"], 0.0)

            status, data = await self.post_json(port, "/api/input", {"type": "wheel", "delta": -1})
            self.assertEqual(status, 200)
            wheel = await stream.until(lambda m: m["type"] == "input", 3.0)
            self.assertEqual(wheel, {"type": "input", "action": "wheel", "delta": -1})
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def test_device_mode_rejects_input_injection(self):
        daemon, port = await self.start_server(sim=False, backend=ManualBackend(), mic=SimMic())
        health = await self.get_json(port, "/api/health")
        self.assertEqual(health["mode"], "device")
        status, data = await self.post_json(port, "/api/input", {"type": "key", "name": "preset", "value": 1})
        self.assertEqual(status, 403)
        self.assertFalse(data["ok"])


if __name__ == "__main__":
    unittest.main()
