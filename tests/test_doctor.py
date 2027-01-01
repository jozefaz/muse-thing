"""Tests for the device self-check doctor."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from musething import doctor  # noqa: E402

PATHS = doctor.DoctorPaths(
    settings_file=Path("/fake/musething/settings.json"),
    musegadget_dir=Path("/fake/musegadget"),
    api_url="http://127.0.0.1:8787/api/health",
)


def fake_probes(**overrides):
    probes = {
        "imports": {name: True for name in doctor.IMPORT_NAMES},
        "executables": {name: "/usr/bin/" + name for name in doctor.REQUIRED_EXECUTABLES + doctor.OPTIONAL_EXECUTABLES},
        "services": {"musethingd": True, "bluetooth": True, "bluealsa": True},
        "kernel_config": {"CONFIG_SND_USB_AUDIO": "y", "CONFIG_USB_DWC2_DUAL_ROLE": "y"},
        "input_names": ["gpio-keys", "rotary"],
        "playback_devices": [{"id": "plughw:1,0", "label": "USB DAC (plughw:1,0)"}],
        "wakeword_library": "/usr/lib/musegadget/libmuse_wakeword.so",
        "aplay_list": "null\nbluealsa\n    BlueALSA PCM\n",
        "file_mode": lambda path: 0o600 if str(path).endswith("settings.json") else 0o700,
        "api_health": lambda url: (True, "ok (device)"),
    }
    probes.update(overrides)
    return probes


class DoctorHelperTests(unittest.TestCase):
    def test_parse_kernel_config(self):
        text = "CONFIG_USB=y\n# CONFIG_SND_USB_AUDIO is not set\nCONFIG_USB_DWC2_DUAL_ROLE=y\n"
        config = doctor.parse_kernel_config(text)
        self.assertEqual(config["CONFIG_USB"], "y")
        self.assertEqual(config["CONFIG_SND_USB_AUDIO"], "n")
        self.assertEqual(config["CONFIG_USB_DWC2_DUAL_ROLE"], "y")

    def test_bluealsa_pcms(self):
        text = "null\nbluealsa\n    BlueALSA PCM\nbluealsa:DEV=AA\n"
        self.assertEqual(doctor.bluealsa_pcms(text), ["bluealsa", "bluealsa:DEV=AA"])
        self.assertEqual(doctor.bluealsa_pcms("null\n    Discard all samples\n"), [])


class DoctorCheckTests(unittest.TestCase):
    def test_all_pass(self):
        checks = doctor.run_checks(fake_probes(), PATHS)
        self.assertTrue(checks)
        self.assertTrue(all(item["status"] == "pass" for item in checks), checks)
        self.assertNotIn("missing", doctor.format_text(checks).lower())

    def test_required_failures_and_optional_warnings(self):
        probes = fake_probes(
            imports={name: name != "dbus" for name in doctor.IMPORT_NAMES},
            executables={"aplay": None, "arecord": "/usr/bin/arecord", "systemctl": "/usr/bin/systemctl", "bluetoothctl": None},
            services={"musethingd": False, "bluetooth": False, "bluealsa": None},
            kernel_config={"CONFIG_SND_USB_AUDIO": "y", "CONFIG_USB_DWC2_DUAL_ROLE": "n"},
            input_names=["gpio-keys"],
            playback_devices=[],
            aplay_list="null\n",
            file_mode=lambda path: 0o644 if str(path).endswith("settings.json") else 0o755,
            api_health=lambda url: (False, "URLError: refused"),
        )
        checks = {item["id"]: item for item in doctor.run_checks(probes, PATHS)}
        self.assertEqual(checks["python-imports"]["status"], "fail")
        self.assertIn("dbus", checks["python-imports"]["detail"])
        self.assertEqual(checks["exe-aplay"]["status"], "fail")
        self.assertEqual(checks["exe-bluetoothctl"]["status"], "warn")
        self.assertEqual(checks["service-musethingd"]["status"], "fail")
        self.assertEqual(checks["service-bluetooth"]["status"], "warn")
        self.assertEqual(checks["service-bluealsa"]["status"], "warn")
        self.assertEqual(checks["kernel-options"]["status"], "warn")
        self.assertEqual(checks["input-devices"]["status"], "warn")
        self.assertEqual(checks["alsa-playback"]["status"], "warn")
        self.assertEqual(checks["bluealsa-pcm"]["status"], "warn")
        self.assertEqual(checks["state-settings"]["status"], "fail")
        self.assertEqual(checks["state-musegadget"]["status"], "fail")
        self.assertEqual(checks["api-health"]["status"], "fail")
        self.assertTrue(any(item["status"] == "fail" for item in checks.values()))

    def test_optional_warnings_do_not_fail_cli(self):
        probes = fake_probes(
            executables={"aplay": "/usr/bin/aplay", "arecord": "/usr/bin/arecord", "systemctl": "/usr/bin/systemctl", "bluetoothctl": None},
            services={"musethingd": True, "bluetooth": False, "bluealsa": False},
            input_names=None,
            kernel_config=None,
            wakeword_library=None,
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = doctor.main([], probes=probes, paths=PATHS)
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("[PASS] Python imports", text)
        self.assertIn("[WARN] Service bluetooth", text)
        self.assertIn("[SKIP] Input devices", text)
        self.assertIn("[WARN] Kernel options", text)
        self.assertIn("[WARN] Wake word library", text)
        self.assertIn("wake word unavailable", text)

    def test_json_output_and_exit_codes(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = doctor.main(["--json"], probes=fake_probes(), paths=PATHS)
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["ok"])
        self.assertTrue(all({"id", "name", "status", "detail", "required"} <= set(item) for item in payload["checks"]))

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = doctor.main(["--json"], probes=fake_probes(api_health=lambda url: (False, "refused")), paths=PATHS)
        self.assertEqual(code, 1)
        payload = json.loads(out.getvalue())
        self.assertFalse(payload["ok"])
        failed = [item for item in payload["checks"] if item["status"] == "fail"]
        self.assertEqual([item["id"] for item in failed], ["api-health"])

    def test_text_failure_exit_code(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = doctor.main([], probes=fake_probes(playback_devices=None), paths=PATHS)
        self.assertEqual(code, 0)
        self.assertIn("[WARN] ALSA playback devices", out.getvalue())

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = doctor.main([], probes=fake_probes(api_health=lambda url: (False, "refused")), paths=PATHS)
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] Daemon API", out.getvalue())


if __name__ == "__main__":
    unittest.main()
