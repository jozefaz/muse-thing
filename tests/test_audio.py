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


if __name__ == "__main__":
    unittest.main()
