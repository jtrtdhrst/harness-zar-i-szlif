"""Exact source ownership and negative paths for the remaining Harness runtime images."""
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "owned_selector", ROOT / "scripts/select_owned_runtime_builds.py")
selector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(selector)

class OwnedRuntimeSelectorTests(unittest.TestCase):
    def test_exact_two_manifest_routes(self):
        manifest = json.loads((ROOT / "ops/service-build-roots.json").read_text())
        rows = {r["id"]: r for r in manifest["resources"]}
        self.assertEqual(len(selector.SERVICE_ROOTS), 2)
        for name, (root, dockerfile) in selector.SERVICE_ROOTS.items():
            with self.subTest(service=name):
                self.assertTrue(rows[name]["source_build_ready"])
                self.assertEqual(rows[name]["source_root"], root)
                self.assertEqual(rows[name]["build_dockerfile"], dockerfile)
                self.assertTrue((ROOT / dockerfile).is_file())
                self.assertTrue((ROOT / dockerfile).resolve().is_relative_to(
                    (ROOT / root).resolve()))

    def test_native_git_applications_are_never_oci_selected(self):
        # Their Coolify applications build from Git directly; the retired OCI
        # publications must not come back through selection or dispatch.
        self.assertEqual(set(selector.NATIVE_GIT_APPS),
                         {"github-ops-mcp", "multica-mcp"})
        for name, root in selector.NATIVE_GIT_APPS.items():
            with self.subTest(service=name):
                self.assertNotIn(name, selector.SERVICE_ROOTS)
                self.assertEqual(selector.select(
                    [root + "/server.py", root + "/Dockerfile"], event_name="push"), [])
                with self.assertRaisesRegex(ValueError,
                                            "invalid_owned_runtime_service"):
                    selector.select([], event_name="workflow_dispatch", service=name)

    def test_own_path_never_builds_other_runtime(self):
        for name, (root, _) in selector.SERVICE_ROOTS.items():
            self.assertEqual(
                [x["service"] for x in selector.select(
                    [root + "/source.py"], event_name="push")], [name])
            for unrelated in ("archives/" + root + "/test.py",
                              root + "-other/test.py", "../" + root + "/test.py"):
                self.assertEqual(selector.select(
                    [unrelated], event_name="push"), [])

    def test_mcp_and_coolify_are_other_build_lanes(self):
        self.assertEqual(selector.select([
            "mcp/plasmic-mcp/src/index.ts", "mcp/mantic-mcp/src/index.ts",
            "mcp/coolify-mcp/src/index.ts", "mcp/opik-mcp/access-guard/guard.py",
            "scripts/test_service_build_roots.py"], event_name="push"), [])

    def test_markdown_only_changes_do_not_publish_runtime_images(self):
        for name, (root, _) in selector.SERVICE_ROOTS.items():
            with self.subTest(service=name):
                self.assertEqual(selector.select([
                    root + "/README.md",
                    root + "/docs/release-notes.markdown",
                ], event_name="push"), [])
                self.assertEqual(
                    [x["service"] for x in selector.select([
                        root + "/README.md",
                        root + "/runtime.py",
                    ], event_name="push")], [name])
        self.assertEqual(selector.select([
            "ops/repowise/native-delivery-evidence-2026-11-28.md",
        ], event_name="push"), [])

    def test_control_change_rebuilds_only_exact_remaining_set(self):
        for control in selector.CONTROL_PATHS:
            self.assertEqual({x["service"] for x in selector.select(
                [control], event_name="push")}, set(selector.SERVICE_ROOTS))

    def test_dispatch_is_explicit_and_untrusted_inputs_denied(self):
        for name in selector.SERVICE_ROOTS:
            self.assertEqual(selector.select(
                [], event_name="workflow_dispatch", service=name)[0]["service"],
                name)
        self.assertEqual(len(selector.select(
            [], event_name="workflow_dispatch", service="all")), 2)
        for invalid in ("", "coolify-mcp", "../../etc", "plasmic-mcp",
                        "github-ops-mcp", "multica-mcp", "foo; echo unsafe"):
            with self.assertRaisesRegex(ValueError, "invalid_owned_runtime_service"):
                selector.select([], event_name="workflow_dispatch", service=invalid)
        with self.assertRaisesRegex(ValueError, "untrusted_event"):
            selector.select([], event_name="pull_request")

if __name__ == "__main__":
    unittest.main()
