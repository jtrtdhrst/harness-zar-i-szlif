#!/usr/bin/env python3
"""Adversarial scope checks for the dormant root-only COO publisher role."""
import importlib.util
import json
from pathlib import Path
import types
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).with_name("multica-zar-github-app-refresh.py")
spec = importlib.util.spec_from_file_location("refresh_checks_publisher", SOURCE)
refresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(refresh)


class ChecksPublisherScopeTests(unittest.TestCase):
    def test_coo_release_can_read_ruleset_but_writer_and_publisher_cannot_administer(self):
        coo_role = refresh.AGENT_BINDINGS[
            "774ab8a9-4e60-42a1-af03-c1c09860c15f"]["GH_TOKEN"]
        self.assertEqual(coo_role, "release")
        release = refresh.ROLE_PERMISSIONS["release"]
        self.assertEqual(release.get("administration"), "read")
        self.assertNotEqual(release.get("administration"), "write")
        for role in ("implementer-harness", "implementer-product",
                     "reviewer-harness", "coo-check-publisher"):
            with self.subTest(role=role):
                self.assertNotIn("administration", refresh.ROLE_PERMISSIONS[role])

    def test_missing_checks_write_maximum_is_a_clean_optional_refusal(self):
        role = refresh.CHECK_PUBLISHER_ROLE
        denied = {"status": 403, "app_id": refresh.APP_ID,
                  "installation_id": refresh.INSTALLATION_ID, "token": None,
                  "expires_at": None, "permissions": {"checks": "read"},
                  "repositories": list(refresh.REPOS)}
        result = types.SimpleNamespace(returncode=0, stdout=json.dumps(denied), stderr="")
        with patch.object(refresh.subprocess, "run", return_value=result), \
             patch.object(refresh, "revoke_new_writer_token") as revoke:
            with self.assertRaisesRegex(RuntimeError, "installation identity / token grant mismatch") as caught:
                refresh.mint(role)
        self.assertNotIsInstance(caught.exception, refresh.WriterGrantPostIssueError)
        revoke.assert_not_called()

    def test_exact_narrow_grant_and_two_repository_allowlist(self):
        role = refresh.CHECK_PUBLISHER_ROLE
        self.assertEqual(refresh.ROLE_PERMISSIONS[role], {
            "checks": "write", "pull_requests": "read",
            "contents": "read", "metadata": "read"})
        self.assertEqual(refresh.ROLE_REPOS[role], refresh.REPOS)
        self.assertEqual(refresh.ROLE_REPO_NAMES[role], refresh.REPO_NAMES)
        for forbidden in ("administration", "actions", "deployments", "workflows"):
            self.assertNotIn(forbidden, refresh.ROLE_PERMISSIONS[role])
        self.assertNotIn(role, {r for targets in refresh.AGENT_BINDINGS.values()
                                for r in targets.values()})

    def test_opt_in_disabled_by_default_and_rejects_malformed_value(self):
        with patch.dict(refresh.os.environ, {}, clear=True):
            self.assertNotIn(refresh.CHECK_PUBLISHER_ROLE, refresh.selected_roles())
        with patch.dict(refresh.os.environ,
                        {refresh.CHECK_PUBLISHER_OPT_IN: "yes"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "Invalid COO check publisher"):
                refresh.selected_roles()

    def test_exact_opt_in_enables_only_publisher_role(self):
        with patch.dict(refresh.os.environ, {
            refresh.CHECK_PUBLISHER_OPT_IN: "true",
            refresh.WRITER_OPT_IN: "false"}, clear=True):
            self.assertIn(refresh.CHECK_PUBLISHER_ROLE, refresh.selected_roles())
            self.assertNotIn(refresh.WRITER_ROLE, refresh.selected_roles())

    def test_minter_requests_exact_scope_and_refuses_broader_provider_grant(self):
        role = refresh.CHECK_PUBLISHER_ROLE
        grant = {"status": 201, "app_id": refresh.APP_ID,
                 "installation_id": refresh.INSTALLATION_ID,
                 "token": "ghs_" + "x" * 50,
                 "expires_at": "2099-01-01T00:00:00Z",
                 "repositories": list(refresh.REPOS),
                 "permissions": refresh.ROLE_PERMISSIONS[role]}
        calls = []
        def fake_run(args, **kwargs):
            calls.append(args[-1].split("--execute=", 1)[1])
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(grant), stderr="")
        with patch.object(refresh.subprocess, "run", side_effect=fake_run):
            got = refresh.mint(role)
        self.assertEqual(got["permissions"], refresh.ROLE_PERMISSIONS[role])
        self.assertIn('"permissions"=>'+refresh.php_map(refresh.ROLE_PERMISSIONS[role]), calls[0])
        grant["permissions"] = {**grant["permissions"], "administration": "write"}
        with patch.object(refresh.subprocess, "run", side_effect=fake_run), \
             patch.object(refresh, "revoke_new_writer_token", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "provider-revoked"):
                refresh.mint(role)


if __name__ == "__main__":
    unittest.main()
