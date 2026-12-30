"""PR builds must reuse trusted publisher selection and classify every MCP root."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import pr_build_root_selection as pr_roots
import native_watch_paths as watch_contract
from pr_build_root_selection import classify_mcp_root, select_pr_build_roots
from select_mcp_builds import MCP_BUILD_CONTEXTS, select as select_mcp
from select_owned_runtime_builds import SERVICE_ROOTS, select as select_owned


class PrBuildRootSelectionTests(unittest.TestCase):
    @staticmethod
    def services(rows):
        return [row["service"] for row in rows]

    def test_native_git_application_source_selects_no_oci_build(self):
        # multica-mcp is a Coolify Git-backed application;
        # their OCI publications were retired (ZARI-557) and their own CI owns
        # the PR source tests.
        for path in ("mcp/multica-mcp/Dockerfile",):
            with self.subTest(path=path):
                self.assertEqual(select_pr_build_roots([path]), [])

    def test_retired_root_deletions_select_no_build_and_reintroduction_fails(self):
        self.assertEqual(select_pr_build_roots(["mcp/github-mcp/server.mjs"]), [])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "mcp" / "github-mcp").mkdir(parents=True)
            with mock.patch.object(pr_roots, "ROOT", root):
                with self.assertRaisesRegex(ValueError, "retired_mcp_source_present"):
                    select_pr_build_roots(["mcp/github-mcp/server.mjs"])

    def test_unregistered_root_fails_closed_even_with_canonical_dockerfile(self):
        # A hosted PR-only build with no main trigger, selector entry or native
        # Coolify target would silently deliver nothing. Registration is
        # required first; no Dockerfile alone may pass the gate.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "mcp" / "brand-new-mcp").mkdir(parents=True)
            (root / "mcp" / "brand-new-mcp" / "Dockerfile").write_text("FROM scratch\n")
            with mock.patch.object(pr_roots, "ROOT", root):
                with self.assertRaisesRegex(
                        ValueError,
                        "unregistered_mcp_source_root:mcp/brand-new-mcp"):
                    select_pr_build_roots([
                        "mcp/brand-new-mcp/Dockerfile",
                        "mcp/brand-new-mcp/server.py",
                    ])
        # And the main event still has no route for it.
        self.assertEqual(select_mcp(
            ["mcp/brand-new-mcp/Dockerfile"], event_name="push"), [])

    def test_registered_source_without_production_route_fails_closed(self):
        # Registration in ops/service-build-roots.json without exactly one
        # automatic publisher is not a delivered MCP: no PR-only pass.
        with mock.patch.dict(pr_roots.REGISTERED_MCP_SOURCES,
                             {"mcp/registered-only-mcp": "Dockerfile"}):
            self.assertEqual(pr_roots.production_routes("mcp/registered-only-mcp"),
                             set())
            with self.assertRaisesRegex(
                    ValueError,
                    "mcp_root_without_production_route:mcp/registered-only-mcp"):
                select_pr_build_roots(["mcp/registered-only-mcp/server.py"])

    def test_mcp_root_classifications_are_explicit(self):
        self.assertEqual(classify_mcp_root("mcp/hindsight-mcp"), "shared-oci-publisher")
        self.assertEqual(classify_mcp_root("mcp/github-mcp"), "retired")
        self.assertEqual(classify_mcp_root("mcp/comfy-mcp"), "native-git-application")
        self.assertEqual(classify_mcp_root("mcp/coolify-mcp"), "native-git-application")
        self.assertEqual(classify_mcp_root("mcp/qdrant-mcp"), "retired")
        self.assertEqual(classify_mcp_root("mcp/harness-scoped-mcp"), "host-installed-operator")
        self.assertEqual(classify_mcp_root("mcp/unregistered-fixture-mcp"),
                         "unregistered")
        for invalid in ("", "mcp", "other/root", "mcp/a/b"):
            with self.subTest(root=invalid):
                with self.assertRaisesRegex(ValueError, "invalid_mcp_source_root"):
                    classify_mcp_root(invalid)

    def test_host_installed_operator_root_is_registered_without_a_build(self):
        # A root-operated stdio MCP has no image and no Coolify resource. It is
        # still registered explicitly, and it must never select a Docker build.
        self.assertEqual(select_pr_build_roots([
            "mcp/harness-scoped-mcp/harness_scoped_mcp.py",
            "mcp/harness-scoped-mcp/tests/test_harness_scoped_mcp.py",
            ".github/workflows/harness-scoped-mcp-ci.yml",
        ]), [])

    def test_native_git_state_wins_for_a_root_in_both_sets(self):
        # Opik is in MCP_BUILD_CONTEXTS and in native_git_migrations. The
        # classification must report its production route (native Git), not
        # the shared OCI publisher it is excluded from on main.
        self.assertIn("mcp/opik-mcp", set(MCP_BUILD_CONTEXTS.values()))
        self.assertIn("opik-mcp", pr_roots.NATIVE_GIT_MCP_SERVICES)
        self.assertEqual(classify_mcp_root("mcp/opik-mcp"),
                         "native-git-application")
        self.assertEqual(pr_roots.production_routes("mcp/opik-mcp"),
                         {"coolify-native"})

    def test_registered_native_mcp_gets_pr_validation_build_from_inventory(self):
        # A native Git MCP registered in the release manifest and the source
        # inventory, but absent from MCP_BUILD_CONTEXTS, must still have its
        # Dockerfile validated on the hosted PR runner. Inventory is the only
        # source of the context/Dockerfile; the native target stays the one
        # production route.
        with mock.patch.object(pr_roots, "NATIVE_GIT_MCP_SERVICES",
                               {"synthetic-native-mcp"}), \
             mock.patch.dict(pr_roots.REGISTERED_MCP_SOURCES,
                             {"mcp/synthetic-native-mcp": "backend/Dockerfile"}):
            self.assertEqual(
                pr_roots.classify_mcp_root("mcp/synthetic-native-mcp"),
                "native-git-application")
            self.assertEqual(
                pr_roots.production_routes("mcp/synthetic-native-mcp"),
                {"coolify-native"})
            selected = select_pr_build_roots(
                ["mcp/synthetic-native-mcp/backend/main.py"])
        self.assertEqual(selected, [{
            "service": "synthetic-native-mcp",
            "directory": "mcp/synthetic-native-mcp",
            "dockerfile": "backend/Dockerfile",
        }])

    def test_native_target_registration_matches_main_source_trigger(self):
        # The Coolify Git target watched path must be the registered source
        # root, and the inventory must map the same Dockerfile: one native
        # main route, no phantom root and no second publisher.
        manifest = json.loads(
            (ROOT / "ops" / "release-lanes.json").read_text(encoding="utf-8"))
        for row in manifest["native_git_migrations"]:
            with self.subTest(service=row["service"]):
                self.assertEqual(row["source_root"], "mcp/" + row["service"])
                watch_contract.validate_app(row["service"], row["watch_paths"])
                self.assertIn(row["source_root"], pr_roots.REGISTERED_MCP_SOURCES)
                self.assertEqual(
                    row["source_root"] + "/" +
                    pr_roots.REGISTERED_MCP_SOURCES[row["source_root"]],
                    row["build_dockerfile"])
                self.assertEqual(pr_roots.production_routes(row["source_root"]),
                                 {"coolify-native"})

    def test_every_registered_mcp_root_has_exactly_one_production_route(self):
        # Main-event coverage, not only the PR event: every registered source
        # is reachable by exactly one automatic production publisher.
        self.assertTrue(pr_roots.REGISTERED_MCP_SOURCES)
        for root in sorted(pr_roots.REGISTERED_MCP_SOURCES):
            with self.subTest(root=root):
                routes = pr_roots.production_routes(root)
                self.assertEqual(len(routes), 1, routes)
        self.assertEqual(pr_roots.production_routes("mcp/hindsight-mcp"),
                         {"shared-oci-main"})

    def test_mcp_root_metadata_is_classified_without_building(self):
        # mcp/README.md is catalog metadata directly under mcp/, not a service
        # root: it must be accepted and select no image. The allowlist is
        # explicit, so another mcp/<name> file still fails closed.
        self.assertEqual(select_pr_build_roots(["mcp/README.md"]), [])
        self.assertEqual(select_pr_build_roots(
            ["mcp/README.md", "docs/README.md"]), [])
        with self.assertRaisesRegex(ValueError, "unregistered_mcp_source_root:mcp/OTHER.md"):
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
            ["mcp/multica-mcp/Dockerfile"],
            ["docs/README.md", "ops/release-lanes.json"],
        )
        for paths in fixtures:
            with self.subTest(paths=paths):
                expected = (
                    select_mcp(paths, event_name="push")
                    # PR validation builds every affected owned root, including
                    # services excluded from automatic main publication.
                    + select_owned(paths, event_name="push",
                                   include_push_excluded=True)
                )
                expected = sorted(expected, key=lambda row: row["service"])
                self.assertEqual(select_pr_build_roots(paths), expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
