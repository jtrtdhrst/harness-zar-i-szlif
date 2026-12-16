import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import harness_git_app_release as rel
from harness_release_admission import Denied

NOW = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)
SOURCE = "a" * 40
HEAD = "b" * 40
UUID_GH = "t09dqe2eppn2eiqmhzlf8xzp"
UUID_MC = "5o4edyfjo0wftfg08mtkknir"


def manifest():
    return json.loads(Path("ops/release-lanes.json").read_text())


def request(service="github-ops-mcp", uuid=UUID_GH, **overrides):
    base = {
        "service": service, "coolify_uuid": uuid, "coolify_kind": "application",
        "pr": 545, "base_ref": "main", "head_sha": HEAD, "source_sha": SOURCE, "merge_sha": SOURCE,
        "approval": {"reviewer_role": "CHO", "reviewer_agent_id": "reviewer-agent",
                     "producer_agent_id": "producer-agent", "approved_sha": HEAD},
    }
    base.update(overrides)
    return base


def grant(service="github-ops-mcp", uuid=UUID_GH, **overrides):
    base = {
        "schema_version": 1, "revoked": False, "coolify_uuid": uuid, "service": service,
        "source_sha": SOURCE, "grant_id": "grant-1", "granted_by": "coo",
        "granted_by_role": "COO", "issue_id": "ZARI-382",
        "expires_at": (NOW + timedelta(hours=2)).isoformat(),
    }
    base.update(overrides)
    return base


class PlanTests(unittest.TestCase):
    def test_plan_admitted_for_github_ops_with_valid_grant(self):
        report = rel.plan(manifest(), request(), grant(), expected_source_sha=SOURCE, now=NOW)
        self.assertTrue(report["admitted"])
        self.assertEqual(report["coolify_uuid"], UUID_GH)

    def test_plan_admitted_for_multica_with_valid_grant(self):
        report = rel.plan(manifest(), request("multica-mcp", UUID_MC),
                          grant("multica-mcp", UUID_MC), expected_source_sha=SOURCE, now=NOW)
        self.assertEqual(report["service"], "multica-mcp")

    def test_hold_without_grant_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(), None, expected_source_sha=SOURCE, now=NOW)
        self.assertEqual(str(ctx.exception), "release_lane_on_hold")

    def test_stale_sha_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(source_sha="d" * 40, merge_sha="d" * 40),
                     grant(), expected_source_sha="d" * 40, now=NOW)
        self.assertEqual(str(ctx.exception), "grant_source_sha_mismatch")

    def test_pr_head_changed_after_review_denied(self):
        bad = request(); bad["approval"]["approved_sha"] = "c" * 40
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), bad, grant(), expected_source_sha=SOURCE, now=NOW)
        self.assertEqual(str(ctx.exception), "pr_head_changed_after_review")

    def test_unauthorized_self_review_denied(self):
        bad = request(); bad["approval"]["producer_agent_id"] = bad["approval"]["reviewer_agent_id"]
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), bad, grant(), expected_source_sha=SOURCE, now=NOW)
        self.assertEqual(str(ctx.exception), "self_review_forbidden")

    def test_wrong_uuid_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(uuid="0" * 24), grant(uuid="0" * 24), expected_source_sha=SOURCE, now=NOW)
        self.assertEqual(str(ctx.exception), "coolify_uuid_mismatch")

    def test_wrong_uuid_grant_mismatch_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(), grant(uuid=UUID_MC), expected_source_sha=SOURCE, now=NOW)
        self.assertEqual(str(ctx.exception), "grant_uuid_mismatch")

    def test_revoked_grant_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(), grant(revoked=True), expected_source_sha=SOURCE, now=NOW)
        self.assertEqual(str(ctx.exception), "grant_revoked")

    def test_source_sha_mismatch_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(), grant(), expected_source_sha="e" * 40, now=NOW)
        self.assertEqual(str(ctx.exception), "admission_source_sha_mismatch")

    def test_unrelated_service_not_git_manual_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(service="emailens-mcp", uuid="16qnapdkj0qqqmeokepdechk"),
                     grant(service="emailens-mcp", uuid="16qnapdkj0qqqmeokepdechk"),
                     expected_source_sha=SOURCE, now=NOW)
        self.assertIn(str(ctx.exception), ("release_route_not_git_manual", "git_release_requires_application"))


class SmokeTests(unittest.TestCase):
    def test_mcp_functional_smoke_requires_initialize_and_tools(self):
        calls = []
        def fake_post(url, payload, headers=None, timeout=20):
            calls.append(payload["method"])
            if payload["method"] == "initialize":
                return 200, {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}}
            if payload["method"] == "tools/list":
                return 200, {"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "workspace.list"}]}}
            raise AssertionError(payload)
        with mock.patch.object(rel, "_mcp_http_post", side_effect=fake_post):
            out = rel.mcp_functional_smoke("https://mcp.example/mcp", token="t")
        self.assertEqual(calls, ["initialize", "tools/list"])
        self.assertEqual(out["tools_count"], 1)

    def test_mcp_functional_smoke_fails_closed(self):
        with mock.patch.object(rel, "_mcp_http_post", return_value=(200, {"jsonrpc":"2.0","id":2,"result":{}})):
            with self.assertRaises(RuntimeError):
                rel.mcp_functional_smoke("https://mcp.example/mcp")


class RollbackImageTests(unittest.TestCase):
    def test_real_rollback_images_shape(self):
        body = {"current": "b" * 40, "images": [{"tag": "b" * 40}, {"tag": "c" * 40}]}
        self.assertEqual(rel._pick_rollback_commit(body, "b" * 40), "b" * 40)

    def test_foreign_or_missing_tag_not_selected(self):
        body = {"current": "b" * 40, "images": [{"tag": "not-a-sha"}]}
        self.assertIsNone(rel._pick_rollback_commit(body, "b" * 40))

    def test_unavailable_rollback_images_fail_preflight(self):
        previous = {"git_commit_sha": "HEAD", "runtime": {"image_id": "sha256:old", "source_commit": "b" * 40}, "rollback_commit": None}
        with self.assertRaises(RuntimeError) as ctx:
            rel.preflight_rollback(previous)
        self.assertEqual(str(ctx.exception), "rollback_preflight_unavailable")

    def test_rollback_restores_previous_config_after_native_rollback(self):
        host = object()
        previous = {"git_commit_sha": "HEAD", "runtime": {"image_id": "sha256:old", "source_commit": "b" * 40}, "rollback_commit": "b" * 40}
        calls = []
        def fake_patch(h, u, payload):
            calls.append(payload)
        with mock.patch.object(rel, "patch_application", side_effect=fake_patch):
            with mock.patch.object(rel, "get_application", side_effect=[{"git_commit_sha": "HEAD"}]):
                with mock.patch.object(rel, "coolify_json", return_value=(200, {"deployments":[{"deployment_uuid":"dep_12345678901234567890"}]})):
                    with mock.patch.object(rel, "wait_for_deployment", return_value={"status": "finished"}):
                        with mock.patch.object(rel, "verify_runtime", return_value={"application_status":"running:healthy","runtime":{"source_commit":"b"*40,"health":"healthy","image_id":"sha256:old"}}):
                            out = rel.rollback(host, UUID_GH, previous, reason="test")
        self.assertEqual(out["restored_git_commit_sha"], "HEAD")
        self.assertEqual(calls[-1]["git_commit_sha"], "HEAD")


class SecurityTests(unittest.TestCase):
    def test_foreign_origin_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.make_host(base_url="https://evil.example/api/v1")
        self.assertEqual(str(ctx.exception), "untrusted_coolify_origin")

    def test_arbitrary_token_file_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.make_host(base_url=rel.COOLIFY_DEFAULT_BASE, token_path="/tmp/token")
        self.assertEqual(str(ctx.exception), "untrusted_coolify_token_path")


class DeployLogicTests(unittest.TestCase):
    def test_post_deploy_uses_post_and_no_sha(self):
        calls = []
        host = object()
        def fake_json(h, method, path, body=None):
            calls.append((method, path, body))
            return 200, {"deployments": [{"deployment_uuid": "dep_12345678901234567890"}]}
        with mock.patch.object(rel, "coolify_json", side_effect=fake_json):
            body = rel.post_deploy(host, UUID_GH)
        self.assertEqual(calls[0][0], "POST")
        self.assertEqual(calls[0][1], "/deploy")
        self.assertEqual(calls[0][2], {"uuid": UUID_GH, "force": False})
        self.assertNotIn("sha", calls[0][2])

    def test_pin_uses_patch_git_commit_sha(self):
        calls = []
        host = object()
        def fake_json(h, method, path, body=None):
            calls.append((method, path, body))
            return 200, {"ok": True}
        with mock.patch.object(rel, "coolify_json", side_effect=fake_json):
            rel.patch_application(host, UUID_GH, {"git_commit_sha": SOURCE})
        self.assertEqual(calls[0][0], "PATCH")
        self.assertIn(UUID_GH, calls[0][1])
        self.assertEqual(calls[0][2]["git_commit_sha"], SOURCE)

    def test_missing_deployment_uuid_rejected(self):
        with self.assertRaises(RuntimeError) as ctx:
            rel.extract_deployment_uuid({"message": "ok"})
        self.assertEqual(str(ctx.exception), "missing_deployment_uuid")

    def test_ambiguous_message_uuid_rejected(self):
        with self.assertRaises(RuntimeError):
            rel.extract_deployment_uuid({"deployments": [{"message": "Deployment started"}]})

    def test_deployment_failure_rejected(self):
        host = object()
        with mock.patch.object(rel, "get_deployment", return_value={"status": "failed"}):
            with self.assertRaises(RuntimeError) as ctx:
                rel.wait_for_deployment(host, "dep_12345678901234567890", deadline_seconds=0, sleep_seconds=0)
        self.assertIn("deployment_failed", str(ctx.exception))

    def test_runtime_unverified_sha_fails_closed(self):
        host = object()
        with mock.patch.object(rel, "get_application", return_value={"status": "running:healthy"}):
            with mock.patch.object(rel, "runtime_evidence", return_value={"status": "ok", "health": "healthy", "source_commit": "f" * 40, "container_id": "c1", "image_id": "sha256:x"}):
                with self.assertRaises(RuntimeError) as ctx:
                    rel.verify_runtime(host, UUID_GH, SOURCE)
        self.assertEqual(str(ctx.exception), "runtime_source_sha_mismatch")

    def test_runtime_missing_sha_fails_closed(self):
        host = object()
        with mock.patch.object(rel, "get_application", return_value={"status": "running:healthy"}):
            with mock.patch.object(rel, "runtime_evidence", return_value={"status": "ok", "health": "healthy", "source_commit": "", "container_id": "c1", "image_id": "sha256:x"}):
                with self.assertRaises(RuntimeError) as ctx:
                    rel.verify_runtime(host, UUID_GH, SOURCE)
        self.assertEqual(str(ctx.exception), "runtime_source_sha_missing")

    def test_deploy_rolls_back_on_failed_runtime(self):
        host = object()
        previous = {"git_commit_sha": "b" * 40, "runtime": {"image_id": "sha256:old", "source_commit": "b" * 40}, "rollback_commit": "b" * 40}
        calls = []
        with mock.patch.object(rel, "capture_previous", return_value=previous):
            with mock.patch.object(rel, "patch_application", side_effect=lambda h,u,p: calls.append(("patch", p))):
                with mock.patch.object(rel, "get_application", side_effect=[{"git_commit_sha": SOURCE, "status": "running:healthy"}, {"git_commit_sha": "b" * 40}]):
                    with mock.patch.object(rel, "post_deploy", return_value={"deployments": [{"deployment_uuid": "dep_12345678901234567890"}]}):
                        with mock.patch.object(rel, "wait_for_deployment", return_value={"status": "finished"}):
                            with mock.patch.object(rel, "verify_runtime", side_effect=[RuntimeError("runtime_source_sha_missing"), {"application_status": "running:healthy", "runtime": {"source_commit": "b" * 40, "image_id": "sha256:old", "health": "healthy"}}]):
                                with mock.patch.object(rel, "coolify_json", return_value=(200, {"deployments":[{"deployment_uuid":"dep_12345678901234567890"}]})):
                                    with self.assertRaises(RuntimeError) as ctx:
                                        rel.deploy(host, UUID_GH, SOURCE, deadline_seconds=1)
        self.assertIn("rolled_back_after", str(ctx.exception))
        # patch called for target SHA; rollback used native rollback endpoint then config restored
        self.assertEqual(calls[0][1]["git_commit_sha"], SOURCE)
        self.assertEqual(calls[-1][1]["git_commit_sha"], "b" * 40)

    def test_rollback_works_when_previous_config_is_head(self):
        host = object()
        previous = {"git_commit_sha": "HEAD", "runtime": {"image_id": "sha256:old", "source_commit": "b" * 40}, "rollback_commit": "b" * 40}
        with mock.patch.object(rel, "get_application", side_effect=[{"git_commit_sha": SOURCE, "status": "running:healthy"}, {"git_commit_sha": "HEAD"}]):
            with mock.patch.object(rel, "capture_previous", return_value=previous):
                with mock.patch.object(rel, "patch_application", return_value=None) as pa:
                    with mock.patch.object(rel, "post_deploy", return_value={"deployments": [{"deployment_uuid": "dep_12345678901234567890"}]}):
                        with mock.patch.object(rel, "wait_for_deployment", return_value={"status": "finished"}):
                            with mock.patch.object(rel, "verify_runtime", side_effect=[RuntimeError("runtime_unhealthy:running:unknown:starting"), {"application_status": "running:healthy", "runtime": {"source_commit": "b" * 40, "image_id": "sha256:old", "health": "healthy"}}]):
                                with mock.patch.object(rel, "coolify_json", return_value=(200, {"deployments":[{"deployment_uuid":"dep_12345678901234567890"}]})) as cj:
                                    with self.assertRaises(RuntimeError) as ctx:
                                        rel.deploy(host, UUID_GH, SOURCE, deadline_seconds=1)
        self.assertIn("rolled_back_after", str(ctx.exception))
        # rollback endpoint called with previous running commit
        self.assertTrue(any(c.args[1] == "POST" and "/rollback" in c.args[2] for c in cj.call_args_list))
        # config restored to HEAD
        self.assertTrue(any(c.args[2].get("git_commit_sha") == "HEAD" for c in pa.call_args_list))

    def test_pin_failure_triggers_rollback(self):
        host = object()
        previous = {"git_commit_sha": "HEAD", "runtime": {"image_id": "sha256:old", "source_commit": "b" * 40}, "rollback_commit": "b" * 40}
        with mock.patch.object(rel, "capture_previous", return_value=previous):
            with mock.patch.object(rel, "patch_application", return_value=None):
                with mock.patch.object(rel, "get_application", return_value={"git_commit_sha": "HEAD", "status": "running:healthy"}):
                    with mock.patch.object(rel, "coolify_json", return_value=(200, {"deployments":[{"deployment_uuid":"dep_12345678901234567890"}]})) as cj:
                        with mock.patch.object(rel, "wait_for_deployment", return_value={"status": "finished"}):
                            with mock.patch.object(rel, "verify_runtime", return_value={"application_status": "running:healthy", "runtime": {"source_commit": "b" * 40, "image_id": "sha256:old", "health": "healthy"}}):
                                with self.assertRaises(RuntimeError) as ctx:
                                    rel.deploy(host, UUID_GH, SOURCE, deadline_seconds=1)
        self.assertIn("rolled_back_after", str(ctx.exception))

    def test_preflight_fails_when_no_rollback_path(self):
        previous = {"git_commit_sha": "HEAD", "runtime": {"image_id": "sha256:old", "source_commit": ""}, "rollback_commit": None}
        with self.assertRaises(RuntimeError) as ctx:
            rel.preflight_rollback(previous)
        self.assertEqual(str(ctx.exception), "rollback_preflight_unavailable")


class ServiceEntryTests(unittest.TestCase):
    def test_rejects_non_git_manual_route(self):
        m2 = json.loads(json.dumps(manifest()))
        for r in m2["other_resources"]:
            if r["id"] == "github-ops-mcp":
                r["release_route"] = "inactive_no_promotion"
        with self.assertRaises(Denied) as ctx:
            rel._service_entry(m2, "github-ops-mcp")
        self.assertIn(str(ctx.exception), ("release_route_not_git_manual", "release_lane_inactive"))

    def test_rejects_auto_deploy_expected_true(self):
        m2 = json.loads(json.dumps(manifest()))
        for r in m2["other_resources"]:
            if r["id"] == "github-ops-mcp":
                r["auto_deploy_expected"] = True
        with self.assertRaises(Denied) as ctx:
            rel._service_entry(m2, "github-ops-mcp")
        self.assertEqual(str(ctx.exception), "auto_deploy_forbidden")


if __name__ == "__main__":
    unittest.main()
