"""Offline regression tests for the isolated PostgreSQL drill."""
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location(
    "ops", Path(__file__).resolve().parents[1] / "scripts/loan_pg_ops.py")
ops = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ops)


class RecoveryIsolation(unittest.TestCase):
    def test_archive_listing_uses_service_and_discards_stdout(self):
        with patch.dict(os.environ, PGDATABASE="unrelated"), patch.object(
                ops.subprocess, "run") as run:
            ops.run("fixture", "pg_restore", "--list", "database.dump")
            options = run.call_args.kwargs
            self.assertNotIn("PGDATABASE", options["env"])
            self.assertEqual(options["env"]["PGSERVICE"], "fixture")
            self.assertEqual(options["stdout"], subprocess.DEVNULL)
            self.assertTrue(options["check"])

    def test_invalid_metadata_closes_restore_before_drop(self):
        admin, restored = MagicMock(), MagicMock()
        cur = admin.cursor.return_value.__enter__.return_value
        check = restored.cursor.return_value.__enter__.return_value
        check.fetchone.return_value = (2, 1, 2, 42)
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                ops, "connect", side_effect=[admin, restored]) as connect, patch.object(
                ops, "run") as run:
            folder = Path(tmp)
            archive = folder / "database.dump"
            archive.write_bytes(b"fixture")
            (folder / "SHA256").write_text(ops.digest(archive))
            with self.assertRaisesRegex(ValueError, "metadata"):
                ops.verify("fixture", folder)
            args = run.call_args.args
            name = args[args.index("-d") + 1]
            self.assertRegex(name, r"^dr_check_[a-f0-9]{32}$")
            connect.assert_called_with("fixture", dbname=name)
            restored.close.assert_called_once()
            self.assertIn("DROP DATABASE", str(cur.execute.call_args))
            self.assertIn(name, str(cur.execute.call_args))
            admin.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
