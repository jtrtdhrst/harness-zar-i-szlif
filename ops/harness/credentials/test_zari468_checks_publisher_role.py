#!/usr/bin/env python3
"""Regression tests for retirement of the legacy COO check publisher."""
import datetime
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).with_name("multica-zar-github-app-refresh.py")
spec = importlib.util.spec_from_file_location("retired_checks_publisher", SOURCE)
refresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(refresh)


class RetiredPublisherTests(unittest.TestCase):
    def setUp(self):
        self.original_fstat = os.fstat

    def root_fstat(self, fd):
        values = list(self.original_fstat(fd))
        values[4] = 0
        values[5] = 0
        return os.stat_result(values)

    def write_grant(self, root, **overrides):
        grant = {
            "role": refresh.RETIRED_CHECK_PUBLISHER_ROLE,
            "app_id": refresh.APP_ID,
            "installation_id": refresh.INSTALLATION_ID,
            "repositories": sorted(refresh.REPOS),
            "permissions": dict(refresh.RETIRED_CHECK_PUBLISHER_PERMISSIONS),
            "expires_at": (datetime.datetime.now(datetime.timezone.utc) +
                           datetime.timedelta(minutes=30)).isoformat(),
            "token": "synthetic-" + "x" * 48,
        }
        grant.update(overrides)
        path = root / (refresh.RETIRED_CHECK_PUBLISHER_ROLE + ".json")
        path.write_text(json.dumps(grant))
        path.chmod(0o600)
        return path, grant

    def test_legacy_opt_in_cannot_mint_a_publisher(self):
        with patch.dict(os.environ, {"COO_CHECK_PUBLISHER_MINT_ENABLED": "true"}, clear=True), \
                patch.object(refresh.subprocess, "run") as provider:
            self.assertNotIn(refresh.RETIRED_CHECK_PUBLISHER_ROLE, refresh.selected_roles())
            self.assertNotIn(refresh.RETIRED_CHECK_PUBLISHER_ROLE, refresh.ROLE_PERMISSIONS)
            with self.assertRaisesRegex(RuntimeError, "Retired COO status role"):
                refresh.mint(refresh.RETIRED_CHECK_PUBLISHER_ROLE)
            provider.assert_not_called()
        self.assertEqual(refresh.ROLE_PERMISSIONS["release"].get("administration"), "read")
        for role in ("github-ops-reviewer-harness", "implementer-harness", "release-harness"):
            self.assertNotEqual(refresh.ROLE_PERMISSIONS[role].get("checks"), "write")

    def test_only_exact_legacy_grant_is_revoked(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path, grant = self.write_grant(root)
            other = root / "release.json"
            other.write_text("unchanged")
            with patch.object(refresh, "DEST", root), \
                    patch.object(refresh.os, "fstat", side_effect=self.root_fstat), \
                    patch.object(refresh, "revoke_new_writer_token", return_value=True) as revoke:
                self.assertTrue(refresh.retire_check_publisher_grant())
            revoke.assert_called_once_with(grant["token"])
            self.assertFalse(path.exists())
            self.assertEqual(other.read_text(), "unchanged")

    def test_wrong_scope_and_revocation_failure_keep_the_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path, _ = self.write_grant(root, repositories=["other/repository"])
            with patch.object(refresh, "DEST", root), \
                    patch.object(refresh.os, "fstat", side_effect=self.root_fstat), \
                    patch.object(refresh, "revoke_new_writer_token") as revoke:
                with self.assertRaisesRegex(RuntimeError, "scope mismatch"):
                    refresh.retire_check_publisher_grant()
            revoke.assert_not_called()
            self.assertTrue(path.exists())
            self.write_grant(root)
            with patch.object(refresh, "DEST", root), \
                    patch.object(refresh.os, "fstat", side_effect=self.root_fstat), \
                    patch.object(refresh, "revoke_new_writer_token", side_effect=RuntimeError("denied")):
                with self.assertRaisesRegex(RuntimeError, "denied"):
                    refresh.retire_check_publisher_grant()
            self.assertTrue(path.exists())

    def test_expired_grant_is_removed_without_provider_call(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path, _ = self.write_grant(root, expires_at="2000-01-01T00:00:00Z")
            with patch.object(refresh, "DEST", root), \
                    patch.object(refresh.os, "fstat", side_effect=self.root_fstat), \
                    patch.object(refresh, "revoke_new_writer_token") as revoke:
                self.assertTrue(refresh.retire_check_publisher_grant())
            revoke.assert_not_called()
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
