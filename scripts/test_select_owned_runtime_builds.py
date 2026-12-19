"""Exact source ownership, metadata scoping and negative paths for the Harness runtime images."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
SPEC = importlib.util.spec_from_file_location(
    "owned_selector", ROOT / "scripts/select_owned_runtime_builds.py")
selector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(selector)

WORKFLOW_TEXT = (ROOT / selector.WORKFLOW).read_text(encoding="utf-8")
INVENTORY_TEXT = (ROOT / selector.INVENTORY).read_text(encoding="utf-8")


def services(rows):
    return [row["service"] for row in rows]


def automatic_services():
    """Runtime roots a main push may still publish without manual dispatch."""
    return set(selector.SERVICE_ROOTS) - set(selector.PUSH_PUBLISH_EXCLUDED)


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

    def test_hermes_gateway_push_publication_is_manual_and_pr_only(self):
        # The active Hermes Gateway Coolify application builds natively from
        # Git and no configured consumer uses harness-hermes-gateway (ZARI-605).
        self.assertEqual(set(selector.PUSH_PUBLISH_EXCLUDED),
                         {"hermes-gateway"})
        hermes = selector.SERVICE_ROOTS["hermes-gateway"][0]
        for path in (hermes + "/gateway.py", hermes + "/Dockerfile"):
            self.assertEqual(selector.select([path], event_name="push"), [])
        # PR source/build regression and explicit dispatch recovery stay.
        self.assertEqual(selector.pr_source_targets([hermes + "/gateway.py"]),
                         {"hermes": True, "multica": False})
        self.assertEqual(services(selector.select(
            [], event_name="workflow_dispatch", service="hermes-gateway")),
            ["hermes-gateway"])
        # The PR validation build still includes the root.
        self.assertEqual(services(selector.select(
            [hermes + "/gateway.py"], event_name="push",
            include_push_excluded=True)), ["hermes-gateway"])

    def test_own_path_never_builds_other_runtime(self):
        for name in automatic_services():
            root = selector.SERVICE_ROOTS[name][0]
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
        for name in automatic_services():
            root = selector.SERVICE_ROOTS[name][0]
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

    def test_renamed_and_deleted_source_paths_select_their_roots(self):
        # --no-renames reports a rename as deleted old path + added new path,
        # so a move between two roots still selects both affected images.
        hermes = selector.SERVICE_ROOTS["hermes-gateway"][0]
        repowise = selector.SERVICE_ROOTS["repowise-deployment-publisher-staging"][0]
        # PR validation keeps both roots; automatic main publication keeps
        # only the RepoWise staging publisher.
        self.assertEqual(set(services(selector.select(
            [hermes + "/old.py", repowise + "/new.py"], event_name="push",
            include_push_excluded=True))),
            {"hermes-gateway", "repowise-deployment-publisher-staging"})
        self.assertEqual(services(selector.select(
            [hermes + "/old.py", repowise + "/new.py"], event_name="push")),
            ["repowise-deployment-publisher-staging"])
        self.assertEqual(services(selector.select(
            [repowise + "/removed.py"], event_name="push")),
            ["repowise-deployment-publisher-staging"])

    def test_metadata_only_workflow_and_selector_changes_publish_nothing(self):
        for path in (
            selector.WORKFLOW,
            "scripts/select_owned_runtime_builds.py",
            "scripts/test_select_owned_runtime_builds.py",
            "scripts/mcp_build_recipe.py",
            ".github/workflows/pr-merge-gate.yml",
        ):
            with self.subTest(path=path):
                self.assertEqual(selector.select(
                    [path], event_name="push", shared_recipe_changed=False,
                    inventory_services_changed=set()), [])

    def test_zari400_metadata_only_changed_paths_publish_nothing(self):
        # Exact paths changed by PR #400, whose post-merge run 49940450279
        # republished both untouched runtime images.
        changed = [
            ".github/workflows/owned-runtime-images-ghcr.yml",
            ".github/workflows/pr-merge-gate.yml",
            ".github/workflows/source-build-roots-pr.yml",
            "mcp/github-mcp/BUILD_DELIVERY_E2E.md",
            "ops/repowise/MCP_SOURCE_BUILDS.md",
            "scripts/mcp_build_recipe.py",
            "scripts/pr_build_root_selection.py",
            "scripts/select_mcp_builds.py",
            "scripts/select_owned_runtime_builds.py",
            "scripts/test_mcp_build_contract.py",
            "scripts/test_mcp_build_recipe.py",
            "scripts/test_merge_gate_workflow.py",
            "scripts/test_non_mcp_build_guard.py",
            "scripts/test_pr_build_root_selection.py",
            "scripts/test_product_squash_release.py",
            "scripts/test_select_mcp_builds.py",
            "scripts/test_select_owned_runtime_builds.py",
        ]
        self.assertEqual(selector.select(
            changed, event_name="push", shared_recipe_changed=False,
            inventory_services_changed=set()), [])

    def test_shared_publish_recipe_change_fans_out_to_every_runtime(self):
        automatic = automatic_services()
        self.assertEqual(set(services(selector.select(
            [selector.WORKFLOW], event_name="push",
            shared_recipe_changed=True))), automatic)
        self.assertEqual(selector.select(
            [selector.WORKFLOW], event_name="push",
            shared_recipe_changed=False), [])
        # Missing comparison evidence keeps the safe full-rebuild direction.
        self.assertEqual(set(services(selector.select(
            [selector.WORKFLOW], event_name="push"))), automatic)
        # PR validation still fans out to every registered root.
        self.assertEqual(set(services(selector.select(
            [selector.WORKFLOW], event_name="push",
            shared_recipe_changed=True, include_push_excluded=True))),
            set(selector.SERVICE_ROOTS))

    def test_mixed_metadata_and_source_publishes_only_the_source(self):
        repowise = selector.SERVICE_ROOTS[
            "repowise-deployment-publisher-staging"][0]
        self.assertEqual(services(selector.select(
            [repowise + "/publisher.py", selector.WORKFLOW, selector.INVENTORY],
            event_name="push", shared_recipe_changed=False,
            inventory_services_changed=set())),
            ["repowise-deployment-publisher-staging"])
        # A Hermes source edit in the same push stays unpublished.
        hermes = selector.SERVICE_ROOTS["hermes-gateway"][0]
        self.assertEqual(selector.select(
            [hermes + "/gateway.py", selector.WORKFLOW, selector.INVENTORY],
            event_name="push", shared_recipe_changed=False,
            inventory_services_changed=set()), [])

    def test_inventory_changes_follow_mapping_evidence(self):
        automatic = automatic_services()
        self.assertEqual(selector.select(
            [selector.INVENTORY], event_name="push",
            inventory_services_changed=set()), [])
        # A Hermes mapping change no longer publishes on main push, but the
        # PR validation build and an explicit dispatch still cover it.
        self.assertEqual(selector.select(
            [selector.INVENTORY], event_name="push",
            inventory_services_changed={"hermes-gateway"}), [])
        self.assertEqual(services(selector.select(
            [selector.INVENTORY], event_name="push",
            inventory_services_changed={"hermes-gateway"},
            include_push_excluded=True)), ["hermes-gateway"])
        self.assertEqual(services(selector.select(
            [selector.INVENTORY], event_name="push",
            inventory_services_changed={
                "repowise-deployment-publisher-staging"})),
            ["repowise-deployment-publisher-staging"])
        # Mixed mapping changes publish only the automatic service.
        self.assertEqual(services(selector.select(
            [selector.INVENTORY], event_name="push",
            inventory_services_changed={
                "hermes-gateway", "repowise-deployment-publisher-staging"})),
            ["repowise-deployment-publisher-staging"])
        self.assertEqual(set(services(selector.select(
            [selector.INVENTORY], event_name="push"))), automatic)
        with self.assertRaisesRegex(ValueError, "invalid_inventory_service"):
            selector.select([selector.INVENTORY], event_name="push",
                           inventory_services_changed={"ghost-service"})

    def test_pr_workflow_uses_the_scoped_source_targets(self):
        workflow = (ROOT / selector.WORKFLOW).read_text(encoding="utf-8")
        self.assertIn("from select_owned_runtime_builds import (", workflow)
        self.assertIn("comparison_evidence", workflow)
        self.assertIn("pr_source_targets(", workflow)
        # The old whole-workflow grep rebuilt Hermes and tested Multica for
        # every metadata edit; it must not return.
        self.assertNotIn("grep -Eq", workflow)

    def test_dispatch_is_explicit_and_untrusted_inputs_denied(self):
        for name in selector.SERVICE_ROOTS:
            # Dispatch is explicit: changed paths never override the choice.
            self.assertEqual(selector.select(
                [selector.WORKFLOW, selector.INVENTORY],
                event_name="workflow_dispatch", service=name)[0]["service"],
                name)
        self.assertEqual(len(selector.select(
            [], event_name="workflow_dispatch", service="all")), 2)
        for invalid in ("", "coolify-mcp", "../../etc", "plasmic-mcp",
                        "github-ops-mcp", "multica-mcp", "foo; echo unsafe"):
            with self.assertRaisesRegex(ValueError, "invalid_owned_runtime_service"):
                selector.select([], event_name="workflow_dispatch", service=invalid)
        with self.assertRaisesRegex(ValueError, "untrusted_event"):
            selector.select([], event_name="pull_request")


class PublishRecipeEvidenceTests(unittest.TestCase):
    def test_metadata_only_workflow_edits_are_not_recipe_changes(self):
        edits = (
            WORKFLOW_TEXT.replace(
                "name: Owned Harness runtime OCI images - two source roots",
                "name: Owned Harness runtime OCI images", 1),
            WORKFLOW_TEXT.replace(
                "      - 'ops/repowise/**'\n",
                "      - 'ops/repowise/**'\n      - 'docs/**'\n", 1),
            WORKFLOW_TEXT.replace(
                "          - repowise-deployment-publisher-staging\n",
                "          - repowise-deployment-publisher-staging\n          - other\n", 1),
            WORKFLOW_TEXT.replace(
                "# github-ops-mcp and multica-mcp are Git-backed",
                "# edited comment about Git-backed", 1),
            # The selector and PR source-regression job are not publish inputs.
            WORKFLOW_TEXT.replace(
                "timeout-minutes: 45", "timeout-minutes: 46", 1),
            WORKFLOW_TEXT.replace(
                "fetch-depth: 0\n          persist-credentials: false",
                "fetch-depth: 0\n          persist-credentials: false\n          # edited",
                1),
            # Comments inside the publish job and between top-level settings
            # are metadata as well.
            WORKFLOW_TEXT.replace(
                "    strategy:\n      fail-fast: false",
                "    # publish comment\n    strategy:\n      fail-fast: false", 1),
            WORKFLOW_TEXT.replace(
                "permissions:\n  contents: read\n",
                "permissions:\n  contents: read\n# top-level comment\n", 1),
        )
        for edited in edits:
            with self.subTest(edited=edited[:60]):
                self.assertNotEqual(edited, WORKFLOW_TEXT)
                self.assertFalse(selector.publish_recipe_changed(
                    WORKFLOW_TEXT, edited))

    def test_real_publish_recipe_edits_change_the_classification(self):
        edits = (
            WORKFLOW_TEXT.replace("timeout-minutes: 60", "timeout-minutes: 61", 1),
            WORKFLOW_TEXT.replace("          push: true\n",
                                  "          push: false\n", 1),
            WORKFLOW_TEXT.replace(
                "          tags: ghcr.io/${{ github.repository_owner }}/harness-${{ matrix.service }}:sha-${{ github.sha }}",
                "          tags: ghcr.io/${{ github.repository_owner }}/harness-${{ matrix.service }}:latest",
                1),
            WORKFLOW_TEXT.replace("      max-parallel: 2\n",
                                  "      max-parallel: 3\n", 1),
            # Top-level settings can change how the publish job runs.
            WORKFLOW_TEXT.replace("\npermissions:\n  contents: read\n",
                                  "\npermissions:\n  contents: write\n", 1),
            WORKFLOW_TEXT.replace(
                "\npermissions:\n  contents: read\n",
                "\npermissions:\n  contents: read\nenv:\n  EXTRA: value\n", 1),
            WORKFLOW_TEXT.replace(
                "\npermissions:\n  contents: read\n",
                "\ndefaults:\n  run:\n    shell: bash\n\npermissions:\n  contents: read\n",
                1),
        )
        for edited in edits:
            with self.subTest(edited=edited[:60]):
                self.assertNotEqual(edited, WORKFLOW_TEXT)
                self.assertTrue(selector.publish_recipe_changed(
                    WORKFLOW_TEXT, edited))

    def test_missing_publish_recipe_evidence_fails_closed(self):
        for before in (None, "", "on: push\n"):
            self.assertTrue(selector.publish_recipe_changed(before, WORKFLOW_TEXT))
        self.assertTrue(selector.publish_recipe_changed(WORKFLOW_TEXT, None))
        self.assertFalse(selector.publish_recipe_changed(
            WORKFLOW_TEXT, WORKFLOW_TEXT))

    def test_inline_and_unrecognized_setting_shapes_fail_closed(self):
        block = "\npermissions:\n  contents: read\n"
        cases = (
            # Inline scalar changed.
            ("permissions: write-all", "permissions: read-all"),
            # Flow mappings changed.
            ("env: {FOO: a}", "env: {FOO: b}"),
            ("concurrency: {group: a}", "concurrency: {group: b}"),
            ("defaults: {run: {shell: bash}}", "defaults: {run: {shell: sh}}"),
            # A key line with an inline comment still carries its block.
            ("permissions:  # note\n  contents: read",
             "permissions:  # note\n  contents: write"),
            # Removing an inline setting is a change, not metadata.
            ("permissions: write-all", ""),
            # Block-to-inline shape change.
            ("permissions:\n  contents: read", "permissions: read"),
            # Explicit-key YAML the parser cannot attribute fails closed.
            ("? permissions\n: write-all", "? permissions\n: read-all"),
        )
        for before_value, after_value in cases:
            with self.subTest(before=before_value, after=after_value):
                before = WORKFLOW_TEXT.replace(block, "\n" + before_value + "\n", 1)
                after = WORKFLOW_TEXT.replace(block, "\n" + after_value + "\n", 1)
                self.assertNotEqual(before, after)
                self.assertTrue(selector.publish_recipe_changed(before, after))

    def test_merge_key_cannot_hide_publish_settings(self):
        block = "\npermissions:\n  contents: read\n"
        merged = WORKFLOW_TEXT.replace(
            block, "\nx-base: &base\n  permissions: write-all\n<<: *base\n", 1)
        self.assertNotEqual(merged, WORKFLOW_TEXT)
        self.assertTrue(selector.publish_recipe_changed(WORKFLOW_TEXT, merged))

    def test_unrecognized_continuation_shapes_fail_closed(self):
        block = "\npermissions:\n  contents: read\n"
        cases = (
            # Anchor/alias: the unchanged alias line still reads the anchor,
            # so an anchor value change is a publish input change.
            ("x-env: &shared {FOO: a}\nenv: *shared",
             "x-env: &shared {FOO: b}\nenv: *shared"),
            # Multiline flow mapping whose continuation keys start at column 0.
            ("env: {\nFOO: a\n}", "env: {\nFOO: b\n}"),
            # Block scalar content starting with '#' is data, not a comment.
            ("env:\n  S: |\n    #a", "env:\n  S: |\n    #b"),
        )
        for before_value, after_value in cases:
            with self.subTest(before=before_value, after=after_value):
                before = WORKFLOW_TEXT.replace(block, "\n" + before_value + "\n", 1)
                after = WORKFLOW_TEXT.replace(block, "\n" + after_value + "\n", 1)
                self.assertNotEqual(before, after)
                self.assertTrue(selector.publish_recipe_changed(before, after))

    def test_inline_comment_on_setting_key_is_metadata(self):
        edited = WORKFLOW_TEXT.replace(
            "permissions:\n  contents: read\n",
            "permissions:  # note\n  contents: read\n", 1)
        self.assertNotEqual(edited, WORKFLOW_TEXT)
        self.assertFalse(selector.publish_recipe_changed(WORKFLOW_TEXT, edited))


class InventoryEvidenceTests(unittest.TestCase):
    def test_metadata_only_inventory_edit_changes_no_mapping(self):
        edited = INVENTORY_TEXT.replace(
            "Coolify already uses the owned subdirectory; release remains manual.",
            "Edited reason only.", 1)
        self.assertNotEqual(edited, INVENTORY_TEXT)
        self.assertEqual(selector.inventory_mapping_changes(
            INVENTORY_TEXT, edited), set())

    def test_mapping_edits_select_exactly_the_affected_service(self):
        def edited(service, field, value):
            document = json.loads(INVENTORY_TEXT)
            row = next(r for r in document["resources"] if r["id"] == service)
            row[field] = value
            return json.dumps(document)

        self.assertEqual(selector.inventory_mapping_changes(
            INVENTORY_TEXT, edited("hermes-gateway", "source_root", "integrations/other")),
            {"hermes-gateway"})
        self.assertEqual(selector.inventory_mapping_changes(
            INVENTORY_TEXT, edited("repowise-deployment-publisher-staging",
                                   "build_dockerfile", "ops/repowise/Dockerfile.other")),
            {"repowise-deployment-publisher-staging"})

    def test_missing_or_unreadable_inventory_evidence_fails_closed(self):
        self.assertIsNone(selector.inventory_mapping_changes(None, INVENTORY_TEXT))
        self.assertIsNone(selector.inventory_mapping_changes("{", INVENTORY_TEXT))
        self.assertIsNone(selector.inventory_mapping_changes(
            '{"resources": [{}]}', INVENTORY_TEXT))


class PrSourceTargetTests(unittest.TestCase):
    def test_metadata_only_workflow_edit_runs_no_source_regression(self):
        self.assertEqual(selector.pr_source_targets(
            [selector.WORKFLOW], shared_recipe_changed=False,
            inventory_services_changed=set()),
            {"hermes": False, "multica": False})

    def test_each_service_keeps_its_own_source_checks(self):
        hermes = selector.SERVICE_ROOTS["hermes-gateway"][0]
        multica = selector.NATIVE_GIT_APPS["multica-mcp"]
        self.assertEqual(selector.pr_source_targets([hermes + "/gateway.py"]),
                         {"hermes": True, "multica": False})
        self.assertEqual(selector.pr_source_targets([multica + "/server.ts"]),
                         {"hermes": False, "multica": True})
        # Documentation inside a root is not a source build input.
        self.assertEqual(selector.pr_source_targets([hermes + "/README.md"]),
                         {"hermes": False, "multica": False})

    def test_shared_recipe_change_rebuilds_hermes_but_not_multica(self):
        self.assertEqual(selector.pr_source_targets(
            [selector.WORKFLOW], shared_recipe_changed=True),
            {"hermes": True, "multica": False})
        # Missing evidence fails closed for the Hermes build.
        self.assertEqual(selector.pr_source_targets([selector.WORKFLOW]),
                         {"hermes": True, "multica": False})

    def test_inventory_mapping_change_scopes_hermes(self):
        self.assertEqual(selector.pr_source_targets(
            [selector.INVENTORY], inventory_services_changed=set()),
            {"hermes": False, "multica": False})
        self.assertEqual(selector.pr_source_targets(
            [selector.INVENTORY], inventory_services_changed={"hermes-gateway"}),
            {"hermes": True, "multica": False})


class OwnedRuntimeMainTests(unittest.TestCase):
    def run_main(self, *, event, repo=selector.REPOSITORY,
                 ref="refs/heads/main", event_name="push", service="all"):
        sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, cwd=ROOT).strip()
        with tempfile.TemporaryDirectory() as td:
            event_path = Path(td) / "event.json"
            event_path.write_text(json.dumps(event), encoding="utf-8")
            output_path = Path(td) / "output"
            output_path.touch()
            env = {
                **os.environ,
                "GITHUB_REPOSITORY": repo,
                "GITHUB_REF": ref,
                "GITHUB_SHA": sha,
                "GITHUB_EVENT_NAME": event_name,
                "GITHUB_EVENT_PATH": str(event_path),
                "GITHUB_OUTPUT": str(output_path),
                "INPUT_SERVICE": service,
            }
            proc = subprocess.run(
                [sys.executable,
                 str(ROOT / "scripts/select_owned_runtime_builds.py")],
                cwd=ROOT, env=env, capture_output=True, text=True)
            matrix = None
            for line in output_path.read_text(encoding="utf-8").splitlines():
                if line.startswith("matrix="):
                    matrix = json.loads(line[len("matrix="):])
            return proc, matrix

    def test_first_push_and_missing_base_fail_closed_to_full_rebuild(self):
        # Full rebuild of every service that still has automatic main
        # publication; the manual-only Hermes root stays out of a push.
        expected = automatic_services()
        for before in ("0" * 40, "f" * 40):
            with self.subTest(before=before):
                proc, matrix = self.run_main(event={"before": before})
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual({row["service"] for row in matrix}, expected)

    def test_other_repository_or_ref_is_rejected(self):
        for kwargs in ({"repo": "other/repo"}, {"ref": "refs/heads/feature"}):
            with self.subTest(kwargs=kwargs):
                proc, matrix = self.run_main(event={"before": "0" * 40}, **kwargs)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("untrusted_repository_or_ref", proc.stderr)
                self.assertIsNone(matrix)

    def test_dispatch_is_explicit_and_preserved(self):
        proc, matrix = self.run_main(
            event={}, event_name="workflow_dispatch", service="hermes-gateway")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(services(matrix), ["hermes-gateway"])


if __name__ == "__main__":
    unittest.main()
