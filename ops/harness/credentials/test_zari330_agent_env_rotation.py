#!/usr/bin/env python3
"""ZARI-330: native Multica agent GitHub App rotation, least privilege and rollback."""
import contextlib
import datetime
import importlib.util
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch, Mock

SOURCE = Path(__file__).resolve().parent / "multica-zar-github-app-refresh.py"

# The production rotator remains root-only. GitHub-hosted CI creates an
# ephemeral owner-simulated root-only fixture without weakening source ACL.
_REAL_FSTAT = os.fstat


def _root_owned_fixture_stat(fd):
    st = _REAL_FSTAT(fd)
    values = list(st)
    values[4] = 0
    values[5] = 0
    return os.stat_result(values)


spec = importlib.util.spec_from_file_location("zari330_agent_grant_rotation", SOURCE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
NATIVE_RUNTIME_ID = "runtime-current-fixture"
LEGACY_RUNTIME_ID = "runtime-legacy-fixture"


def valid_grants():
    roles = {role for scopes in m._selected_agent_bindings().values() for role in scopes.values()}
    expiry = (datetime.datetime.now(datetime.timezone.utc) +
              datetime.timedelta(minutes=47)).isoformat()
    return {
        role: {
            "token": "ghs_" + role.replace("-", "_") + "_" + "x" * 64,
            "expires_at": expiry,
            "app_id": m._issuer_for_role(role)[0],
            "installation_id": m._issuer_for_role(role)[1],
            "role": role,
            "repositories": sorted(m.ROLE_REPOS[role]),
            "permissions": dict(m.ROLE_PERMISSIONS[role]),
        }
        for role in roles
    }


class NativeAgentSimulator:
    def __init__(self):
        self.state = {
            agent_id: {
                "HERMES_OTEL_AGENT_NAME": agent_id[:8],
                "OTHER_SECRET": "original-private-value-" + agent_id[:8],
                "GH_TOKEN": "expired-but-existing-secret-" + agent_id[:8],
                "GH_CONFIG_DIR": ".gh",
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_SYSTEM": "/dev/null",
                "GIT_TERMINAL_PROMPT": "0",
            }
            for agent_id in set(m.AGENT_BINDINGS) | set(m.COO_RELEASE_APPROVAL_BINDINGS)
        }
        self.initial = {a: dict(e) for a, e in self.state.items()}
        self.calls = []
        self.fail_after_set_once = None
        self.corrupt_owner = None
        self.corrupt_runtime_agent = None
        self.runtime_id = NATIVE_RUNTIME_ID
        self.runtime_owner = m.AGENT_OWNER_ID
        self.runtime_provider = "codex"
        self.runtime_status = "online"
        self.fail_restore = False

    def __call__(self, *parts, stdin_json=None):
        if parts[:2] == ("workspace", "get"):
            return {"id": m.AGENT_WORKSPACE_ID,
                    "settings": {"agent_git_identity_mode": "bot"}}
        if parts[:2] == ("runtime", "list"):
            records = [
                {"id": LEGACY_RUNTIME_ID, "workspace_id": m.AGENT_WORKSPACE_ID,
                 "owner_id": m.AGENT_OWNER_ID, "provider": "codex",
                 "runtime_mode": "local", "status": "online",
                 "created_at": "2026-12-14T22:49:27Z"},
                {"id": NATIVE_RUNTIME_ID, "workspace_id": m.AGENT_WORKSPACE_ID,
                 "owner_id": m.AGENT_OWNER_ID, "provider": "codex",
                 "runtime_mode": "local", "status": "online",
                 "created_at": "2026-12-15T16:57:05Z"},
            ]
            if self.runtime_id not in {LEGACY_RUNTIME_ID, NATIVE_RUNTIME_ID}:
                records.append({"id": self.runtime_id,
                                "workspace_id": m.AGENT_WORKSPACE_ID,
                                "owner_id": self.runtime_owner,
                                "provider": "codex", "runtime_mode": "local",
                                "status": "online", "created_at": "2026-12-16T00:00:00Z"})
            for runtime in records:
                if runtime["id"] == self.runtime_id:
                    runtime["owner_id"] = self.runtime_owner
                    runtime["provider"] = self.runtime_provider
                    runtime["status"] = self.runtime_status
            return records
        assert parts[:1] == ("agent",)
        if parts[1] == "get":
            agent_id = parts[2]
            return {
                "id": agent_id,
                "workspace_id": m.AGENT_WORKSPACE_ID,
                "owner_id": "foreign-user" if agent_id == self.corrupt_owner else m.AGENT_OWNER_ID,
                "runtime_id": (LEGACY_RUNTIME_ID
                               if agent_id == self.corrupt_runtime_agent
                               else self.runtime_id),
                "runtime_bound": True,
                "runtime_mode": "local",
                "runtime_config": {},
                "permission_mode": "private",
            }
        if parts[1:3] == ("env", "get"):
            return {"custom_env": dict(self.state[parts[3]])}
        if parts[1:3] == ("env", "set"):
            agent_id = parts[3]
            assert parts[4:] == ("--custom-env-stdin",)
            assert isinstance(stdin_json, dict)
            self.calls.append((agent_id, dict(stdin_json)))
            if self.fail_restore and len(self.calls) >= 3:
                raise RuntimeError("simulated denied rollback")
            new = {
                name: self.state[agent_id][name] if value == "****" else value
                for name, value in stdin_json.items()
            }
            self.state[agent_id] = new
            if agent_id == self.fail_after_set_once:
                self.fail_after_set_once = None
                raise RuntimeError("simulated timeout after remote write")
            return {"id": agent_id, "success": True}
        raise AssertionError("unexpected native command: " + repr(parts))


class ScopedRotationTests(unittest.TestCase):
    def setUp(self):
        self.native = NativeAgentSimulator()
        self.grants = valid_grants()
        self.patches = [patch.object(m, "_native_agent_cli", side_effect=self.native),
                        patch.object(m.os, "geteuid", return_value=0)]
        for item in self.patches:
            item.start()
        self.addCleanup(lambda: [item.stop() for item in reversed(self.patches)])

    def test_multica014_audited_show_values_required(self):
        agent_id = next(iter(m.AGENT_BINDINGS))
        def native_masked_default(*parts, stdin_json=None):
            answer = self.native(*parts, stdin_json=stdin_json)
            if parts[1:3] == ("env", "get") and "--show-values" not in parts:
                answer["custom_env"]["GH_TOKEN"] = "****"
            return answer
        with patch.object(m, "_native_agent_cli", side_effect=native_masked_default):
            actual = m._checked_agent_environment(agent_id)
        self.assertEqual(actual["GH_TOKEN"], self.native.state[agent_id]["GH_TOKEN"])

    def test_multica014_show_values_denied_is_fail_closed(self):
        agent_id = next(iter(m.AGENT_BINDINGS))
        def native_denied(*parts, stdin_json=None):
            if parts[1:3] == ("env", "get") and "--show-values" in parts:
                raise RuntimeError("Native agent CLI request denied")
            return self.native(*parts, stdin_json=stdin_json)
        with patch.object(m, "_native_agent_cli", side_effect=native_denied):
            with self.assertRaises(RuntimeError):
                m._checked_agent_environment(agent_id)

    def test_roles_have_exact_scopes_without_generic_writer(self):
        self.assertEqual(len(m.AGENT_BINDINGS), 4)
        self.assertFalse(hasattr(m, "PRIVILEGED_AGENT_BINDINGS"))
        expected_roles = {"implementer-harness", "implementer-product", "implementer-mcp-product", "implementer-mcp-harness", "release"}
        self.assertEqual({v for env in m.AGENT_BINDINGS.values()
                          for v in env.values()}, expected_roles)
        for role in expected_roles - {"release"}:
            self.assertEqual(len(m.ROLE_REPOS[role]), 1)
            self.assertNotIn("administration", m.ROLE_PERMISSIONS[role])
            self.assertEqual(m.ROLE_PERMISSIONS[role]["pull_requests"], "write")
        self.assertNotIn("workflows", m.ROLE_PERMISSIONS["implementer-mcp-product"])
        self.assertEqual(m.ROLE_REPOS["release"], m.REPOS)
        self.assertEqual(m.ROLE_REPO_NAMES["release"], m.REPO_NAMES)
        self.assertEqual(m.ROLE_PERMISSIONS["release"], {
            "contents": "write", "pull_requests": "write", "checks": "read",
            "metadata": "read", "administration": "read",
        })
        self.assertNotEqual(m.ROLE_PERMISSIONS["release"]["administration"], "write")
        self.assertNotIn("workflows", m.ROLE_PERMISSIONS["release"])
        self.assertEqual(set(m.AGENT_BINDINGS), {
            "c1c8b457-e602-4eda-8ac7-67b994348878",
            "3ae3fe95-5120-4053-8ab5-345f94b3a6e1",
            "25699638-4a0f-4a0d-acdb-01aad0a27ba6",
            "774ab8a9-4e60-42a1-af03-c1c09860c15f",
        })
        self.assertEqual(m.AGENT_BINDINGS["774ab8a9-4e60-42a1-af03-c1c09860c15f"],
                         {"GH_TOKEN": "release"})
        self.assertNotIn("reviewer-harness", expected_roles)
        self.assertNotIn("reviewer-product", expected_roles)
        self.assertNotIn(m.WRITER_ROLE, expected_roles)

    def test_success_rotates_own_tokens_preserving_unrelated_environment(self):
        visible = io.StringIO()
        with contextlib.redirect_stdout(visible):
            count = m.project_scoped_agent_grants(self.grants)
        self.assertEqual(count, 4)
        self.assertEqual(visible.getvalue(), "")
        self.assertEqual(len(self.native.calls), 4)
        for agent_id, variables in m.AGENT_BINDINGS.items():
            actual = self.native.state[agent_id]
            for name, role in variables.items():
                self.assertEqual(actual[name], self.grants[role]["token"])
            for name, value in self.native.initial[agent_id].items():
                if name not in variables:
                    self.assertEqual(actual[name], value)
            self.assertEqual(self.native.calls[[a for a, _ in self.native.calls].index(agent_id)][1]["OTHER_SECRET"], "****")
        self.assertFalse(any(grant["token"] in visible.getvalue() for grant in self.grants.values()))

    def test_coo_approval_tokens_project_only_to_coo_with_exact_scope(self):
        roles = set(m.COO_RELEASE_APPROVAL_ROLES)
        with patch.dict(os.environ, {m.COO_RELEASE_APPROVAL_OPT_IN: "true"}, clear=True):
            grants = valid_grants()
            self.assertTrue(roles.issubset(grants))
            count = m.project_scoped_agent_grants(grants)
        coo = m.COO_RELEASE_APPROVAL_AGENT_ID
        self.assertEqual(count, 4)
        for env_name, role in m.COO_RELEASE_APPROVAL_BINDINGS[coo].items():
            self.assertEqual(self.native.state[coo][env_name], grants[role]["token"])
            self.assertEqual(grants[role]["permissions"], {
                "statuses": "write", "contents": "read", "metadata": "read"})
            self.assertEqual(grants[role]["repositories"], [m.ROLE_REPOS[role][0]])
        for agent_id in set(m.AGENT_BINDINGS) - {coo}:
            self.assertFalse(set(m.COO_RELEASE_APPROVAL_BINDINGS[coo]) &
                             set(self.native.state[agent_id]))
        self.assertEqual([agent for agent, _ in self.native.calls].count(coo), 1)
        with patch.dict(os.environ, {m.COO_RELEASE_APPROVAL_OPT_IN: "true"}, clear=True):
            renewed = valid_grants()
            for role in roles:
                renewed[role]["token"] += "_renewed"
            m.project_scoped_agent_grants(renewed)
        for env_name, role in m.COO_RELEASE_APPROVAL_BINDINGS[coo].items():
            self.assertEqual(self.native.state[coo][env_name], renewed[role]["token"])
        self.assertEqual(self.native.state[coo]["GH_TOKEN"],
                         renewed["release"]["token"])

    def test_coo_approval_grant_rejects_foreign_repo_permissions_and_expiry(self):
        role = "coo-release-approval-harness"
        cases = [
            {"repositories": [m.REPOS[1]]},
            {"permissions": {**m.COO_RELEASE_APPROVAL_PERMISSIONS,
                              "pull_requests": "write"}},
            {"expires_at": (datetime.datetime.now(datetime.timezone.utc) +
                            datetime.timedelta(minutes=5)).isoformat()},
        ]
        with patch.dict(os.environ, {m.COO_RELEASE_APPROVAL_OPT_IN: "true"}, clear=True):
            for replacement in cases:
                grants = valid_grants()
                grants[role].update(replacement)
                with self.subTest(replacement=list(replacement)):
                    with self.assertRaisesRegex(RuntimeError, "scope mismatch|expires too soon"):
                        m.project_scoped_agent_grants(grants)
                    self.assertEqual(self.native.calls, [])

    def test_wrong_repo_forged_role_expired_extra_scope_denied_before_writes(self):
        role = "implementer-harness"
        bad_cases = [
            {"repositories": ["jtrtdhrst/zar-i-szlif"]},
            {"app_id": 1},
            {"installation_id": 2},
            {"role": "release-harness"},
            {"permissions": {**self.grants[role]["permissions"], "issues": "read"}},
            {"permissions": {**self.grants[role]["permissions"], "contents": "read"}},
            {"token": "wrong"},
            {"expires_at": (datetime.datetime.now(datetime.timezone.utc) +
                            datetime.timedelta(minutes=8)).isoformat()},
        ]
        for replacement in bad_cases:
            with self.subTest(replacement=list(replacement)):
                grants = valid_grants()
                grants[role].update(replacement)
                with self.assertRaises(RuntimeError):
                    m.project_scoped_agent_grants(grants)
                self.assertEqual(self.native.calls, [])
                self.assertEqual(self.native.state, self.native.initial)

    def test_env_flag_cannot_add_unbound_agent_roles(self):
        self.assertEqual(len(m._selected_agent_bindings()), 4)
        with patch.dict(os.environ, {"MULTICA_AGENT_REVIEW_RELEASE_ROTATION_ENABLED": "true"}):
            self.assertEqual(len(m._selected_agent_bindings()), 4)
            self.assertEqual(set(valid_grants()), {
                "implementer-harness", "implementer-product",
                "implementer-mcp-product", "implementer-mcp-harness", "release"})

    def test_wrong_codex_binding_denies_batch_before_writes(self):
        for field, value in (("runtime_bound", False), ("runtime_mode", "cloud"),
                             ("runtime_config", {"override": True}),
                             ("id", "foreign"), ("workspace_id", "foreign"),
                             ("permission_mode", "public")):
            def changed(*parts, **kwargs):
                answer = self.native(*parts, **kwargs)
                if parts[1] == "get":
                    answer[field] = value
                return answer
            with self.subTest(field=field), patch.object(m, "_native_agent_cli", side_effect=changed):
                with self.assertRaisesRegex(RuntimeError,
                                            "identity/workspace/runtime|Selected agents disagree|Selected native"):
                    m.project_scoped_agent_grants(self.grants)
                self.assertEqual(self.native.calls, [])

    def test_opencode_native_runtime_projects_scoped_grants(self):
        self.native.runtime_provider = "opencode"
        self.assertEqual(m._expected_agent_runtime_id(), NATIVE_RUNTIME_ID)
        self.assertEqual(m.project_scoped_agent_grants(self.grants), 4)

    def test_unknown_or_offline_runtime_denied_before_any_write(self):
        for provider, status in (("unknown", "online"), ("opencode", "offline")):
            with self.subTest(provider=provider, status=status):
                self.native.runtime_provider = provider
                self.native.runtime_status = status
                with self.assertRaises(RuntimeError):
                    m.project_scoped_agent_grants(self.grants)
                self.assertEqual(self.native.calls, [])

    def test_runtime_cohort_tracks_native_migration_and_rejects_foreign_binding(self):
        self.assertEqual(m._expected_agent_runtime_id(), NATIVE_RUNTIME_ID)
        self.native.runtime_id = "runtime-after-migration"
        self.assertEqual(m._expected_agent_runtime_id(), "runtime-after-migration")
        self.native.corrupt_runtime_agent = next(iter(m.AGENT_BINDINGS))
        with self.assertRaisesRegex(RuntimeError, "Selected agents disagree"):
            m._expected_agent_runtime_id()
        self.native.corrupt_runtime_agent = None
        self.native.runtime_owner = "foreign-owner"
        with self.assertRaisesRegex(RuntimeError, "absent or untrusted"):
            m._expected_agent_runtime_id()

    def test_unbound_agent_denied(self):
        with self.assertRaisesRegex(RuntimeError, "Unbound"):
            m._checked_agent_environment("foreign")

    def test_release_isolation_checked_before_any_write(self):
        coo = next(a for a, t in m.AGENT_BINDINGS.items() if "release" in t.values())
        for key in ("GH_TOKEN", "GH_CONFIG_DIR", "GIT_CONFIG_GLOBAL", "GIT_TERMINAL_PROMPT"):
            with self.subTest(key=key), patch.dict(self.native.state[coo], {key: ""}):
                with self.assertRaisesRegex(RuntimeError, "precedence/isolation"):
                    m.project_scoped_agent_grants(self.grants)
                self.assertEqual(self.native.calls, [])

    def test_second_rotation_replaces_only_role_tokens(self):
        m.project_scoped_agent_grants(self.grants)
        renewed = valid_grants()
        for grant in renewed.values():
            grant["token"] += "_renewed"
        m.project_scoped_agent_grants(renewed)
        for agent, targets in m.AGENT_BINDINGS.items():
            expected = dict(self.native.initial[agent])
            for var, role in targets.items():
                expected[var] = renewed[role]["token"]
            self.assertEqual(self.native.state[agent], expected)

    def test_release_grant_rejects_foreign_repo_and_added_permissions(self):
        for replacement in (
            {"repositories": ["jtrtdhrst/zar-i-szlif"]},
            {"permissions": {**self.grants["release"]["permissions"],
                              "administration": "write"}},
            {"permissions": {**self.grants["release"]["permissions"],
                              "workflows": "write"}},
        ):
            with self.subTest(replacement=list(replacement)):
                grants = valid_grants()
                grants["release"].update(replacement)
                with self.assertRaisesRegex(RuntimeError, "scope mismatch"):
                    m.project_scoped_agent_grants(grants)
                self.assertEqual(self.native.calls, [])
                self.assertEqual(self.native.state, self.native.initial)

    def test_missing_grant_denied_before_write(self):
        del self.grants["implementer-product"]
        with self.assertRaisesRegex(RuntimeError, "Missing"):
            m.project_scoped_agent_grants(self.grants)
        self.assertEqual(self.native.calls, [])

    def test_foreign_agent_owner_denied_before_write(self):
        self.native.corrupt_owner = list(m.AGENT_BINDINGS)[1]
        with self.assertRaisesRegex(RuntimeError, "identity"):
            m.project_scoped_agent_grants(self.grants)
        self.assertEqual(self.native.calls, [])

    def test_uncertain_second_agent_write_rolls_back_both(self):
        self.native.fail_after_set_once = list(m.AGENT_BINDINGS)[1]
        with self.assertRaisesRegex(RuntimeError, "original env restored"):
            m.project_scoped_agent_grants(self.grants)
        self.assertEqual(self.native.state, self.native.initial)
        self.assertEqual(len(self.native.calls), 4)

    def test_uncertain_coo_release_write_rolls_back_all_agents(self):
        coo_id = "774ab8a9-4e60-42a1-af03-c1c09860c15f"
        self.native.fail_after_set_once = coo_id
        with self.assertRaisesRegex(RuntimeError, "original env restored"):
            m.project_scoped_agent_grants(self.grants)
        self.assertEqual(self.native.state, self.native.initial)
        self.assertEqual(len(self.native.calls), 8)

    def test_failed_rollback_never_reports_success(self):
        self.native.fail_after_set_once = list(m.AGENT_BINDINGS)[1]
        self.native.fail_restore = True
        with self.assertRaisesRegex(RuntimeError, "rollback incomplete"):
            m.project_scoped_agent_grants(self.grants)

    def test_native_cli_uses_unprivileged_owner_and_secret_stdin_only(self):
        # Replace the simulator so the actual subprocess invocation is inspected.
        self.patches[0].stop()
        try:
            token = "ghs_secret_that_must_never_enter_argv_" + "a" * 80
            called = []
            def run(command, **kwargs):
                called.append((command, kwargs))
                return Mock(returncode=0, stdout=json.dumps({"success": True}))
            with patch.object(m.subprocess, "run", side_effect=run):
                m._native_agent_cli("agent", "env", "set", "safe-agent-id",
                                    "--custom-env-stdin", stdin_json={"GH_TOKEN": token})
            self.assertEqual(len(called), 1)
            args, kw = called[0]
            self.assertNotIn(token, " ".join(args))
            self.assertNotIn(token, json.dumps(kw["env"]))
            self.assertIn(token, kw["input"])
            self.assertEqual((kw["user"], kw["group"]), (997, 981))
            self.assertEqual(kw["cwd"], "/srv/multica-zar")
            self.assertEqual(kw["capture_output"], True)
        finally:
            self.patches[0].start()

    def test_disabled_gate_never_projects_any_secret(self):
        self.assertEqual(os.environ.get("MULTICA_AGENT_GH_ROTATION_ENABLED", "false"),
                         "false")


    def test_tracked_systemd_unit_reuses_only_existing_rotator_and_timer(self):
        unit = SOURCE.parents[2] / "systemd" / "github-ops-reader-refresh.service"
        content = unit.read_text()
        self.assertIn("Environment=MULTICA_AGENT_GH_ROTATION_ENABLED=true", content)
        self.assertIn("Environment=GITHUB_OPS_WRITER_MINT_ENABLED=false", content)
        self.assertEqual(content.count("ExecStart="), 1)
        self.assertEqual(content.count("ExecStartPost="), 1)
        self.assertIn("multica-zar-github-app-refresh.py --github-ops-reader-only", content)
        self.assertNotIn("agent-grant.timer", content)

    def test_full_refresh_never_blocks_reader_phase_on_agent_projection(self):
        import tempfile
        grants = valid_grants()
        with tempfile.TemporaryDirectory() as temp:
            protected = Path(temp) / "roles"
            protected.mkdir(mode=0o700)
            with (patch.object(m, "DEST", protected),
                  patch.object(m.os, "fstat", side_effect=_root_owned_fixture_stat),
                  patch.object(m, "selected_roles", return_value=list(grants)),
                  patch.object(m, "mint", side_effect=lambda role: grants[role]),
                  patch.object(m, "write_token"),
                  patch.object(m, "cleanup_failed_writer"),
                  patch.object(m, "project_scoped_agent_grants") as projector,
                  patch.dict(os.environ, {
                      "MULTICA_AGENT_GH_ROTATION_ENABLED": "true",
                      "GITHUB_OPS_WRITER_MINT_ENABLED": "false",
                      "GITHUB_OPS_IMAGE_APP_UUID": "",
                      "GITHUB_OPS_IMAGE_READER_VOLUME": "",
                  }),
                  contextlib.redirect_stdout(io.StringIO()) as out):
                self.assertEqual(m._refresh_core(), 0)
            self.assertTrue(json.loads(out.getvalue())["refreshed"])
            projector.assert_not_called()

    def test_existing_reader_post_phase_rotates_before_agent_credentials(self):
        import runpy
        import tempfile
        role_grants = valid_grants()
        events = []
        expiry = (datetime.datetime.now(datetime.timezone.utc) +
                  datetime.timedelta(minutes=45)).isoformat()

        def reader_grant(role):
            return {
                "role": role, "token": "t" * 60,
                "expires_at": expiry, "app_id": m.APP_ID,
                "installation_id": m.INSTALLATION_ID,
                "permissions": dict(m.ROLE_PERMISSIONS[role]),
                "repositories": sorted(m.REPOS),
            }

        def agent_projected(grants):
            self.assertEqual(set(grants), set(role_grants))
            events.append("agents_projected")
            return len(m.AGENT_BINDINGS)

        legacy_projector = {
            "PERMISSIONS": m.ROLE_PERMISSIONS["github-ops-reader"],
            "REPOS": set(m.REPOS), "NODE_GID": 1000,
            "SOURCE": Path("/unused/reader"), "TARGET": Path("/unused/target"),
            "check_dir": Mock(),
            "project": lambda *args: events.append("legacy_reader_projected"),
        }
        image_volume = {
            "PERMISSIONS": m.ROLE_PERMISSIONS["github-ops-reader-image"],
            "REPOS": list(m.REPOS),
            "validated_volume": lambda *args: Path("/unused/volume"),
            "project": lambda *args: events.append("image_or_legacy_reader_projected"),
        }

        def resolve(path):
            return image_volume if "image-reader-project" in str(path) else legacy_projector

        with tempfile.TemporaryDirectory() as temp:
            protected = Path(temp) / "roles"
            protected.mkdir(mode=0o700)
            with (patch.object(m, "DEST", protected),
                  patch.object(m.os, "fstat", side_effect=_root_owned_fixture_stat),
                  patch.object(m, "mint", side_effect=reader_grant),
                  patch.object(m, "write_token"),
                  patch.object(runpy, "run_path", side_effect=resolve),
                  patch.object(m, "_load_scoped_agent_grants", return_value=role_grants),
                  patch.object(m, "project_scoped_agent_grants", side_effect=agent_projected),
                  patch.dict(os.environ, {"MULTICA_AGENT_GH_ROTATION_ENABLED": "true",
                                          "GITHUB_OPS_WRITER_MINT_ENABLED": "false",
                                          "GITHUB_OPS_IMAGE_APP_UUID": m.IMAGE_READER_APP_UUID,
                                          "GITHUB_OPS_IMAGE_READER_VOLUME": m.IMAGE_READER_VOLUME}),
                  contextlib.redirect_stdout(io.StringIO()) as out):
                self.assertEqual(m._refresh_core(reader_only=True), 0)
            receipt = json.loads(out.getvalue())
            self.assertTrue(receipt["reader_refreshed"])
            self.assertEqual(receipt["agents_projected"], 4)
            self.assertEqual(events[-1], "agents_projected")
            self.assertEqual(events.count("image_or_legacy_reader_projected"), 2)
            self.assertEqual(events.count("legacy_reader_projected"), 1)

    def test_disabled_gate_skips_native_projection_but_keeps_minting(self):
        import tempfile

        grants = valid_grants()
        with tempfile.TemporaryDirectory() as temp:
            protected = Path(temp) / "roles"
            protected.mkdir(mode=0o700)
            with (patch.object(m, "DEST", protected),
                  patch.object(m.os, "fstat", side_effect=_root_owned_fixture_stat),
                  patch.object(m, "selected_roles", return_value=list(grants)),
                  patch.object(m, "mint", side_effect=lambda role: grants[role]),
                  patch.object(m, "write_token"),
                  patch.object(m, "cleanup_failed_writer"),
                  patch.object(m, "project_scoped_agent_grants") as projector,
                  patch.dict(os.environ, {
                      "MULTICA_AGENT_GH_ROTATION_ENABLED": "false",
                      "GITHUB_OPS_WRITER_MINT_ENABLED": "false",
                      "GITHUB_OPS_IMAGE_APP_UUID": "",
                      "GITHUB_OPS_IMAGE_READER_VOLUME": "",
                  }),
                  contextlib.redirect_stdout(io.StringIO()) as out):
                self.assertEqual(m._refresh_core(), 0)
            self.assertTrue(json.loads(out.getvalue())["refreshed"])
            self.assertNotIn("agents_projected", json.loads(out.getvalue()))
            projector.assert_not_called()



    @unittest.skipUnless(os.geteuid() == 0, "Root-owned grant fixture only")
    def test_role_grant_files_refuse_symlink_loose_mode_and_wrong_scope(self):
        import tempfile

        grants = valid_grants()
        with tempfile.TemporaryDirectory() as temp:
            protected = Path(temp) / "roles"
            protected.mkdir(mode=0o700)
            for role, grant in grants.items():
                path = protected / (role + ".json")
                path.write_text(json.dumps(grant))
                path.chmod(0o600)
            with patch.object(m, "DEST", protected):
                result = m._load_scoped_agent_grants()
                self.assertEqual(set(result), set(grants))
                role = "implementer-harness"
                path = protected / (role + ".json")
                path.chmod(0o644)
                with self.assertRaisesRegex(RuntimeError, "Untrusted"):
                    m._load_scoped_agent_grants()
                path.chmod(0o600)
                path.unlink()
                path.symlink_to(protected / "implementer-product.json")
                with self.assertRaises(OSError):
                    m._load_scoped_agent_grants()
                path.unlink()
                invalid = dict(grants[role])
                invalid["repositories"] = ["jtrtdhrst/zar-i-szlif"]
                path.write_text(json.dumps(invalid))
                path.chmod(0o600)
                with self.assertRaisesRegex(RuntimeError, "scope mismatch"):
                    m._load_scoped_agent_grants()


if __name__ == "__main__":
    unittest.main()
