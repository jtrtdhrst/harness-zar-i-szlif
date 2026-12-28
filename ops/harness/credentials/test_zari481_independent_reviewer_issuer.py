#!/usr/bin/env python3
"""ZARI-481: distinct reviewer issuer and isolated role projection contract."""
import base64
import contextlib
import datetime
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).with_name("multica-zar-github-app-refresh.py")
spec = importlib.util.spec_from_file_location("zari481_reviewer_refresh", SOURCE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
import github_app_capability_registry as capability_registry
VERIFY_REVIEWER_WORKSPACE_IDENTITY = m._verify_reviewer_workspace_git_identity

def grant_for(role, **overrides):
    app_id, installation_id = m._issuer_for_role(role)
    grant = {
        "token": "ghs_fixture_" + role.replace("-", "_") + "_" + "x" * 48,
        "expires_at": (datetime.datetime.now(datetime.timezone.utc) +
                       datetime.timedelta(minutes=47)).isoformat(),
        "app_id": app_id,
        "installation_id": installation_id,
        "role": role,
        "repositories": sorted(m.ROLE_REPOS[role]),
        "permissions": dict(m.ROLE_PERMISSIONS[role]),
    }
    grant.update(overrides)
    return grant


_ORIGINAL_FSTAT = os.fstat


def root_owned_fstat(fd):
    info = _ORIGINAL_FSTAT(fd)
    values = list(info)
    values[4] = 0
    values[5] = 0
    return os.stat_result(values)


def untrusted_owned_fstat(fd):
    info = _ORIGINAL_FSTAT(fd)
    values = list(info)
    values[4] = 65534
    values[5] = 65534
    return os.stat_result(values)


_ORIGINAL_LSTAT = os.lstat


def root_owned_lstat(path, *args, **kwargs):
    info = _ORIGINAL_LSTAT(path, *args, **kwargs)
    values = list(info)
    values[4] = 0
    values[5] = 0
    return os.stat_result(values)


class IndependentReviewerIssuerTests(unittest.TestCase):
    def setUp(self):
        self.gate = patch.dict(os.environ, {
            m.REVIEWER_OPT_IN: "true",
            m.REVIEWER_IDENTITY_MODE: "runtime",
        })
        self.gate.start()
        self.addCleanup(self.gate.stop)
        self.workspace_cli = patch.object(m, "_native_agent_cli", return_value={
            "id": m.AGENT_WORKSPACE_ID,
            "settings": {"agent_git_identity_mode": "bot"},
        })
        self.workspace_cli.start()
        self.addCleanup(self.workspace_cli.stop)

    def test_nonsecret_registry_matches_both_reviewer_role_contracts(self):
        inventory = capability_registry.verify_rotator_contract(
            app_id=m.REVIEWER_APP_ID,
            installation_id=m.REVIEWER_INSTALLATION_ID,
            owner=m.REVIEWER_APP_OWNER,
            roles=m.INDEPENDENT_REVIEWER_ROLES,
            permissions=m.ROLE_PERMISSIONS,
            repositories=m.ROLE_REPOS,
            key_path=m.REVIEWER_APP_PRIVATE_KEY,
        )
        reviewer = inventory["applications"]["independent_reviewer"]
        self.assertEqual(reviewer["secret_reference"],
                         "multica-backend:GITHUB_APP_PRIVATE_KEY")
        self.assertEqual(reviewer["provider_readback_state"], "not_verified")
        self.assertEqual(inventory["native_managed_bot"][
            "reviewer_fallback_compatible"], False)

    def test_registry_mismatch_fails_closed_before_reviewer_issuance(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "registry.json"
            inventory = capability_registry.load_registry()
            inventory["applications"]["independent_reviewer"]["app_id"] = m.APP_ID
            path.write_text(json.dumps(inventory))
            with self.assertRaisesRegex(RuntimeError, "identity or capability"):
                capability_registry.verify_rotator_contract(
                    app_id=m.REVIEWER_APP_ID,
                    installation_id=m.REVIEWER_INSTALLATION_ID,
                    owner=m.REVIEWER_APP_OWNER,
                    roles=m.INDEPENDENT_REVIEWER_ROLES,
                    permissions=m.ROLE_PERMISSIONS,
                    repositories=m.ROLE_REPOS,
                    key_path=m.REVIEWER_APP_PRIVATE_KEY,
                    registry_path=path,
                )

    def test_registry_rejects_secret_values(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "registry.json"
            inventory = capability_registry.load_registry()
            inventory["applications"]["independent_reviewer"]["private_key"] = "synthetic-secret"
            path.write_text(json.dumps(inventory))
            with self.assertRaisesRegex(RuntimeError, "schema rejected"):
                capability_registry.load_registry(path)

    def test_capability_classifier_requires_fresh_exact_provider_readback(self):
        now = datetime.datetime(2026, 12, 14, 12, 0, tzinfo=datetime.timezone.utc)
        good = {
            "status": "verified",
            "role": "github-ops-reviewer-harness",
            "app_id": m.REVIEWER_APP_ID,
            "app_slug": "multica-zar-i-szlif",
            "installation_id": m.REVIEWER_INSTALLATION_ID,
            "installation_owner": "jtrtdhrst",
            "permissions": dict(m.ROLE_PERMISSIONS["github-ops-reviewer-harness"]),
            "repositories": [m.REPOS[0]],
            "last_verified_at": (now - datetime.timedelta(minutes=5)).isoformat(),
            "expires_at": (now + datetime.timedelta(minutes=50)).isoformat(),
        }
        classify = capability_registry.classify_capability
        self.assertEqual(classify("absent", "MISSING", now=now),
                         "ABSENT_PROVIDER_CREDENTIAL")
        self.assertEqual(classify("configured", "MISSING", now=now),
                         "PRESENT_UNBOUND")
        self.assertEqual(classify("configured", "PRESENT", None, now), "UNKNOWN")
        self.assertEqual(classify("transient_failure", "PRESENT", now=now),
                         "TRANSIENT_FAILURE")
        for override in (
                {"app_id": m.APP_ID},
                {"installation_id": m.INSTALLATION_ID},
                {"repositories": [m.REPOS[1]]},
                {"permissions": {**good["permissions"], "contents": "write"}},
        ):
            with self.subTest(override=override):
                self.assertEqual(classify("configured", "PRESENT",
                                          {**good, **override}, now),
                                 "WRONG_IDENTITY_OR_SCOPE")
        for status in ("expired", "revoked"):
            self.assertEqual(classify("configured", "PRESENT",
                                      {**good, "status": status}, now),
                             "EXPIRED_OR_REVOKED")
        self.assertEqual(classify("configured", "PRESENT",
                                  {**good, "last_verified_at":
                                   (now - datetime.timedelta(minutes=30)).isoformat()}, now),
                         "TRANSIENT_FAILURE")
        self.assertEqual(classify("configured", "PRESENT", good, now),
                         "VERIFIED_READY")

    def test_static_owner_report_and_missing_binding_never_claim_live_readiness(self):
        with patch.object(capability_registry, "inspect_key_binding", return_value="MISSING"):
            result = capability_registry.capability_summary(
                registry_path=capability_registry.REGISTRY_PATH,
                key_path=capability_registry.REVIEWER_KEY_PATH,
            )
        self.assertEqual(result["consumer_binding"], "MISSING")
        self.assertEqual(result["provider_readback"], "NOT_VERIFIED")
        self.assertEqual(result["classification"], "PRESENT_UNBOUND")
        self.assertFalse(result["reviewer_fallback_compatible"])

    def test_default_is_dormant_and_does_not_bind_reviewer_agents(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(m._reviewer_rotation_enabled())
            self.assertNotIn("github-ops-reviewer-harness", m.selected_roles())
            self.assertNotIn("github-ops-reviewer-product", m.selected_roles())
            self.assertFalse(hasattr(m, "REVIEWER_AGENT_BINDINGS"))

    def test_gate_requires_distinct_issuer_and_runtime_identity(self):
        with patch.dict(os.environ, {m.REVIEWER_OPT_IN: "yes"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "mint gate"):
                m.selected_roles()
        with patch.dict(os.environ, {m.REVIEWER_OPT_IN: "true"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "isolated runtime identity"):
                m.selected_roles()
        with patch.object(m, "REVIEWER_APP_ID", m.APP_ID):
            with self.assertRaisesRegex(RuntimeError, "Independent reviewer issuer"):
                m.selected_roles()
        with patch.object(m, "REVIEWER_INSTALLATION_ID", m.INSTALLATION_ID):
            with self.assertRaisesRegex(RuntimeError, "Independent reviewer issuer"):
                m.selected_roles()
        self.assertEqual(m._issuer_for_role("github-ops-reviewer-harness"),
                         (5774969, 182354529))
        self.assertEqual(m._issuer_for_role("github-ops-reviewer-product"),
                         (5774969, 182354529))

    def test_workspace_git_identity_accepts_actual_bot_mode_only(self):
        expected_call = ("workspace", "get", m.AGENT_WORKSPACE_ID)
        with patch.object(m, "_native_agent_cli", return_value={
                "id": m.AGENT_WORKSPACE_ID,
                "settings": {"agent_git_identity_mode": "bot"},
        }) as native:
            self.assertTrue(VERIFY_REVIEWER_WORKSPACE_IDENTITY())
        native.assert_called_once_with(*expected_call)
        for workspace in (
                {"id": m.AGENT_WORKSPACE_ID, "settings": {"agent_git_identity_mode": "host"}},
                {"id": m.AGENT_WORKSPACE_ID, "settings": {}},
                {"id": "foreign-workspace", "settings": {"agent_git_identity_mode": "bot"}},
        ):
            with patch.object(m, "_native_agent_cli", return_value=workspace):
                with self.assertRaisesRegex(RuntimeError, "workspace Git identity"):
                    VERIFY_REVIEWER_WORKSPACE_IDENTITY()

    def test_actual_bot_workspace_selects_reviewer_roles(self):
        with patch.object(m, "_native_agent_cli", return_value={
                "id": m.AGENT_WORKSPACE_ID,
                "settings": {"agent_git_identity_mode": "bot"},
        }) as native:
            roles = m.selected_roles()
        self.assertTrue(set(m.INDEPENDENT_REVIEWER_ROLES).issubset(roles))
        native.assert_called_once_with("workspace", "get", m.AGENT_WORKSPACE_ID)

    def test_roles_are_distinct_actor_exact_repo_and_read_only_except_review(self):
        expected = {"contents": "read", "pull_requests": "write",
                    "checks": "read", "metadata": "read"}
        self.assertEqual(m.ROLE_PERMISSIONS["github-ops-reviewer-harness"], expected)
        self.assertEqual(m.ROLE_PERMISSIONS["github-ops-reviewer-product"], expected)
        self.assertEqual(m.ROLE_REPOS["github-ops-reviewer-harness"], (m.REPOS[0],))
        self.assertEqual(m.ROLE_REPOS["github-ops-reviewer-product"], (m.REPOS[1],))
        for role in m.INDEPENDENT_REVIEWER_ROLES:
            self.assertNotEqual(m._issuer_for_role(role), (m.APP_ID, m.INSTALLATION_ID))
            for forbidden in ("actions", "administration", "checks:write", "contents:write",
                              "workflows", "statuses"):
                self.assertNotIn(forbidden, m.ROLE_PERMISSIONS[role])
        self.assertFalse(hasattr(m, "REVIEWER_AGENT_BINDINGS"))

    def test_selected_roles_include_reviewer_grants_only_when_enabled(self):
        roles = m.selected_roles()
        self.assertTrue(set(m.INDEPENDENT_REVIEWER_ROLES).issubset(roles))
        with patch.dict(os.environ, {m.REVIEWER_OPT_IN: "false"}):
            self.assertFalse(set(m.INDEPENDENT_REVIEWER_ROLES) & set(m.selected_roles()))
            self.assertFalse(hasattr(m, "REVIEWER_AGENT_BINDINGS"))

    def test_minter_uses_independent_app_installation_and_exact_role_payload(self):
        for role in m.INDEPENDENT_REVIEWER_ROLES:
            repo_name = m.ROLE_REPO_NAMES[role][0]
            full_repo = m.ROLE_REPOS[role][0]
            expected = grant_for(role)
            calls = []

            def request(method, path, jwt, body=None):
                calls.append((method, path, jwt, body))
                if method == "GET" and path == "/app":
                    return 200, {"id": m.REVIEWER_APP_ID, "slug": "multica-zar-i-szlif"}
                if method == "GET" and path == f"/app/installations/{m.REVIEWER_INSTALLATION_ID}":
                    return 200, {
                        "id": m.REVIEWER_INSTALLATION_ID,
                        "app_id": m.REVIEWER_APP_ID,
                        "account": {"login": "jtrtdhrst"},
                        "permissions": {"contents": "write", "pull_requests": "write",
                                        "checks": "read", "metadata": "read"},
                    }
                if method == "POST" and path == f"/app/installations/{m.REVIEWER_INSTALLATION_ID}/access_tokens":
                    return 201, {
                        "token": expected["token"],
                        "expires_at": expected["expires_at"],
                        "permissions": expected["permissions"],
                        "repositories": [{"full_name": full_repo}],
                    }
                raise AssertionError((method, path))

            with patch.object(m, "_github_app_jwt", return_value="fixture.jwt"), \
                    patch.object(m, "_github_app_request", side_effect=request), \
                    patch.object(m.subprocess, "run") as run:
                actual = m.mint(role)
            run.assert_not_called()
            self.assertEqual(actual["app_id"], m.REVIEWER_APP_ID)
            self.assertEqual(actual["installation_id"], m.REVIEWER_INSTALLATION_ID)
            self.assertEqual(actual["repositories"], [m.ROLE_REPOS[role][0]])
            self.assertEqual(actual["permissions"], m.ROLE_PERMISSIONS[role])
            self.assertEqual([call[:2] for call in calls], [
                ("GET", "/app"),
                ("GET", f"/app/installations/{m.REVIEWER_INSTALLATION_ID}"),
                ("POST", f"/app/installations/{m.REVIEWER_INSTALLATION_ID}/access_tokens"),
            ])
            self.assertTrue(all(call[2] == "fixture.jwt" for call in calls))
            self.assertEqual(calls[-1][3], {
                "repositories": [repo_name],
                "permissions": m.ROLE_PERMISSIONS[role],
            })
            self.assertNotIn(expected["token"], repr(calls))

    def test_minter_refuses_reviewer_credential_without_explicit_opt_in(self):
        role = "github-ops-reviewer-harness"
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(m.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "mint gate is disabled"):
                m.mint(role)
        run.assert_not_called()

    def test_minter_revokes_wrong_issuer_scope_permission_and_expiry(self):
        role = "github-ops-reviewer-harness"
        invalid = [
            {"repositories": [{"full_name": m.REPOS[1]}]},
            {"permissions": {**m.ROLE_PERMISSIONS[role], "contents": "write"}},
            {"permissions": {**m.ROLE_PERMISSIONS[role], "checks": "write"}},
            {"expires_at": (datetime.datetime.now(datetime.timezone.utc) +
                            datetime.timedelta(minutes=3)).isoformat()},
        ]
        for mutation in invalid:
            grant = grant_for(role, **mutation)
            response_body = {
                "token": grant["token"],
                "expires_at": grant["expires_at"],
                "permissions": grant["permissions"],
                "repositories": ([{"full_name": value} for value in grant["repositories"]]
                                 if grant["repositories"] and isinstance(grant["repositories"][0], str)
                                 else grant["repositories"]),
            }
            def request(method, path, jwt, body=None):
                if method == "GET" and path == "/app":
                    return 200, {"id": m.REVIEWER_APP_ID, "slug": "multica-zar-i-szlif"}
                if method == "GET" and path == f"/app/installations/{m.REVIEWER_INSTALLATION_ID}":
                    return 200, {
                        "id": m.REVIEWER_INSTALLATION_ID, "app_id": m.REVIEWER_APP_ID,
                        "account": {"login": "jtrtdhrst"},
                        "permissions": {"contents": "write", "pull_requests": "write",
                                        "checks": "read", "metadata": "read"},
                    }
                if method == "POST":
                    return 201, response_body
                raise AssertionError((method, path))
            with self.subTest(mutation=list(mutation)), \
                    patch.object(m, "_github_app_jwt", return_value="fixture.jwt"), \
                    patch.object(m, "_github_app_request", side_effect=request), \
                    patch.object(m, "revoke_new_writer_token", return_value=True) as revoke:
                with self.assertRaises(m.WriterGrantPostIssueError):
                    m.mint(role)
                revoke.assert_called_once_with(grant["token"])

    def test_reviewer_app_and_installation_identity_are_checked_before_token_request(self):
        role = "github-ops-reviewer-product"
        app_path = "/app"
        installation_path = f"/app/installations/{m.REVIEWER_INSTALLATION_ID}"
        cases = (
            (app_path, {"id": m.APP_ID}),
            (installation_path, {"id": m.REVIEWER_INSTALLATION_ID, "app_id": m.APP_ID,
                                 "account": {"login": "jtrtdhrst"}, "permissions": {}}),
            (installation_path, {"id": m.REVIEWER_INSTALLATION_ID,
                                 "app_id": m.REVIEWER_APP_ID,
                                 "account": {"login": "jtrtdhrst"},
                                 "permissions": {"contents": "write",
                                                 "pull_requests": "read",
                                                 "checks": "read", "metadata": "read"}}),
        )
        for bad_path, bad_payload in cases:
            calls = []

            def request(actual_method, path, jwt, body=None):
                calls.append((actual_method, path))
                if path == "/app":
                    return (200, bad_payload) if bad_path == app_path else (
                        200, {"id": m.REVIEWER_APP_ID, "slug": "multica-zar-i-szlif"})
                if path.startswith("/app/installations/") and actual_method == "GET":
                    payload = bad_payload if bad_path == installation_path else {
                        "id": m.REVIEWER_INSTALLATION_ID, "app_id": m.REVIEWER_APP_ID,
                        "account": {"login": "jtrtdhrst"},
                        "permissions": {"contents": "write", "pull_requests": "write",
                                        "checks": "read", "metadata": "read"},
                    }
                    return 200, payload
                raise AssertionError("Token request must not occur after identity mismatch")

            with self.subTest(path=bad_path, payload=bad_payload), \
                    patch.object(m, "_github_app_jwt", return_value="fixture.jwt"), \
                    patch.object(m, "_github_app_request", side_effect=request):
                with self.assertRaisesRegex(RuntimeError, "identity|permissions"):
                    m.mint(role)
            self.assertNotIn(("POST", f"/app/installations/{m.REVIEWER_INSTALLATION_ID}/access_tokens"), calls)

    def test_app_jwt_uses_root_only_key_and_real_signature(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            key_path = root / "reviewer.pem"
            public_path = root / "reviewer-public.pem"
            signature_path = root / "signature.bin"
            generated = subprocess.run(
                ["/usr/bin/openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt",
                 "rsa_keygen_bits:2048", "-out", str(key_path)],
                capture_output=True, check=False, timeout=15,
            )
            self.assertEqual(generated.returncode, 0, generated.stderr.decode(errors="replace"))
            key_path.chmod(0o400)
            with patch.object(m, "REVIEWER_APP_PRIVATE_KEY", key_path), \
                    patch.object(m.os, "fstat", side_effect=root_owned_fstat), \
                    patch.object(m.os, "lstat", side_effect=root_owned_lstat), \
                    patch.object(m.os, "geteuid", return_value=0):
                jwt = m._github_app_jwt(now=2_000_000_000)
            header, payload, signature = jwt.split(".")
            claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
            self.assertEqual(claims["iss"], str(m.REVIEWER_APP_ID))
            self.assertEqual(claims["iat"], 1_999_999_970)
            self.assertEqual(claims["exp"], 2_000_000_480)
            self.assertEqual(json.loads(base64.urlsafe_b64decode(header + "==")),
                             {"alg": "RS256", "typ": "JWT"})
            signature_path.write_bytes(base64.urlsafe_b64decode(signature + "=="))
            public = subprocess.run(
                ["/usr/bin/openssl", "pkey", "-in", str(key_path), "-pubout", "-out",
                 str(public_path)], capture_output=True, check=False, timeout=10,
            )
            self.assertEqual(public.returncode, 0, public.stderr.decode(errors="replace"))
            verified = subprocess.run(
                ["/usr/bin/openssl", "dgst", "-sha256", "-verify", str(public_path),
                 "-signature", str(signature_path)],
                input=f"{header}.{payload}".encode(), capture_output=True, check=False, timeout=10,
            )
            self.assertEqual(verified.returncode, 0, verified.stdout.decode(errors="replace"))

    def test_app_jwt_rejects_group_readable_or_untrusted_key(self):
        with tempfile.TemporaryDirectory() as temp:
            key_path = Path(temp) / "reviewer.pem"
            key_path.write_text("synthetic key material")
            key_path.chmod(0o640)
            with patch.object(m, "REVIEWER_APP_PRIVATE_KEY", key_path), \
                    patch.object(m.os, "fstat", side_effect=untrusted_owned_fstat), \
                    patch.object(m.os, "lstat", side_effect=root_owned_lstat), \
                    patch.object(m.os, "geteuid", return_value=0), \
                    patch.object(m.subprocess, "run") as run:
                with self.assertRaisesRegex(RuntimeError, "private key"):
                    m._github_app_jwt()
            run.assert_not_called()

    def test_app_jwt_rejects_group_readable_key_even_when_root_owned(self):
        with tempfile.TemporaryDirectory() as temp:
            key_path = Path(temp) / "reviewer.pem"
            key_path.write_text("synthetic key material")
            key_path.chmod(0o640)
            with patch.object(m, "REVIEWER_APP_PRIVATE_KEY", key_path), \
                    patch.object(m.os, "fstat", side_effect=root_owned_fstat), \
                    patch.object(m.os, "lstat", side_effect=root_owned_lstat), \
                    patch.object(m.os, "geteuid", return_value=0), \
                    patch.object(m.subprocess, "run") as run:
                with self.assertRaisesRegex(RuntimeError, "private key"):
                    m._github_app_jwt()
            run.assert_not_called()

    def test_missing_app_key_fails_before_provider_request(self):
        with patch.object(m, "_open_reviewer_app_private_key",
                          side_effect=RuntimeError("private key unavailable")), \
                patch.object(m, "_github_app_request") as request:
            with self.assertRaisesRegex(RuntimeError, "private key unavailable"):
                m.mint("github-ops-reviewer-harness")
        request.assert_not_called()

    def test_github_api_opener_disables_proxies_and_rejects_redirects(self):
        with patch.object(m.urllib.request, "build_opener", return_value=object()) as build:
            m._github_api_opener()
        proxy, redirect = build.call_args.args
        self.assertIsInstance(proxy, m.urllib.request.ProxyHandler)
        self.assertEqual(proxy.proxies, {})
        self.assertIsInstance(redirect, m._RejectGitHubRedirect)
        self.assertIsNone(redirect.redirect_request(
            None, None, 302, "Found", {}, "https://attacker.example/collect"))

    def test_provider_revocation_uses_fixed_github_endpoint(self):
        class Response:
            status = 204

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class Opener:
            def open(self, request, timeout):
                self.request = request
                self.timeout = timeout
                return Response()

        opener = Opener()
        fixture_token = "ghs_fixture_" + "x" * 48
        with patch.object(m, "_github_api_opener", return_value=opener):
            self.assertTrue(m.revoke_new_writer_token(fixture_token))
        self.assertEqual(opener.request.full_url, "https://api.github.com/installation/token")
        self.assertEqual(opener.request.get_method(), "DELETE")
        self.assertEqual(opener.request.get_header("Authorization"), "Bearer " + fixture_token)
        self.assertEqual(opener.timeout, 10)

    def test_agent_projection_is_absent(self):
        self.assertFalse(hasattr(m, "project_scoped_agent_grants"))
        self.assertNotIn("MULTICA_AGENT_GH_ROTATION_ENABLED", SOURCE.read_text())

    def test_disabled_path_revokes_and_removes_only_valid_unexpired_reviewer_tokens(self):
        with tempfile.TemporaryDirectory() as temp:
            roles = Path(temp) / "roles"
            roles.mkdir(mode=0o700)
            role = "github-ops-reviewer-harness"
            grant = grant_for(role)
            path = roles / f"{role}.json"
            path.write_text(json.dumps(grant))
            path.chmod(0o600)
            with patch.object(m, "DEST", roles), \
                    patch.object(m.os, "fstat", side_effect=root_owned_fstat), \
                    patch.object(m, "revoke_new_writer_token", return_value=True) as revoke:
                self.assertEqual(m.retire_independent_reviewer_grants(), 1)
            revoke.assert_called_once_with(grant["token"])
            self.assertFalse(path.exists())

    def test_expired_reviewer_token_is_removed_without_reuse_or_provider_call(self):
        with tempfile.TemporaryDirectory() as temp:
            roles = Path(temp) / "roles"
            roles.mkdir(mode=0o700)
            role = "github-ops-reviewer-product"
            grant = grant_for(role, expires_at="2000-01-01T00:00:00Z")
            path = roles / f"{role}.json"
            path.write_text(json.dumps(grant))
            path.chmod(0o600)
            with patch.object(m, "DEST", roles), \
                    patch.object(m.os, "fstat", side_effect=root_owned_fstat), \
                    patch.object(m, "revoke_new_writer_token") as revoke:
                self.assertEqual(m.retire_independent_reviewer_grants(), 1)
            revoke.assert_not_called()
            self.assertFalse(path.exists())

    def test_retirement_refuses_nonroot_owned_grant(self):
        with tempfile.TemporaryDirectory() as temp:
            roles = Path(temp) / "roles"
            roles.mkdir(mode=0o700)
            role = "github-ops-reviewer-harness"
            path = roles / f"{role}.json"
            path.write_text(json.dumps(grant_for(role)))
            path.chmod(0o600)
            with patch.object(m, "DEST", roles), \
                    patch.object(m.os, "fstat", side_effect=untrusted_owned_fstat), \
                    patch.object(m, "revoke_new_writer_token") as revoke:
                with self.assertRaisesRegex(RuntimeError, "Untrusted independent reviewer grant"):
                    m.retire_independent_reviewer_grants()
            revoke.assert_not_called()
            self.assertTrue(path.exists())

    def test_retirement_refuses_wrong_app_without_deleting_or_revoking(self):
        with tempfile.TemporaryDirectory() as temp:
            roles = Path(temp) / "roles"
            roles.mkdir(mode=0o700)
            role = "github-ops-reviewer-harness"
            grant = grant_for(role, app_id=m.APP_ID)
            path = roles / f"{role}.json"
            path.write_text(json.dumps(grant))
            path.chmod(0o600)
            with patch.object(m, "DEST", roles), \
                    patch.object(m.os, "fstat", side_effect=root_owned_fstat), \
                    patch.object(m, "revoke_new_writer_token") as revoke:
                with self.assertRaisesRegex(RuntimeError, "scope mismatch"):
                    m.retire_independent_reviewer_grants()
            revoke.assert_not_called()
            self.assertTrue(path.exists())

    def test_failed_refresh_revokes_preexisting_reviewer_grant(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            root.chmod(0o700)
            roles = root / "roles"
            role = "github-ops-reviewer-harness"
            grant = grant_for(role)
            roles.mkdir(mode=0o700)
            path = roles / f"{role}.json"
            path.write_text(json.dumps(grant))
            path.chmod(0o600)
            with patch.object(m, "DEST", roles), \
                    patch.object(m.os, "geteuid", return_value=0), \
                    patch.object(m.os, "fstat", side_effect=root_owned_fstat), \
                    patch.object(m, "selected_roles", return_value=[
                        m.WRITER_ROLE, m.CHECK_PUBLISHER_ROLE, role]), \
                    patch.object(m, "mint", side_effect=[
                        {"expires_at": "2099-01-01T00:00:00Z", "token": "writer-fixture"},
                        {"expires_at": "2099-01-01T00:00:00Z", "token": "publisher-fixture"},
                        RuntimeError("fixture reviewer mint failure"),
                    ]), \
                    patch.object(m, "write_token"), \
                    patch.object(m, "cleanup_failed_writer") as writer_cleanup, \
                    patch.object(m, "retire_check_publisher_grant") as publisher_cleanup, \
                    patch.object(m, "revoke_new_writer_token", return_value=True) as revoke:
                with self.assertRaisesRegex(RuntimeError, "fixture reviewer mint failure"):
                    m._refresh_core()
            revoke.assert_called_once_with(grant["token"])
            self.assertFalse(path.exists())
            writer_cleanup.assert_not_called()
            publisher_cleanup.assert_not_called()

if __name__ == "__main__":
    unittest.main()
