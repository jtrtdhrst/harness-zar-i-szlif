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

CHO = "19eb944f-ff52-4fbd-ba67-56924764591b"
CTO = "3a54e0b4-6526-4de5-a1fd-e66e205cb3b4"
REVIEWER_GIT_ISOLATION = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_COUNT": "3",
    "GIT_CONFIG_KEY_0": "credential.helper",
    "GIT_CONFIG_VALUE_0": "",
    "GIT_CONFIG_KEY_1": "core.askPass",
    "GIT_CONFIG_VALUE_1": "/usr/bin/false",
    "GIT_CONFIG_KEY_2": "credential.interactive",
    "GIT_CONFIG_VALUE_2": "false",
    "GIT_CONFIG_PARAMETERS": "",
    "GIT_ASKPASS": "/usr/bin/false",
    "SSH_ASKPASS": "/usr/bin/false",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ALLOW_PROTOCOL": "https",
}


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


class NativeAgentFixture:
    def __init__(self):
        ids = [*m.AGENT_BINDINGS, *m.REVIEWER_AGENT_BINDINGS]
        self.state = {}
        for agent_id in ids:
            env = {
                "OTHER_SECRET": "fixture-private-" + agent_id[:8],
                "GH_TOKEN": "old-custom-token-" + agent_id[:8],
                "GITHUB_TOKEN": "",
                "GH_ENTERPRISE_TOKEN": "",
                "GITHUB_ENTERPRISE_TOKEN": "",
                "TERMINAL_ENV": "docker",
                "DOCKER_HOST": "unix:///run/user/997/docker.sock",
                "TERMINAL_DOCKER_VOLUMES": "[]",
                "TERMINAL_DOCKER_PERSIST_ACROSS_PROCESSES": "false",
                "TERMINAL_DOCKER_IMAGE_PINNED": "1",
                "TERMINAL_DOCKER_MOUNT_CWD_TO_WORKSPACE": "true",
                "TERMINAL_DOCKER_FORWARD_ENV": json.dumps([
                    "MULTICA_TOKEN", "MULTICA_TASK_ID", "GH_TOKEN",
                    "GH_CONFIG_DIR", m.REVIEWER_IDENTITY_MODE,
                    *REVIEWER_GIT_ISOLATION,
                ] if agent_id in m.REVIEWER_AGENT_BINDINGS else [
                    "MULTICA_TOKEN", "MULTICA_TASK_ID", "GH_TOKEN",
                    "GH_TOKEN_HARNESS", "GH_TOKEN_PRODUCT",
                ]),
            }
            if agent_id in m.REVIEWER_AGENT_BINDINGS:
                env.update({
                    m.REVIEWER_IDENTITY_MODE: "runtime",
                    "GH_CONFIG_DIR": f"/tmp/multica-gh-{agent_id}",
                    **REVIEWER_GIT_ISOLATION,
                })
            self.state[agent_id] = env
        self.initial = {agent: dict(env) for agent, env in self.state.items()}
        self.calls = []
        self.fail_after_set_once = None

    def __call__(self, *parts, stdin_json=None):
        if parts[:2] == ("workspace", "get"):
            return {
                "id": m.AGENT_WORKSPACE_ID,
                "settings": {"agent_git_identity_mode": "bot"},
            }
        if parts[1] == "get":
            agent_id = parts[2]
            return {
                "id": agent_id,
                "workspace_id": m.AGENT_WORKSPACE_ID,
                "owner_id": m.AGENT_OWNER_ID,
                "runtime_id": m.AGENT_RUNTIME_ID,
                "permission_mode": "private",
            }
        if parts[1:3] == ("env", "get"):
            return {"custom_env": dict(self.state[parts[3]])}
        if parts[1:3] == ("env", "set"):
            agent_id = parts[3]
            assert parts[4:] == ("--custom-env-stdin",)
            self.calls.append((agent_id, dict(stdin_json)))
            self.state[agent_id] = {
                key: self.state[agent_id][key] if value == "****" else value
                for key, value in stdin_json.items()
            }
            if agent_id == self.fail_after_set_once:
                self.fail_after_set_once = None
                raise RuntimeError("fixture timeout after remote write")
            return {"id": agent_id, "success": True}
        raise AssertionError("Unexpected native CLI fixture invocation")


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
            self.assertFalse(set(m.REVIEWER_AGENT_BINDINGS) & set(m._selected_agent_bindings()))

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

    def test_reviewer_agent_readback_rejects_managed_git_helper_override(self):
        native = NativeAgentFixture()
        native.state[CHO]["GIT_CONFIG_VALUE_0"] = "!printf broad-token"
        with patch.object(m, "_native_agent_cli", side_effect=native):
            with self.assertRaisesRegex(RuntimeError, "precedence/isolation"):
                m._checked_agent_environment(CHO)

    def test_reviewer_git_isolation_disables_local_managed_credential_helper(self):
        self.assertEqual(m.REVIEWER_GIT_ISOLATION_ENV, REVIEWER_GIT_ISOLATION)
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp) / "repo"
            subprocess.run(["git", "init", "--quiet", str(repo)], check=True)
            subprocess.run([
                "git", "-C", str(repo), "config", "credential.helper",
                "!printf 'username=managed-bot\\npassword=synthetic-broad-token\\n'",
            ], check=True)
            env = {
                "PATH": os.defpath,
                "HOME": temp,
                "GH_TOKEN": "synthetic-reviewer-token",
                "GH_CONFIG_DIR": str(Path(temp) / "gh-config"),
                **REVIEWER_GIT_ISOLATION,
            }
            result = subprocess.run(
                ["git", "-C", str(repo), "credential", "fill"],
                input="protocol=https\nhost=github.com\n\n",
                capture_output=True, text=True, check=False, env=env,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("synthetic-broad-token", result.stdout + result.stderr)

    def test_workspace_guard_prevents_projection_before_any_native_read_or_write(self):
        with patch.object(m, "_verify_reviewer_workspace_git_identity",
                          side_effect=RuntimeError("Reviewer workspace Git identity is not isolated")), \
                patch.object(m.os, "geteuid", return_value=0), \
                patch.object(m, "_native_agent_cli") as native:
            with self.assertRaisesRegex(RuntimeError, "workspace Git identity"):
                m.project_scoped_agent_grants({})
        native.assert_not_called()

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
        self.assertEqual(set(m.REVIEWER_AGENT_BINDINGS), {CHO, CTO})
        self.assertEqual(m.REVIEWER_AGENT_BINDINGS[CHO], {
            "GH_TOKEN": "github-ops-reviewer-harness"})
        self.assertEqual(m.REVIEWER_AGENT_BINDINGS[CTO], {
            "GH_TOKEN": "github-ops-reviewer-product"})

    def test_selected_roles_include_reviewer_grants_only_when_enabled(self):
        roles = m.selected_roles()
        self.assertTrue(set(m.INDEPENDENT_REVIEWER_ROLES).issubset(roles))
        self.assertEqual(set(m._selected_agent_bindings()) & set(m.REVIEWER_AGENT_BINDINGS),
                         {CHO, CTO})
        with patch.dict(os.environ, {m.REVIEWER_OPT_IN: "false"}):
            self.assertFalse(set(m.INDEPENDENT_REVIEWER_ROLES) & set(m.selected_roles()))
            self.assertFalse(set(m.REVIEWER_AGENT_BINDINGS) & set(m._selected_agent_bindings()))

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

    def test_role_verifier_rejects_revoked_or_foreign_grant_before_projection(self):
        role = "github-ops-reviewer-product"
        for grant in (grant_for(role, app_id=m.APP_ID),
                      grant_for(role, installation_id=m.INSTALLATION_ID),
                      grant_for(role, repositories=[m.REPOS[0]]),
                      grant_for(role, permissions={**m.ROLE_PERMISSIONS[role],
                                                   "contents": "write"}),
                      grant_for(role, expires_at=(datetime.datetime.now(datetime.timezone.utc) +
                                                  datetime.timedelta(minutes=2)).isoformat())):
            with self.assertRaises(RuntimeError):
                m._verified_agent_grant(role, grant)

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

    def test_fresh_roles_project_to_exact_reviewers_without_secret_output(self):
        native = NativeAgentFixture()
        grants = {role: grant_for(role) for role in
                  {role for binding in m._selected_agent_bindings().values()
                   for role in binding.values()}}
        with patch.object(m, "_native_agent_cli", side_effect=native), \
                patch.object(m.os, "geteuid", return_value=0), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            count = m.project_scoped_agent_grants(grants)
        self.assertEqual(count, 6)
        self.assertEqual(native.state[CHO]["GH_TOKEN"], grants[
            "github-ops-reviewer-harness"]["token"])
        self.assertEqual(native.state[CTO]["GH_TOKEN"], grants[
            "github-ops-reviewer-product"]["token"])
        self.assertEqual(native.state[CHO]["GIT_CONFIG_GLOBAL"], "/dev/null")
        self.assertEqual(native.state[CTO]["GIT_CONFIG_GLOBAL"], "/dev/null")
        self.assertNotIn("token", output.getvalue().lower())
        self.assertFalse(any(g["token"] in output.getvalue() for g in grants.values()))
        self.assertEqual(native.state[CHO]["OTHER_SECRET"], native.initial[CHO]["OTHER_SECRET"])
        self.assertEqual(native.state[CTO]["OTHER_SECRET"], native.initial[CTO]["OTHER_SECRET"])

    def test_no_broad_fallback_or_incomplete_isolation_before_any_write(self):
        invalid_states = [
            {"GIT_CONFIG_GLOBAL": ""},
            {"GIT_CONFIG_COUNT": "0"},
            {"GIT_CONFIG_KEY_0": "http.extraHeader"},
            {"GIT_CONFIG_VALUE_0": "!printf broad-token"},
            {"GIT_CONFIG_PARAMETERS": "credential.helper=!printf broad-token"},
            {"GIT_ALLOW_PROTOCOL": "https ssh"},
            {"GH_CONFIG_DIR": "/tmp/shared-gh"},
            {"GITHUB_TOKEN": "broad-fallback-token"},
            {"GH_ENTERPRISE_TOKEN": "broad-fallback-token"},
            {"GITHUB_ENTERPRISE_TOKEN": "broad-fallback-token"},
            {"GIT_TERMINAL_PROMPT": "1"},
            {"GIT_ASKPASS": "/tmp/untrusted-askpass"},
            {m.REVIEWER_IDENTITY_MODE: "bot"},
        ]
        for invalid in invalid_states:
            native = NativeAgentFixture()
            native.state[CTO].update(invalid)
            native.initial[CTO] = dict(native.state[CTO])
            with self.subTest(invalid=list(invalid)), \
                    patch.object(m, "_native_agent_cli", side_effect=native), \
                    patch.object(m.os, "geteuid", return_value=0):
                grants = {role: grant_for(role) for role in
                          {role for binding in m._selected_agent_bindings().values()
                           for role in binding.values()}}
                with self.assertRaisesRegex(RuntimeError, "precedence/isolation"):
                    m.project_scoped_agent_grants(grants)
                self.assertEqual(native.calls, [])
                self.assertEqual(native.state, native.initial)

    def test_reviewer_forward_allowlist_rejects_broad_or_cross_role_tokens(self):
        for forbidden in ("GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN",
                          "GITHUB_ENTERPRISE_TOKEN", "GH_TOKEN_HARNESS", "GH_TOKEN_PRODUCT",
                          "GH_TOKEN_WRITER", "GH_TOKEN_RELEASE", "COO_GITHUB_TOKEN"):
            native = NativeAgentFixture()
            forwarded = json.loads(native.state[CHO]["TERMINAL_DOCKER_FORWARD_ENV"])
            forwarded.append(forbidden)
            native.state[CHO]["TERMINAL_DOCKER_FORWARD_ENV"] = json.dumps(forwarded)
            native.initial[CHO] = dict(native.state[CHO])
            grants = {role: grant_for(role) for role in
                      {role for binding in m._selected_agent_bindings().values()
                       for role in binding.values()}}
            with self.subTest(forbidden=forbidden), \
                    patch.object(m, "_native_agent_cli", side_effect=native), \
                    patch.object(m.os, "geteuid", return_value=0):
                with self.assertRaisesRegex(RuntimeError, "forwarded exclusively"):
                    m.project_scoped_agent_grants(grants)
                self.assertEqual(native.calls, [])
                self.assertEqual(native.state, native.initial)

    def test_partial_reviewer_projection_rolls_back_all_agent_environment(self):
        native = NativeAgentFixture()
        native.fail_after_set_once = CTO
        grants = {role: grant_for(role) for role in
                  {role for binding in m._selected_agent_bindings().values()
                   for role in binding.values()}}
        with patch.object(m, "_native_agent_cli", side_effect=native), \
                patch.object(m.os, "geteuid", return_value=0):
            with self.assertRaisesRegex(RuntimeError, "original env restored"):
                m.project_scoped_agent_grants(grants)
        self.assertEqual(native.state, native.initial)


if __name__ == "__main__":
    unittest.main()
