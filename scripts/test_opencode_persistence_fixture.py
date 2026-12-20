"""Regressions for the bounded OpenCode persistence fixture (ZARI-661).

These tests use disposable SQLite databases only; they never touch the task
runtime database or the Multica daemon.
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import opencode_persistence_fixture as fixture  # noqa: E402


class DiskFullTest(unittest.TestCase):
    def test_result_is_lost_without_corruption_and_retry_waits_for_space(self):
        with tempfile.TemporaryDirectory() as directory:
            result = fixture.reproduce_disk_full(directory)
        self.assertIn("database or disk is full", result["error"])
        self.assertLess(result["elapsed_s"], 2, "SQLITE_FULL fails immediately")
        self.assertTrue(result["result_lost"], "the uncommitted tool result is never published")
        self.assertIn("database or disk is full", result["retry_while_full_error"])
        self.assertTrue(result["retry_after_space_ok"])
        self.assertEqual(result["integrity"], "ok")


class BusyTimeoutTest(unittest.TestCase):
    def test_result_is_lost_after_the_hardcoded_busy_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            result = fixture.reproduce_busy_timeout(directory)
        self.assertIn("database is locked", result["error"])
        self.assertGreaterEqual(result["elapsed_s"], 4.5, "the writer waits the 5 s busy timeout")
        self.assertLess(result["elapsed_s"], 15)
        self.assertTrue(result["result_lost"], "the uncommitted tool result is never published")
        self.assertTrue(result["retry_after_lock_ok"])
        self.assertEqual(result["integrity"], "ok")


if __name__ == "__main__":
    unittest.main()
