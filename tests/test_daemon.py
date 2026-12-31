"""Call state machine, inputs, mute, and preflight tests (no SDK or hardware)."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from musething.audio import SimMic  # noqa: E402
from musething.daemon import MuseThingDaemon  # noqa: E402
from musething.settings import SettingsStore  # noqa: E402
from musething.voice import (  # noqa: E402
    AudioChunk,
    PlaybackFlushed,
    TranscriptDelta,
    TranscriptDone,
    VoiceError,
    Working,
)


class ManualBackend:
    name = "manual"
    sim = True

    def __init__(self):
        self.entered = asyncio.Event()
        self.hooks = None

    async def run(self, *, mic, settings, hooks):
        self.hooks = hooks
        self.entered.set()
        await asyncio.Event().wait()


class FailingBackend:
    name = "failing"
    sim = True

    async def run(self, *, mic, settings, hooks):
        raise VoiceError("Pairing required.", "not_paired")


class FakeBluetooth:
    """In-memory Bluetooth controller double for daemon tests."""

    def __init__(self, devices=None, *, connect_result=(True, None), busy=False, connecting=False, name="Kitchen Speaker"):
        self.devices = [dict(device) for device in (devices or [])]
        self.connect_result = connect_result
        self.busy = busy
        self.connecting = connecting
        self.name = name
        self.on_connected = None
        self.refresh_calls = 0
        self.scans = 0
        self.scan_result = (True, None)
        self.connect_calls = []

    def snapshot(self):
        return {
            "available": True,
            "problem": None,
            "scanning": False,
            "busy": bool(self.busy or self.connecting),
            "action": "connect" if self.connecting else None,
            "pending_mac": None,
            "devices": [dict(device) for device in self.devices],
            "error": None,
            "last_message": None,
            "simulated": False,
        }

    def refresh(self):
        self.refresh_calls += 1
        return True

    def is_busy(self):
        return bool(self.busy or self.connecting)

    def is_connecting(self):
        return bool(self.connecting)

    def start_scan(self):
        self.scans += 1
        return self.scan_result

    def connect(self, mac):
        self.connect_calls.append(mac)
        ok, message = self.connect_result
        if ok:
            device = next((d for d in self.devices if d["mac"] == mac), None)
            if device is not None:
                device["paired"] = True
                device["trusted"] = True
                device["connected"] = True
            if self.on_connected is not None:
                self.on_connected(mac, self.name)
        return ok, message


def bt_device(mac="AA:BB:CC:DD:EE:FF", *, name="Kitchen Speaker", paired=True, connected=True):
    return {
        "id": "bt:" + mac,
        "mac": mac,
        "name": name,
        "label": f"{name} (Bluetooth)",
        "kind": "bluetooth",
        "paired": paired,
        "trusted": paired,
        "connected": connected,
    }


async def next_message(queue, predicate, timeout=1.5):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise AssertionError("timed out waiting for event")
        payload = await asyncio.wait_for(queue.get(), remaining)
        message = json.loads(payload)
        if predicate(message):
            return message


class DaemonTestCase(unittest.IsolatedAsyncioTestCase):
    async def make_daemon(self, *, sim=True, backend=None, mic=None, bluetooth=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        daemon = MuseThingDaemon(
            sim=sim,
            state_dir=Path(tmp.name),
            enable_probes=False,
            backend=backend,
            mic=mic,
            bluetooth=bluetooth,
        )
        await daemon.start()
        self.addAsyncCleanup(daemon.stop)
        return daemon, Path(tmp.name)

    async def test_call_lifecycle_and_transcript(self):
        backend = ManualBackend()
        daemon, _ = await self.make_daemon(backend=backend)
        await daemon.start_call()
        await asyncio.wait_for(backend.entered.wait(), 2.0)
        hooks = backend.hooks

        snap = daemon.snapshot()
        self.assertTrue(snap["call"]["active"])
        self.assertTrue(snap["call"]["starting"])
        self.assertEqual(snap["call"]["phase"], "starting")
        self.assertTrue(snap["audio"]["mic"]["active"])

        hooks.ready()
        snap = daemon.snapshot()
        self.assertTrue(snap["call"]["ready"])
        self.assertEqual(snap["call"]["phase"], "listening")
        self.assertEqual(snap["transcript"][-1]["role"], "system")
        self.assertEqual(snap["transcript"][-1]["text"], "Conversation started")

        hooks.emit(Working(True))
        self.assertEqual(daemon.snapshot()["call"]["phase"], "thinking")

        hooks.emit(TranscriptDelta("r1", "Hello"))
        snap = daemon.snapshot()
        self.assertEqual(snap["call"]["phase"], "thinking")
        entry = snap["transcript"][-1]
        self.assertEqual((entry["role"], entry["text"], entry["final"]), ("muse", "Hello", False))
        self.assertEqual(snap["last_reply"]["text"], "Hello")
        self.assertFalse(snap["last_reply"]["final"])

        hooks.emit(TranscriptDone("r1", "Hello there"))
        snap = daemon.snapshot()
        entry = snap["transcript"][-1]
        self.assertEqual((entry["text"], entry["final"], entry["interrupted"]), ("Hello there", True, False))
        self.assertTrue(snap["last_reply"]["final"])

        hooks.emit(Working(False))
        self.assertEqual(daemon.snapshot()["call"]["phase"], "listening")
        hooks.emit(AudioChunk("r1", 0, b"\x00\x00" * 960))
        self.assertEqual(daemon.snapshot()["call"]["phase"], "speaking")

        # A new response opens a new bubble; flushing it marks it interrupted.
        hooks.emit(TranscriptDelta("r2", "Wait"))
        hooks.emit(TranscriptDone("r2", "Wait, one more thing."))
        hooks.emit(TranscriptDelta("r3", "Hold on"))
        self.assertFalse(daemon.snapshot()["transcript"][-1]["final"])
        hooks.emit(PlaybackFlushed(("r3",)))
        entry = daemon.snapshot()["transcript"][-1]
        self.assertEqual((entry["text"], entry["final"], entry["interrupted"]), ("Hold on", True, True))

        # Empty flushed words are removed.
        hooks.emit(TranscriptDelta("r4", ""))
        self.assertEqual(daemon.snapshot()["transcript"][-1]["text"], "Hold on")

        await daemon.end_call("user")
        snap = daemon.snapshot()
        self.assertFalse(snap["call"]["active"])
        self.assertEqual(snap["call"]["phase"], "idle")
        self.assertEqual(snap["call"]["reason"], "user")
        self.assertEqual(snap["call"]["reason_text"], "Call ended.")
        self.assertFalse(snap["audio"]["mic"]["active"])
        self.assertEqual(snap["transcript"][-1]["role"], "system")
        self.assertEqual(snap["transcript"][-1]["text"], "Call ended.")

    async def test_avatar_caption_streams_and_resets_for_new_call(self):
        backend = ManualBackend()
        daemon, _ = await self.make_daemon(backend=backend)

        cap = daemon.snapshot()["caption"]
        self.assertEqual((cap["source"], cap["text"], cap["hint"]), ("state", "Press the dial and just talk.", True))

        await daemon.start_call()
        await asyncio.wait_for(backend.entered.wait(), 2.0)
        hooks = backend.hooks
        cap = daemon.snapshot()["caption"]
        self.assertEqual((cap["source"], cap["text"], cap["hint"]), ("state", "Connecting to Muse…", True))

        hooks.ready()
        cap = daemon.snapshot()["caption"]
        self.assertEqual((cap["text"], cap["hint"]), ("Listening…", True))

        daemon.set_mute(True)
        self.assertEqual(daemon.snapshot()["caption"]["text"], "Microphone is muted. Press M to unmute.")
        daemon.set_mute(False)

        hooks.emit(TranscriptDelta("r1", "Hello"))
        cap = daemon.snapshot()["caption"]
        self.assertEqual((cap["source"], cap["text"], cap["live"], cap["hint"]), ("muse", "Hello", True, False))

        hooks.emit(TranscriptDone("r1", "Hello there"))
        cap = daemon.snapshot()["caption"]
        self.assertEqual((cap["text"], cap["live"]), ("Hello there", False))

        hooks.emit(AudioChunk("r1", 0, b"\x00\x00" * 960))
        cap = daemon.snapshot()["caption"]
        self.assertEqual((cap["text"], cap["live"]), ("Hello there", True))

        hooks.emit(TranscriptDelta("r2", "Wait"))
        hooks.emit(PlaybackFlushed(("r2",)))
        cap = daemon.snapshot()["caption"]
        self.assertEqual((cap["text"], cap["interrupted"], cap["live"]), ("Wait", True, False))

        await daemon.end_call("user")
        cap = daemon.snapshot()["caption"]
        self.assertEqual((cap["source"], cap["text"], cap["interrupted"], cap["live"]), ("muse", "Wait", True, False))

        await asyncio.sleep(0.01)
        backend.entered.clear()
        await daemon.start_call()
        await asyncio.wait_for(backend.entered.wait(), 2.0)
        cap = daemon.snapshot()["caption"]
        self.assertEqual((cap["source"], cap["text"]), ("state", "Connecting to Muse…"))
        await daemon.end_call("user")

    async def test_end_call_is_idempotent(self):
        daemon, _ = await self.make_daemon()
        await daemon.end_call()  # idle: nothing happens
        backend = ManualBackend()
        daemon.backend = backend
        await daemon.start_call()
        await asyncio.wait_for(backend.entered.wait(), 2.0)
        await asyncio.gather(daemon.end_call(), daemon.end_call())
        self.assertFalse(daemon.snapshot()["call"]["active"])

    async def test_failing_backend_reports_error_and_toast(self):
        daemon, _ = await self.make_daemon(backend=FailingBackend())
        queue = daemon.hub.subscribe()
        await daemon.start_call()
        await asyncio.wait_for(daemon._call_task, 3.0)
        snap = daemon.snapshot()
        self.assertFalse(snap["call"]["active"])
        self.assertEqual(snap["call"]["error"], "Pairing required.")
        self.assertEqual(snap["call"]["error_code"], "not_paired")
        self.assertEqual(snap["call"]["reason"], "error")
        self.assertEqual(snap["transcript"][-1]["text"], "Call failed: Pairing required.")
        toast = await next_message(queue, lambda m: m["type"] == "toast", 1.0)
        self.assertEqual(toast["level"], "error")
        daemon.hub.unsubscribe(queue)

    async def test_mute_persists_and_updates_mic(self):
        daemon, state_dir = await self.make_daemon()
        self.assertFalse(daemon.mic.muted)
        daemon.set_mute(True)
        snap = daemon.snapshot()
        self.assertTrue(snap["audio"]["muted"])
        self.assertTrue(daemon.mic.muted)
        self.assertTrue(SettingsStore(state_dir / "settings.json").settings.mic_muted)

        daemon.toggle_mute()
        self.assertFalse(daemon.mic.muted)
        self.assertFalse(SettingsStore(state_dir / "settings.json").settings.mic_muted)
        self.assertFalse(daemon.snapshot()["audio"]["muted"])

    async def test_settings_update_applies_to_audio(self):
        daemon, _ = await self.make_daemon()
        daemon.update_setting("mic_gain_db", 12.0)
        self.assertEqual(daemon.mic.gain_db, 12.0)
        self.assertEqual(daemon.snapshot()["settings"]["mic_gain_db"], 12.0)
        daemon.update_setting("idle_timeout_s", 180)
        self.assertEqual(daemon.snapshot()["settings"]["idle_timeout_s"], 180)
        with self.assertRaises(Exception):
            daemon.update_setting("mic_gain_db", 5.0)

    async def test_presets_back_and_wheel(self):
        backend = ManualBackend()
        daemon, _ = await self.make_daemon(backend=backend)
        queue = daemon.hub.subscribe()

        await daemon.handle_input({"type": "key", "name": "preset", "value": 3})
        self.assertEqual(daemon.tab, "face")
        await daemon.handle_input({"type": "key", "name": "preset", "value": 9})
        self.assertEqual(daemon.tab, "face")
        await daemon.handle_input({"type": "key", "name": "preset", "value": "2"})
        self.assertEqual(daemon.tab, "face")
        await daemon.handle_input({"type": "key", "name": "back"})
        self.assertEqual(daemon.tab, "home")

        await daemon.handle_input({"type": "wheel", "delta": 2})
        wheel = await next_message(queue, lambda m: m["type"] == "input", 1.0)
        self.assertEqual(wheel, {"type": "input", "action": "wheel", "delta": 2})
        await daemon.handle_input({"type": "wheel", "delta": "bad"})
        await daemon.handle_input({"type": "wheel", "delta": 0})
        await daemon.handle_input({"type": "other"})

        # Back ends an active call before it changes tabs.
        await daemon.start_call()
        await asyncio.wait_for(backend.entered.wait(), 2.0)
        await daemon.handle_input({"type": "key", "name": "back"})
        snap = daemon.snapshot()
        self.assertFalse(snap["call"]["active"])
        self.assertEqual(snap["call"]["reason"], "user")
        self.assertEqual(daemon.tab, "home")
        daemon.hub.unsubscribe(queue)

    async def test_output_failure_keeps_call_and_warns(self):
        backend = ManualBackend()
        daemon, _ = await self.make_daemon(backend=backend)
        await daemon.start_call()
        await asyncio.wait_for(backend.entered.wait(), 2.0)
        queue = daemon.hub.subscribe()
        backend.hooks.output_failed("Audio output stopped: no device")
        snap = daemon.snapshot()
        self.assertEqual(snap["audio"]["output"]["error"], "Audio output stopped: no device")
        self.assertTrue(snap["audio"]["output"]["text_only"])
        self.assertTrue(snap["call"]["active"])
        warning = await next_message(queue, lambda m: m["type"] == "toast", 1.0)
        self.assertEqual(warning["level"], "warn")
        self.assertIn("Continuing with text only", warning["message"])
        # A stale generation is ignored.
        daemon.output_failed(backend.hooks.generation - 1, "stale error")
        self.assertEqual(daemon.snapshot()["audio"]["output"]["error"], "Audio output stopped: no device")
        await daemon.end_call()
        daemon.hub.unsubscribe(queue)

    async def test_unpaired_preflight_fails_without_starting_backend(self):
        backend = ManualBackend()
        daemon, _ = await self.make_daemon(sim=False, backend=backend, mic=SimMic())
        queue = daemon.hub.subscribe()
        await daemon.start_call()
        snap = daemon.snapshot()
        self.assertFalse(snap["call"]["active"])
        self.assertEqual(snap["call"]["phase"], "idle")
        self.assertEqual(snap["call"]["error_code"], "not_paired")
        self.assertTrue(snap["call"]["error"])
        self.assertEqual(snap["call"]["reason"], "error")
        self.assertEqual(snap["caption"]["source"], "error")
        self.assertEqual(snap["caption"]["text"], snap["call"]["error"])
        self.assertIn("Call failed:", snap["transcript"][-1]["text"])
        self.assertFalse(backend.entered.is_set())
        toast = await next_message(queue, lambda m: m["type"] == "toast", 1.0)
        self.assertEqual(toast["level"], "error")
        daemon.hub.unsubscribe(queue)

    async def test_snapshot_survives_repeated_calls(self):
        backend = ManualBackend()
        daemon, _ = await self.make_daemon(backend=backend)
        for index in range(2):
            await daemon.start_call()
            await asyncio.wait_for(backend.entered.wait(), 2.0)
            backend.entered.clear()
            backend.hooks.ready()
            backend.hooks.emit(TranscriptDelta(f"r{index}", f"Answer {index}"))
            backend.hooks.emit(TranscriptDone(f"r{index}", f"Answer {index}"))
            await daemon.end_call()
            snap = daemon.snapshot()
            self.assertFalse(snap["call"]["active"])
            self.assertTrue(any(e["text"] == f"Answer {index}" for e in snap["transcript"]))
            self.assertEqual(snap["last_reply"]["text"], f"Answer {index}")
        self.assertGreaterEqual(len(daemon.snapshot()["transcript"]), 6)

    async def test_bluetooth_routes_auto_and_falls_back_to_captions(self):
        mac = "AA:BB:CC:DD:EE:FF"
        fake = FakeBluetooth([bt_device(mac, connected=True)])
        daemon, _ = await self.make_daemon(
            sim=False, backend=ManualBackend(), mic=SimMic(), bluetooth=fake
        )
        daemon._devices = [{
            "id": "plughw:1,0", "kind": "device", "card": 1, "device": 0,
            "label": "USB DAC (plughw:1,0)",
        }]
        self.assertGreaterEqual(fake.refresh_calls, 1)

        snap = daemon.snapshot()
        self.assertIn("bluetooth", snap)
        self.assertTrue(snap["bluetooth"]["available"])
        self.assertEqual([d["mac"] for d in snap["bluetooth"]["devices"]], [mac])
        out = snap["audio"]["output"]
        self.assertEqual((out["kind"], out["resolved"], out["connected"], out["text_only"]),
                         ("bluetooth", "bt:" + mac, True, False))
        self.assertEqual([d["id"] for d in out["devices"]], ["plughw:1,0", "bt:" + mac])
        bt_entry = out["devices"][1]
        self.assertEqual((bt_entry["kind"], bt_entry["mac"], bt_entry["connected"]),
                         ("bluetooth", mac, True))

        # Explicit connected Bluetooth output does not reconnect.
        clean = daemon.update_setting("output_device", "bt:aa:bb:cc:dd:ee:ff")
        self.assertEqual(clean, "bt:" + mac)
        self.assertEqual(fake.connect_calls, [])
        snap = daemon.snapshot()
        self.assertEqual(snap["audio"]["output"]["selected"], "bt:" + mac)
        self.assertEqual(snap["audio"]["output"]["kind"], "bluetooth")

        # A disconnected selected speaker keeps captions as the fallback.
        fake.devices[0]["connected"] = False
        out = daemon.snapshot()["audio"]["output"]
        self.assertEqual((out["kind"], out["connected"], out["text_only"]),
                         ("bluetooth", False, True))
        self.assertEqual(out["label"], "Text only")

        # Auto skips offline Bluetooth and falls back to the USB DAC.
        daemon.update_setting("output_device", "auto")
        out = daemon.snapshot()["audio"]["output"]
        self.assertEqual((out["kind"], out["resolved"], out["text_only"]),
                         ("device", "plughw:1,0", False))

        # Explicit Bluetooth that vanished from BlueZ also stays captions-only.
        fake.devices[:] = []
        daemon.update_setting("output_device", "bt:" + mac)
        snap = daemon.snapshot()
        out = snap["audio"]["output"]
        self.assertEqual((out["kind"], out["connected"], out["text_only"]),
                         ("bluetooth", False, True))
        self.assertEqual(snap["bluetooth"]["devices"], [])

    async def test_bluetooth_connect_success_saves_output_and_toasts(self):
        mac = "AA:BB:CC:DD:EE:FF"
        fake = FakeBluetooth([bt_device(mac, paired=True, connected=False)])
        daemon, state_dir = await self.make_daemon(
            sim=False, backend=ManualBackend(), mic=SimMic(), bluetooth=fake
        )
        fake.on_connected = daemon._bluetooth_connected
        queue = daemon.hub.subscribe()
        clean = daemon.update_setting("output_device", "bt:aa:bb:cc:dd:ee:ff")
        self.assertEqual(clean, "bt:" + mac)
        self.assertEqual(fake.connect_calls, [mac])
        self.assertEqual(
            SettingsStore(state_dir / "settings.json").settings.output_device,
            "bt:" + mac,
        )
        toast = await next_message(queue, lambda m: m["type"] == "toast", 1.0)
        self.assertEqual(toast["level"], "info")
        self.assertIn("Connected to Kitchen Speaker", toast["message"])
        out = daemon.snapshot()["audio"]["output"]
        self.assertEqual((out["kind"], out["connected"], out["text_only"]),
                         ("bluetooth", True, False))
        daemon.hub.unsubscribe(queue)

    async def test_bluetooth_connect_failure_warns_and_keeps_captions(self):
        mac = "AA:BB:CC:DD:EE:FF"
        fake = FakeBluetooth(
            [bt_device(mac, paired=True, connected=False)],
            connect_result=(False, "The speaker did not connect."),
        )
        daemon, _ = await self.make_daemon(
            sim=False, backend=ManualBackend(), mic=SimMic(), bluetooth=fake
        )
        queue = daemon.hub.subscribe()
        daemon.update_setting("output_device", "bt:" + mac)
        self.assertEqual(fake.connect_calls, [mac])
        toast = await next_message(queue, lambda m: m["type"] == "toast", 1.0)
        self.assertEqual(toast["level"], "warn")
        self.assertIn("did not connect", toast["message"])
        out = daemon.snapshot()["audio"]["output"]
        self.assertEqual((out["connected"], out["text_only"]), (False, True))
        daemon.hub.unsubscribe(queue)

    async def test_bluetooth_actions_and_guards(self):
        mac = "AA:BB:CC:DD:EE:FF"
        fake = FakeBluetooth([bt_device(mac, paired=False, connected=False)])
        daemon, _ = await self.make_daemon(
            sim=False, backend=ManualBackend(), mic=SimMic(), bluetooth=fake
        )
        self.assertEqual((await daemon.start_bluetooth_scan()), (True, None))
        self.assertEqual(fake.scans, 1)
        self.assertEqual(await daemon.connect_bluetooth("bad"),
                         (False, "That is not a valid Bluetooth address."))
        self.assertEqual(fake.connect_calls, [])
        self.assertEqual(await daemon.connect_bluetooth(mac.lower()), (True, None))
        self.assertEqual(fake.connect_calls, [mac])

        # A connecting speaker blocks call start and Muse pairing.
        fake.connecting = True
        self.assertTrue(daemon.bluetooth.is_connecting())
        await daemon.start_call()
        snap = daemon.snapshot()
        self.assertFalse(snap["call"]["active"])
        self.assertEqual(snap["call"]["error_code"], "bluetooth_busy")
        ok, message = await daemon.start_pairing()
        self.assertFalse(ok)
        self.assertIn("Bluetooth speaker setup", message)
        fake.connecting = False

        # Open Muse pairing blocks Bluetooth actions.
        with mock.patch.object(daemon.pairing, "is_open", return_value=True):
            ok, message = await daemon.start_bluetooth_scan()
            self.assertFalse(ok)
            self.assertIn("Muse pairing is open", message)
            ok, message = await daemon.connect_bluetooth(mac)
            self.assertFalse(ok)
            self.assertIn("Muse pairing is open", message)
        self.assertEqual(fake.scans, 1)
        self.assertEqual(fake.connect_calls, [mac])

        # An active conversation blocks scanning and connecting.
        backend = ManualBackend()
        active_bluetooth = FakeBluetooth([bt_device(mac)])
        active, _ = await self.make_daemon(
            sim=True, backend=backend, bluetooth=active_bluetooth
        )
        await active.start_call()
        await asyncio.wait_for(backend.entered.wait(), 2.0)
        ok, message = await active.start_bluetooth_scan()
        self.assertFalse(ok)
        self.assertIn("End the conversation", message)
        ok, message = await active.connect_bluetooth(mac)
        self.assertFalse(ok)
        self.assertIn("End the conversation", message)
        self.assertEqual(active_bluetooth.scans, 0)
        self.assertEqual(active_bluetooth.connect_calls, [])
        await active.end_call()


if __name__ == "__main__":
    unittest.main()
