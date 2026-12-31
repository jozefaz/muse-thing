"""Tests for settings persistence, input decoding, and system parsing."""

from __future__ import annotations

import json
import os
import stat
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from musething.input import (  # noqa: E402
    EVENT_STRUCT,
    EV_KEY,
    EV_REL,
    KEY_1,
    KEY_4,
    KEY_ENTER,
    KEY_ESC,
    KEY_M,
    REL_HWHEEL,
    decode_input_event,
    eviocgname,
    parse_input_events,
)
from musething.settings import (  # noqa: E402
    Settings,
    SettingsError,
    SettingsStore,
    validate_setting,
)
from musething.system_info import (  # noqa: E402
    parse_default_route,
    read_meminfo,
)
from musething.daemon import describe_end_reason  # noqa: E402


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "settings.json"

    def test_defaults_and_roundtrip(self):
        store = SettingsStore(self.path)
        self.assertEqual(store.settings.mic_gain_db, 0.0)
        self.assertEqual(store.settings.idle_timeout_s, 90)
        self.assertEqual(store.settings.output_device, "auto")
        self.assertFalse(store.settings.mic_muted)

        store.update("mic_gain_db", 6.0)
        store.update("mic_threshold", 300)
        store.update("idle_timeout_s", 180)
        store.update("output_device", "plughw:1,0")
        mode = stat.S_IMODE(os.stat(self.path).st_mode)
        self.assertEqual(mode, 0o600)
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved["mic_gain_db"], 6.0)

        again = SettingsStore(self.path)
        self.assertEqual(again.settings.mic_gain_db, 6.0)
        self.assertEqual(again.settings.mic_threshold, 300)
        self.assertEqual(again.settings.idle_timeout_s, 180)
        self.assertEqual(again.settings.output_device, "plughw:1,0")

    def test_invalid_updates_do_not_change_state(self):
        store = SettingsStore(self.path)
        for key, value in [
            ("mic_gain_db", 5.0),
            ("mic_gain_db", True),
            ("mic_gain_db", "6"),
            ("mic_threshold", 250),
            ("mic_threshold", True),
            ("idle_timeout_s", 45),
            ("output_device", "hw:0,0; rm -rf /"),
            ("output_device", "hw:0,0"),
            ("unknown", 1),
        ]:
            with self.subTest(key=key, value=value):
                with self.assertRaises(SettingsError):
                    store.update(key, value)
        self.assertEqual(store.settings.mic_gain_db, 0.0)
        self.assertEqual(store.settings.output_device, "auto")

    def test_out_of_range_or_bad_file(self):
        self.path.write_text("{not json")
        store = SettingsStore(self.path)
        self.assertEqual(store.settings.mic_gain_db, 0.0)
        self.path.write_text(json.dumps({"mic_gain_db": 999, "idle_timeout_s": 30, "junk": 1}))
        store = SettingsStore(self.path)
        self.assertEqual(store.settings.mic_gain_db, 0.0)  # invalid value ignored
        self.assertEqual(store.settings.idle_timeout_s, 30)
        self.assertFalse(hasattr(store.settings, "junk"))

    def test_validate_setting_returns_normalized(self):
        self.assertEqual(validate_setting("mic_gain_db", 6), 6.0)
        self.assertIsInstance(validate_setting("mic_gain_db", 6), float)
        self.assertEqual(validate_setting("output_device", "plughw:2,1"), "plughw:2,1")
        self.assertEqual(validate_setting("output_device", "none"), "none")
        self.assertEqual(
            validate_setting("output_device", " bt:aa:bb:cc:dd:ee:ff "),
            "bt:AA:BB:CC:DD:EE:FF",
        )

    def test_bluetooth_output_setting_persists_canonical_id(self):
        store = SettingsStore(self.path)
        clean = store.update("output_device", "bt:aa:bb:cc:dd:ee:ff")
        self.assertEqual(clean, "bt:AA:BB:CC:DD:EE:FF")
        self.assertEqual(store.settings.output_device, "bt:AA:BB:CC:DD:EE:FF")
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved["output_device"], "bt:AA:BB:CC:DD:EE:FF")
        again = SettingsStore(self.path)
        self.assertEqual(again.settings.output_device, "bt:AA:BB:CC:DD:EE:FF")

        for bad in (
            "bt:",
            "bt:AA:BB:CC:DD:EE",
            "bt:AA:BB:CC:DD:EE:GG",
            "bt:AA-BB-CC-DD-EE-FF",
            "BT:AA:BB:CC:DD:EE:FF",
            "bt:AA:BB:CC:DD:EE:FF; reboot",
            123,
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(SettingsError):
                    store.update("output_device", bad)
        self.assertEqual(store.settings.output_device, "bt:AA:BB:CC:DD:EE:FF")


class InputTests(unittest.TestCase):
    def test_key_mapping(self):
        self.assertEqual(decode_input_event(EV_KEY, KEY_1, 1), {"type": "key", "name": "preset", "value": 1})
        self.assertEqual(decode_input_event(EV_KEY, KEY_4, 1), {"type": "key", "name": "preset", "value": 4})
        self.assertEqual(decode_input_event(EV_KEY, KEY_ENTER, 1), {"type": "key", "name": "select"})
        self.assertEqual(decode_input_event(EV_KEY, KEY_ESC, 1), {"type": "key", "name": "back"})
        self.assertEqual(decode_input_event(EV_KEY, KEY_M, 1), {"type": "key", "name": "mute"})

    def test_release_repeat_and_unknown_are_ignored(self):
        self.assertIsNone(decode_input_event(EV_KEY, KEY_ENTER, 0))
        self.assertIsNone(decode_input_event(EV_KEY, KEY_ENTER, 2))
        self.assertIsNone(decode_input_event(EV_KEY, 999, 1))
        self.assertIsNone(decode_input_event(EV_REL, 8, 1))  # REL_WHEEL is not the horizontal wheel
        self.assertIsNone(decode_input_event(EV_REL, REL_HWHEEL, 0))

    def test_wheel_delta(self):
        self.assertEqual(decode_input_event(EV_REL, REL_HWHEEL, 1), {"type": "wheel", "delta": 1})
        self.assertEqual(decode_input_event(EV_REL, REL_HWHEEL, -1), {"type": "wheel", "delta": -1})
        self.assertEqual(decode_input_event(EV_REL, REL_HWHEEL, 9), {"type": "wheel", "delta": 4})
        self.assertEqual(decode_input_event(EV_REL, REL_HWHEEL, -9), {"type": "wheel", "delta": -4})

    def test_parse_multiple_events(self):
        raw = b""
        for ev_type, code, value in [(EV_KEY, KEY_1, 1), (EV_KEY, KEY_1, 0), (EV_REL, REL_HWHEEL, -1)]:
            raw += EVENT_STRUCT.pack(0, 100, ev_type, code, value)
        events = list(parse_input_events(raw))
        self.assertEqual(len(events), 3)
        self.assertEqual(events[0][1:], (KEY_1, 1))
        self.assertEqual(decode_input_event(*events[2]), {"type": "wheel", "delta": -1})
        # A partial trailing event is ignored.
        self.assertEqual(list(parse_input_events(raw[:-1])), events[:2])

    def test_event_size_and_ioctl(self):
        long_size = struct.calcsize("l")
        self.assertEqual(EVENT_STRUCT.size, 24 if long_size == 8 else 16)
        self.assertEqual(eviocgname(256), (2 << 30) | (256 << 16) | (ord("E") << 8) | 0x06)


class SystemParsingTests(unittest.TestCase):
    def test_default_route(self):
        route = (
            "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
            "eth0\t0001A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0\n"
            "usb0\t00000000\t0101A8C0\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"
            "usb1\t00000000\t00000000\t0001\t0\t0\t0\t00000000\t0\t0\t0\n"
        )
        self.assertEqual(parse_default_route(route), "usb0")
        self.assertIsNone(parse_default_route("Iface\tDestination\n"))
        self.assertIsNone(parse_default_route(""))

    def test_meminfo(self):
        text = "MemTotal:        1000000 kB\nMemFree:          200000 kB\nMemAvailable:     400000 kB\n"
        mem = read_meminfo(text)
        self.assertEqual(mem["total_mb"], 977)
        self.assertAlmostEqual(mem["used_pct"], 60.0, places=1)
        self.assertEqual(read_meminfo("")["used_pct"], None)

    def test_end_reason_text(self):
        self.assertEqual(describe_end_reason("idle_timeout"), "Call ended after a quiet pause.")
        self.assertEqual(describe_end_reason("user"), "Call ended.")
        self.assertIn("time limit", describe_end_reason("overall_timeout"))
        self.assertIn("Muse ended", describe_end_reason("remote_end"))
        self.assertEqual(describe_end_reason(None), "Call ended.")
        self.assertEqual(Settings.__name__, "Settings")


if __name__ == "__main__":
    unittest.main()
