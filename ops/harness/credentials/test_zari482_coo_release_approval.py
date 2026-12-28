#!/usr/bin/env python3
"""Regression tests for retirement of legacy COO status grants."""
import datetime
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

SOURCE = Path(__file__).with_name("multica-zar-github-app-refresh.py")
spec = importlib.util.spec_from_file_location("zari482_retired_coo", SOURCE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class RetiredCooApprovalTests(unittest.TestCase):
    def setUp(self):
        self.original_fstat = os.fstat

    def root_fstat(self, fd):
        values = list(self.original_fstat(fd))
        values[4] = 0
        values[5] = 0
        return os.stat_result(values)

    def write_grant(self, root, role, **overrides):
        grant = {
            "role": role,
            "app_id": m.REVIEWER_APP_ID,
            "installation_id": m.REVIEWER_INSTALLATION_ID,
            "repositories": [m.RETIRED_COO_RELEASE_APPROVAL_ROLES[role][0]],
            "permissions": dict(m.RETIRED_COO_RELEASE_APPROVAL_PERMISSIONS),
            "expires_at": (datetime.datetime.now(datetime.timezone.utc) +
                           datetime.timedelta(minutes=30)).isoformat(),
            "token": "synthetic-" + role,
        }
        grant.update(overrides)
        path = root / (role + ".json")
        path.write_text(json.dumps(grant))
        path.chmod(0o600)
        return path, grant

    def test_retired_roles_cannot_be_minted_even_with_legacy_opt_in(self):
        with patch.dict(os.environ, {"COO_RELEASE_APPROVAL_MINT_ENABLED": "true"}, clear=True), \
                patch.object(m, "_github_app_request") as provider:
            roles = m.selected_roles()
            for role in m.RETIRED_COO_RELEASE_APPROVAL_ROLES:
                self.assertNotIn(role, roles)
                self.assertNotIn(role, m.ROLE_PERMISSIONS)
                with self.assertRaisesRegex(RuntimeError, "Retired COO status role"):
                    m.mint(role)
            provider.assert_not_called()

    def test_retirement_revokes_only_exact_legacy_grants(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            grants = [self.write_grant(root, role) for role in m.RETIRED_COO_RELEASE_APPROVAL_ROLES]
            unrelated = root / "github-ops-reviewer-harness.json"
            unrelated.write_text("unchanged")
            with patch.object(m, "DEST", root), \
                    patch.object(m.os, "fstat", side_effect=self.root_fstat), \
                    patch.object(m, "revoke_new_writer_token", return_value=True) as revoke:
                self.assertEqual(m.retire_coo_release_approval_grants(), 2)
            self.assertCountEqual([c.args[0] for c in revoke.call_args_list],
                                  [grant["token"] for _, grant in grants])
            self.assertTrue(all(not path.exists() for path, _ in grants))
            self.assertEqual(unrelated.read_text(), "unchanged")

    def test_wrong_scope_is_not_revoked_or_deleted(self):
        role = next(iter(m.RETIRED_COO_RELEASE_APPROVAL_ROLES))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path, _ = self.write_grant(root, role, repositories=["other/repository"])
            with patch.object(m, "DEST", root), \
                    patch.object(m.os, "fstat", side_effect=self.root_fstat), \
                    patch.object(m, "revoke_new_writer_token") as revoke:
                with self.assertRaisesRegex(RuntimeError, "scope mismatch"):
                    m.retire_coo_release_approval_grants()
            revoke.assert_not_called()
            self.assertTrue(path.exists())

    def test_revocation_failure_keeps_the_grant_for_recovery(self):
        role = next(iter(m.RETIRED_COO_RELEASE_APPROVAL_ROLES))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path, _ = self.write_grant(root, role)
            with patch.object(m, "DEST", root), \
                    patch.object(m.os, "fstat", side_effect=self.root_fstat), \
                    patch.object(m, "revoke_new_writer_token", side_effect=RuntimeError("denied")):
                with self.assertRaisesRegex(RuntimeError, "denied"):
                    m.retire_coo_release_approval_grants()
            self.assertTrue(path.exists())

    def test_symlink_is_not_followed(self):
        role = next(iter(m.RETIRED_COO_RELEASE_APPROVAL_ROLES))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            victim = root / "victim"
            victim.write_text("unchanged")
            (root / (role + ".json")).symlink_to(victim)
            with patch.object(m, "DEST", root), \
                    patch.object(m, "revoke_new_writer_token") as revoke:
                with self.assertRaises(OSError):
                    m.retire_coo_release_approval_grants()
            revoke.assert_not_called()
            self.assertEqual(victim.read_text(), "unchanged")

    def test_revocation_denial_has_no_network_fallback(self):
        class DeniedOpener:
            def open(self, request, timeout):
                raise HTTPError(request.full_url, 401, "denied", {}, None)

        with patch.object(m, "_github_api_opener", return_value=DeniedOpener()), \
                patch("urllib.request.urlopen", side_effect=AssertionError("network fallback")):
            with self.assertRaises(HTTPError) as caught:
                m.revoke_new_writer_token("synthetic-token-" + "x" * 48)
            caught.exception.close()


if __name__ == "__main__":
    unittest.main()
