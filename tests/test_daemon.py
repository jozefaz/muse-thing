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
from musething.settings import SettingsError, SettingsStore  # noqa: E402
from musething.wakeword import WakeWordSetupError  # noqa: E402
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


class FakeWakeDetector:
    def __init__(self, sensitivity):
        self.sensitivity = sensitivity
        self.closed = False

    def close(self):
        self.closed = True


class FakeWakeListener:
    def __init__(self, harness, source, detector):
        self.harness = harness
        self.source = source
        self.detector = detector
        self.preroll_bytes = 48000
        self.backlog_bytes = 0
        self.closed = False
        self._wake = asyncio.Event()

    async def wait(self):
        await self._wake.wait()
        return True

    def trigger(self):
        self._wake.set()

    async def aclose(self):
        self.closed = True
        aclose = getattr(self.source, "aclose", None)
        if callable(aclose):
            try:
                await aclose()
            except Exception:
                pass


class WakeHarness:
    """Injected detector/listener doubles for daemon wake-word tests."""

    def __init__(self, unavailable=None):
        self.unavailable = unavailable
        self.detectors = []
        self.listeners = []

    def detector_factory(self, sensitivity):
        if self.unavailable is not None:
            raise WakeWordSetupError(self.unavailable, unavailable=True)
        detector = FakeWakeDetector(sensitivity)
        self.detectors.append(detector)
        return detector

    def listener_factory(self, source, detector):
        listener = FakeWakeListener(self, source, detector)
        self.listeners.append(listener)
        return listener

    def trigger(self):
        if not self.listeners:
            raise AssertionError("no wake listener")
        self.listeners[-1].trigger()


class WakeBackend:
    """Call double that records whether admitted wake audio was handed over."""

    name = "wake"
    sim = True

    def __init__(self):
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0
        self.mic = None
        self.hooks = None
        self.wake_input = "missing"
        self.reason = "user"

    async def run(self, *, mic, settings, hooks, **kwargs):
        self.calls += 1
        self.mic = mic
        self.hooks = hooks
        self.wake_input = kwargs.get("wake_input", "missing")
        self.entered.set()
        await self.release.wait()
        return self.reason


class FakeBluetooth:
    """In-memory Bluetooth controller double for daemon tests."""

    def __init__(self, devices=None, *, connect_result=(True, None), busy=False, connecting=False, name="Kitchen Speaker"):
        self.devices = [dict(device) for device in (devices or [])]
        self.connect_result = connect_result
        self.busy = busy
        self.connecting = connecting
        self.name = name
        self.on_connected = None
        self.on_disconnected = None
        self.on_forgotten = None
        self.other_paired = 0
        self.refresh_calls = 0
        self.scans = 0
        self.scan_result = (True, None)
        self.stop_scans = 0
        self.stop_scan_result = (True, None)
        self.connect_calls = []
        self.disconnect_calls = []
        self.disconnect_result = (True, None)
        self.forget_calls = []
        self.forget_result = (True, None)

    def snapshot(self):
        return {
            "available": True,
            "problem": None,
            "scanning": False,
            "busy": bool(self.busy or self.connecting),
            "action": "connect" if self.connecting else None,
            "pending_mac": None,
            "devices": [dict(device) for device in self.devices],
            "other_paired": int(self.other_paired),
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

    def stop_scan(self):
        self.stop_scans += 1
        return self.stop_scan_result

    def forget(self, mac):
        self.forget_calls.append(mac)
        ok, message = self.forget_result
        if ok:
            device = next((d for d in self.devices if d["mac"] == mac), None)
            name = device.get("name") if device else self.name
            self.devices = [d for d in self.devices if d["mac"] != mac]
            if self.on_forgotten is not None:
                self.on_forgotten(mac, name or self.name)
        return ok, message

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

    def disconnect(self, mac):
        self.disconnect_calls.append(mac)
        ok, message = self.disconnect_result
        if ok:
            device = next((d for d in self.devices if d["mac"] == mac), None)
            name = self.name
            if device is not None:
                device["connected"] = False
                name = device.get("name") or name
            if self.on_disconnected is not None:
                self.on_disconnected(mac, name)
        return ok, message


class DeferredBluetooth(FakeBluetooth):
    """Fake controller that finishes connections only when told to."""

    def __init__(self, devices=None):
        super().__init__(devices)
        self.pending_mac = None
        self.busy_rejections = 0

    def connect(self, mac):
        if self.pending_mac is not None:
            self.busy_rejections += 1
            return False, "Bluetooth is busy. Wait for the current action to finish."
        self.pending_mac = mac
        self.busy = True
        self.connect_calls.append(mac)
        return True, None

    def finish_connect(self):
        mac = self.pending_mac
        if mac is None:
            raise AssertionError("no pending connection")
        self.pending_mac = None
        self.busy = False
        for device in self.devices:
            if device["mac"] == mac:
                device["paired"] = True
                device["trusted"] = True
                device["connected"] = True
        if self.on_connected is not None:
            self.on_connected(mac, self.name)


class FakeOutput:
    """In-memory playback output for speaker test tests."""

    def __init__(self, *, fail=False, failed_flag=False, error="Speaker unplugged."):
        self.chunks = []
        self.started = False
        self.closed = False
        self.fail = fail
        self.failed_flag = failed_flag
        self.error = error
        self.failed = False

    def start(self):
        self.started = True
        if self.failed_flag:
            self.failed = True

    def write(self, pcm):
        if self.failed_flag:
            self.failed = True
            return 0
        if self.fail:
            self.failed = True
            raise OSError(self.error)
        self.chunks.append(pcm)
        return len(pcm)

    def close(self):
        self.closed = True


async def wait_until(predicate, timeout=1.5):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            raise AssertionError("timed out waiting for condition")
        await asyncio.sleep(0.005)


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
    async def make_daemon(
        self,
        *,
        sim=True,
        backend=None,
        mic=None,
        bluetooth=None,
        output_factory=None,
        wake_detector_factory=None,
        wake_listener_factory=None,
        long_press_s=0.75,
    ):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        daemon = MuseThingDaemon(
            sim=sim,
            state_dir=Path(tmp.name),
            enable_probes=False,
            backend=backend,
            mic=mic,
            bluetooth=bluetooth,
            output_factory=output_factory,
            wake_detector_factory=wake_detector_factory,
            wake_listener_factory=wake_listener_factory,
            long_press_s=long_press_s,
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
            ok, message = await daemon.forget_bluetooth(mac)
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
        ok, message = active.stop_bluetooth_scan()
        self.assertFalse(ok)
        self.assertIn("End the conversation", message)
        ok, message = await active.forget_bluetooth(mac)
        self.assertFalse(ok)
        self.assertIn("End the conversation", message)
        self.assertEqual(active_bluetooth.scans, 0)
        self.assertEqual(active_bluetooth.connect_calls, [])
        await active.end_call()

    async def test_key_down_up_and_long_press_overlay(self):
        daemon, _ = await self.make_daemon(backend=ManualBackend(), long_press_s=0.04)

        # A short press runs on release, not on key down.
        await daemon.handle_input({"type": "key", "name": "preset", "value": 3, "phase": "down"})
        self.assertEqual(daemon.tab, "home")
        self.assertEqual(daemon.snapshot()["input"]["held"], ["preset:3"])
        await daemon.handle_input({"type": "key", "name": "preset", "value": 3, "phase": "up"})
        snap = daemon.snapshot()
        self.assertEqual(snap["tab"], "face")
        self.assertEqual(snap["input"]["last_gesture"]["key"], "preset")
        self.assertEqual(snap["input"]["last_gesture"]["value"], 3)
        self.assertEqual(snap["input"]["last_gesture"]["gesture"], "short")
        self.assertEqual(snap["input"]["held"], [])

        # Holding Preset 4 opens Quick Settings. Release does not switch tabs.
        await daemon.handle_input({"type": "key", "name": "preset", "value": 4, "phase": "down"})
        self.assertIsNone(daemon.snapshot()["ui"]["overlay"])
        await asyncio.sleep(0.07)
        snap = daemon.snapshot()
        self.assertEqual(snap["ui"]["overlay"], "quick-settings")
        self.assertEqual(snap["ui"]["focus"], "qs-mute")
        self.assertEqual(snap["input"]["held"], ["preset:4"])
        await daemon.handle_input({"type": "key", "name": "preset", "value": 4, "phase": "up"})
        snap = daemon.snapshot()
        self.assertEqual(snap["ui"]["overlay"], "quick-settings")
        self.assertEqual(snap["tab"], "face")
        self.assertEqual(snap["input"]["last_gesture"]["gesture"], "long")
        self.assertGreaterEqual(snap["input"]["last_gesture"]["hold_ms"], 40)

        # Back short closes the overlay before returning Home.
        await daemon.handle_input({"type": "key", "name": "back", "phase": "down"})
        await daemon.handle_input({"type": "key", "name": "back", "phase": "up"})
        snap = daemon.snapshot()
        self.assertIsNone(snap["ui"]["overlay"])
        self.assertEqual(snap["tab"], "face")
        self.assertEqual(snap["input"]["last_gesture"]["gesture"], "short")

    async def test_dial_focus_activation_and_global_long_press(self):
        backend = ManualBackend()
        daemon, _ = await self.make_daemon(backend=backend, long_press_s=0.04)
        queue = daemon.hub.subscribe()
        try:
            # Dial selects the focused Settings control instead of toggling a call.
            daemon.set_tab("settings")
            daemon.set_focus("set-mute-btn")
            await daemon.handle_input({"type": "key", "name": "select", "phase": "down"})
            await daemon.handle_input({"type": "key", "name": "select", "phase": "up"})
            activate = await next_message(queue, lambda m: m["type"] == "input" and m["action"] == "activate", 1.0)
            self.assertEqual(activate["id"], "set-mute-btn")
            self.assertFalse(daemon.snapshot()["call"]["active"])

            # In an overlay, Dial short and long both activate the focused row.
            daemon.open_overlay("quick-settings")
            await daemon.handle_input({"type": "key", "name": "select", "phase": "down"})
            await daemon.handle_input({"type": "key", "name": "select", "phase": "up"})
            activate = await next_message(queue, lambda m: m["type"] == "input" and m["action"] == "activate", 1.0)
            self.assertEqual(activate["id"], "qs-mute")

            daemon.set_focus("qs-close")
            await daemon.handle_input({"type": "key", "name": "select", "phase": "down"})
            await asyncio.sleep(0.07)
            await daemon.handle_input({"type": "key", "name": "select", "phase": "up"})
            activate = await next_message(queue, lambda m: m["type"] == "input" and m["action"] == "activate", 1.0)
            self.assertEqual(activate["id"], "qs-close")
            snap = daemon.snapshot()
            self.assertEqual(snap["input"]["last_gesture"]["gesture"], "long")
            self.assertFalse(snap["call"]["active"])

            # Outside an overlay, Dial hold is the global Talk/End shortcut.
            daemon.close_overlay()
            daemon.set_tab("home")
            await daemon.handle_input({"type": "key", "name": "select", "phase": "down"})
            await asyncio.sleep(0.07)
            await daemon.handle_input({"type": "key", "name": "select", "phase": "up"})
            await asyncio.wait_for(backend.entered.wait(), 2.0)
            self.assertTrue(daemon.snapshot()["call"]["active"])
            self.assertEqual(daemon.snapshot()["input"]["last_gesture"]["gesture"], "long")

            # A short Dial press on Home ends the active call.
            await daemon.handle_input({"type": "key", "name": "select", "phase": "down"})
            await daemon.handle_input({"type": "key", "name": "select", "phase": "up"})
            await asyncio.sleep(0.05)
            snap = daemon.snapshot()
            self.assertFalse(snap["call"]["active"])
            self.assertEqual(snap["call"]["reason"], "user")
        finally:
            daemon.hub.unsubscribe(queue)

    async def test_long_press_matrix_ambient_and_back(self):
        daemon, _ = await self.make_daemon(backend=ManualBackend(), long_press_s=0.04)
        queue = daemon.hub.subscribe()
        try:
            async def long_press(name, value=None):
                event = {"type": "key", "name": name, "phase": "down"}
                if value is not None:
                    event["value"] = value
                await daemon.handle_input(event)
                await asyncio.sleep(0.07)
                await daemon.handle_input({"type": "key", "name": name, "value": value, "phase": "up"})

            await long_press("preset", 1)
            self.assertEqual(daemon.snapshot()["ui"]["overlay"], "quick-actions")
            self.assertEqual(daemon.snapshot()["ui"]["focus"], "qa-call")

            await long_press("preset", 3)
            self.assertEqual(daemon.snapshot()["ui"]["overlay"], "ambient")
            self.assertIsNone(daemon.snapshot()["ui"]["focus"])

            # Any wheel step wakes Ambient mode and is swallowed.
            while not queue.empty():
                queue.get_nowait()
            await daemon.handle_input({"type": "wheel", "delta": 1})
            self.assertIsNone(daemon.snapshot()["ui"]["overlay"])
            queued = []
            while not queue.empty():
                queued.append(json.loads(queue.get_nowait()))
            self.assertFalse(any(m.get("type") == "input" and m.get("action") == "wheel" for m in queued))

            # Any key also wakes Ambient and is swallowed (no preset switch or mute).
            await long_press("preset", 3)
            self.assertEqual(daemon.snapshot()["ui"]["overlay"], "ambient")
            await daemon.handle_input({"type": "key", "name": "preset", "value": 1, "phase": "down"})
            await daemon.handle_input({"type": "key", "name": "preset", "value": 1, "phase": "up"})
            self.assertIsNone(daemon.snapshot()["ui"]["overlay"])
            self.assertEqual(daemon.tab, "home")
            await long_press("preset", 3)
            muted_before = daemon.snapshot()["audio"]["muted"]
            await daemon.handle_input({"type": "key", "name": "mute", "phase": "down"})
            await daemon.handle_input({"type": "key", "name": "mute", "phase": "up"})
            self.assertIsNone(daemon.snapshot()["ui"]["overlay"])
            self.assertEqual(daemon.snapshot()["audio"]["muted"], muted_before)

            # Preset 2 hold closes an overlay, opens Chat, and asks for latest reply.
            daemon.open_overlay("quick-actions")
            await long_press("preset", 2)
            jump = await next_message(queue, lambda m: m["type"] == "input" and m["action"] == "jump-latest", 1.0)
            self.assertEqual(jump["action"], "jump-latest")
            snap = daemon.snapshot()
            self.assertEqual(snap["tab"], "chat")
            self.assertIsNone(snap["ui"]["overlay"])
            self.assertEqual(snap["input"]["last_gesture"]["gesture"], "long")

            # Mute hold outside a call opens Quick Settings without toggling mute.
            await long_press("mute")
            snap = daemon.snapshot()
            self.assertEqual(snap["ui"]["overlay"], "quick-settings")
            self.assertFalse(snap["audio"]["muted"])

            # Back hold closes the overlay and goes Home, but leaves a call active.
            backend = ManualBackend()
            daemon.backend = backend
            daemon.close_overlay()
            daemon.set_tab("settings")
            await daemon.start_call()
            await asyncio.wait_for(backend.entered.wait(), 2.0)
            daemon.open_overlay("quick-settings")
            await long_press("back")
            snap = daemon.snapshot()
            self.assertIsNone(snap["ui"]["overlay"])
            self.assertEqual(snap["tab"], "home")
            self.assertTrue(snap["call"]["active"])
        finally:
            daemon.hub.unsubscribe(queue)

    async def test_momentary_mute_hold_during_call(self):
        backend = ManualBackend()
        daemon, state_dir = await self.make_daemon(backend=backend, long_press_s=0.04)
        await daemon.start_call()
        await asyncio.wait_for(backend.entered.wait(), 2.0)

        # Holding Mute during a call mutes at once, but does not save the latch.
        await daemon.handle_input({"type": "key", "name": "mute", "phase": "down"})
        snap = daemon.snapshot()
        self.assertTrue(snap["audio"]["muted"])
        self.assertTrue(daemon.mic.muted)
        self.assertFalse(daemon.settings.mic_muted)
        await asyncio.sleep(0.07)
        self.assertTrue(daemon.mic.muted)
        await daemon.handle_input({"type": "key", "name": "mute", "phase": "up"})
        snap = daemon.snapshot()
        self.assertFalse(snap["audio"]["muted"])
        self.assertFalse(daemon.settings.mic_muted)
        self.assertFalse(SettingsStore(state_dir / "settings.json").settings.mic_muted)
        self.assertEqual(snap["input"]["last_gesture"]["gesture"], "long")

        # A short press still toggles the saved latch.
        await daemon.handle_input({"type": "key", "name": "mute", "phase": "down"})
        await daemon.handle_input({"type": "key", "name": "mute", "phase": "up"})
        snap = daemon.snapshot()
        self.assertTrue(snap["audio"]["muted"])
        self.assertTrue(daemon.settings.mic_muted)
        self.assertEqual(snap["input"]["last_gesture"]["gesture"], "short")

        # A latched mute temporarily unmutes while held, then re-latches.
        await daemon.handle_input({"type": "key", "name": "mute", "phase": "down"})
        self.assertFalse(daemon.mic.muted)
        self.assertTrue(daemon.settings.mic_muted)
        await asyncio.sleep(0.07)
        self.assertFalse(daemon.mic.muted)
        await daemon.handle_input({"type": "key", "name": "mute", "phase": "up"})
        self.assertTrue(daemon.mic.muted)
        self.assertTrue(daemon.settings.mic_muted)

        # A short press while latched unmutes and saves that state.
        await daemon.handle_input({"type": "key", "name": "mute", "phase": "down"})
        await daemon.handle_input({"type": "key", "name": "mute", "phase": "up"})
        self.assertFalse(daemon.mic.muted)
        self.assertFalse(daemon.settings.mic_muted)

    async def test_overlay_and_focus_validation(self):
        daemon, _ = await self.make_daemon()
        # A fresh device auto-opens the setup wizard; close it first.
        self.assertEqual(daemon.snapshot()["ui"]["overlay"], "setup")
        self.assertEqual(daemon.snapshot()["onboarding"]["step"], "welcome")
        daemon.close_overlay()
        for bad in ("bogus", "", None):
            with self.subTest(bad=bad):
                with self.assertRaises(Exception):
                    daemon.open_overlay(bad)
        self.assertIsNone(daemon.snapshot()["ui"]["overlay"])
        daemon.open_overlay("output")
        snap = daemon.snapshot()
        self.assertEqual(snap["ui"], {"overlay": "output", "focus": "out-auto", "stack": ["output"]})
        for bad in ("bad focus", "x" * 81, 123):
            with self.subTest(bad=bad):
                with self.assertRaises(Exception):
                    daemon.set_focus(bad)
        daemon.set_focus("out-dev:bt:AA:BB:CC:DD:EE:FF")
        self.assertEqual(daemon.snapshot()["ui"]["focus"], "out-dev:bt:AA:BB:CC:DD:EE:FF")
        daemon.set_focus(None)
        self.assertIsNone(daemon.snapshot()["ui"]["focus"])

    async def test_setup_wizard_auto_open_progress_and_finish(self):
        backend = ManualBackend()
        daemon, state_dir = await self.make_daemon(backend=backend)
        snap = daemon.snapshot()
        self.assertEqual(snap["ui"]["overlay"], "setup")
        self.assertEqual(snap["ui"]["focus"], "setup-primary")
        ob = snap["onboarding"]
        self.assertFalse(ob["complete"])
        self.assertTrue(ob["active"])
        self.assertEqual(ob["step"], "welcome")
        self.assertEqual(ob["step_index"], 0)
        self.assertEqual(ob["total_steps"], 6)
        self.assertEqual(ob["steps"], ["welcome", "network", "token", "pairing", "speaker", "tour"])
        self.assertEqual(ob["skipped_steps"], [])

        # Dial selects the focused wizard button instead of starting a call.
        queue = daemon.hub.subscribe()
        try:
            await daemon.handle_input({"type": "key", "name": "select", "phase": "down"})
            await daemon.handle_input({"type": "key", "name": "select", "phase": "up"})
            activate = await next_message(
                queue, lambda m: m["type"] == "input" and m["action"] == "activate", 1.0
            )
            self.assertEqual(activate["id"], "setup-primary")
            self.assertFalse(daemon.snapshot()["call"]["active"])
        finally:
            daemon.hub.unsubscribe(queue)

        daemon.setup_next()
        self.assertEqual(daemon.snapshot()["onboarding"]["step"], "network")
        self.assertEqual(SettingsStore(state_dir / "settings.json").settings.onboarding_step, "network")
        daemon.setup_prev()
        self.assertEqual(daemon.snapshot()["onboarding"]["step"], "welcome")
        daemon.setup_prev()
        self.assertEqual(daemon.snapshot()["onboarding"]["step"], "welcome")

        daemon.setup_next()
        daemon.setup_skip()
        ob = daemon.snapshot()["onboarding"]
        self.assertEqual((ob["step"], ob["skipped_steps"]), ("token", ["network"]))
        for expected in ("pairing", "speaker", "tour"):
            daemon.setup_next()
            self.assertEqual(daemon.snapshot()["onboarding"]["step"], expected)
        daemon.setup_next()
        snap = daemon.snapshot()
        self.assertIsNone(snap["ui"]["overlay"])
        self.assertEqual(snap["tab"], "home")
        ob = snap["onboarding"]
        self.assertTrue(ob["complete"])
        self.assertFalse(ob["active"])
        self.assertEqual(ob["step"], "welcome")
        self.assertEqual(ob["skipped_steps"], ["network"])
        saved = SettingsStore(state_dir / "settings.json").settings
        self.assertTrue(saved.onboarding_complete)
        self.assertEqual(saved.onboarding_step, "welcome")
        self.assertEqual(saved.onboarding_skipped, ["network"])

        # Replay the tour after completion, then skip it.
        self.assertEqual(daemon.start_setup("tour"), "tour")
        snap = daemon.snapshot()
        self.assertEqual(snap["ui"]["overlay"], "setup")
        self.assertEqual(snap["ui"]["focus"], "setup-primary")
        self.assertTrue(snap["onboarding"]["active"])
        self.assertEqual(snap["onboarding"]["step"], "tour")
        self.assertTrue(snap["onboarding"]["complete"])
        daemon.setup_skip()
        ob = daemon.snapshot()["onboarding"]
        self.assertTrue(ob["complete"])
        self.assertIn("tour", ob["skipped_steps"])
        self.assertIsNone(daemon.snapshot()["ui"]["overlay"])
        with self.assertRaises(Exception):
            daemon.start_setup("bogus")

    async def test_setup_close_resume_restart_and_explore_first(self):
        daemon, state_dir = await self.make_daemon(backend=ManualBackend())
        daemon.setup_next()
        daemon.setup_next()
        self.assertEqual(daemon.snapshot()["onboarding"]["step"], "token")
        daemon.close_overlay()
        snap = daemon.snapshot()
        self.assertIsNone(snap["ui"]["overlay"])
        self.assertFalse(snap["onboarding"]["active"])
        self.assertEqual(snap["onboarding"]["step"], "token")
        await daemon.stop()

        # A restart resumes the saved step and opens the wizard again.
        again = MuseThingDaemon(
            sim=True, state_dir=state_dir, enable_probes=False, backend=ManualBackend()
        )
        await again.start()
        self.addAsyncCleanup(again.stop)
        snap = again.snapshot()
        self.assertEqual(snap["ui"]["overlay"], "setup")
        self.assertEqual(snap["ui"]["focus"], "setup-primary")
        self.assertEqual(snap["onboarding"]["step"], "token")
        self.assertFalse(snap["onboarding"]["complete"])

        # "I'll explore first" closes the guide and does not auto-open it again.
        again.setup_prev()
        again.setup_prev()
        self.assertEqual(again.snapshot()["onboarding"]["step"], "welcome")
        again.setup_skip()
        snap = again.snapshot()
        self.assertIsNone(snap["ui"]["overlay"])
        self.assertTrue(snap["onboarding"]["complete"])
        self.assertEqual(snap["onboarding"]["step"], "welcome")
        self.assertTrue(SettingsStore(state_dir / "settings.json").settings.onboarding_complete)

        # Starting from Help after completion begins at welcome.
        self.assertEqual(again.start_setup(), "welcome")
        again.close_overlay()
        again.open_overlay("legend")
        snap = again.snapshot()
        self.assertEqual(snap["ui"]["overlay"], "legend")
        self.assertEqual(snap["ui"]["focus"], "legend-tab-buttons")

    async def test_output_volume_persists_per_route_and_requires_speaker(self):
        mac = "AA:BB:CC:DD:EE:FF"
        fake = FakeBluetooth([bt_device(mac, connected=True)])
        daemon, state_dir = await self.make_daemon(
            sim=False, backend=ManualBackend(), mic=SimMic(), bluetooth=fake
        )
        daemon._devices = [{
            "id": "plughw:1,0", "kind": "device", "card": 1, "device": 0,
            "label": "USB DAC (plughw:1,0)",
        }]
        out = daemon.snapshot()["audio"]["output"]
        self.assertEqual((out["kind"], out["volume_class"], out["volume"]), ("bluetooth", "bluetooth", 70))
        self.assertEqual(out["volumes"], {"bluetooth": 70, "device": 70})

        self.assertEqual(daemon.update_setting("output_volume", 40), 40)
        out = daemon.snapshot()["audio"]["output"]
        self.assertEqual((out["volume_class"], out["volume"]), ("bluetooth", 40))
        snap = daemon.snapshot()
        self.assertEqual((snap["settings"]["volume_bluetooth"], snap["settings"]["volume_device"]), (40, 70))
        self.assertIn(40, snap["choices"]["output_volume"])
        saved = SettingsStore(state_dir / "settings.json").settings
        self.assertEqual((saved.volume_bluetooth, saved.volume_device), (40, 70))

        daemon.update_setting("output_device", "plughw:1,0")
        out = daemon.snapshot()["audio"]["output"]
        self.assertEqual((out["kind"], out["volume_class"], out["volume"]), ("device", "device", 70))
        self.assertEqual(daemon.update_setting("output_volume", 90), 90)
        saved = SettingsStore(state_dir / "settings.json").settings
        self.assertEqual((saved.volume_bluetooth, saved.volume_device), (40, 90))

        # Each route keeps its own memory.
        daemon.update_setting("output_device", "bt:" + mac)
        self.assertEqual(daemon.snapshot()["audio"]["output"]["volume"], 40)
        daemon.update_setting("output_device", "plughw:1,0")
        self.assertEqual(daemon.snapshot()["audio"]["output"]["volume"], 90)

        for bad in (55, 110, True, "50"):
            with self.subTest(bad=bad):
                with self.assertRaises(Exception):
                    daemon.update_setting("output_volume", bad)

        # Captions only and simulator have no active speaker to adjust.
        daemon.update_setting("output_device", "none")
        out = daemon.snapshot()["audio"]["output"]
        self.assertEqual((out["volume_class"], out["volume"]), (None, None))
        with self.assertRaises(Exception):
            daemon.update_setting("output_volume", 50)
        sim, _ = await self.make_daemon()
        with self.assertRaises(Exception):
            sim.update_setting("output_volume", 50)

    async def test_output_offline_states_and_disconnect_action(self):
        mac = "AA:BB:CC:DD:EE:FF"
        fake = FakeBluetooth([bt_device(mac, connected=True)])
        daemon, state_dir = await self.make_daemon(
            sim=False, backend=ManualBackend(), mic=SimMic(), bluetooth=fake
        )
        daemon._devices = [{
            "id": "plughw:1,0", "kind": "device", "card": 1, "device": 0,
            "label": "USB DAC (plughw:1,0)",
        }]
        fake.on_disconnected = daemon._bluetooth_disconnected
        daemon.update_setting("output_device", "bt:" + mac)
        self.assertEqual(daemon.snapshot()["audio"]["output"]["kind"], "bluetooth")

        queue = daemon.hub.subscribe()
        self.assertEqual(await daemon.disconnect_bluetooth(mac.lower()), (True, None))
        self.assertEqual(fake.disconnect_calls, [mac])
        toast = await next_message(queue, lambda m: m["type"] == "toast", 1.0)
        self.assertEqual(toast["level"], "info")
        self.assertIn("Disconnected from Kitchen Speaker", toast["message"])
        daemon.hub.unsubscribe(queue)

        snap = daemon.snapshot()
        self.assertFalse(snap["bluetooth"]["devices"][0]["connected"])
        out = snap["audio"]["output"]
        self.assertEqual(out["selected"], "bt:" + mac)
        self.assertEqual(
            (out["kind"], out["connected"], out["offline"], out["offline_kind"], out["text_only"], out["label"]),
            ("bluetooth", False, True, "bluetooth", True, "Text only"),
        )
        self.assertIsNone(out["volume"])
        self.assertIsNone(out["volume_class"])
        self.assertEqual(SettingsStore(state_dir / "settings.json").settings.output_device, "bt:" + mac)
        with self.assertRaises(Exception):
            daemon.update_setting("output_volume", 50)

        # Auto skips the offline Bluetooth speaker and uses the USB DAC.
        daemon.update_setting("output_device", "auto")
        out = daemon.snapshot()["audio"]["output"]
        self.assertEqual((out["kind"], out["resolved"], out["text_only"], out["volume_class"]),
                         ("device", "plughw:1,0", False, "device"))

        # An unplugged USB DAC falls back to captions with an offline state.
        daemon.update_setting("output_device", "plughw:1,0")
        daemon._devices[:] = []
        out = daemon.snapshot()["audio"]["output"]
        self.assertEqual(
            (out["kind"], out["connected"], out["offline"], out["offline_kind"], out["text_only"], out["label"]),
            ("device", False, True, "usb", True, "Text only"),
        )
        self.assertIsNone(out["volume"])

        self.assertEqual(
            await daemon.disconnect_bluetooth("bad"),
            (False, "That is not a valid Bluetooth address."),
        )

    async def test_speaker_test_chime_volume_failure_and_stop_on_call(self):
        mac = "AA:BB:CC:DD:EE:FF"
        fake = FakeBluetooth([bt_device(mac, connected=True)])
        made = []
        pending_outputs = []

        def factory(choice):
            out = pending_outputs.pop(0) if pending_outputs else FakeOutput()
            made.append((choice, out))
            return out

        backend = ManualBackend()
        daemon, _ = await self.make_daemon(
            sim=False, backend=backend, mic=SimMic(), bluetooth=fake, output_factory=factory
        )
        daemon._devices = []
        daemon.speaker_test_seconds = 0.04
        daemon.update_setting("output_volume", 50)
        queue = daemon.hub.subscribe()

        started, message = await daemon.test_speaker()
        self.assertEqual((started, message), (True, None))
        playing = daemon.snapshot()["audio"]["output"]["test"]
        self.assertTrue(playing["active"])
        self.assertEqual((playing["status"], playing["volume"]), ("playing", 50))
        await wait_until(lambda: daemon._speaker_test_task is None or daemon._speaker_test_task.done())
        result = daemon.snapshot()["audio"]["output"]["test"]
        self.assertFalse(result["active"])
        self.assertEqual(result["status"], "ok")
        self.assertIn("Speaker ready on Kitchen Speaker", result["message"])
        self.assertIn("50%", result["message"])
        self.assertEqual(len(made), 1)
        choice, out = made[0]
        self.assertEqual((choice["kind"], choice["connected"]), ("bluetooth", True))
        self.assertTrue(out.started)
        self.assertTrue(out.closed)
        pcm = b"".join(out.chunks)
        self.assertEqual(len(pcm), 1920)
        self.assertNotEqual(pcm, b"\x00" * len(pcm))
        toast = await next_message(queue, lambda m: m["type"] == "toast" and "Speaker ready" in m["message"], 1.0)
        self.assertEqual(toast["level"], "info")

        # A raised write failure reports visibly and closes the output.
        pending_outputs.append(FakeOutput(fail=True, error="Speaker unplugged."))
        self.assertEqual((await daemon.test_speaker())[0], True)
        await wait_until(lambda: daemon._speaker_test_task is None or daemon._speaker_test_task.done())
        result = daemon.snapshot()["audio"]["output"]["test"]
        self.assertEqual(result["status"], "error")
        self.assertIn("Speaker test failed: Speaker unplugged.", result["message"])
        self.assertIn("Captions stay on.", result["message"])
        self.assertTrue(made[-1][1].closed)
        toast = await next_message(queue, lambda m: m["type"] == "toast" and "Speaker test failed" in m["message"], 1.0)
        self.assertEqual(toast["level"], "warn")

        # ResilientOutput-style failure flags are detected too.
        pending_outputs.append(FakeOutput(failed_flag=True, error="Audio output stopped: no device"))
        await daemon.test_speaker()
        await wait_until(lambda: daemon._speaker_test_task is None or daemon._speaker_test_task.done())
        result = daemon.snapshot()["audio"]["output"]["test"]
        self.assertEqual(result["status"], "error")
        self.assertIn("Audio output stopped: no device", result["message"])
        await next_message(queue, lambda m: m["type"] == "toast" and "Speaker test failed" in m["message"], 1.0)

        # Captions only reports the exact reason and does not create output.
        daemon.update_setting("output_device", "none")
        before = len(made)
        started, message = await daemon.test_speaker()
        self.assertEqual((started, message), (False, "Captions only — connect a speaker."))
        result = daemon.snapshot()["audio"]["output"]["test"]
        self.assertEqual((result["status"], result["message"]), ("captions", "Captions only — connect a speaker."))
        self.assertEqual(len(made), before)
        toast = await next_message(queue, lambda m: m["type"] == "toast" and "Captions only" in m["message"], 1.0)
        self.assertEqual(toast["level"], "info")

        # An active call blocks tests, and a new call stops a running test.
        daemon.update_setting("output_device", "bt:" + mac)
        with mock.patch.object(daemon, "refresh_muse_status", return_value=False):
            daemon._muse["paired"] = True
            await daemon.start_call()
            await asyncio.wait_for(backend.entered.wait(), 2.0)
            started, message = await daemon.test_speaker()
            self.assertEqual((started, message), (False, "End the conversation before testing the speaker."))
            self.assertEqual((await daemon.disconnect_bluetooth(mac))[0], False)
            await daemon.end_call()
            backend.entered.clear()

            daemon.speaker_test_seconds = 1.0
            pending_outputs.append(FakeOutput())
            self.assertEqual((await daemon.test_speaker())[0], True)
            long_out = made[-1][1]
            await wait_until(lambda: long_out.started)
            # A second test is rejected while the chime is playing.
            self.assertEqual(await daemon.test_speaker(), (False, "Speaker test is already playing."))
            await daemon.start_call()
            await asyncio.wait_for(backend.entered.wait(), 2.0)
            result = daemon.snapshot()["audio"]["output"]["test"]
            self.assertFalse(result["active"])
            self.assertEqual(result["status"], "stopped")
            self.assertIn("stopped for the call", result["message"])
            self.assertTrue(long_out.closed)
            await daemon.end_call()
        daemon.hub.unsubscribe(queue)

        sim, _ = await self.make_daemon()
        started, message = await sim.test_speaker()
        self.assertEqual((started, message), (False, "Captions only — connect a speaker."))
        self.assertEqual(sim.snapshot()["audio"]["output"]["test"]["status"], "captions")

    async def test_bluetooth_scan_stop_forget_alias_and_phone_hint(self):
        mac = "AA:BB:CC:DD:EE:FF"
        fake = FakeBluetooth([bt_device(mac, connected=True)])
        fake.other_paired = 1
        daemon, state_dir = await self.make_daemon(
            sim=False, backend=ManualBackend(), mic=SimMic(), bluetooth=fake
        )
        daemon._devices = []
        fake.on_forgotten = daemon._bluetooth_forgotten
        fake.on_connected = daemon._bluetooth_connected
        snap = daemon.snapshot()
        self.assertEqual(snap["bluetooth"]["other_paired"], 1)

        # Rename saves an alias and shows it in the Bluetooth list and output list.
        daemon.update_setting("output_device", "bt:" + mac)
        self.assertEqual(daemon.rename_bluetooth(mac, "  Desk   Speaker "), "Desk Speaker")
        snap = daemon.snapshot()
        self.assertEqual(snap["bluetooth"]["devices"][0]["name"], "Desk Speaker")
        self.assertEqual(snap["bluetooth"]["devices"][0]["alias"], "Desk Speaker")
        self.assertEqual(snap["audio"]["output"]["label"], "Desk Speaker (Bluetooth)")
        self.assertEqual(snap["audio"]["output"]["devices"][0]["label"], "Desk Speaker (Bluetooth)")
        saved = SettingsStore(state_dir / "settings.json").settings
        self.assertEqual(saved.bluetooth_aliases, {mac: "Desk Speaker"})

        with mock.patch.object(daemon.store, "save", side_effect=OSError("disk full")):
            with self.assertRaises(SettingsError):
                daemon.rename_bluetooth(mac, "Saved?")
        self.assertEqual(daemon.snapshot()["settings"]["bluetooth_aliases"], {mac: "Desk Speaker"})

        with self.assertRaises(SettingsError):
            daemon.rename_bluetooth("bad", "Name")
        with self.assertRaises(SettingsError):
            daemon.rename_bluetooth(mac, "x" * 41)
        with self.assertRaises(SettingsError):
            daemon.rename_bluetooth(mac, 42)

        # Stop scan goes through the controller and errors are shown.
        self.assertEqual(daemon.stop_bluetooth_scan(), (True, None))
        self.assertEqual(fake.stop_scans, 1)
        fake.stop_scan_result = (False, "No Bluetooth scan is running.")
        self.assertEqual(daemon.stop_bluetooth_scan(), (False, "No Bluetooth scan is running."))

        # Forget removes the device, clears the alias/last speaker, and resets output to auto.
        self.assertEqual(daemon.rename_bluetooth(mac, ""), "")
        self.assertEqual(daemon.rename_bluetooth(mac, "Kitchen"), "Kitchen")
        daemon._save_settings()
        daemon.settings.last_bluetooth_mac = mac
        daemon._save_settings()
        self.assertEqual(await daemon.forget_bluetooth(mac.lower()), (True, None))
        self.assertEqual(fake.forget_calls, [mac])
        snap = daemon.snapshot()
        self.assertEqual(snap["bluetooth"]["devices"], [])
        self.assertEqual(snap["audio"]["output"]["selected"], "auto")
        self.assertEqual(snap["settings"]["bluetooth_aliases"], {})
        self.assertEqual(snap["settings"]["last_bluetooth_mac"], "")
        self.assertEqual(fake.forget_calls, [mac])
        saved = SettingsStore(state_dir / "settings.json").settings
        self.assertEqual((saved.output_device, saved.bluetooth_aliases, saved.last_bluetooth_mac), ("auto", {}, ""))
        self.assertEqual(await daemon.forget_bluetooth("bad"), (False, "That is not a valid Bluetooth address."))

    async def test_boot_auto_reconnects_last_speaker_only_when_wanted(self):
        mac = "AA:BB:CC:DD:EE:FF"
        for selected, expect_connect in (("auto", True), ("bt:" + mac, True), ("plughw:1,0", False), ("none", False)):
            with self.subTest(selected=selected):
                tmp = tempfile.TemporaryDirectory()
                self.addCleanup(tmp.cleanup)
                state_dir = Path(tmp.name)
                (state_dir / "settings.json").write_text(json.dumps({
                    "output_device": selected,
                    "last_bluetooth_mac": mac,
                    "onboarding_complete": True,
                }))
                fake = FakeBluetooth([bt_device(mac, connected=False)])
                daemon = MuseThingDaemon(
                    sim=False, state_dir=state_dir, enable_probes=False,
                    backend=ManualBackend(), mic=SimMic(), bluetooth=fake,
                )
                fake.on_connected = daemon._bluetooth_connected
                self.addAsyncCleanup(daemon.stop)
                await daemon.start()
                if expect_connect:
                    await wait_until(lambda: mac in fake.connect_calls)
                    self.assertEqual(daemon.snapshot()["settings"]["output_device"], selected)
                    self.assertTrue(daemon.snapshot()["bluetooth"]["devices"][0]["connected"])
                    saved = SettingsStore(state_dir / "settings.json").settings
                    self.assertEqual(saved.last_bluetooth_mac, mac)
                    self.assertEqual(saved.output_device, selected)
                else:
                    self.assertEqual(fake.connect_calls, [])
                    saved = SettingsStore(state_dir / "settings.json").settings
                    self.assertEqual(saved.last_bluetooth_mac, mac)

    async def test_boot_auto_reconnect_waits_for_refresh_and_retries(self):
        mac = "AA:BB:CC:DD:EE:FF"
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state_dir = Path(tmp.name)
        (state_dir / "settings.json").write_text(json.dumps({
            "output_device": "auto",
            "last_bluetooth_mac": mac,
            "onboarding_complete": True,
        }))
        fake = FakeBluetooth([bt_device(mac, connected=False)])
        fake.refreshing = True
        real_connect = fake.connect
        attempts = []

        def flaky_connect(target):
            attempts.append(target)
            if len(attempts) == 1:
                return False, "Bluetooth is still starting."
            return real_connect(target)

        fake.connect = flaky_connect
        daemon = MuseThingDaemon(
            sim=False, state_dir=state_dir, enable_probes=False,
            backend=ManualBackend(), mic=SimMic(), bluetooth=fake,
        )
        fake.on_connected = daemon._bluetooth_connected
        self.addAsyncCleanup(daemon.stop)
        with mock.patch("musething.daemon.AUTO_RECONNECT_DELAYS", (0.0, 0.02)):
            await daemon.start()
            await asyncio.sleep(0.05)
            self.assertEqual(attempts, [])
            fake.refreshing = False
            await wait_until(lambda: mac in fake.connect_calls)
        self.assertTrue(daemon.snapshot()["bluetooth"]["devices"][0]["connected"])
        self.assertEqual(attempts, [mac, mac])
        saved = SettingsStore(state_dir / "settings.json").settings
        self.assertEqual((saved.output_device, saved.last_bluetooth_mac), ("auto", mac))

    async def test_failed_boot_auto_reconnect_does_not_skip_manual_output_save(self):
        mac = "AA:BB:CC:DD:EE:FF"
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state_dir = Path(tmp.name)
        (state_dir / "settings.json").write_text(json.dumps({
            "output_device": "auto",
            "last_bluetooth_mac": mac,
            "onboarding_complete": True,
        }))
        fake = DeferredBluetooth([bt_device(mac, connected=False)])
        daemon = MuseThingDaemon(
            sim=False, state_dir=state_dir, enable_probes=False,
            backend=ManualBackend(), mic=SimMic(), bluetooth=fake,
        )
        fake.on_connected = daemon._bluetooth_connected
        self.addAsyncCleanup(daemon.stop)
        await daemon.start()
        # Start a manual connection before the boot auto-reconnect task runs.
        self.assertEqual(await daemon.connect_bluetooth(mac), (True, None))
        self.assertEqual(fake.connect_calls, [mac])
        # The boot attempt fails busy while the manual connection is in flight.
        await wait_until(lambda: fake.busy_rejections == 1)
        fake.finish_connect()
        snap = daemon.snapshot()
        self.assertEqual(snap["settings"]["output_device"], "bt:" + mac)
        self.assertEqual(snap["audio"]["output"]["selected"], "bt:" + mac)
        saved = SettingsStore(state_dir / "settings.json").settings
        self.assertEqual(saved.output_device, "bt:" + mac)

    async def test_late_boot_auto_reconnect_preserves_explicit_output_selection(self):
        mac_a = "AA:BB:CC:DD:EE:FF"
        mac_b = "11:22:33:44:55:66"
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state_dir = Path(tmp.name)
        (state_dir / "settings.json").write_text(json.dumps({
            "output_device": "auto",
            "last_bluetooth_mac": mac_a,
            "onboarding_complete": True,
        }))
        fake = DeferredBluetooth([
            bt_device(mac_a, name="Kitchen Speaker", connected=False),
            bt_device(mac_b, name="Office Speaker", connected=False),
        ])
        daemon = MuseThingDaemon(
            sim=False, state_dir=state_dir, enable_probes=False,
            backend=ManualBackend(), mic=SimMic(), bluetooth=fake,
        )
        fake.on_connected = daemon._bluetooth_connected
        self.addAsyncCleanup(daemon.stop)
        await daemon.start()
        await wait_until(lambda: fake.pending_mac == mac_a)
        daemon.update_setting("output_device", "bt:" + mac_b)
        self.assertEqual(fake.busy_rejections, 1)
        fake.finish_connect()
        snap = daemon.snapshot()
        self.assertEqual(snap["settings"]["output_device"], "bt:" + mac_b)
        self.assertEqual(snap["audio"]["output"]["selected"], "bt:" + mac_b)
        saved = SettingsStore(state_dir / "settings.json").settings
        self.assertEqual(saved.output_device, "bt:" + mac_b)

    async def test_wake_word_starts_call_then_rearms_after_no_speech(self):
        harness = WakeHarness()
        backend = WakeBackend()
        daemon, _ = await self.make_daemon(
            backend=backend,
            wake_detector_factory=harness.detector_factory,
            wake_listener_factory=harness.listener_factory,
        )
        self.assertEqual(daemon.snapshot()["wake"]["state"], "off")
        daemon.update_setting("wake_word_enabled", True)
        await wait_until(
            lambda: daemon.snapshot()["wake"]["state"] == "listening"
            and len(harness.listeners) == 1
        )
        self.assertTrue(daemon.mic.active)
        self.assertEqual(harness.detectors[0].sensitivity, "default")
        self.assertEqual(
            daemon.snapshot()["caption"]["text"],
            "Say “Hey Muse” or press the dial.",
        )
        self.assertFalse(harness.listeners[0].closed)

        daemon.open_overlay("ambient")
        self.assertEqual(daemon.snapshot()["ui"]["overlay"], "ambient")
        harness.trigger()
        await asyncio.wait_for(backend.entered.wait(), 2.0)
        snap = daemon.snapshot()
        self.assertTrue(snap["call"]["active"])
        self.assertIsNone(snap["ui"]["overlay"])
        self.assertEqual(snap["wake"]["state"], "paused")
        self.assertIs(backend.wake_input, harness.listeners[0])
        self.assertEqual(backend.wake_input.preroll_bytes, 48000)

        backend.reason = "no_speech"
        backend.release.set()
        await wait_until(
            lambda: not daemon.snapshot()["call"]["active"]
            and len(harness.listeners) >= 2
            and daemon.snapshot()["wake"]["state"] == "listening"
        )
        self.assertTrue(harness.listeners[0].closed)
        self.assertIsNot(harness.listeners[1], harness.listeners[0])
        self.assertFalse(harness.listeners[1].closed)
        self.assertFalse(harness.detectors[0].closed)
        self.assertTrue(daemon.mic.active)
        self.assertEqual(
            daemon.snapshot()["transcript"][-1]["text"],
            "Call ended: no speech detected.",
        )

        daemon.update_setting("wake_word_enabled", False)
        await wait_until(
            lambda: harness.listeners[1].closed
            and harness.detectors[0].closed
            and not daemon.mic.active
        )
        self.assertEqual(daemon.snapshot()["wake"]["state"], "off")

    async def test_muted_microphone_pauses_wake_state_and_caption(self):
        harness = WakeHarness()
        daemon, _ = await self.make_daemon(
            backend=WakeBackend(),
            wake_detector_factory=harness.detector_factory,
            wake_listener_factory=harness.listener_factory,
        )
        daemon.update_setting("wake_word_enabled", True)
        await wait_until(
            lambda: daemon.snapshot()["wake"]["state"] == "listening"
        )
        daemon.set_mute(True)
        snap = daemon.snapshot()
        self.assertEqual(snap["wake"]["state"], "muted")
        self.assertIsNone(snap["wake"]["problem"])
        self.assertEqual(
            snap["caption"]["text"],
            "Microphone is muted. Press M to unmute.",
        )
        daemon.set_mute(False)
        self.assertEqual(daemon.snapshot()["wake"]["state"], "listening")
        self.assertEqual(
            daemon.snapshot()["caption"]["text"],
            "Say “Hey Muse” or press the dial.",
        )

    async def test_wake_retries_after_preflight_failure(self):
        harness = WakeHarness()
        backend = WakeBackend()
        with mock.patch("musething.daemon.WAKE_RETRY_SECONDS", 0.02):
            daemon, _ = await self.make_daemon(
                backend=backend,
                wake_detector_factory=harness.detector_factory,
                wake_listener_factory=harness.listener_factory,
            )
            daemon.update_setting("wake_word_enabled", True)
            await wait_until(
                lambda: daemon.snapshot()["wake"]["state"] == "listening"
                and len(harness.listeners) == 1
            )
            daemon.pairing._busy = True
            harness.trigger()
            await wait_until(
                lambda: daemon.snapshot()["wake"]["state"] == "error"
                and backend.calls == 0
                and harness.listeners[0].closed
            )
            self.assertEqual(daemon.snapshot()["wake"]["problem"], "Pairing is open. Finish pairing first.")
            daemon.pairing._busy = False
            await wait_until(
                lambda: daemon.snapshot()["wake"]["state"] == "listening"
                and len(harness.listeners) >= 2
            )
            self.assertIsNone(daemon.snapshot()["wake"]["problem"])
            self.assertEqual(backend.calls, 0)
            harness.trigger()
            await asyncio.wait_for(backend.entered.wait(), 2.0)
            self.assertEqual(backend.calls, 1)
            self.assertIs(backend.wake_input, harness.listeners[-1])

    async def test_wake_word_missing_library_reports_unavailable(self):
        harness = WakeHarness(
            unavailable=(
                "Hey Muse is unavailable: the native wake-word library "
                "(libmuse_wakeword.so) is not installed."
            )
        )
        backend = WakeBackend()
        daemon, _ = await self.make_daemon(
            backend=backend,
            wake_detector_factory=harness.detector_factory,
            wake_listener_factory=harness.listener_factory,
        )
        daemon.update_setting("wake_word_enabled", True)
        await wait_until(
            lambda: daemon.snapshot()["wake"]["state"] == "unavailable"
            and not daemon.mic.active
        )
        snap = daemon.snapshot()
        self.assertIn("not installed", snap["wake"]["problem"])
        self.assertEqual(backend.calls, 0)
        self.assertEqual(harness.listeners, [])
        self.assertFalse(snap["call"]["active"])
        daemon.update_setting("wake_word_enabled", False)
        await wait_until(lambda: daemon.snapshot()["wake"]["state"] == "off")

    async def test_manual_call_preempts_wake_listening_and_rearms(self):
        harness = WakeHarness()
        backend = WakeBackend()
        daemon, _ = await self.make_daemon(
            backend=backend,
            wake_detector_factory=harness.detector_factory,
            wake_listener_factory=harness.listener_factory,
        )
        daemon.update_setting("wake_word_enabled", True)
        await wait_until(
            lambda: daemon.snapshot()["wake"]["state"] == "listening"
            and len(harness.listeners) == 1
        )
        await daemon.start_call()
        await asyncio.wait_for(backend.entered.wait(), 2.0)
        self.assertEqual(backend.wake_input, "missing")
        self.assertTrue(harness.listeners[0].closed)
        self.assertEqual(daemon.snapshot()["wake"]["state"], "paused")

        backend.reason = "user"
        backend.release.set()
        await wait_until(
            lambda: not daemon.snapshot()["call"]["active"]
            and len(harness.listeners) >= 2
            and daemon.snapshot()["wake"]["state"] == "listening"
        )
        self.assertFalse(harness.listeners[1].closed)

    async def test_wake_sensitivity_change_rebuilds_detector(self):
        harness = WakeHarness()
        backend = WakeBackend()
        daemon, _ = await self.make_daemon(
            backend=backend,
            wake_detector_factory=harness.detector_factory,
            wake_listener_factory=harness.listener_factory,
        )
        daemon.update_setting("wake_word_enabled", True)
        await wait_until(
            lambda: daemon.snapshot()["wake"]["state"] == "listening"
            and len(harness.listeners) == 1
        )
        daemon.update_setting("wake_sensitivity", "high")
        await wait_until(
            lambda: len(harness.listeners) >= 2
            and len(harness.detectors) >= 2
            and daemon.snapshot()["wake"]["state"] == "listening"
        )
        self.assertTrue(harness.listeners[0].closed)
        self.assertTrue(harness.detectors[0].closed)
        self.assertEqual(harness.detectors[1].sensitivity, "high")
        self.assertEqual(daemon.snapshot()["wake"]["sensitivity"], "high")

    async def test_stop_releases_wake_listener_and_detector(self):
        harness = WakeHarness()
        daemon, _ = await self.make_daemon(
            backend=WakeBackend(),
            wake_detector_factory=harness.detector_factory,
            wake_listener_factory=harness.listener_factory,
        )
        daemon.update_setting("wake_word_enabled", True)
        await wait_until(
            lambda: daemon.snapshot()["wake"]["state"] == "listening"
            and len(harness.listeners) == 1
        )
        await daemon.stop()
        self.assertTrue(harness.listeners[0].closed)
        self.assertTrue(harness.detectors[0].closed)
        self.assertFalse(daemon.mic.active)


if __name__ == "__main__":
    unittest.main()
