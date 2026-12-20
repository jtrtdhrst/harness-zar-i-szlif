"""Focused regressions for the reviewed native Coolify watch-path contract.

Structural only: the installed matcher semantics are ported from Coolify
4.7.5 source, and the audit classifies the tracked files of every owned Harness
Git application. This suite never calls Coolify, GitHub or Docker and does not
attest live settings.
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import native_watch_paths as watch  # noqa: E402

MANIFEST = ROOT / "ops" / "release-lanes.json"
OWNED_SERVICES = {
    "github-ops-mcp", "hermes-gateway", "multica-mcp",
    "emailens-mcp", "plasmic-mcp", "supabase-mcp", "ubuntu-mcp",
    "mantic-mcp", "playwright-mcp", "coolify-mcp", "comfy-mcp", "opik-mcp",
}


def manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def manifest_entries(data):
    entries = {}
    for lane in data["lanes"]:
        entries[lane["id"]] = lane
    for resource in data["other_resources"]:
        entries[resource["id"]] = resource
    for migration in data["native_git_migrations"]:
        entries[migration["service"]] = migration
    return entries


class NativeMatcherParityTests(unittest.TestCase):
    """Vectors derived from the exact Coolify 4.7.5 PHP implementation."""

    def assertMatches(self, pattern, yes=(), no=()):
        for path in yes:
            with self.subTest(pattern=pattern, path=path, expected=True):
                self.assertTrue(watch.glob_match(pattern, path))
        for path in no:
            with self.subTest(pattern=pattern, path=path, expected=False):
                self.assertFalse(watch.glob_match(pattern, path))

    def test_double_star_crosses_directories(self):
        self.assertMatches("mcp/foo/**",
                           yes=["mcp/foo/README.md", "mcp/foo/src/a/b.ts",
                                "mcp/foo/.dockerignore"],
                           no=["mcp/foo", "mcp/foobar/x", "mcp/other/foo/x",
                               "x/mcp/foo/a"])

    def test_single_star_never_crosses_a_slash(self):
        self.assertMatches("mcp/foo/*",
                           yes=["mcp/foo/README.md", "mcp/foo/Dockerfile"],
                           no=["mcp/foo/src/a.ts", "mcp/foo/a/b"])
        self.assertMatches("mcp/*/Dockerfile",
                           yes=["mcp/foo/Dockerfile", "mcp/bar/Dockerfile"],
                           no=["mcp/foo/backend/Dockerfile"])

    def test_double_star_slash_matches_zero_or_more_directories(self):
        self.assertMatches("mcp/foo/**/*.md",
                           yes=["mcp/foo/README.md", "mcp/foo/a/README.md",
                                "mcp/foo/a/b/README.md"],
                           no=["mcp/foo/README.txt", "mcp/foo/a.ts"])

    def test_question_mark_and_character_classes(self):
        self.assertMatches("mcp/foo/?.mjs", yes=["mcp/foo/a.mjs"],
                           no=["mcp/foo/ab.mjs", "mcp/foo/a/b.mjs"])
        self.assertMatches("mcp/foo/[ab].mjs", yes=["mcp/foo/a.mjs", "mcp/foo/b.mjs"],
                           no=["mcp/foo/c.mjs"])
        self.assertMatches("mcp/foo/[!ab].mjs", yes=["mcp/foo/c.mjs"],
                           no=["mcp/foo/a.mjs"])

    def test_patterns_are_anchored(self):
        self.assertMatches("mcp/foo", yes=["mcp/foo"],
                           no=["mcp/foo/bar", "x/mcp/foo"])

    def test_last_matching_pattern_wins(self):
        patterns = ["mcp/foo/**", "!mcp/foo/README.md"]
        self.assertEqual(watch.match_paths(["mcp/foo/README.md", "mcp/foo/src/a.ts"],
                                           patterns), ["mcp/foo/src/a.ts"])
        reversed_patterns = ["!mcp/foo/README.md", "mcp/foo/**"]
        self.assertEqual(watch.match_paths(["mcp/foo/README.md"], reversed_patterns),
                         ["mcp/foo/README.md"])

    def test_exclusion_only_list_includes_everything_else(self):
        self.assertEqual(watch.match_paths(["mcp/foo/README.md", "mcp/foo/a.ts"],
                                           ["!mcp/foo/README.md"]), ["mcp/foo/a.ts"])

    def test_exact_pattern_narrowing_does_not_match_siblings(self):
        patterns = ["mcp/foo/**", "!mcp/foo/Dockerfile"]
        self.assertEqual(watch.match_paths(["mcp/foo/Dockerfile",
                                            "mcp/foo/Dockerfile.http"], patterns),
                         ["mcp/foo/Dockerfile.http"])


class ChangedFilesModelTests(unittest.TestCase):
    def test_rename_contributes_both_names(self):
        self.assertEqual(
            watch.github_compare_changed_files(
                ["mcp/foo/new.mjs", "mcp/foo/keep.mjs"],
                ["mcp/foo/old.mjs"]),
            ["mcp/foo/new.mjs", "mcp/foo/keep.mjs", "mcp/foo/old.mjs"])

    def test_compare_cap_is_unknown(self):
        files = [f"mcp/foo/f{i}" for i in range(watch.GITHUB_COMPARE_FILE_LIMIT)]
        self.assertIsNone(watch.github_compare_changed_files(files))

    def test_unknown_files_deploy_and_blank_watch_paths_deploy(self):
        patterns = ["mcp/foo/**", "!mcp/foo/README.md"]
        self.assertTrue(watch.webhook_should_deploy(None, patterns))
        self.assertTrue(watch.webhook_should_deploy(["anything"], None))
        self.assertTrue(watch.webhook_should_deploy(["anything"], []))

    def test_commit_fallback_collects_added_removed_modified(self):
        commits = [{"added": ["a"], "removed": ["b"], "modified": ["c", "a"]},
                   {"added": ["d"]}]
        self.assertEqual(watch.commit_list_changed_files(commits),
                         ["a", "b", "c", "d"])


class NativeWatchContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = manifest()
        cls.entries = manifest_entries(cls.data)
        cls.contracts = watch.application_contracts()

    def test_exactly_the_twelve_owned_git_applications_are_audited(self):
        self.assertEqual(set(self.contracts), OWNED_SERVICES)
        for service, app in self.contracts.items():
            with self.subTest(service=service):
                entry = self.entries[service]
                self.assertEqual(app["uuid"],
                                 entry.get("coolify_uuid") or entry.get("production_coolify_uuid"))
                self.assertEqual(app["root"], entry["source_root"])
                self.assertTrue(entry["watch_paths"])

    def test_manifest_patterns_are_the_reviewed_narrowed_contract(self):
        for service in sorted(OWNED_SERVICES):
            with self.subTest(service=service):
                watch.validate_app(service, self.entries[service]["watch_paths"])

    def test_manifest_patterns_are_exactly_root_plus_audited_non_inputs(self):
        for service, app in self.contracts.items():
            with self.subTest(service=service):
                self.assertEqual(self.entries[service]["watch_paths"],
                                 watch.expected_watch_paths(service))
                self.assertTrue(all(pattern.startswith("!")
                                    for pattern in watch.expected_watch_paths(service)[1:]))

    def test_every_tracked_file_is_classified_exactly_once(self):
        watch.validate_audit_patterns()
        for service in sorted(OWNED_SERVICES):
            with self.subTest(service=service):
                classification = watch.classify_files(service)
                self.assertTrue(classification)
                self.assertNotIn(None, classification.values())
                self.assertNotIn("ambiguous", classification.values())

    def test_positive_build_inputs_and_negative_non_inputs(self):
        for service, app in self.contracts.items():
            patterns = self.entries[service]["watch_paths"]
            root = app["root"].rstrip("/")
            classification = watch.classify_files(service)
            inputs = [root + "/" + rel for rel, kind in classification.items()
                      if kind == "input"]
            non_inputs = [root + "/" + rel for rel, kind in classification.items()
                          if kind == "non_input"]
            self.assertTrue(inputs, service)
            self.assertTrue(non_inputs, service)
            self.assertEqual(watch.match_paths(inputs, patterns), inputs, service)
            self.assertEqual(watch.match_paths(non_inputs, patterns), [], service)
            # A mixed push still deploys exactly once for the input it contains.
            self.assertTrue(watch.webhook_should_deploy(
                [non_inputs[0], inputs[0]], patterns), service)
            self.assertFalse(watch.webhook_should_deploy(non_inputs, patterns), service)

    def test_each_app_has_a_named_readme_exclusion(self):
        # The specific regression from the issue: a root README triggered a
        # production build even though no Dockerfile copies it into runtime.
        for service, app in self.contracts.items():
            if not (ROOT / app["root"] / "README.md").is_file():
                continue
            with self.subTest(service=service):
                self.assertFalse(watch.match_paths(
                    [app["root"].rstrip("/") + "/README.md"],
                    self.entries[service]["watch_paths"]))
                self.assertEqual(watch.classify_files(service)["README.md"],
                                 "non_input")

    def test_coolify_machine_scope_inventory_triggers_its_build(self):
        # ZARI-599: the coolify-mcp runtime image bundles config/ and applies
        # the reviewed inventory at startup, so an inventory-only push must
        # rebuild and redeploy instead of being skipped as a non-input.
        service = "coolify-mcp"
        inventory = "config/machine-principal-scopes.json"
        path = "mcp/coolify-mcp/" + inventory
        patterns = self.entries[service]["watch_paths"]
        self.assertEqual(watch.classify_files(service)[inventory], "input")
        self.assertIn(path, watch.match_paths([path], patterns))
        self.assertTrue(watch.webhook_should_deploy([path], patterns))
        # The other reviewed non-inputs of the same application stay excluded.
        non_inputs = ["mcp/coolify-mcp/" + relative
                      for relative, kind in watch.classify_files(service).items()
                      if kind == "non_input"]
        self.assertTrue(non_inputs)
        self.assertFalse(watch.webhook_should_deploy(non_inputs, patterns))
        revisions = [revision["issue"] for revision in watch.load_audit().get("revisions", [])]
        self.assertIn("ZARI-599", revisions)

    def test_add_delete_and_rename_using_both_rename_names(self):
        for service, app in self.contracts.items():
            with self.subTest(service=service):
                patterns = self.entries[service]["watch_paths"]
                root = app["root"].rstrip("/")
                classification = watch.classify_files(service)
                inputs = [root + "/" + rel for rel, kind in classification.items()
                          if kind == "input"]
                non_inputs = [root + "/" + rel for rel, kind in classification.items()
                              if kind == "non_input"]
                source, second_input = inputs[0], inputs[-1]
                ignored, second_ignored = non_inputs[0], non_inputs[-1]
                # add / modify / delete of a real input always deploys
                for changed in ([source], [source], [source]):
                    self.assertTrue(watch.webhook_should_deploy(changed, patterns))
                # add / modify / delete of a proven non-input never deploys
                for changed in ([ignored], [ignored], [ignored]):
                    self.assertFalse(watch.webhook_should_deploy(changed, patterns))
                # rename keeps both names: every direction is judged correctly
                self.assertTrue(watch.webhook_should_deploy(
                    watch.github_compare_changed_files([ignored], [source]),
                    patterns), "input renamed to a non-input must deploy on the old name")
                self.assertTrue(watch.webhook_should_deploy(
                    watch.github_compare_changed_files([second_input], [source]),
                    patterns), "input renamed within the root must deploy")
                self.assertTrue(watch.webhook_should_deploy(
                    watch.github_compare_changed_files([source], [ignored]),
                    patterns), "non-input renamed to an input must deploy on the new name")
                self.assertFalse(watch.webhook_should_deploy(
                    watch.github_compare_changed_files([ignored], [second_ignored]),
                    patterns), "non-input renamed to a non-input must not deploy")

    def test_cross_application_fan_out_is_explicit(self):
        apps = list(self.contracts)
        for service in apps:
            app = self.contracts[service]
            root = app["root"].rstrip("/")
            for relative, kind in watch.classify_files(service).items():
                if kind != "input":
                    continue
                path = root + "/" + relative
                matching = [name for name in apps
                            if watch.match_paths([path], self.entries[name]["watch_paths"])]
                with self.subTest(path=path):
                    # A shared path would list every consumer here. The audited
                    # cross-application shared-input set is empty.
                    self.assertEqual(matching, [service])
        self.assertEqual(watch.load_audit()["cross_application_shared_inputs"], [])

    def test_opik_multi_application_fan_out(self):
        candidate = next(row for row in watch.load_audit()["multi_application_roots"]
                         if row["root"] == "mcp/opik-mcp")
        backend = next(app for app in candidate["applications"]
                       if app["service"] == "opik-mcp-backend-watch-candidate")
        production = next(app for app in candidate["applications"]
                          if app["service"] == "opik-mcp")
        self.assertEqual(production["observed_watch_paths"], ["mcp/opik-mcp/**"])
        self.assertEqual(backend["observed_watch_paths"], ["mcp/opik-mcp/backend/**"])
        patterns = self.entries["opik-mcp"]["watch_paths"]
        for relative, kind in watch.classify_files("opik-mcp").items():
            if kind != "input":
                continue
            path = "mcp/opik-mcp/" + relative
            self.assertTrue(watch.match_paths([path], patterns), path)
            if relative.startswith("backend/"):
                self.assertTrue(watch.match_paths([path], backend["observed_watch_paths"]),
                                f"backend input lost by the backend-watch candidate: {path}")
        # A proxy input belongs to the production application only.
        self.assertTrue(watch.match_paths(["mcp/opik-mcp/proxy/Dockerfile"], patterns))
        self.assertFalse(watch.match_paths(["mcp/opik-mcp/proxy/Dockerfile"],
                                           backend["observed_watch_paths"]))

    def test_prior_watch_settings_are_retained_for_rollback(self):
        for service, app in self.contracts.items():
            with self.subTest(service=service):
                prior = app["prior_watch_paths"]
                self.assertEqual(prior, [app["root"].rstrip("/") + "/**"])
                root = app["root"].rstrip("/")
                inputs = [root + "/" + rel for rel, kind in watch.classify_files(service).items()
                          if kind == "input"]
                # Rollback never loses a build: the broad prior pattern covers
                # every reviewed input (it may rebuild more).
                self.assertEqual(watch.match_paths(inputs, prior), inputs)
                self.assertTrue(app["prior_watch_source"])

    def test_contract_rejects_unsafe_or_unreviewed_mutations(self):
        service = "multica-mcp"
        patterns = self.entries[service]["watch_paths"]
        root = "mcp/multica-mcp"
        mutations = {
            "exclusion-dropped-for-readme": [p for p in patterns if p != f"!{root}/*.md"],
            "input-excluded": patterns + [f"!{root}/server.mjs"],
            "widened-to-mcp": ["mcp/**"],
            "other-root": ["mcp/other/**"],
            "second-inclusion": patterns + [f"{root}/docs/paperclip-tool-baseline.json"],
            "exclusion-before-root": [patterns[1], patterns[0]] + patterns[2:],
            "exclusion-outside-root": patterns + ["!mcp/other-mcp/**"],
            "duplicate-pattern": patterns + [patterns[1]],
            "missing-root": patterns[1:],
            "absolute-pattern": ["/" + patterns[0]] + patterns[1:],
        }
        for label, mutated in mutations.items():
            with self.subTest(mutation=label):
                with self.assertRaises(watch.WatchPathContractError):
                    watch.validate_app(service, mutated)

    def test_audit_data_is_native_and_dated(self):
        audit = watch.load_audit()
        self.assertEqual(audit["schema_version"], 1)
        self.assertEqual(audit["issue"], "ZARI-596")
        self.assertEqual(audit["observed_at"], "2026-12-19")
        self.assertEqual(audit["matcher"]["product"], "Coolify")
        self.assertEqual(audit["matcher"]["installed_version"], "4.7.5")
        self.assertIn("matchPaths", audit["matcher"]["source"])
        self.assertIn("previous_filename", audit["matcher"]["changed_files_semantics"])
        for service, app in self.contracts.items():
            with self.subTest(service=service):
                self.assertTrue(app["evidence"])
                self.assertTrue(app["build_components"])


if __name__ == "__main__":
    unittest.main()
