"""Tests for the device setup helper (SDK token storage)."""

from __future__ import annotations

import contextlib
import io
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from musething import setup  # noqa: E402

TOKEN = "mgst_" + "A" * 42 + "A"


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "musegadget"

    def test_validate_token(self):
        self.assertEqual(setup.validate_token(f"  {TOKEN}\n"), TOKEN)
        for bad in ["", "mgst_short", TOKEN + "A", TOKEN.replace("mgst_", "xxxx_"), "mgst_" + "!" * 43]:
            with self.subTest(bad=bad[:12]):
                with self.assertRaises(ValueError):
                    setup.validate_token(bad)

    def test_save_token_permissions_and_summary(self):
        path = setup.save_token(TOKEN, self.dir)
        self.assertEqual(path, self.dir / "sdk_token")
        self.assertEqual(path.read_text().strip(), TOKEN)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.dir).st_mode), 0o700)
        status, detail = setup.token_summary(self.dir)
        self.assertEqual(status, "present")
        self.assertNotIn(TOKEN, detail or "")
        self.assertIn("48 characters", detail)
        self.assertEqual(setup.pairing_summary(self.dir), "not paired")

    def test_summary_missing_and_invalid(self):
        self.assertEqual(setup.token_summary(self.dir), ("missing", None))
        self.dir.mkdir(parents=True)
        (self.dir / "sdk_token").write_text("not-a-token\n")
        status, detail = setup.token_summary(self.dir)
        self.assertEqual(status, "invalid")
        self.assertIn("not a valid", detail)
        self.dir.mkdir(exist_ok=True)
        (self.dir / "pairing.json").write_text("{}")
        self.assertEqual(setup.pairing_summary(self.dir), "saved pairing found")

    def test_cli_store_and_status(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"MUSEGADGET_STATE_DIR": str(self.dir)}):
            with contextlib.redirect_stdout(out):
                code = setup.main(["--sdk-token", TOKEN])
            self.assertEqual(code, 0)
            self.assertNotIn(TOKEN, out.getvalue())
            self.assertIn("SDK token saved", out.getvalue())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = setup.main([])
            self.assertEqual(code, 0)
            self.assertIn("SDK token: present", out.getvalue())
            self.assertIn("Pairing:   not paired", out.getvalue())

        out = io.StringIO()
        with mock.patch.dict(os.environ, {"MUSEGADGET_STATE_DIR": str(self.dir)}):
            with contextlib.redirect_stderr(out):
                code = setup.main(["--sdk-token", "bad"])
            self.assertEqual(code, 2)
            self.assertIn("not saved", out.getvalue())
            # The previous good token is unchanged.
            self.assertEqual((self.dir / "sdk_token").read_text().strip(), TOKEN)

    def test_cli_status_without_token(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"MUSEGADGET_STATE_DIR": str(self.dir)}):
            with contextlib.redirect_stdout(out):
                code = setup.main([])
        self.assertEqual(code, 1)
        self.assertIn("SDK token: missing", out.getvalue())
        self.assertIn("musething-setup --sdk-token", out.getvalue())


if __name__ == "__main__":
    unittest.main()
