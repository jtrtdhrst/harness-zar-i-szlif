#!/usr/bin/env python3
"""ZARI-481: distinct reviewer issuer and isolated role projection contract."""
import contextlib
import datetime
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

SOURCE = Path(__file__).with_name("multica-zar-github-app-refresh.py")
spec = importlib.util.spec_from_file_location("zari481_reviewer_refresh", SOURCE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

CHO = "19eb944f-ff52-4fbd-ba67-56924764591b"
CTO = "3a54e0b4-6526-4de5-a1fd-e66e205cb3b4"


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
    return type("Stat", (), {
        "st_mode": info.st_mode, "st_uid": 0, "st_gid": 0,
        "st_nlink": info.st_nlink,
    })()


def untrusted_owned_fstat(fd):
    info = _ORIGINAL_FSTAT(fd)
    return type("Stat", (), {
        "st_mode": info.st_mode, "st_uid": 65534, "st_gid": 65534,
        "st_nlink": info.st_nlink,
    })()


class NativeAgentFixture:
    def __init__(self):
        ids = [*m.AGENT_BINDINGS, *m.REVIEWER_AGENT_BINDINGS]
        self.state = {}
        for agent_id in ids:
            env = {
                "OTHER_SECRET": "fixture-private-" + agent_id[:8],
                "GH_TOKEN": "old-custom-token-" + agent_id[:8],
                "TERMINAL_ENV": "docker",
                "DOCKER_HOST": "unix:///run/user/997/docker.sock",
                "TERMINAL_DOCKER_VOLUMES": "[]",
                "TERMINAL_DOCKER_PERSIST_ACROSS_PROCESSES": "false",
                "TERMINAL_DOCKER_IMAGE_PINNED": "1",
                "TERMINAL_DOCKER_MOUNT_CWD_TO_WORKSPACE": "true",
                "TERMINAL_DOCKER_FORWARD_ENV": json.dumps([
                    "MULTICA_TOKEN", "MULTICA_TASK_ID", "GH_TOKEN",
                    "GH_CONFIG_DIR", "GIT_CONFIG_GLOBAL",
                    "GIT_TERMINAL_PROMPT", m.REVIEWER_IDENTITY_MODE,
                ] if agent_id in m.REVIEWER_AGENT_BINDINGS else [
                    "MULTICA_TOKEN", "MULTICA_TASK_ID", "GH_TOKEN",
                    "GH_TOKEN_HARNESS", "GH_TOKEN_PRODUCT",
                ]),
            }
            if agent_id in m.REVIEWER_AGENT_BINDINGS:
                env.update({
                    m.REVIEWER_IDENTITY_MODE: "runtime",
                    "GIT_CONFIG_GLOBAL": "/dev/null",
                    "GH_CONFIG_DIR": f"/tmp/multica-gh-{agent_id}",
                    "GIT_TERMINAL_PROMPT": "0",
                })
            self.state[agent_id] = env
        self.initial = {agent: dict(env) for agent, env in self.state.items()}
        self.calls = []
        self.fail_after_set_once = None

    def __call__(self, *parts, stdin_json=None):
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
        for role, repo_name in (("github-ops-reviewer-harness", "harness-zar-i-szlif"),
                                ("github-ops-reviewer-product", "zar-i-szlif")):
            expected = grant_for(role)
            calls = []

            def run(args, **kwargs):
                php = args[-1].split("--execute=", 1)[1]
                calls.append(php)
                return Mock(returncode=0, stdout=json.dumps({"status": 201, **expected}))

            with patch.object(m.subprocess, "run", side_effect=run):
                actual = m.mint(role)
            self.assertEqual(actual["app_id"], m.REVIEWER_APP_ID)
            self.assertEqual(actual["installation_id"], m.REVIEWER_INSTALLATION_ID)
            self.assertEqual(actual["repositories"], [m.ROLE_REPOS[role][0]])
            self.assertEqual(actual["permissions"], m.ROLE_PERMISSIONS[role])
            self.assertIn(f'where("app_id",{m.REVIEWER_APP_ID})', calls[0])
            self.assertIn(f'where("installation_id",{m.REVIEWER_INSTALLATION_ID})', calls[0])
            self.assertIn(f'"{repo_name}"', calls[0])
            self.assertIn('"pull_requests"=>"write"', calls[0])
            self.assertNotIn(expected["token"], calls[0])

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
            {"app_id": m.APP_ID},
            {"installation_id": m.INSTALLATION_ID},
            {"repositories": [m.REPOS[1]]},
            {"permissions": {**m.ROLE_PERMISSIONS[role], "contents": "write"}},
            {"permissions": {**m.ROLE_PERMISSIONS[role], "checks": "write"}},
            {"expires_at": (datetime.datetime.now(datetime.timezone.utc) +
                            datetime.timedelta(minutes=3)).isoformat()},
        ]
        for mutation in invalid:
            grant = grant_for(role, **mutation)
            with self.subTest(mutation=list(mutation)), \
                    patch.object(m.subprocess, "run", return_value=Mock(
                        returncode=0, stdout=json.dumps({"status": 201, **grant}))), \
                    patch.object(m, "revoke_new_writer_token", return_value=True) as revoke:
                with self.assertRaises(m.WriterGrantPostIssueError):
                    m.mint(role)
                revoke.assert_called_once_with(grant["token"])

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
            {"GH_CONFIG_DIR": "/tmp/shared-gh"},
            {"GITHUB_TOKEN": "broad-fallback-token"},
            {"GIT_TERMINAL_PROMPT": "1"},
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
        for forbidden in ("GITHUB_TOKEN", "GH_TOKEN_HARNESS", "GH_TOKEN_PRODUCT",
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
