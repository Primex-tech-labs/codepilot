"""Tests for clean-database startup verification script."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from scripts.verify_setup import verify_clean_startup


class VerifySetupTests(unittest.TestCase):
    """Unit tests for clean-database startup verification."""

    def test_verify_clean_startup_succeeds_with_fresh_db(self) -> None:
        """verify_clean_startup creates DB via init-db and confirms /health 200."""
        with tempfile.TemporaryDirectory() as tmpdir:

            def fake_run(cmd, cwd, env, capture_output, text, timeout):
                proc = MagicMock()
                proc.returncode = 0
                proc.stderr = ""
                if "init-db" in cmd:
                    db_file = Path(env["DATABASE_URL"].replace("sqlite:///", ""))
                    db_file.write_bytes(b"sqlite")
                    proc.stdout = "Initialized database."
                else:
                    proc.stdout = '{"status": 200, "body": {"status": "ok"}}'
                return proc

            with patch(
                "scripts.verify_setup.subprocess.run", side_effect=fake_run
            ) as mock_run:
                res = verify_clean_startup(repo_root=Path(tmpdir))

            self.assertTrue(res["ok"])
            self.assertTrue(res["db_created"])
            self.assertEqual(mock_run.call_count, 2)

    def test_verify_clean_startup_raises_on_init_failure(self) -> None:
        """verify_clean_startup fails loudly if flask init-db exits non-zero."""
        with tempfile.TemporaryDirectory() as tmpdir:
            proc = MagicMock(returncode=1, stdout="", stderr="migration error")
            with patch("scripts.verify_setup.subprocess.run", return_value=proc):
                with self.assertRaisesRegex(RuntimeError, "init-db failed"):
                    verify_clean_startup(repo_root=Path(tmpdir))

    def test_verify_clean_startup_raises_on_health_failure(self) -> None:
        """verify_clean_startup fails loudly if /health does not return 200."""
        with tempfile.TemporaryDirectory() as tmpdir:

            def fake_run(cmd, cwd, env, capture_output, text, timeout):
                if "init-db" in cmd:
                    db_file = Path(env["DATABASE_URL"].replace("sqlite:///", ""))
                    db_file.write_bytes(b"sqlite")
                    return MagicMock(returncode=0, stdout="ok", stderr="")
                return MagicMock(returncode=1, stdout='{"status": 500}', stderr="err")

            with patch("scripts.verify_setup.subprocess.run", side_effect=fake_run):
                with self.assertRaisesRegex(RuntimeError, "/health check failed"):
                    verify_clean_startup(repo_root=Path(tmpdir))


if __name__ == "__main__":
    unittest.main()
