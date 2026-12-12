"""Guard path-scoped CI for the manual Plasmic hold and owned MCP edge."""
import fnmatch
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLASMIC_WORKFLOW = ROOT / ".github" / "workflows" / "plasmic-manual-hold-ci.yml"
EDGE_WORKFLOW = ROOT / ".github" / "workflows" / "mcp-edge-source-ci.yml"
PLASMIC_CONTRACT = ROOT / "apps" / "plasmic" / "release-contract.json"
EDGE_DOCKERFILE = ROOT / "gateways" / "mcp-edge" / "Dockerfile.coolify"
TEST_PATH = "scripts/test_independent_source_root_ci.py"


def event_block(workflow, event):
    match = re.search(
        rf"(?ms)^  {re.escape(event)}:\n(.*?)(?=^  [A-Za-z_][\w-]*:|^permissions:)",
        workflow,
    )
    if not match:
        raise AssertionError(f"missing {event} event")
    return match.group(1)


def event_paths(workflow, event):
    block = event_block(workflow, event)
    match = re.search(r"(?m)^    paths:\s*\n((?:^      - .*\n?)+)", block)
    if not match:
        raise AssertionError(f"missing {event}.paths filter")
    return {
        line.strip()[2:].strip().strip("'\"")
        for line in match.group(1).splitlines()
    }


def matches_any(path, patterns):
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)


def workflow_trigger_events(workflow):
    match = re.search(r"(?ms)^on:\s*\n(.*?)(?=^[^\s#][^:\n]*:|\Z)", workflow)
    if not match:
        raise AssertionError("missing top-level on trigger block")
    return set(re.findall(r"(?m)^  ([A-Za-z_][\w-]*):\s*$", match.group(1)))


def assert_allowed_workflow_triggers(workflow):
    allowed = {"pull_request", "push"}
    events = workflow_trigger_events(workflow)
    if events != allowed:
        raise AssertionError(f"workflow trigger events must be {sorted(allowed)}, got {sorted(events)}")
    for event in sorted(allowed):
        if "branches: [main]" not in event_block(workflow, event):
            raise AssertionError(f"{event} trigger must be scoped to main")


class IndependentSourceRootCITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if PLASMIC_WORKFLOW.is_file():
            cls.plasmic = PLASMIC_WORKFLOW.read_text(encoding="utf-8")
        else:
            cls.plasmic = ""
        if EDGE_WORKFLOW.is_file():
            cls.edge = EDGE_WORKFLOW.read_text(encoding="utf-8")
        else:
            cls.edge = ""

    def test_plasmic_has_exact_push_and_pr_path_coverage(self):
        self.assertTrue(PLASMIC_WORKFLOW.is_file())
        expected = {
            "apps/plasmic/**",
            ".github/workflows/plasmic-manual-hold-ci.yml",
            TEST_PATH,
        }
        for event in ("pull_request", "push"):
            with self.subTest(event=event):
                self.assertEqual(event_paths(self.plasmic, event), expected)
                self.assertIn("branches: [main]", event_block(self.plasmic, event))

    def test_edge_has_exact_push_and_pr_path_coverage(self):
        self.assertTrue(EDGE_WORKFLOW.is_file())
        expected = {
            "gateways/mcp-edge/**",
            ".github/workflows/mcp-edge-source-ci.yml",
            TEST_PATH,
        }
        for event in ("pull_request", "push"):
            with self.subTest(event=event):
                self.assertEqual(event_paths(self.edge, event), expected)
                self.assertIn("branches: [main]", event_block(self.edge, event))

    def test_workflows_allow_only_main_push_and_pull_request_triggers(self):
        for name, workflow in (("plasmic", self.plasmic), ("edge", self.edge)):
            with self.subTest(workflow=name):
                assert_allowed_workflow_triggers(workflow)

    def test_workflow_trigger_allowlist_rejects_added_events(self):
        workflow = PLASMIC_WORKFLOW.read_text(encoding="utf-8")
        for extra in ("workflow_dispatch", "schedule", "workflow_call", "repository_dispatch", "custom_event"):
            with self.subTest(event=extra):
                mutated = workflow.replace("  push:\n", f"  {extra}:\n    branches: [main]\n  push:\n", 1)
                with self.assertRaisesRegex(AssertionError, "trigger events"):
                    assert_allowed_workflow_triggers(mutated)

    def test_root_filters_are_positive_and_do_not_cross_trigger(self):
        for event in ("pull_request", "push"):
            plasmic_paths = event_paths(self.plasmic, event)
            edge_paths = event_paths(self.edge, event)
            self.assertTrue(matches_any("apps/plasmic/platform/wab/Dockerfile", plasmic_paths))
            self.assertTrue(matches_any("gateways/mcp-edge/Dockerfile.coolify", edge_paths))
            self.assertFalse(matches_any("gateways/mcp-edge/Dockerfile.coolify", plasmic_paths))
            self.assertFalse(matches_any("apps/plasmic/platform/wab/Dockerfile", edge_paths))
            for unrelated in ("docs/README.md", "mcp/other-service/Dockerfile"):
                with self.subTest(event=event, path=unrelated):
                    self.assertFalse(matches_any(unrelated, plasmic_paths))
                    self.assertFalse(matches_any(unrelated, edge_paths))

    def test_plasmic_is_explicit_manual_hold_without_build_or_publish(self):
        self.assertTrue(PLASMIC_CONTRACT.is_file())
        contract = json.loads(PLASMIC_CONTRACT.read_text(encoding="utf-8"))
        self.assertEqual(contract["release_state"], "BLOCKED")
        self.assertIs(contract["source_build_ready"], False)
        self.assertIsNone(contract["current_app_source"])
        text = self.plasmic.lower()
        self.assertIn("manual hold", text)
        self.assertIn("source_build_ready=false", text)
        self.assertIn("no image build", text)
        self.assertIn("no publish", text)
        self.assertIn("no deployment", text)
        for forbidden in (
            "docker build",
            "docker/build-push-action",
            "docker/login-action",
            "docker push",
            "ghcr.io",
            "packages: write",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, text)
        self.assertIn("contents: read", text)

    def test_edge_tests_and_pr_only_dockerfile_validation_no_release(self):
        text = self.edge.lower()
        for required in (
            "npm ci --ignore-scripts --no-audit --no-fund",
            "npm run typecheck",
            "test/paperclip-owner-oauth.test.mjs",
            "test/paperclip-principal.test.mjs",
            "../../paperclip/mcp-gateway/owner-oauth-policy.mjs",
            "../../paperclip/mcp-gateway/principal.mjs",
            "not_run: cross-root paperclip tests",
            "node --experimental-strip-types --test",
            "python3 scripts/test_independent_source_root_ci.py --exclude-dockerfile",
            "independentsourcerootcitests.test_edge_dockerfile_static_contract",
        ):
            with self.subTest(required=required):
                self.assertIn(required, text)
        self.assertIn("name: static-validate mcp edge dockerfile (pr only)", text)
        self.assertIn("if: github.event_name == 'pull_request'", text)
        self.assertNotRegex(text, r"\bdocker\s+build\b")
        self.assertNotIn("docker/build-push-action", text)
        for forbidden in (
            "docker push",
            "docker/build-push-action",
            "docker/login-action",
            "ghcr.io",
            "packages: write",
            "wrangler deploy",
            "deployment",
            "/api/v1/deploy",
            "coolify deploy",
            "curl -x patch",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, text)
        self.assertIn("contents: read", text)

    def test_edge_dockerfile_static_contract(self):
        self.assertTrue(EDGE_DOCKERFILE.is_file())
        context = EDGE_DOCKERFILE.parent
        source = EDGE_DOCKERFILE.read_text(encoding="utf-8")
        lines = [line.strip() for line in source.splitlines() if line.strip()]
        self.assertEqual(lines[0], "FROM node:24-alpine")
        for required in (
            "ENV NODE_ENV=production PORT=8787",
            "WORKDIR /app",
            "USER node",
            "EXPOSE 8787",
            'CMD ["node","coolify-server.mjs"]',
        ):
            with self.subTest(required=required):
                self.assertIn(required, lines)
        self.assertIn("HEALTHCHECK", source)
        self.assertIn("127.0.0.1:8787/healthz", source)
        copies = re.findall(r"(?im)^\s*COPY\s+(\S+)\s+(\S+)\s*$", source)
        self.assertEqual(len(copies), 3)
        for source_path, _destination in copies:
            relative = Path(source_path)
            with self.subTest(copy=source_path):
                self.assertFalse(relative.is_absolute())
                self.assertNotIn("..", relative.parts)
                self.assertTrue((context / relative).is_file())
        self.assertNotRegex(source, r"(?im)^\s*(?:ADD|COPY)\s+[^\n]*\.\./")


if __name__ == "__main__":
    if "--exclude-dockerfile" in sys.argv:
        sys.argv.remove("--exclude-dockerfile")
        tests = unittest.defaultTestLoader.loadTestsFromTestCase(IndependentSourceRootCITests)
        selected = unittest.TestSuite(
            test for test in tests
            if test._testMethodName != "test_edge_dockerfile_static_contract"
        )
        result = unittest.TextTestRunner(verbosity=2).run(selected)
        raise SystemExit(not result.wasSuccessful())
    unittest.main(verbosity=2)
