"""Regression tests for main-only, source-scoped automatic MCP artifact builds."""
from pathlib import Path
import unittest
import yaml
import select_mcp_builds as images


class McpBuildSelectionTests(unittest.TestCase):
    def test_single_mcp_path_selects_only_its_image(self):
        self.assertEqual(images.select(
            ["docs/README.md", "mcp/hindsight-mcp/src/server.ts"],
            event_name="push"),
            [{"service": "hindsight-mcp", "directory": "mcp/hindsight-mcp", "dockerfile": "Dockerfile"}])

    def test_unrelated_or_held_external_paths_never_trigger_builds(self):
        self.assertEqual(images.select(
            ["ops/repowise/Dockerfile.publisher", "docs/old-not-source.txt",
             "paperclip-mcp/Dockerfile", "comfy/engine/Dockerfile"],
            event_name="push"), [])

    def test_rename_or_delete_paths_still_select_changed_service(self):
        # --no-renames reports renames/deletes as path changes; prefix selection
        # must still rebuild the affected service.
        self.assertEqual(images.select(
            ["mcp/hindsight-mcp/old-name.mjs"],
            event_name="push"),
            [{"service": "hindsight-mcp", "directory": "mcp/hindsight-mcp",
              "dockerfile": "Dockerfile"}])

    def test_comfy_mcp_canonical_source_is_native_excluded_but_dispatchable(self):
        # ComfyUI MCP now has a native Git-backed Coolify application, so the
        # shared OCI publisher must not run automatically on main. Explicit
        # rollback recovery and PR validation still build the same root.
        selected = images.select(["mcp/comfy-mcp/output-image-refs.js"], event_name="push")
        self.assertEqual(selected, [])
        self.assertEqual(images.select(["mcp/comfy-mcp/output-image-refs.js"],
                                       event_name="push", include_migrated=True),
                         [{"service":"comfy-mcp","directory":"mcp/comfy-mcp","dockerfile":"Dockerfile"}])
        self.assertEqual(images.EXPECTED_REPOSITORY,"jtrtdhrst/harness-zar-i-szlif")

    def test_independent_mcp_build_paths(self):
        selected = images.select(["mcp/hindsight-mcp/README.md"], event_name="push")
        self.assertEqual([item["service"] for item in selected], ["hindsight-mcp"])
        # Opik runs on a native Git-backed Coolify application: its main push
        # must not publish a second OCI image from this workflow.
        self.assertEqual(images.select(["mcp/opik-mcp/backend/main.py"],
                                       event_name="push"), [])

    def test_coolify_mcp_has_exactly_one_publisher(self):
        # The live Coolify service and rollback use the /coolify-mcp namespace
        # owned by coolify-mcp-ci.yml. The shared workflow must not publish a
        # second, differently named harness-coolify-mcp image.
        self.assertNotIn("coolify-mcp", images.MCP_BUILD_CONTEXTS)
        self.assertEqual(
            images.select(["mcp/coolify-mcp/src/http.ts"], event_name="push"), [])
        workflow = (Path(__file__).resolve().parent.parent /
                    ".github" / "workflows" / "mcp-images-ghcr.yml"
                    ).read_text(encoding="utf8")
        self.assertNotIn("mcp/coolify-mcp/**", workflow)
        self.assertNotIn("- coolify-mcp\n", workflow)

    def test_retired_qdrant_mcp_cannot_rebuild(self):
        self.assertNotIn("qdrant-mcp",images.MCP_BUILD_CONTEXTS)
        self.assertEqual(images.select(["mcp/qdrant-mcp/server.py"],event_name="push"),[])

    def test_unregistered_mcp_cannot_rebuild(self):
        self.assertNotIn("unregistered-fixture-mcp",images.MCP_BUILD_CONTEXTS)
        self.assertEqual(images.select(["mcp/unregistered-fixture-mcp/server.py"],event_name="push"),[])
        with self.assertRaisesRegex(ValueError,"invalid_manually_selected_service"):
            images.select([],event_name="workflow_dispatch",manual_service="unregistered-fixture-mcp")

    def test_consecutive_pushes_do_not_lose_other_service_builds(self):
        # Every separate push must remain queued, even if an earlier build runs.
        # GitHub workflow-level concurrency has only one replaceable pending slot.
        from pathlib import Path
        workflow = (Path(__file__).resolve().parent.parent /
                    ".github" / "workflows" / "mcp-images-ghcr.yml"
                    ).read_text(encoding="utf8")
        self.assertNotIn("\nconcurrency:", workflow)
        first = images.select(["mcp/hindsight-mcp/src/server.ts"], event_name="push")
        second = images.select([], event_name="workflow_dispatch",
                               manual_service="opik-mcp")
        self.assertEqual([item["service"] for item in first], ["hindsight-mcp"])
        self.assertEqual([item["service"] for item in second], ["opik-mcp"])
        self.assertNotEqual(first, second)

    def test_shared_recipe_change_rebuilds_only_active_consumers(self):
        # The build-and-push job is shared by every still-active OCI consumer.
        # Migrated native Git services are excluded automatically, but an
        # explicit dispatch still covers the full allowlist for rollback.
        active = set(images.MCP_BUILD_CONTEXTS) - images.NATIVE_GIT_MIGRATED
        selected = images.select(
            [".github/workflows/mcp-images-ghcr.yml"],
            event_name="push", shared_recipe_changed=True)
        self.assertEqual({item["service"] for item in selected}, active)
        self.assertEqual(len(selected), len(active))
        # A service-root change shipped alongside a recipe change still
        # rebuilds the full active set because the shared builder changed.
        selected_with_root = images.select(
            [".github/workflows/mcp-images-ghcr.yml",
             "mcp/opik-mcp/backend/main.py"],
            event_name="push", shared_recipe_changed=True)
        self.assertEqual({item["service"] for item in selected_with_root}, active)
        dispatched = images.select([], event_name="workflow_dispatch",
                                    manual_service="all")
        self.assertEqual({item["service"] for item in dispatched},
                         set(images.MCP_BUILD_CONTEXTS))

    def test_metadata_only_workflow_and_selector_changes_rebuild_nothing(self):
        # ZARI-554 regression: editing only trigger paths/options or the
        # selector launched nine unrelated publications and exhausted the
        # self-hosted runner disk. Neither is a build input.
        for path in (".github/workflows/mcp-images-ghcr.yml",
                     "scripts/select_mcp_builds.py"):
            with self.subTest(path=path):
                self.assertEqual(images.select(
                    [path], event_name="push",
                    shared_recipe_changed=False), [])

    def test_unrelated_workflow_or_file_changes_do_not_fan_out(self):
        # Only the shared MCP build workflow/selector are build inputs; unrelated
        # workflows and non-MCP files must not trigger MCP image builds.
        self.assertEqual(images.select(
            [".github/workflows/coolify-mcp-ci.yml",
             ".github/workflows/hermes-gateway-image.yml",
             "docs/README.md",
             "ops/release-lanes.json"],
            event_name="push"), [])

    def test_selection_logic_change_alone_builds_nothing(self):
        # Selector edits are validated by the PR baseline unit tests; they must
        # not republish every image. A following source change still selects
        # its affected service.
        self.assertEqual(images.select(
            ["scripts/select_mcp_builds.py"], event_name="push"), [])
        self.assertEqual({x["service"] for x in images.select(
            ["mcp/hindsight-mcp/src/server.ts"], event_name="push")},
            {"hindsight-mcp"})
        self.assertEqual({x["service"] for x in images.select(
            ["mcp/plasmic-mcp/src/index.ts"], event_name="push")}, set())

    def test_migrated_native_git_services_are_not_automatically_published(self):
        # Coolify builds these from Git after the native cutover; the shared OCI
        # publisher has no active main-push consumer for them.
        self.assertEqual(images.NATIVE_GIT_MIGRATED,
                         {"comfy-mcp", "emailens-mcp", "mantic-mcp", "opik-mcp",
                          "plasmic-mcp", "playwright-mcp", "supabase-mcp",
                          "ubuntu-mcp"})
        for service in sorted(images.NATIVE_GIT_MIGRATED):
            with self.subTest(service=service):
                root = images.MCP_BUILD_CONTEXTS[service]
                self.assertEqual(images.select([root + "/src/index.ts"],
                                               event_name="push"), [])
                # Explicit rollback recovery and PR validation still build it.
                self.assertEqual([x["service"] for x in images.select(
                    [], event_name="workflow_dispatch", manual_service=service)],
                    [service])
                self.assertEqual([x["service"] for x in images.select(
                    [root + "/src/index.ts"], event_name="push",
                    include_migrated=True)], [service])
        from pr_build_root_selection import select_pr_build_roots
        for service in sorted(images.NATIVE_GIT_MIGRATED):
            root = images.MCP_BUILD_CONTEXTS[service]
            with self.subTest(pr_validation=service):
                selected = select_pr_build_roots([root + "/Dockerfile"])
                self.assertIn(service, [row["service"] for row in selected])

    def test_workflow_push_paths_match_the_publisher_allowlist(self):
        # The trigger paths and the selector are separate hand-maintained
        # lists. A service added to one alone would silently lose its main
        # build, so every publisher root must have exactly its push path and
        # no other MCP path may be present.
        workflow = (Path(__file__).resolve().parent.parent /
                    ".github" / "workflows" / "mcp-images-ghcr.yml"
                    ).read_text(encoding="utf8")
        document = yaml.safe_load(workflow)
        triggers = document.get("on") or document.get(True)
        paths = triggers["push"]["paths"]
        self.assertEqual({path for path in paths if path.startswith("mcp/")},
                         {root + "/**" for root in images.MCP_BUILD_CONTEXTS.values()})

    def test_native_migration_exclusions_match_the_release_manifest(self):
        # ops/release-lanes.json is the recorded cutover source of truth. Any
        # MCP with a shared OCI publisher that migrated there must be excluded
        # from automatic main publication; a hand-maintained set that drifts
        # (Opik was omitted) republishes a duplicate image next to Coolify.
        import json
        manifest = json.loads(
            (Path(__file__).resolve().parent.parent / "ops" /
             "release-lanes.json").read_text(encoding="utf8"))
        migrated = {row["service"] for row in manifest["native_git_migrations"]}
        self.assertEqual(images.NATIVE_GIT_MIGRATED,
                         migrated & set(images.MCP_BUILD_CONTEXTS))
        self.assertIn("opik-mcp", images.NATIVE_GIT_MIGRATED)

    def test_manual_dispatch_accepts_exact_allowlist(self):
        for service in images.MCP_BUILD_CONTEXTS:
            self.assertEqual(images.select([], event_name="workflow_dispatch",
                manual_service=service),
                [{"service": service, "directory": images.MCP_BUILD_CONTEXTS[service],
                  "dockerfile": ("Dockerfile.http" if service == "mantic-mcp" else
                                 "backend/Dockerfile" if service == "opik-mcp" else "Dockerfile")}])
        self.assertEqual(len(images.select([], event_name="workflow_dispatch",
                                           manual_service="all")), 9)

    def test_rejects_injected_service_and_untrusted_events(self):
        for candidate in ("../../etc", "ops", "mcp-all; touch /tmp/unsafe",
                          "not-a-service", "coolify-mcp", ""):
            with self.subTest(service=candidate):
                with self.assertRaisesRegex(ValueError,
                                            "invalid_manually_selected_service"):
                    images.select([], event_name="workflow_dispatch",
                                  manual_service=candidate)
        with self.assertRaisesRegex(ValueError, "untrusted_event"):
            images.select([], event_name="pull_request")

    def test_mantic_artifact_is_production_http_bridge_not_stdio(self):
        mantic = images.select([], event_name="workflow_dispatch",
                               manual_service="mantic-mcp")[0]
        self.assertEqual(mantic["dockerfile"], "Dockerfile.http")
        from pathlib import Path
        path = Path(__file__).resolve().parent.parent / mantic["directory"] / mantic["dockerfile"]
        source = path.read_text(encoding="utf8")
        self.assertIn('EXPOSE 8090', source)
        self.assertIn('ENTRYPOINT ["node", "/app/bridge/bridge.mjs"]', source)
        workflow = (Path(__file__).resolve().parent.parent /
                    ".github" / "workflows" / "mcp-images-ghcr.yml").read_text(encoding="utf8")
        self.assertIn("matrix.dockerfile", workflow)
        self.assertIn('test -f "$BUILD_ROOT/$DOCKERFILE"', workflow)

    def test_allowlist_has_real_dockerfiles(self):
        from pathlib import Path
        repo = Path(__file__).resolve().parent.parent
        for service, directory in images.MCP_BUILD_CONTEXTS.items():
            with self.subTest(service=service):
                self.assertTrue((repo / directory /
                                 ("Dockerfile.http" if service == "mantic-mcp" else "backend/Dockerfile" if service == "opik-mcp" else "Dockerfile")).is_file())


if __name__ == "__main__":
    unittest.main()
