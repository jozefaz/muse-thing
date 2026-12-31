"""Tests for voice event conversion, hooks, and pairing helpers."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from musething.voice import (  # noqa: E402
    AudioChunk,
    CallHooks,
    InputSuppressed,
    PairingController,
    PlaybackFlushed,
    ResponseDone,
    ResponseStarted,
    TranscriptDelta,
    TranscriptDone,
    Working,
    convert_sdk_event,
    read_muse_status,
)


def _event(class_name, **attrs):
    cls = type(class_name, (), {})
    event = cls()
    for key, value in attrs.items():
        setattr(event, key, value)
    return event


class ConvertEventTests(unittest.TestCase):
    def test_all_sdk_events_convert(self):
        self.assertEqual(
            convert_sdk_event(_event("TranscriptDelta", response_id="r1", text="Hi")),
            TranscriptDelta("r1", "Hi"),
        )
        self.assertEqual(
            convert_sdk_event(_event("TranscriptDone", response_id="r1", text="Hi there")),
            TranscriptDone("r1", "Hi there"),
        )
        self.assertEqual(convert_sdk_event(_event("ResponseStarted", response_id="r1")), ResponseStarted("r1"))
        self.assertEqual(convert_sdk_event(_event("ResponseDone", response_id="r1", status="completed")), ResponseDone("r1", "completed"))
        self.assertEqual(
            convert_sdk_event(_event("AudioChunk", response_id="r1", offset=960, pcm=b"\x01\x02")),
            AudioChunk("r1", 960, b"\x01\x02"),
        )
        self.assertEqual(convert_sdk_event(_event("Working", working=True)), Working(True))
        self.assertEqual(convert_sdk_event(_event("InputSuppressed")), InputSuppressed())
        self.assertEqual(
            convert_sdk_event(_event("PlaybackFlushed", response_ids=["r1", None])),
            PlaybackFlushed(("r1", None)),
        )

    def test_malformed_and_unknown_events(self):
        self.assertIsNone(convert_sdk_event(_event("SomethingElse")))
        delta = convert_sdk_event(_event("TranscriptDelta", response_id=None, text=123))
        self.assertEqual(delta, TranscriptDelta(None, ""))
        audio = convert_sdk_event(_event("AudioChunk", response_id=None, offset=None, pcm=None))
        self.assertEqual(audio, AudioChunk(None, 0, b""))
        flushed = convert_sdk_event(_event("PlaybackFlushed", response_ids=None))
        self.assertEqual(flushed, PlaybackFlushed(()))


class HookTests(unittest.TestCase):
    def test_hooks_forward_to_daemon(self):
        events = []

        class Target:
            def call_ready(self, generation):
                events.append(("ready", generation))

            def voice_event(self, generation, event):
                events.append((generation, event))

            def output_failed(self, generation, message):
                events.append(("failed", generation, message))

        hooks = CallHooks(Target(), 7)
        hooks.ready()
        hooks.emit(Working(True))
        hooks.output_failed("no speaker")
        self.assertEqual(events, [
            ("ready", 7),
            (7, Working(True)),
            ("failed", 7, "no speaker"),
        ])


class StatusTests(unittest.IsolatedAsyncioTestCase):
    def test_sim_status_shape(self):
        status = read_muse_status(sim=True)
        self.assertTrue(status["paired"])
        self.assertTrue(status["simulated"])
        self.assertEqual(status["node_id"], "demo-000001")
        self.assertNotIn("access_token", status)
        self.assertNotIn("refresh_token", status)

    async def test_pairing_controller_sim(self):
        changes = []
        controller = PairingController(asyncio.get_running_loop(), lambda: changes.append(1), sim=True)
        snapshot = controller.snapshot()
        for key in ("open", "busy", "ble_name", "seconds_left", "last_outcome", "last_message", "error"):
            self.assertIn(key, snapshot)
        self.assertFalse(controller.is_open())
        self.assertFalse(controller.is_busy())
        self.assertIn("Simulator", snapshot["last_message"])
        ok, message = controller.start()
        self.assertFalse(ok)
        self.assertIn("simulated", message.lower())


if __name__ == "__main__":
    unittest.main()
