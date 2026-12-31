"""Regressions for owned runtime source selection after RepoWise retirement."""
import unittest
import select_owned_runtime_builds as sel
class OwnedRuntimeSelectionTests(unittest.TestCase):
    def test_repowise_retired_from_selection(self):
        self.assertNotIn("repowise", " ".join(sel.SERVICE_ROOTS).lower())
        self.assertEqual(set(sel.SERVICE_ROOTS), {"hermes-gateway"})
        self.assertEqual(set(sel.NATIVE_GIT_APPS), {"github-ops-mcp", "multica-mcp"})
    def test_inventory_mapping_changes_only_tracked_services(self):
        before = "{\"resources\": [{\"id\": \"hermes-gateway\", \"source_root\": \"integrations/hermes-paperclip/gateway\", \"build_dockerfile\": \"integrations/hermes-paperclip/gateway/Dockerfile\"}]}"
        after = before.replace("integrations/hermes-paperclip/gateway\"", "other/root\"", 1)
        self.assertEqual(sel.inventory_mapping_changes(before, before), set())
        self.assertEqual(sel.inventory_mapping_changes(before, after), {"hermes-gateway"})
        self.assertIsNone(sel.inventory_mapping_changes("not-json", before))
    def test_select_excludes_retired_paths_and_keeps_hermes(self):
        self.assertEqual(sel.select(["ops/repowise/x"], event_name="push"), [])
        selected = sel.select(["integrations/hermes-paperclip/gateway/server.py"], event_name="push", include_push_excluded=True)
        self.assertEqual([item["service"] for item in selected], ["hermes-gateway"])
        self.assertEqual(sel.select(["integrations/hermes-paperclip/gateway/README.md"], event_name="push", include_push_excluded=True), [])
    def test_pr_source_targets(self):
        targets = sel.pr_source_targets(["integrations/hermes-paperclip/gateway/run_mcp.py", "mcp/multica-mcp/server.mjs"])
        self.assertEqual(targets, {"hermes": True, "multica": True})
        self.assertEqual(sel.pr_source_targets(["ops/repowise/x"]), {"hermes": False, "multica": False})
if __name__ == "__main__":
    unittest.main()
