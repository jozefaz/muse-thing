"""Tests for the microphone DSP, resampling, and playback output contracts."""

from __future__ import annotations

import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from musething.audio import (  # noqa: E402
    FRAME_BYTES,
    AlsaMic,
    AplayOutput,
    MicError,
    MicPipeline,
    NullOutput,
    Resampler16to24,
    ResilientOutput,
    SimMic,
    generate_test_tone,
    make_output,
    output_volume_class,
    parse_asound_cards,
    parse_asound_pcm,
    resolve_output,
)


class ResamplerTests(unittest.TestCase):
    def test_constant_signal_and_ratio(self):
        resampler = Resampler16to24()
        out = []
        for _ in range(10):
            out.extend(resampler.feed([0.25] * 160))
        # One input sample of look-ahead is always retained.
        self.assertEqual(len(out), 2399)
        self.assertTrue(all(abs(value - 0.25) < 1e-6 for value in out))
        out.extend(resampler.feed([0.25]))
        self.assertEqual(len(out), 2400)

    def test_chunking_does_not_change_output(self):
        n = 1600
        signal = [math.sin(2.0 * math.pi * 440.0 * i / 16000.0) for i in range(n)]

        def run(chunk_size):
            resampler = Resampler16to24()
            output = []
            for start in range(0, n, chunk_size):
                output.extend(resampler.feed(signal[start:start + chunk_size]))
            return output

        one = run(n)
        small = run(37)
        self.assertEqual(len(one), len(small))
        self.assertEqual(len(one), (n - 1) * 3 // 2 + 1)
        for a, b in zip(one, small):
            self.assertAlmostEqual(a, b, places=9)

    def test_tone_frequency_is_preserved(self):
        n = 16000
        resampler = Resampler16to24()
        out = []
        for start in range(0, n, 160):
            chunk = [math.sin(2.0 * math.pi * 440.0 * i / 16000.0) for i in range(start, start + 160)]
            out.extend(resampler.feed(chunk))
        crossings = sum(1 for a, b in zip(out, out[1:]) if (a < 0) != (b < 0))
        expected = 880.0 * len(out) / 24000.0
        self.assertLess(abs(crossings - expected), 4)
        self.assertGreater(max(out), 0.95)
        self.assertLess(min(out), -0.95)


class MicPipelineTests(unittest.TestCase):
    @staticmethod
    def _raw(samples, channels=4):
        return b"".join(
            int(value * 2147483648).to_bytes(4, "little", signed=True)
            for frame in samples
            for value in frame[:channels]
        )

    def test_downmix_scale_and_level(self):
        raw = self._raw([(0.1, 0.1, 0.1, 0.1)] * 160)
        pipeline = MicPipeline(channels=4, gain_db=0.0)
        pcm = pipeline.process(raw)
        self.assertEqual(len(pcm), 478)  # 239 samples, one sample look-ahead
        self.assertAlmostEqual(pipeline.rms, 0.1, places=4)
        self.assertAlmostEqual(pipeline.dbfs, -20.0, places=1)
        import struct
        first = struct.unpack_from("<h", pcm, 0)[0]
        self.assertAlmostEqual(first, 3277, delta=2)

    def test_downmix_cancels_opposite_channels(self):
        raw = self._raw([(0.5, -0.5, 0.5, -0.5)] * 160)
        pipeline = MicPipeline(channels=4, gain_db=18.0)
        pcm = pipeline.process(raw)
        self.assertEqual(set(pcm), {0})
        self.assertLess(pipeline.dbfs, -80.0)

    def test_gain_and_clipping(self):
        raw = self._raw([(0.9, 0.9, 0.9, 0.9)] * 160)
        import struct
        plain = struct.unpack("<" + "h" * 239, MicPipeline(channels=4, gain_db=0.0).process(raw))
        loud = struct.unpack("<" + "h" * 239, MicPipeline(channels=4, gain_db=18.0).process(raw))
        self.assertGreater(loud[0], plain[0])
        self.assertEqual(max(loud), 32767)

    def test_invalid_channels(self):
        with self.assertRaises(ValueError):
            MicPipeline(channels=0)


class OutputContractTests(unittest.IsolatedAsyncioTestCase):
    def test_generate_test_tone_length_and_volume(self):
        import struct

        full = generate_test_tone(1.0, 100)
        self.assertEqual(len(full), 24000 * 2)
        samples = struct.unpack("<" + "h" * (len(full) // 2), full)
        self.assertGreater(max(samples), 5000)
        self.assertLess(min(samples), -5000)
        # Fade-in starts near zero; fade-out ends near zero.
        self.assertLess(abs(samples[0]), 50)
        self.assertLess(abs(samples[-1]), 50)

        half = generate_test_tone(1.0, 50)
        quiet = generate_test_tone(1.0, 20)
        max_full = max(abs(v) for v in samples)
        max_half = max(abs(v) for v in struct.unpack("<" + "h" * (len(half) // 2), half))
        max_quiet = max(abs(v) for v in struct.unpack("<" + "h" * (len(quiet) // 2), quiet))
        self.assertLess(max_half, max_full)
        self.assertLess(max_quiet, max_half)
        self.assertAlmostEqual(max_half / max_full, 0.5, places=2)
        self.assertEqual(generate_test_tone(1.0, 0), b"\x00" * (24000 * 2))
        self.assertEqual(len(generate_test_tone(0.04, 70)), 960 * 2)
        # Tiny or huge durations are clamped to a safe range.
        self.assertEqual(len(generate_test_tone(0.001, 70)), int(24000 * 0.04) * 2)
        self.assertEqual(len(generate_test_tone(99, 70)), 24000 * 2 * 2)

    def test_output_volume_class_and_offline_devices(self):
        self.assertEqual(output_volume_class({"kind": "bluetooth", "connected": True}), "bluetooth")
        self.assertIsNone(output_volume_class({"kind": "bluetooth", "connected": False}))
        self.assertEqual(output_volume_class({"kind": "device", "id": "plughw:1,0"}), "device")
        self.assertIsNone(output_volume_class({"kind": "device", "id": "plughw:1,0", "connected": False}))
        self.assertIsNone(output_volume_class({"kind": "none"}))
        missing = resolve_output("plughw:5,0", [])
        self.assertEqual((missing["kind"], missing["connected"]), ("device", False))
        self.assertIn("not detected", missing["label"])
        unplugged = make_output(missing)
        self.assertIsInstance(unplugged, ResilientOutput)
        self.assertIsInstance(unplugged.inner, NullOutput)

    def test_null_output(self):
        out = NullOutput()
        self.assertGreaterEqual(out.queue_bytes, 2 * FRAME_BYTES)
        self.assertEqual(out.queued_bytes, 0)
        self.assertEqual(out.write(b"\x00\x00" * 960), 0)
        self.assertEqual(out.flush(), 0)
        with self.assertRaises(ValueError):
            out.write(b"\x00")
        with self.assertRaises(ValueError):
            out.write(b"\x00" * (FRAME_BYTES + 2))

    def test_resilient_output_degrades_on_failure(self):
        class BrokenOutput:
            queue_bytes = 7 * FRAME_BYTES
            output_latency = 0.45
            input_latency = 0.45

            def start(self):
                pass

            @property
            def queued_bytes(self):
                raise OSError("speaker unplugged")

            def write(self, pcm):
                raise OSError("speaker unplugged")

            def flush(self):
                raise OSError("speaker unplugged")

            def close(self):
                pass

        failures = []
        out = ResilientOutput(BrokenOutput(), on_fail=failures.append)
        out.start()
        self.assertEqual(out.queued_bytes, 0)
        self.assertEqual(out.write(b"\x00\x00" * 960), 0)
        self.assertEqual(out.flush(), 0)
        self.assertTrue(out.failed)
        self.assertEqual(failures, ["speaker unplugged"])
        self.assertEqual(out.output_latency, 0.0)
        self.assertEqual(out.input_latency, 0.0)
        out.close()

    def test_resilient_output_passes_through_null(self):
        out = ResilientOutput(NullOutput())
        out.start()
        self.assertFalse(out.failed)
        self.assertEqual(out.write(b"\x00\x00" * 960), 0)
        self.assertEqual(out.flush(), 0)
        out.close()

    async def test_aplay_missing_marks_failure(self):
        out = AplayOutput("plughw:9,9", aplay="/nonexistent/aplay-for-musething-test")
        out.start()
        out.write(b"\x00\x00" * 960)
        deadline = 120
        while deadline > 0 and out._failed is None:
            await self._sleep(0.01)
            deadline -= 1
        self.assertIsNotNone(out._failed)
        with self.assertRaises(OSError):
            _ = out.queued_bytes
        with self.assertRaises(OSError):
            out.write(b"\x00\x00" * 960)
        out.close()

    @staticmethod
    async def _sleep(seconds):
        import asyncio
        await asyncio.sleep(seconds)

    async def test_sim_mic_frames_mute_and_errors(self):
        import asyncio
        mic = SimMic()
        mic.bind_loop(asyncio.get_running_loop())
        mic.start()
        try:
            gen = mic.frames()
            frame1 = await asyncio.wait_for(gen.__anext__(), 2.0)
            self.assertEqual(len(frame1), FRAME_BYTES)
            frame2 = await asyncio.wait_for(gen.__anext__(), 2.0)
            self.assertEqual(len(frame2), FRAME_BYTES)
            self.assertTrue(mic.active or mic.error)
            mic.muted = True
            for _ in range(12):
                zero = await asyncio.wait_for(gen.__anext__(), 2.0)
                if zero == b"\x00" * FRAME_BYTES:
                    break
            else:
                self.fail("muted microphone never produced a silent frame")
            self.assertEqual(mic.meter()["level"], 0.0)
        finally:
            mic.stop()
        with self.assertRaises(MicError):
            await asyncio.wait_for(gen.__anext__(), 1.0)

    def test_alsa_mic_missing_arecord(self):
        mic = AlsaMic(arecord="/nonexistent/arecord-for-musething-test")
        with self.assertRaises(MicError):
            mic.start()
        self.assertFalse(mic.active)
        self.assertIn("arecord", mic.error or "")
        mic.stop()


class DeviceParsingTests(unittest.TestCase):
    def test_parse_asound_pcm_and_cards(self):
        cards = """
 0 [Device         ]: USB-Audio - USB Audio Device
                      C-Media Electronics Inc. USB Audio Device at usb-ff000000
 1 [Device_1       ]: USB-Audio - USB Condenser Microphone
                      C-Media Electronics Inc. USB Condenser Microphone at usb-ff000000
"""
        pcm = """
00-00: ALC295 Analog : ALC295 Analog : playback 1 : capture 1
01-00: USB Audio : USB Audio : capture 1
01-01: USB Audio : USB Audio : playback 1 : capture 1
"""
        card_map = parse_asound_cards(cards)
        self.assertEqual(card_map[0], "USB Audio Device")
        self.assertEqual(card_map[1], "USB Condenser Microphone")
        devices = parse_asound_pcm(pcm, cards)
        self.assertEqual([d["id"] for d in devices], ["plughw:0,0", "plughw:1,1"])
        self.assertTrue(all(d["kind"] == "device" for d in devices))
        self.assertIn("USB Audio Device", devices[0]["label"])
        self.assertIn("USB Condenser Microphone", devices[1]["label"])

    def test_duplicate_pcm_lines_are_merged(self):
        pcm = "01-00: USB DAC : USB DAC : playback 1\n01-00: USB DAC : USB DAC : playback 2\n"
        devices = parse_asound_pcm(pcm)
        self.assertEqual([d["id"] for d in devices], ["plughw:1,0"])

    def test_empty_proc(self):
        self.assertEqual(parse_asound_pcm("", ""), [])

    def test_resolve_output(self):
        devices = [
            {"id": "plughw:0,0", "card": 0, "device": 0, "label": "Internal (plughw:0,0)"},
            {"id": "plughw:1,0", "card": 1, "device": 0, "label": "USB DAC (plughw:1,0)"},
        ]
        auto = resolve_output("auto", devices)
        self.assertEqual(auto["kind"], "device")
        self.assertEqual(auto["id"], "plughw:1,0")
        explicit = resolve_output("plughw:0,0", devices)
        self.assertEqual(explicit["id"], "plughw:0,0")
        none = resolve_output("none", devices)
        self.assertEqual(none["kind"], "none")
        missing = resolve_output("plughw:5,0", devices)
        self.assertEqual(missing["kind"], "device")
        self.assertIn("not detected", missing["label"])
        self.assertEqual(resolve_output("auto", [])["kind"], "none")
        self.assertEqual(resolve_output("auto", devices[:1])["id"], "plughw:0,0")

    def test_resolve_bluetooth_output_and_auto_priority(self):
        usb = {
            "id": "plughw:1,0", "kind": "device", "card": 1, "device": 0,
            "label": "USB DAC (plughw:1,0)",
        }
        internal = {
            "id": "plughw:0,0", "kind": "device", "card": 0, "device": 0,
            "label": "Internal (plughw:0,0)",
        }
        mac = "AA:BB:CC:DD:EE:FF"
        connected_bt = {
            "id": "bt:" + mac, "kind": "bluetooth", "mac": mac,
            "label": "Kitchen (Bluetooth)", "paired": True, "connected": True,
        }
        offline_bt = {
            "id": "bt:11:22:33:44:55:66", "kind": "bluetooth",
            "mac": "11:22:33:44:55:66", "label": "Garage (Bluetooth)",
            "paired": True, "connected": False,
        }

        auto = resolve_output("auto", [internal, usb, connected_bt, offline_bt])
        self.assertEqual((auto["kind"], auto["id"], auto["connected"], auto["auto"]),
                         ("bluetooth", "bt:" + mac, True, True))
        self.assertTrue(auto["mac"] == mac)

        # Paired but disconnected Bluetooth is skipped by auto.
        auto_usb = resolve_output("auto", [internal, usb, offline_bt])
        self.assertEqual((auto_usb["kind"], auto_usb["id"]), ("device", "plughw:1,0"))
        self.assertEqual(resolve_output("auto", [internal, offline_bt])["id"], "plughw:0,0")
        self.assertEqual(resolve_output("auto", [offline_bt])["kind"], "none")

        explicit = resolve_output("bt:" + mac, [connected_bt])
        self.assertEqual((explicit["kind"], explicit["id"], explicit["connected"]),
                         ("bluetooth", "bt:" + mac, True))
        offline = resolve_output("bt:" + mac, [offline_bt])
        self.assertEqual((offline["kind"], offline["connected"]), ("bluetooth", False))
        missing = resolve_output("bt:" + mac, [])
        self.assertEqual(missing["kind"], "bluetooth")
        self.assertFalse(missing["connected"])
        self.assertIn("not connected", missing["label"])

    def test_make_output_uses_bluealsa_or_null_for_bluetooth(self):
        mac = "AA:BB:CC:DD:EE:FF"
        connected = make_output({
            "kind": "bluetooth", "id": "bt:" + mac, "mac": mac, "connected": True,
        })
        self.assertIsInstance(connected, ResilientOutput)
        self.assertIsInstance(connected.inner, AplayOutput)
        self.assertEqual(connected.inner.device, f"bluealsa:DEV={mac},PROFILE=a2dp")

        offline = make_output({
            "kind": "bluetooth", "id": "bt:" + mac, "mac": mac, "connected": False,
        })
        self.assertIsInstance(offline.inner, NullOutput)

        missing = make_output({"kind": "bluetooth", "id": "bt:" + mac, "connected": False})
        self.assertIsInstance(missing.inner, NullOutput)

        usb = make_output({"kind": "device", "id": "plughw:1,0"})
        self.assertIsInstance(usb.inner, AplayOutput)
        self.assertEqual(usb.inner.device, "plughw:1,0")

        none = make_output({"kind": "none"})
        self.assertIsInstance(none.inner, NullOutput)


if __name__ == "__main__":
    unittest.main()
