"""Tests for wake-word SDK wrappers and the real backend wake handoff."""

from __future__ import annotations

import asyncio
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from musething import wakeword  # noqa: E402
from musething.settings import Settings  # noqa: E402
from musething.voice import RealMuseBackend  # noqa: E402


def _fake_sdk_modules(FakeVoiceCall):
    class FakeSession:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def run(self, stop):
            await stop.wait()

        async def wait_transport_ready(self, timeout):
            return None

    class FakeOutcome:
        AUTH_REJECTED = "auth_rejected"
        UNPAIRED = "unpaired"
        FORBIDDEN = "forbidden"
        UNREACHABLE = "unreachable"
        CLOSED = "closed"

    sdk = types.ModuleType("musegadget")
    sdk.__path__ = []
    sdk.__version__ = "test"

    config = types.ModuleType("musegadget.config")
    config.VALID = "valid"
    config.INVALID = "invalid"
    config.REJECTED = "rejected"
    config.UNCLEAR = "unclear"
    config.NO_NODE_ID = "no node id"
    config.pairing_state = lambda: (
        config.VALID,
        {"access_token": "token", "api_url_v2": "https://api"},
    )
    config.pairing_owner = lambda pairing: "owner"
    config.pairing_is = lambda owner: True

    identity = types.ModuleType("musegadget.identity")

    class FakeIdentity:
        def paired_node_id(self, pairing):
            return "gadget-000001"

    identity.load_or_create = lambda: FakeIdentity()

    muse_api = types.ModuleType("musegadget.muse_api")
    muse_api.FETCH_TIMEOUT_S = 1.0
    muse_api.fetch_vms_with_status = lambda token, root: (
        [{"vm_id": "vm-test"}],
        200,
    )
    muse_api.api_root = lambda value: "https://api"
    muse_api.vm_session_id = lambda vm: vm["vm_id"]

    server_hosts = types.ModuleType("musegadget.server_hosts")
    server_hosts.noise_host = lambda host: "noise.example"

    tls = types.ModuleType("musegadget.tls")
    tls.client_context = lambda: None

    link_client = types.ModuleType("musegadget.link_client")
    link_client.DeviceDescription = lambda *args: args
    link_client.LinkSession = FakeSession
    link_client.Outcome = FakeOutcome

    voice_call = types.ModuleType("musegadget.voice_call")
    voice_call.TRANSPORT_READY_TIMEOUT_S = 35.0
    voice_call.VoiceCall = FakeVoiceCall

    sdk.config = config
    sdk.identity = identity
    sdk.muse_api = muse_api
    sdk.server_hosts = server_hosts
    sdk.tls = tls
    sdk.link_client = link_client
    sdk.voice_call = voice_call
    return {
        "musegadget": sdk,
        "musegadget.config": config,
        "musegadget.identity": identity,
        "musegadget.muse_api": muse_api,
        "musegadget.server_hosts": server_hosts,
        "musegadget.tls": tls,
        "musegadget.link_client": link_client,
        "musegadget.voice_call": voice_call,
    }


class WakeWordHelperTests(unittest.TestCase):
    def test_missing_sdk_errors(self):
        missing = {
            "musegadget": None,
            "musegadget.wakeword": None,
            "musegadget.wakeword_input": None,
        }
        with mock.patch.dict(sys.modules, missing):
            with self.assertRaises(wakeword.WakeWordSetupError) as caught:
                wakeword.create_detector("default")
            self.assertIn("not installed", str(caught.exception))
            self.assertTrue(caught.exception.unavailable)
            with self.assertRaises(wakeword.WakeWordSetupError) as caught:
                wakeword.create_listener(object(), object())
            self.assertIn("not installed", str(caught.exception))
            self.assertTrue(caught.exception.unavailable)

    def test_missing_native_library_is_unavailable(self):
        class WakeWordUnavailableError(RuntimeError):
            pass

        class FakeDetector:
            def __init__(self, *, sensitivity="default"):
                raise WakeWordUnavailableError("missing library")

        sdk = types.ModuleType("musegadget")
        sdk.__path__ = []
        wake_mod = types.ModuleType("musegadget.wakeword")
        wake_mod.WakeWordDetector = FakeDetector
        wake_mod.WakeWordUnavailableError = WakeWordUnavailableError
        modules = {"musegadget": sdk, "musegadget.wakeword": wake_mod}
        with mock.patch.dict(sys.modules, modules):
            with self.assertRaises(wakeword.WakeWordSetupError) as caught:
                wakeword.create_detector("default")
            self.assertIn("not installed", str(caught.exception))
            self.assertTrue(caught.exception.unavailable)

    def test_create_detector_and_listener_use_sdk(self):
        calls = {}

        class WakeWordUnavailableError(RuntimeError):
            pass

        class FakeDetector:
            def __init__(self, *, sensitivity="default"):
                calls["detector"] = sensitivity
                self.closed = False

            def close(self):
                self.closed = True

        class FakeInput:
            def __init__(self, source, detector, *, realtime=True):
                calls["listener"] = (source, detector, realtime)

        sdk = types.ModuleType("musegadget")
        sdk.__path__ = []
        wake_mod = types.ModuleType("musegadget.wakeword")
        wake_mod.WakeWordDetector = FakeDetector
        wake_mod.WakeWordUnavailableError = WakeWordUnavailableError
        input_mod = types.ModuleType("musegadget.wakeword_input")
        input_mod.WakeWordInput = FakeInput
        modules = {
            "musegadget": sdk,
            "musegadget.wakeword": wake_mod,
            "musegadget.wakeword_input": input_mod,
        }
        with mock.patch.dict(sys.modules, modules):
            detector = wakeword.create_detector("high")
            self.assertEqual(calls["detector"], "high")
            source = object()
            listener = wakeword.create_listener(source, detector)
            self.assertEqual(calls["listener"], (source, detector, True))
            self.assertIsNotNone(listener)
            wakeword.close_detector(detector)
            self.assertTrue(detector.closed)

    def test_wake_call_options_use_preroll_as_speech_offset(self):
        class FakeInput:
            preroll_bytes = 48000

        self.assertEqual(
            wakeword.wake_call_options(FakeInput()),
            {"speech_timeout": 5.0, "speech_after_bytes": 48000},
        )
        self.assertEqual(
            wakeword.wake_call_options(object()),
            {"speech_timeout": 5.0, "speech_after_bytes": 0},
        )


class RealBackendWakeTests(unittest.IsolatedAsyncioTestCase):
    async def test_wake_call_passes_preroll_timeout_and_admitted_source(self):
        captured = {}

        class FakeWakeInput:
            preroll_bytes = 48000

        class FakeVoiceCall:
            def __init__(self, session, **kwargs):
                captured["call_kwargs"] = kwargs
                self.ready = asyncio.Event()
                self.cleanup_cancelled = False
                self.cleanup_error = None

            async def run(self, source, output, *, realtime_input=False):
                captured["source"] = source
                captured["realtime_input"] = realtime_input
                return "no_speech"

        modules = _fake_sdk_modules(FakeVoiceCall)
        wake_input = FakeWakeInput()
        settings = Settings(output_device="none", idle_timeout_s=60)
        backend = RealMuseBackend(output_devices=lambda: [])
        with mock.patch.dict(sys.modules, modules):
            reason = await backend.run(
                mic=object(),
                settings=settings,
                hooks=mock.Mock(),
                wake_input=wake_input,
            )
        self.assertEqual(reason, "no_speech")
        self.assertEqual(captured["call_kwargs"]["speech_timeout"], 5.0)
        self.assertEqual(captured["call_kwargs"]["speech_after_bytes"], 48000)
        self.assertEqual(captured["call_kwargs"]["idle_timeout"], 60.0)
        self.assertTrue(captured["call_kwargs"]["half_duplex"])
        self.assertIs(captured["source"], wake_input)
        self.assertTrue(captured["realtime_input"])

    async def test_manual_call_keeps_direct_microphone_source(self):
        captured = {}

        class FakeVoiceCall:
            def __init__(self, session, **kwargs):
                captured["call_kwargs"] = kwargs
                self.ready = asyncio.Event()

            async def run(self, source, output, *, realtime_input=False):
                captured["source"] = source
                captured["realtime_input"] = realtime_input
                return "remote_end"

        modules = _fake_sdk_modules(FakeVoiceCall)
        frames = object()

        class FakeMic:
            def frames(self):
                return frames

        settings = Settings(output_device="none")
        backend = RealMuseBackend(output_devices=lambda: [])
        with mock.patch.dict(sys.modules, modules):
            reason = await backend.run(
                mic=FakeMic(), settings=settings, hooks=mock.Mock()
            )
        self.assertEqual(reason, "remote_end")
        self.assertNotIn("speech_timeout", captured["call_kwargs"])
        self.assertNotIn("speech_after_bytes", captured["call_kwargs"])
        self.assertIs(captured["source"], frames)
        self.assertTrue(captured["realtime_input"])


if __name__ == "__main__":
    unittest.main()
