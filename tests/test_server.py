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
from test_daemon import FakeBluetooth, ManualBackend, bt_device  # noqa: E402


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
    async def start_server(self, *, sim=True, backend=None, mic=None, bluetooth=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        daemon = MuseThingDaemon(
            sim=sim, state_dir=Path(tmp.name), enable_probes=False, backend=backend, mic=mic,
            bluetooth=bluetooth,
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
        self.assertNotIn(b"Bluetooth audio comes later", payload)

        status, headers, payload = await self.request(port, "GET", "/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers["content-type"])
        self.assertIn(b"/api/events", payload)
        self.assertIn(b"scan_bluetooth", payload)
        self.assertIn(b"connect_bluetooth", payload)
        self.assertIn(b"connect-bluetooth", payload)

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
        for key in ("muse", "pairing", "bluetooth", "audio", "input", "network", "system", "settings", "choices", "transcript", "caption"):
            self.assertIn(key, state)
        self.assertTrue(state["bluetooth"]["simulated"])
        self.assertFalse(state["bluetooth"]["available"])
        self.assertIn("Simulator", state["bluetooth"]["problem"])
        self.assertEqual(state["bluetooth"]["devices"], [])
        self.assertEqual(state["audio"]["output"]["kind"], "sim")
        self.assertTrue(state["audio"]["output"]["text_only"])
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
            {"type": "tap"},
            [],
        ):
            with self.subTest(bad=bad):
                status, data = await self.post_json(port, "/api/input", bad)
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
