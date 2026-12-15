#!/usr/bin/env python3
"""Adversarial issuer, scope and projection tests for COO-only status roles."""
import datetime
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

SOURCE = __import__("pathlib").Path(__file__).with_name(
    "multica-zar-github-app-refresh.py")
spec = importlib.util.spec_from_file_location("zari482_coo_approval", SOURCE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class CooApprovalIssuerTests(unittest.TestCase):
    def setUp(self):
        self.role = "coo-release-approval-harness"
        self.repo = "jtrtdhrst/harness-zar-i-szlif"
        self.expiry = (datetime.datetime.now(datetime.timezone.utc) +
                       datetime.timedelta(minutes=47)).isoformat()
        self.grant = {
            "status": 201,
            "app_id": m.REVIEWER_APP_ID,
            "installation_id": m.REVIEWER_INSTALLATION_ID,
            "token": "ghs_synthetic_coo_approval_" + "x" * 48,
            "expires_at": self.expiry,
            "permissions": dict(m.COO_RELEASE_APPROVAL_PERMISSIONS),
            "repositories": [self.repo],
        }
        self.installation = {
            "id": m.REVIEWER_INSTALLATION_ID,
            "app_id": m.REVIEWER_APP_ID,
            "account": {"login": "jtrtdhrst"},
            "permissions": {"statuses": "write", "contents": "write",
                            "metadata": "read", "pull_requests": "write"},
        }

    def _provider(self, grant=None):
        calls = []
        issued = self.grant if grant is None else dict(grant)
        if isinstance(issued.get("repositories"), list):
            issued["repositories"] = [
                {"full_name": repo.get("full_name") if isinstance(repo, dict) else repo}
                for repo in issued["repositories"]]
        responses = [
            (200, {"id": m.REVIEWER_APP_ID, "slug": "multica-zar-i-szlif"}),
            (200, self.installation),
            (201, issued),
        ]

        def request(method, path, jwt, body=None):
            calls.append((method, path, body))
            return responses.pop(0)

        return calls, request

    def test_mints_each_repo_with_exact_provider_readback_and_distinct_coo_binding(self):
        expected = {"statuses": "write", "contents": "read", "metadata": "read"}
        for role, repo in m.COO_RELEASE_APPROVAL_ROLES.items():
            with self.subTest(role=role):
                self.role = role
                self.repo = repo[0]
                grant = {**self.grant, "repositories": [self.repo]}
                calls, request = self._provider(grant)
                with patch.dict(os.environ, {m.COO_RELEASE_APPROVAL_OPT_IN: "true"}), \
                        patch.object(m, "_verify_reviewer_workspace_git_identity",
                                     return_value=True), \
                        patch.object(m, "_github_app_jwt", return_value="synthetic-app-jwt"), \
                        patch.object(m, "_github_app_request", side_effect=request):
                    actual = m.mint(role)
                self.assertEqual(actual["role"], role)
                self.assertEqual(actual["permissions"], expected)
                self.assertEqual(actual["repositories"], [self.repo])
                self.assertEqual(actual["app_id"], m.REVIEWER_APP_ID)
                self.assertEqual(actual["installation_id"], m.REVIEWER_INSTALLATION_ID)
                self.assertEqual(calls[-1][2], {
                    "repositories": [m.ROLE_REPO_NAMES[role][0],],
                    "permissions": expected,
                })

    def test_mint_is_dormant_without_opt_in(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(m, "_github_app_request") as provider:
            with self.assertRaisesRegex(RuntimeError, "mint gate is disabled"):
                m.mint(self.role)
        provider.assert_not_called()

    def test_wrong_repo_or_extra_status_scope_is_revoked_and_rejected(self):
        invalid = [
            {**self.grant, "repositories": ["jtrtdhrst/zar-i-szlif"]},
            {**self.grant, "permissions": {
                **self.grant["permissions"], "pull_requests": "write"}},
            {**self.grant, "permissions": {
                **self.grant["permissions"], "statuses": "read"}},
        ]
        for grant in invalid:
            calls, request = self._provider(grant)
            with self.subTest(grant=grant), \
                    patch.dict(os.environ, {m.COO_RELEASE_APPROVAL_OPT_IN: "true"}), \
                    patch.object(m, "_verify_reviewer_workspace_git_identity",
                                 return_value=True), \
                    patch.object(m, "_github_app_jwt", return_value="synthetic-app-jwt"), \
                    patch.object(m, "_github_app_request", side_effect=request), \
                    patch.object(m, "revoke_new_writer_token", return_value=True) as revoke:
                with self.assertRaisesRegex(RuntimeError, "provider-revoked"):
                    m.mint(self.role)
                revoke.assert_called_once_with(grant["token"])

    def test_review_token_contract_remains_reduced_and_separate(self):
        reviewer = "github-ops-reviewer-harness"
        self.assertEqual(m._issuer_for_role(reviewer),
                         (m.REVIEWER_APP_ID, m.REVIEWER_INSTALLATION_ID))
        self.assertEqual(m.ROLE_PERMISSIONS[reviewer], {
            "contents": "read", "pull_requests": "write",
            "checks": "read", "metadata": "read"})
        self.assertNotIn("statuses", m.ROLE_PERMISSIONS[reviewer])
        self.assertNotIn("statuses", m.ROLE_PERMISSIONS["implementer-harness"])
        self.assertNotIn("statuses", m.ROLE_PERMISSIONS["release-harness"])
        self.assertEqual(m.COO_RELEASE_APPROVAL_BINDINGS,
                         {m.COO_RELEASE_APPROVAL_AGENT_ID: {
                             "COO_RELEASE_APPROVAL_TOKEN_HARNESS":
                                 "coo-release-approval-harness",
                             "COO_RELEASE_APPROVAL_TOKEN_PRODUCT":
                                 "coo-release-approval-product"}})

    def test_retirement_revokes_only_exact_coo_grants(self):
        original_fstat = os.fstat

        def root_owned_fstat(fd):
            info = original_fstat(fd)
            values = list(info)
            values[4] = 0
            values[5] = 0
            return os.stat_result(values)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            tokens = []
            for role in m.COO_RELEASE_APPROVAL_ROLES:
                token = "ghs_synthetic_" + role + "_" + "x" * 48
                tokens.append(token)
                path = root / f"{role}.json"
                path.write_text(json.dumps({
                    "role": role,
                    "app_id": m.REVIEWER_APP_ID,
                    "installation_id": m.REVIEWER_INSTALLATION_ID,
                    "repositories": sorted(m.ROLE_REPOS[role]),
                    "permissions": m.ROLE_PERMISSIONS[role],
                    "expires_at": (datetime.datetime.now(datetime.timezone.utc) +
                                   datetime.timedelta(minutes=30)).isoformat(),
                    "token": token,
                }))
                path.chmod(0o600)
            with patch.object(m, "DEST", root), \
                    patch.object(m.os, "fstat", side_effect=root_owned_fstat), \
                    patch.object(m, "revoke_new_writer_token", return_value=True) as revoke:
                self.assertEqual(m.retire_coo_release_approval_grants(), 2)
            self.assertCountEqual([call.args[0] for call in revoke.call_args_list], tokens)
            self.assertFalse(list(root.glob("coo-release-approval-*.json")))

    def test_installation_without_statuses_write_fails_before_access_token_request(self):
        calls, request = self._provider()
        self.installation["permissions"]["statuses"] = "read"
        with patch.dict(os.environ, {m.COO_RELEASE_APPROVAL_OPT_IN: "true"}), \
                patch.object(m, "_verify_reviewer_workspace_git_identity", return_value=True), \
                patch.object(m, "_github_app_jwt", return_value="synthetic-app-jwt"), \
                patch.object(m, "_github_app_request", side_effect=request):
            with self.assertRaisesRegex(RuntimeError, "permissions are insufficient"):
                m.mint(self.role)
        self.assertEqual([method for method, _, _ in calls], ["GET", "GET"])

    def test_revocation_failure_is_propagated_without_network_fallback(self):
        class DeniedOpener:
            def open(self, request, timeout):
                raise HTTPError(request.full_url, 401, "denied", {}, None)

        token = "ghs_synthetic_revocation_" + "x" * 48
        with patch.object(m, "_github_api_opener", return_value=DeniedOpener()) as opener, \
                patch("urllib.request.urlopen", side_effect=AssertionError("network fallback")):
            with self.assertRaises(HTTPError) as caught:
                m.revoke_new_writer_token(token)
            caught.exception.close()
        opener.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
