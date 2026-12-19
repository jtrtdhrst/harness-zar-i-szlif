"""PR builds must reuse trusted publisher selection and fail closed on unknown MCP roots."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from pr_build_root_selection import select_pr_build_roots
from select_mcp_builds import MCP_BUILD_CONTEXTS, select as select_mcp
from select_owned_runtime_builds import SERVICE_ROOTS, select as select_owned


class PrBuildRootSelectionTests(unittest.TestCase):
    @staticmethod
    def services(rows):
        return [row["service"] for row in rows]

    def test_native_git_application_source_selects_no_oci_build(self):
        # github-ops-mcp and multica-mcp are Coolify Git-backed applications;
        # their OCI publications were retired (ZARI-557) and their own CI owns
        # the PR source tests.
        for path in ("mcp/multica-mcp/Dockerfile", "mcp/github-mcp/server.mjs"):
            with self.subTest(path=path):
                self.assertEqual(select_pr_build_roots([path]), [])

    def test_unknown_mcp_source_root_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "unclassified_mcp_source_root"):
            select_pr_build_roots(["mcp/unregistered-fixture-mcp/server.py"])

    def test_mcp_root_metadata_is_classified_without_building(self):
        # mcp/README.md is catalog metadata directly under mcp/, not a service
        # root: it must be accepted and select no image. The allowlist is
        # explicit, so another mcp/<name> file still fails closed.
        self.assertEqual(select_pr_build_roots(["mcp/README.md"]), [])
        self.assertEqual(select_pr_build_roots(
            ["mcp/README.md", "docs/README.md"]), [])
        with self.assertRaisesRegex(ValueError, "unclassified_mcp_source_root:mcp/OTHER.md"):
            select_pr_build_roots(["mcp/OTHER.md"])

    def test_retired_qdrant_mcp_source_stays_non_building(self):
        self.assertEqual(select_pr_build_roots(["mcp/qdrant-mcp/server.py"]), [])

    def test_coolify_mcp_source_is_known_but_not_shared_built(self):
        # coolify-mcp-ci.yml owns this service's live /coolify-mcp image.
        # Touching its source or docs must not be rejected as unclassified and
        # must not select the shared harness-coolify-mcp build.
        self.assertNotIn("coolify-mcp", MCP_BUILD_CONTEXTS)
        self.assertEqual(select_pr_build_roots([
            "mcp/coolify-mcp/BUILD_DELIVERY_E2E.md",
            "mcp/coolify-mcp/src/http.ts",
        ]), [])

    def test_unrelated_and_owned_markdown_only_changes_select_no_images(self):
        self.assertEqual(select_pr_build_roots([
            "docs/README.md",
            "mcp/multica-mcp/README.md",
            "ops/harness/INSTALL-RUNBOOK.md",
        ]), [])

    def test_renamed_source_paths_select_both_old_and_new_roots(self):
        # --no-renames reports a rename/delete as old+new path changes, so both
        # affected source roots must still be built.
        selected = select_pr_build_roots([
            "mcp/plasmic-mcp/src/old-index.ts",
            "mcp/playwright-mcp/idle-proxy.cjs",
        ])
        self.assertEqual(self.services(selected), ["plasmic-mcp", "playwright-mcp"])

    def test_shared_selector_and_inventory_controls_match_publisher_sets(self):
        fixtures = (
            # Selector edits and metadata-only workflow edits are not build
            # inputs; only an actual recipe diff fans out (tested separately).
            ("scripts/select_mcp_builds.py", set()),
            (".github/workflows/mcp-images-ghcr.yml", set()),
            # Missing owned comparison evidence keeps the full-rebuild direction.
            ("ops/service-build-roots.json", set(SERVICE_ROOTS)),
            ("scripts/select_owned_runtime_builds.py", set()),
            (".github/workflows/owned-runtime-images-ghcr.yml", set(SERVICE_ROOTS)),
        )
        for path, expected in fixtures:
            with self.subTest(path=path):
                self.assertEqual(set(self.services(select_pr_build_roots([path]))), expected)

    def test_owned_metadata_changes_select_nothing_with_comparison_evidence(self):
        workflow = ".github/workflows/owned-runtime-images-ghcr.yml"
        self.assertEqual(select_pr_build_roots(
            [workflow], shared_owned_recipe_changed=False,
            owned_inventory_services_changed=set()), [])
        self.assertEqual(set(self.services(select_pr_build_roots(
            [workflow], shared_owned_recipe_changed=True))), set(SERVICE_ROOTS))
        self.assertEqual(select_pr_build_roots(
            ["ops/service-build-roots.json"],
            owned_inventory_services_changed=set()), [])
        self.assertEqual(self.services(select_pr_build_roots(
            ["ops/service-build-roots.json"],
            owned_inventory_services_changed={"hermes-gateway"})),
            ["hermes-gateway"])

    def test_mcp_recipe_change_fans_out_only_when_recipe_really_changed(self):
        workflow = ".github/workflows/mcp-images-ghcr.yml"
        self.assertEqual(set(self.services(select_pr_build_roots(
            [workflow], shared_mcp_recipe_changed=True))), set(MCP_BUILD_CONTEXTS))
        self.assertEqual(select_pr_build_roots(
            [workflow], shared_mcp_recipe_changed=False), [])

    def test_policy_and_host_consumer_changes_do_not_build_oci_images(self):
        paths = [
            "ops/release-lanes.json",
            "scripts/check-release-lanes.py",
            "scripts/harness_release_admission.py",
            "scripts/test_harness_release_admission.py",
        ]
        self.assertEqual(select_pr_build_roots(paths), [])

        workflow = (ROOT / ".github/workflows/pr-merge-gate.yml").read_text(encoding="utf-8")
        checker = (ROOT / "scripts/check-release-lanes.py").read_text(encoding="utf-8")
        self.assertIn("python3 scripts/check-release-lanes.py --self-test", workflow)
        self.assertIn('"test_harness_release_admission.py"', checker)

    def test_required_pr_matrix_calls_the_canonical_shared_selector(self):
        workflow = (ROOT / ".github/workflows/pr-merge-gate.yml").read_text(encoding="utf-8")
        self.assertIn("from pr_build_root_selection import select_pr_build_roots", workflow)
        self.assertIn("matrix=select_pr_build_roots(", workflow)
        self.assertIn("shared_mcp_recipe_changed=shared_recipe_changed", workflow)
        self.assertIn("shared_owned_recipe_changed=shared_owned_recipe_changed", workflow)
        self.assertIn("owned_inventory_services_changed=owned_inventory_services_changed", workflow)
        self.assertIn("from mcp_build_recipe import WORKFLOW as MCP_IMAGES_WORKFLOW, recipe_changed", workflow)
        self.assertIn("comparison_evidence('HEAD^1', changed)", workflow)

    def test_pr_matrix_is_exact_union_of_trusted_publisher_selectors(self):
        fixtures = (
            ["mcp/multica-mcp/Dockerfile"],
            ["scripts/select_mcp_builds.py"],
            [".github/workflows/mcp-images-ghcr.yml"],
            ["ops/service-build-roots.json"],
            ["mcp/multica-mcp/Dockerfile", "mcp/github-mcp/Dockerfile"],
            ["docs/README.md", "ops/release-lanes.json"],
        )
        for paths in fixtures:
            with self.subTest(paths=paths):
                expected = (
                    select_mcp(paths, event_name="push")
                    + select_owned(paths, event_name="push")
                )
                expected = sorted(expected, key=lambda row: row["service"])
                self.assertEqual(select_pr_build_roots(paths), expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
