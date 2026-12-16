import json
import os
import stat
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
        "service": service,
        "coolify_uuid": uuid,
        "coolify_kind": "application",
        "pr": 545,
        "base_ref": "main",
        "head_sha": HEAD,
        "source_sha": SOURCE,
        "merge_sha": SOURCE,
        "approval": {
            "reviewer_role": "CHO",
            "reviewer_agent_id": "reviewer-agent",
            "producer_agent_id": "producer-agent",
            "approved_sha": HEAD,
        },
    }
    base.update(overrides)
    return base


def grant(service="github-ops-mcp", uuid=UUID_GH, **overrides):
    base = {
        "schema_version": 1,
        "revoked": False,
        "coolify_uuid": uuid,
        "service": service,
        "source_sha": SOURCE,
        "grant_id": "grant-1",
        "granted_by": "coo",
        "granted_by_role": "COO",
        "issue_id": "ZARI-382",
        "expires_at": (NOW + timedelta(hours=2)).isoformat(),
    }
    base.update(overrides)
    return base


class PlanTests(unittest.TestCase):
    def test_plan_admitted_for_github_ops_with_valid_grant(self):
        report = rel.plan(manifest(), request(), grant(), expected_source_sha=SOURCE)
        self.assertTrue(report["admitted"])
        self.assertEqual(report["service"], "github-ops-mcp")
        self.assertEqual(report["coolify_uuid"], UUID_GH)

    def test_plan_admitted_for_multica_with_valid_grant(self):
        report = rel.plan(manifest(), request("multica-mcp", UUID_MC),
                          grant("multica-mcp", UUID_MC), expected_source_sha=SOURCE)
        self.assertEqual(report["service"], "multica-mcp")
        self.assertEqual(report["coolify_uuid"], UUID_MC)

    def test_hold_without_grant_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(), None, expected_source_sha=SOURCE)
        self.assertEqual(str(ctx.exception), "release_lane_on_hold")

    def test_stale_sha_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(source_sha="d" * 40, merge_sha="d" * 40),
                     grant(), expected_source_sha="d" * 40)
        self.assertEqual(str(ctx.exception), "grant_source_sha_mismatch")

    def test_pr_head_changed_after_review_denied(self):
        bad = request()
        bad["approval"]["approved_sha"] = "c" * 40
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), bad, grant(), expected_source_sha=SOURCE)
        self.assertEqual(str(ctx.exception), "pr_head_changed_after_review")

    def test_unauthorized_self_review_denied(self):
        bad = request()
        bad["approval"]["producer_agent_id"] = bad["approval"]["reviewer_agent_id"]
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), bad, grant(), expected_source_sha=SOURCE)
        self.assertEqual(str(ctx.exception), "self_review_forbidden")

    def test_wrong_uuid_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(uuid="0" * 24), grant(uuid="0" * 24),
                     expected_source_sha=SOURCE)
        self.assertEqual(str(ctx.exception), "coolify_uuid_mismatch")

    def test_wrong_uuid_grant_mismatch_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(), grant(uuid=UUID_MC), expected_source_sha=SOURCE)
        self.assertEqual(str(ctx.exception), "grant_uuid_mismatch")

    def test_revoked_grant_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(), grant(revoked=True), expected_source_sha=SOURCE)
        self.assertEqual(str(ctx.exception), "grant_revoked")

    def test_expired_grant_denied(self):
        g = grant(expires_at=(NOW - timedelta(minutes=1)).isoformat())
        with self.assertRaises(Denied):
            rel.plan(manifest(), request(), g, expected_source_sha=SOURCE)

    def test_unrelated_service_not_git_manual_denied(self):
        # emailens-mcp is auto_main digest lane, not a git app release lane
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(service="emailens-mcp", uuid="16qnapdkj0qqqmeokepdechk"),
                     grant(service="emailens-mcp", uuid="16qnapdkj0qqqmeokepdechk"),
                     expected_source_sha=SOURCE)
        self.assertIn(str(ctx.exception), ("release_route_not_git_manual", "git_release_requires_application"))

    def test_source_sha_mismatch_denied(self):
        with self.assertRaises(Denied) as ctx:
            rel.plan(manifest(), request(), grant(), expected_source_sha="e" * 40)
        self.assertEqual(str(ctx.exception), "admission_source_sha_mismatch")


class DeployTests(unittest.TestCase):
    def test_missing_token_denies_without_deploy(self):
        client = rel.CoolifyGitApp(base_url="http://127.0.0.1:1", token_path=Path("/nope/token"))
        with mock.patch.dict(os.environ, {}, clear=True):
            os.environ.pop("COOLIFY_TOKEN", None)
            with self.assertRaises(Exception):
                client._token()

    def test_deploy_calls_coolify_with_exact_sha_and_uuid(self):
        client = rel.CoolifyGitApp(base_url="http://coolify.local/api/v1", token_path=Path("/nope"))
        calls = {}
        def fake_request(method, path, body=None):
            calls["method"] = method
            calls["path"] = path
            return 200, {"deployment_uuid": "dep-1"}
        client.request = fake_request
        client._token = lambda: "token"
        body = client.deploy_application(UUID_GH, SOURCE)
        self.assertEqual(calls["method"], "GET")
        self.assertIn(f"uuid={UUID_GH}", calls["path"])
        self.assertIn(f"sha={SOURCE}", calls["path"])
        self.assertIn("force=false", calls["path"])
        self.assertEqual(body["deployment_uuid"], "dep-1")

    def test_failed_health_denies(self):
        client = rel.CoolifyGitApp(base_url="http://coolify.local/api/v1")
        client._token = lambda: "token"
        client.get_application = lambda uuid: {"status": "running:unhealthy", "git_commit_sha": SOURCE}
        client.get_deployment = lambda dep: {"status": "failed"}
        with self.assertRaises(RuntimeError) as ctx:
            rel.wait_for_deploy(client, UUID_GH, SOURCE, deadline_seconds=0, sleep_seconds=0,
                                deployment_uuid="dep-1")
        self.assertIn("deploy_not_verified", str(ctx.exception))

    def test_running_but_wrong_sha_denies(self):
        client = rel.CoolifyGitApp(base_url="http://coolify.local/api/v1")
        client._token = lambda: "token"
        # returns healthy but wrong SHA
        client.get_application = lambda uuid: {"status": "running:healthy", "git_commit_sha": "f" * 40}
        client.get_deployment = lambda dep: {"status": "finished"}
        with self.assertRaises(RuntimeError):
            rel.wait_for_deploy(client, UUID_GH, SOURCE, deadline_seconds=0, sleep_seconds=0,
                                deployment_uuid="dep-1")

    def test_running_without_sha_proof_denies(self):
        client = rel.CoolifyGitApp(base_url="http://coolify.local/api/v1")
        client._token = lambda: "token"
        client.get_application = lambda uuid: {"status": "running:healthy"}
        client.get_deployment = lambda dep: {"status": "finished"}
        with self.assertRaises(RuntimeError):
            rel.wait_for_deploy(client, UUID_GH, SOURCE, deadline_seconds=0, sleep_seconds=0,
                                deployment_uuid="dep-1")


class ServiceEntryTests(unittest.TestCase):
    def test_rejects_non_git_manual_route(self):
        m = manifest()
        # mutate a copy
        m2 = json.loads(json.dumps(m))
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
