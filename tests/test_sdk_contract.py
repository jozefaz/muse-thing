"""Contract tests for the real Muse Gadget SDK calls.

These tests are skipped unless ``musegadget`` is importable.  They run in a
host venv with the pinned SDK and the same ``cryptography`` and ``websockets``
versions the image ships (see ``scripts/sdk-check.sh``).
"""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from musething.audio import FRAME_BYTES, AplayOutput, NullOutput, ResilientOutput  # noqa: E402
from musething.settings import Settings  # noqa: E402
from musething.voice import (  # noqa: E402
    AudioChunk,
    InputSuppressed,
    PairingController,
    PlaybackFlushed,
    RealMuseBackend,
    ResponseDone,
    ResponseStarted,
    TranscriptDelta,
    TranscriptDone,
    VoiceError,
    Working,
    convert_sdk_event,
    read_muse_status,
)

HAS_SDK = importlib.util.find_spec("musegadget") is not None

TOKEN = "mgst_" + "A" * 42 + "A"
PAIRING = {
    "access_token": "test-access-token",
    "refresh_token": "test-refresh-token",
    "access_token_saved_at": 0,
    "node_id": "gadget-000001",
    "token_type": "device",
    "username": "test-user",
    "api_url": "",
    "api_url_v2": "https://api.muse.ai",
    "noise_host": "hatch.metaaivm.com",
}


@unittest.skipUnless(HAS_SDK, "Muse Gadget SDK is not installed")
class SdkContractTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"MUSEGADGET_STATE_DIR": str(self.dir)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("MUSEGADGET_SDK_TOKEN", None)

    def _write_token(self, token: str = TOKEN) -> None:
        (self.dir / "sdk_token").write_text(token + "\n", encoding="utf-8")

    def _write_pairing(self) -> None:
        (self.dir / "identity.json").write_text(
            json.dumps({"mac": "02:00:00:00:00:01"}), encoding="utf-8"
        )
        (self.dir / "pairing.json").write_text(json.dumps(PAIRING), encoding="utf-8")

    async def _backend_error(self, fetch_result) -> VoiceError:
        from musegadget import muse_api, tls

        with mock.patch.object(tls, "client_context", return_value=None), mock.patch.object(
            muse_api, "fetch_vms_with_status", return_value=fetch_result
        ):
            with self.assertRaises(VoiceError) as caught:
                await RealMuseBackend().run(
                    mic=object(), settings=Settings(), hooks=mock.Mock()
                )
        return caught.exception

    def test_real_sdk_events_convert(self):
        from musegadget import voice_call as sdk

        cases = (
            (sdk.ResponseStarted("r1"), ResponseStarted("r1")),
            (sdk.TranscriptDelta("r1", "Hi"), TranscriptDelta("r1", "Hi")),
            (sdk.TranscriptDone("r1", "Hi there"), TranscriptDone("r1", "Hi there")),
            (sdk.ResponseDone("r1", "completed"), ResponseDone("r1", "completed")),
            (sdk.AudioChunk("r1", 960, b"\x01\x02"), AudioChunk("r1", 960, b"\x01\x02")),
            (sdk.Working(True), Working(True)),
            (sdk.InputSuppressed(), InputSuppressed()),
            (sdk.PlaybackFlushed(("r1", None)), PlaybackFlushed(("r1", None))),
        )
        for sdk_event, expected in cases:
            self.assertEqual(convert_sdk_event(sdk_event), expected)

    def test_backend_sdk_calls_match_pinned_api(self):
        from musegadget import __version__, muse_api, server_hosts
        from musegadget.link_client import DeviceDescription, LinkSession
        from musegadget.pair import pair
        from musegadget.voice_call import VoiceCall
        from musegadget.wakeword import WakeWordDetector
        from musegadget.wakeword_input import WakeWordInput
        from websockets.asyncio.client import connect

        description = DeviceDescription("gadget-000001", "Muse Thing", __version__, {})
        session = LinkSession(
            noise_host=server_hosts.noise_host(None),
            vm_id="vm-test",
            app_id="hatch-web",
            vm_auth_token="test-token",
            register_device=False,
            device=description,
            run_command=lambda *unused: {"ok": False, "error": "unsupported command"},
            owner_guard=lambda: True,
        )
        call = VoiceCall(
            session,
            device_id="gadget-000001",
            half_duplex=True,
            mic_threshold=300,
            idle_timeout=20.0,
            overall_timeout=3600.0,
            on_event=lambda event: None,
        )
        self.assertIsInstance(call.ready, asyncio.Event)

        wake_call = VoiceCall(
            session,
            device_id="gadget-000001",
            half_duplex=True,
            speech_timeout=5.0,
            speech_after_bytes=48000,
        )
        self.assertIsInstance(wake_call.ready, asyncio.Event)
        inspect.signature(WakeWordDetector).bind(sensitivity="default")
        inspect.signature(WakeWordInput).bind(object(), object(), realtime=True)

        inspect.signature(pair).bind(
            on_open=lambda window: None, force=False, timeout_s=300
        )
        inspect.signature(muse_api.fetch_vms_with_status).bind(
            "test-token", "https://api.muse.ai"
        )
        inspect.signature(muse_api.vm_session_id).bind(
            {"vm_id": "vm-test", "vm_url": "wss://vm-test.example"}
        )
        # The SDK refuses a websockets connect() without process_redirect.
        self.assertTrue(callable(getattr(connect, "process_redirect", None)))

    def test_output_contract_is_recognized_by_voicecall(self):
        from musegadget import server_hosts
        from musegadget.link_client import DeviceDescription, LinkSession
        from musegadget.voice_call import VoiceCall, output_latency

        description = DeviceDescription("gadget-000001", "Muse Thing", "0.1.0", {})
        session = LinkSession(
            noise_host=server_hosts.noise_host(None),
            vm_id="vm-test",
            vm_auth_token="test-token",
            device=description,
            run_command=lambda *unused: {"ok": False},
        )
        call = VoiceCall(session, device_id="gadget-000001")

        aplay = AplayOutput("hw:9,0")
        bluealsa = AplayOutput("bluealsa:DEV=AA:BB:CC:DD:EE:FF,PROFILE=a2dp")
        outputs = (
            NullOutput(),
            ResilientOutput(NullOutput()),
            ResilientOutput(aplay),
            ResilientOutput(bluealsa),
        )
        for output in outputs:
            call._output = output
            self.assertGreaterEqual(output.queue_bytes, 2 * FRAME_BYTES)
            self.assertEqual(call._output_room(), output.queue_bytes)
            self.assertIsInstance(output.write(b"\0\0"), int)
            self.assertIsInstance(output.flush(), int)
        self.assertEqual(output_latency(NullOutput()), 0.0)
        self.assertEqual(output_latency(ResilientOutput(aplay)), 0.45)
        self.assertEqual(output_latency(ResilientOutput(bluealsa)), 0.45)

    def test_real_backend_accepts_bluetooth_output_provider(self):
        devices = [{
            "id": "bt:AA:BB:CC:DD:EE:FF", "kind": "bluetooth",
            "mac": "AA:BB:CC:DD:EE:FF", "label": "Speaker (Bluetooth)",
            "paired": True, "connected": True,
        }]
        backend = RealMuseBackend(output_devices=lambda: devices)
        self.assertEqual(backend._output_devices(), devices)
        self.assertEqual(RealMuseBackend().name, "muse")

    def test_status_reads_real_sdk_state(self):
        from musegadget import __version__

        status = read_muse_status()
        self.assertTrue(status["available"])
        self.assertFalse(status["paired"])
        self.assertEqual(status["state"], "gone")
        self.assertEqual(status["sdk_version"], __version__)
        self.assertRegex(status["ble_name"] or "", r"^MuseGadget[0-9A-F]{6}$")
        self.assertFalse(status["sdk_token_present"])

        self._write_token()
        self.assertTrue(read_muse_status()["sdk_token_present"])

        self._write_pairing()
        status = read_muse_status()
        self.assertTrue(status["paired"])
        self.assertEqual(status["state"], "valid")
        self.assertEqual(status["node_id"], "gadget-000001")
        self.assertIsNone(status["problem"])

    async def test_unpaired_call_fails_before_network(self):
        from musegadget import muse_api, tls

        with mock.patch.object(tls, "client_context", return_value=None), mock.patch.object(
            muse_api, "fetch_vms_with_status"
        ) as fetch:
            with self.assertRaises(VoiceError) as caught:
                await RealMuseBackend().run(
                    mic=object(), settings=Settings(), hooks=mock.Mock()
                )
        self.assertEqual(caught.exception.code, "not_paired")
        fetch.assert_not_called()

    async def test_backend_error_messages(self):
        self._write_token()
        self._write_pairing()
        cases = (
            (([], None), "network", "Could not reach Muse"),
            (([], 500), "api", "HTTP 500"),
            (([], 401), "rejected", "rejected"),
            (([], 403), "rejected", "rejected"),
            (([], 200), "no_vm", "No Muse is set up"),
            (
                ([{"vm_id": "a"}, {"vm_id": "b"}], 200),
                "multiple_vm",
                "Expected one active Muse, found 2",
            ),
        )
        for result, code, text in cases:
            with self.subTest(result=result):
                error = await self._backend_error(result)
                self.assertEqual(error.code, code)
                self.assertIn(text, error.message)

    async def test_transport_rejections_map_to_messages(self):
        from musegadget import link_client, muse_api, tls

        self._write_token()
        self._write_pairing()
        vm = {"vm_id": "vm-test", "vm_url": "wss://vm-test.example", "vm_auth_token": "tok"}

        class FakeSession:
            outcome = None

            def __init__(self, **kwargs):
                pass

            async def run(self, stop):
                return self.__class__.outcome

            async def wait_transport_ready(self, timeout):
                # Give run() time to finish, as the real session does.
                await asyncio.sleep(0.01)
                raise ConnectionError("no transport")

        cases = (
            (link_client.Outcome.AUTH_REJECTED, "rejected", "rejected the saved pairing"),
            (link_client.Outcome.UNPAIRED, "rejected", "removed this device"),
            (link_client.Outcome.FORBIDDEN, "forbidden", "refused the voice connection"),
            (link_client.Outcome.UNREACHABLE, "unreachable", "unreachable right now"),
            (link_client.Outcome.CLOSED, "transport", "did not answer the voice connection"),
        )
        for outcome, code, text in cases:
            with self.subTest(outcome=outcome):
                FakeSession.outcome = outcome
                with mock.patch.object(tls, "client_context", return_value=None), \
                        mock.patch.object(
                            muse_api, "fetch_vms_with_status", return_value=([vm], 200)
                        ), mock.patch.object(link_client, "LinkSession", FakeSession):
                    with self.assertRaises(VoiceError) as caught:
                        await RealMuseBackend().run(
                            mic=object(), settings=Settings(), hooks=mock.Mock()
                        )
                self.assertEqual(caught.exception.code, code)
                self.assertIn(text, caught.exception.message)

    async def test_pairing_controller_uses_real_sdk_token_check(self):
        changes = []
        controller = PairingController(
            asyncio.get_running_loop(), lambda: changes.append(1)
        )
        ok, message = controller.start()
        self.assertFalse(ok)
        self.assertIn("SDK token", message)
        self.assertIn("SDK token", controller.snapshot()["error"] or "")
        self.assertTrue(changes)

        self._write_token("not-a-token")
        ok, message = controller.start()
        self.assertFalse(ok)
        self.assertIn("SDK token", message)
        self.assertIn("SDK token", controller.snapshot()["error"] or "")


if __name__ == "__main__":
    unittest.main()
