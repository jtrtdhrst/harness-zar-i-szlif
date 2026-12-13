"""Integration tests for the protected-base COO publisher entrypoint."""
import io
import json
from contextlib import redirect_stderr
from pathlib import Path
import tempfile
import unittest
from types import MappingProxyType, SimpleNamespace

import coo_premerge_publisher as publisher
import coo_premerge_workflow as workflow
from coo_premerge_grant import Denied
import test_coo_premerge_evidence as evidence_tests
from test_coo_premerge_grant_v2 import fixture
import test_coo_premerge_publisher as publisher_test_helpers

HEAD = publisher_test_helpers.HEAD
REPO = publisher_test_helpers.REPO
FakeChecksAPI = publisher_test_helpers.FakeChecksAPI
workflow_event = publisher_test_helpers.workflow_event
BASE_SHA = "b" * 40


def invocation_environment(event, *, event_name="workflow_run", repository=REPO,
                           ref="refs/heads/main", sha=BASE_SHA):
    directory = tempfile.TemporaryDirectory()
    event_path = Path(directory.name) / "event.json"
    event_path.write_text(json.dumps(event), encoding="utf-8")
    env = {
        "GITHUB_EVENT_NAME": event_name,
        "GITHUB_EVENT_PATH": str(event_path),
        "GITHUB_REPOSITORY": repository,
        "GITHUB_REF": ref,
        "GITHUB_SHA": sha,
    }
    return directory, env


def publish_through_entrypoint(environ, *, overrides=None, prior_runs=None):
    api = FakeChecksAPI(prior_runs=prior_runs)
    publisher_tests = publisher_test_helpers.CheckRunPublicationTests()
    service = publisher_tests.publisher(
        publisher.GitHubChecksClient("test-only-token", request=api.request))

    def evidence_provider(_target):
        evidence = publisher_tests.evidence()
        evidence.update(overrides or {})
        evidence["grant_payload"] = fixture()
        return evidence

    runtime_factory = lambda _context: SimpleNamespace(
        publisher=service, evidence_provider=evidence_provider)
    try:
        result = workflow.run_from_environment(
            environ, checkout_sha=BASE_SHA, runtime_factory=runtime_factory)
    except Denied as exc:
        return None, api, exc
    return result, api, None


class ProtectedWorkflowEntrypointTests(unittest.TestCase):
    def test_review_freshness_adversarial_suite_is_in_required_ci(self):
        suite = unittest.defaultTestLoader.loadTestsFromModule(evidence_tests)
        result = unittest.TestResult()
        suite.run(result)
        self.assertGreater(result.testsRun, 0)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)

    def test_valid_base_event_runs_signed_publisher_using_only_trusted_provider(self):
        event = workflow_event()
        event["grant_payload"] = {"admit": True, "signature": "forged"}
        directory, env = invocation_environment(event)
        self.addCleanup(directory.cleanup)
        api = FakeChecksAPI()
        publisher_tests = publisher_test_helpers.CheckRunPublicationTests()
        service = publisher_tests.publisher(
            publisher.GitHubChecksClient("test-only-token", request=api.request))
        provider_calls = []

        def evidence_provider(target):
            provider_calls.append(target)
            return {**publisher_tests.evidence(), "grant_payload": fixture()}

        factories = []

        def runtime_factory(context):
            factories.append(context)
            return SimpleNamespace(publisher=service, evidence_provider=evidence_provider)

        result = workflow.run_from_environment(
            env, checkout_sha=BASE_SHA, runtime_factory=runtime_factory)

        self.assertEqual(result["conclusion"], "success")
        self.assertEqual([call[0] for call in api.calls], ["GET", "POST", "PATCH"])
        self.assertEqual(len(factories), 1)
        self.assertEqual(len(provider_calls), 2)
        self.assertEqual(factories[0].target,
                         {"pr": 462, "head_sha": HEAD, "run_id": 48883708305})
        self.assertTrue(all(target == factories[0].target for target in provider_calls))

    def test_untrusted_event_context_is_rejected_before_runtime_or_api(self):
        invalid_contexts = (
            {"GITHUB_EVENT_NAME": "pull_request"},
            {"GITHUB_REPOSITORY": "foreign/public-repo"},
            {"GITHUB_REF": "refs/pull/462/merge"},
            {"GITHUB_SHA": "c" * 40},
        )
        for change in invalid_contexts:
            with self.subTest(change=change):
                directory, env = invocation_environment(workflow_event())
                self.addCleanup(directory.cleanup)
                env.update(change)
                calls = []
                with self.assertRaises(Denied):
                    workflow.run_from_environment(
                        env, checkout_sha=BASE_SHA,
                        runtime_factory=lambda context: calls.append(context))
                self.assertEqual(calls, [])

    def test_stale_pr_head_evidence_never_creates_a_check(self):
        directory, env = invocation_environment(workflow_event())
        self.addCleanup(directory.cleanup)
        api = FakeChecksAPI()
        publisher_tests = publisher_test_helpers.CheckRunPublicationTests()
        service = publisher_tests.publisher(
            publisher.GitHubChecksClient("test-only-token", request=api.request))

        def evidence_provider(_target):
            return {**publisher_tests.evidence(), "head_sha": "c" * 40,
                    "grant_payload": fixture()}

        runtime_factory = lambda _context: SimpleNamespace(
            publisher=service, evidence_provider=evidence_provider)
        with self.assertRaisesRegex(
                Denied, "premerge_evidence_target_or_completeness_mismatch"):
            workflow.run_from_environment(
                env, checkout_sha=BASE_SHA, runtime_factory=runtime_factory)
        self.assertEqual(api.calls, [])

    def test_replayed_grant_is_rejected_through_entrypoint_before_create(self):
        directory, env = invocation_environment(workflow_event())
        self.addCleanup(directory.cleanup)
        prior = [{"name": publisher.CHECK_NAME, "head_sha": HEAD,
                  "external_id": "grant-v2-unique-001", "app": {"id": 5398752}}]
        _, api, error = publish_through_entrypoint(env, prior_runs=prior)
        self.assertIsInstance(error, Denied)
        self.assertIn("grant_replayed", str(error))
        self.assertEqual([call[0] for call in api.calls], ["GET"])

    def test_failed_ci_hold_and_partial_inventory_are_rejected_through_entrypoint(self):
        base_evidence = publisher_test_helpers.CheckRunPublicationTests().evidence()
        failed_runs = [dict(row) for row in base_evidence["check_runs"]]
        failed_runs[0]["conclusion"] = "failure"
        inventory = base_evidence["inventory"]
        partial_inventory = {
            **inventory,
            "coolify_inventory": {
                **inventory["coolify_inventory"],
                "resources": inventory["coolify_inventory"]["resources"][:1],
            },
        }
        cases = (
            ("failed_ci", {"check_runs": failed_runs}),
            ("active_hold", {"security_hold": True}),
            ("partial_inventory", {"inventory": partial_inventory}),
        )
        for name, overrides in cases:
            with self.subTest(case=name):
                directory, env = invocation_environment(workflow_event())
                self.addCleanup(directory.cleanup)
                _, api, error = publish_through_entrypoint(env, overrides=overrides)
                self.assertIsInstance(error, Denied)
                if api.calls:
                    self.assertEqual(api.calls[-1][0], "PATCH")
                    self.assertEqual(api.calls[-1][2]["conclusion"], "failure")

    def test_checkout_must_match_github_sha_before_runtime_creation(self):
        directory, env = invocation_environment(workflow_event())
        self.addCleanup(directory.cleanup)
        calls = []
        with self.assertRaisesRegex(Denied, "publisher_source_untrusted"):
            workflow.run_from_environment(
                env, checkout_sha="c" * 40,
                runtime_factory=lambda context: calls.append(context))
        self.assertEqual(calls, [])

    def test_missing_trusted_runtime_fails_closed_without_check_api(self):
        directory, env = invocation_environment(workflow_event())
        self.addCleanup(directory.cleanup)
        with self.assertRaisesRegex(Denied, "premerge_runtime_not_provisioned"):
            workflow.run_from_environment(
                env, checkout_sha=BASE_SHA, runtime_factory=None)

    def test_read_only_environment_mapping_is_accepted(self):
        directory, env = invocation_environment(workflow_event())
        self.addCleanup(directory.cleanup)
        with self.assertRaisesRegex(Denied, "premerge_runtime_not_provisioned"):
            workflow.run_from_environment(
                MappingProxyType(env), checkout_sha=BASE_SHA, runtime_factory=None)

    def test_executable_entrypoint_stays_unarmed_without_live_authority(self):
        directory, env = invocation_environment(workflow_event())
        self.addCleanup(directory.cleanup)
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            result = workflow.main([], environ=env, checkout_sha=BASE_SHA)
        self.assertEqual(result, 1)
        self.assertIn('"reason":"premerge_publisher_not_armed"', stderr.getvalue())

    def test_workflow_uses_only_protected_base_code_and_stays_disabled_by_default(self):
        workflow_path = (Path(__file__).parents[1] / ".github" / "workflows"
                         / "coo-premerge-publisher.yml")
        source = workflow_path.read_text(encoding="utf-8")
        self.assertIn("workflow_run:", source)
        self.assertIn('workflows: ["PR Merge Gate"]', source)
        self.assertIn("vars.COO_PREMERGE_PUBLISHER_ENABLED == 'true'", source)
        self.assertIn("ref: ${{ github.sha }}", source)
        self.assertIn("persist-credentials: false", source)
        self.assertIn("python3 scripts/coo_premerge_workflow.py", source)
        self.assertNotIn("workflow_run.head_sha", source)
        self.assertNotRegex(source, r"(?m)^\s*checks:\s*write\s*$")

    def test_missing_or_oversized_event_file_fails_before_runtime_creation(self):
        cases = (None, "x" * (workflow.MAX_EVENT_BYTES + 1))
        for content in cases:
            with self.subTest(content_size=None if content is None else len(content)):
                directory, env = invocation_environment(workflow_event())
                self.addCleanup(directory.cleanup)
                if content is None:
                    env["GITHUB_EVENT_PATH"] = str(Path(directory.name) / "missing.json")
                else:
                    event_path = Path(env["GITHUB_EVENT_PATH"])
                    event_path.write_text(content, encoding="utf-8")
                calls = []
                with self.assertRaises(Denied):
                    workflow.run_from_environment(
                        env, checkout_sha=BASE_SHA,
                        runtime_factory=lambda context: calls.append(context))
                self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
