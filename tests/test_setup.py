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

    def test_token_block_roundtrip_and_checksum(self):
        block = setup.encode_token_block(TOKEN)
        self.assertEqual(len(block), 4096)
        self.assertEqual(block[:8], b"MUSETOK1")
        self.assertEqual(int.from_bytes(block[8:12], "little"), 48)
        self.assertEqual(int.from_bytes(block[12:16], "little"), 0xF1FD6CE8)
        self.assertEqual(setup.decode_token_block(block), TOKEN)
        damaged = bytearray(block)
        damaged[20] ^= 1
        self.assertIsNone(setup.decode_token_block(bytes(damaged)))
        padding = bytearray(block)
        padding[-1] = 1
        self.assertIsNone(setup.decode_token_block(bytes(padding)))
        self.assertIsNone(setup.decode_token_block(b"x" * 4096))

    def test_import_flash_token_saves_and_erases_staging(self):
        env = Path(self.tmp.name) / "env.img"
        env.write_bytes(b"\0" * 4096 + setup.encode_token_block(TOKEN))
        self.assertEqual(setup.import_flash_token(self.dir, env), "imported")
        token_path = self.dir / "sdk_token"
        self.assertEqual(token_path.read_text().strip(), TOKEN)
        self.assertEqual(stat.S_IMODE(os.stat(token_path).st_mode), 0o600)
        self.assertEqual(env.read_bytes()[-4096:], b"\0" * 4096)

        self.assertEqual(setup.import_flash_token(self.dir, env), "missing")
        self.assertEqual(token_path.read_text().strip(), TOKEN)

        token2 = "mgst_" + "B" * 42 + "A"
        env.write_bytes(b"\0" * 4096 + setup.encode_token_block(token2))
        self.assertEqual(setup.import_flash_token(self.dir, env), "imported")
        self.assertEqual(token_path.read_text().strip(), token2)
        self.assertEqual(env.read_bytes()[-4096:], b"\0" * 4096)

    def test_import_flash_token_rejects_damaged_block(self):
        env = Path(self.tmp.name) / "env.img"
        block = bytearray(setup.encode_token_block(TOKEN))
        block[20] ^= 1
        env.write_bytes(b"\0" * 4096 + bytes(block))
        with self.assertRaises(ValueError):
            setup.import_flash_token(self.dir, env)
        self.assertFalse((self.dir / "sdk_token").exists())

    def test_import_flash_token_missing_device_fails_instead_of_silent_skip(self):
        missing = Path(self.tmp.name) / "no-env.img"
        with self.assertRaises(FileNotFoundError):
            setup.import_flash_token(self.dir, missing, wait_s=0)
        self.assertFalse((self.dir / "sdk_token").exists())

    def test_import_flash_token_clear_failure_does_not_save(self):
        env = Path(self.tmp.name) / "env.img"
        block = setup.encode_token_block(TOKEN)
        env.write_bytes(b"\0" * 4096 + block)
        with mock.patch.object(setup, "clear_flash_block", side_effect=OSError("read only")):
            with self.assertRaises(OSError):
                setup.import_flash_token(self.dir, env, wait_s=0)
        self.assertFalse((self.dir / "sdk_token").exists())
        self.assertEqual(env.read_bytes()[-4096:], block)

    def test_import_flash_token_save_failure_restores_block(self):
        env = Path(self.tmp.name) / "env.img"
        block = setup.encode_token_block(TOKEN)
        env.write_bytes(b"\0" * 4096 + block)
        with mock.patch.object(setup, "save_token", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                setup.import_flash_token(self.dir, env, wait_s=0)
        self.assertFalse((self.dir / "sdk_token").exists())
        self.assertEqual(env.read_bytes()[-4096:], block)

    def test_cli_import_flash_token(self):
        env = Path(self.tmp.name) / "env.img"
        env.write_bytes(b"\0" * 4096 + setup.encode_token_block(TOKEN))
        environ = {
            "MUSEGADGET_STATE_DIR": str(self.dir),
            "MUSEGADGET_FLASH_DEVICE": str(env),
            "MUSEGADGET_FLASH_WAIT_S": "0",
        }
        out = io.StringIO()
        with mock.patch.dict(os.environ, environ):
            with contextlib.redirect_stdout(out):
                code = setup.main(["--import-flash-token"])
        self.assertEqual(code, 0)
        self.assertNotIn(TOKEN, out.getvalue())
        self.assertIn("imported", out.getvalue())
        self.assertEqual((self.dir / "sdk_token").read_text().strip(), TOKEN)
        self.assertEqual(env.read_bytes()[-4096:], b"\0" * 4096)

        env.unlink()
        out = io.StringIO()
        with mock.patch.dict(os.environ, environ):
            with contextlib.redirect_stderr(out):
                code = setup.main(["--import-flash-token"])
        self.assertEqual(code, 1)
        self.assertIn("Could not import", out.getvalue())
        self.assertEqual((self.dir / "sdk_token").read_text().strip(), TOKEN)

        env.write_bytes(b"\0" * 8192)
        out = io.StringIO()
        with mock.patch.dict(os.environ, environ):
            with contextlib.redirect_stdout(out):
                code = setup.main(["--import-flash-token"])
        self.assertEqual(code, 0)
        self.assertIn("No flash-staged SDK token found", out.getvalue())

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
