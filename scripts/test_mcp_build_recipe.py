"""Only a real MCP image build-recipe edit may trigger a full fleet rebuild."""
import unittest
from pathlib import Path

from mcp_build_recipe import (RECIPE_JOB, WORKFLOW, recipe_changed,
                              recipe_digest, recipe_job)

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_TEXT = (ROOT / WORKFLOW).read_text(encoding="utf-8")


class McpBuildRecipeTests(unittest.TestCase):
    def test_recipe_is_the_exact_build_job(self):
        block = recipe_job(WORKFLOW_TEXT)
        self.assertTrue(block.startswith("  build-and-push:\n"))
        self.assertIn("buildah bud --pull=newer", block)
        self.assertIn("buildah push --digestfile", block)
        self.assertNotIn("  select:\n", block)
        self.assertNotIn("      - 'mcp/comfy-mcp/**'", block)
        self.assertNotIn("        options:\n", block)

    def test_trigger_metadata_and_comments_do_not_change_the_recipe(self):
        metadata_edits = (
            WORKFLOW_TEXT.replace("      - 'mcp/comfy-mcp/**'\n",
                                  "      - 'mcp/comfy-mcp/**'\n      - 'docs/**'\n", 1),
            WORKFLOW_TEXT.replace("          - ubuntu-mcp\n",
                                  "          - ubuntu-mcp\n          - hindsight-mcp\n", 1),
            WORKFLOW_TEXT.replace("# Artifact build only;",
                                  "# Artifact build only (edited comment);", 1),
            WORKFLOW_TEXT.replace("  timeout-minutes: 5\n", "  timeout-minutes: 6\n", 1),
        )
        for edited in metadata_edits:
            with self.subTest(edited=edited[:80]):
                self.assertNotEqual(edited, WORKFLOW_TEXT)
                self.assertFalse(recipe_changed(WORKFLOW_TEXT, edited))

    def test_real_recipe_edits_change_the_digest(self):
        recipe_edits = (
            WORKFLOW_TEXT.replace("buildah bud --pull=newer",
                                  "buildah bud --pull=missing", 1),
            WORKFLOW_TEXT.replace("max-parallel: 3", "max-parallel: 4", 1),
            WORKFLOW_TEXT.replace('--tag "$local_ref"', '--tag "other:latest"', 1),
            WORKFLOW_TEXT.replace("runs-on: [self-hosted, linux, x64, local-build]",
                                  "runs-on: ubuntu-latest", 1),
        )
        for edited in recipe_edits:
            with self.subTest(edited=edited[:80]):
                self.assertNotEqual(edited, WORKFLOW_TEXT)
                self.assertNotEqual(recipe_digest(WORKFLOW_TEXT), recipe_digest(edited))
                self.assertTrue(recipe_changed(WORKFLOW_TEXT, edited))

    def test_identical_recipe_is_unchanged(self):
        self.assertFalse(recipe_changed(WORKFLOW_TEXT, WORKFLOW_TEXT))

    def test_missing_or_unreadable_side_fails_safe(self):
        self.assertTrue(recipe_changed(None, WORKFLOW_TEXT))
        self.assertTrue(recipe_changed(WORKFLOW_TEXT, None))
        self.assertTrue(recipe_changed("", WORKFLOW_TEXT))
        self.assertTrue(recipe_changed("on: push\n", WORKFLOW_TEXT))
        self.assertTrue(recipe_changed(
            WORKFLOW_TEXT.replace(f"  {RECIPE_JOB}:", "  renamed:"), WORKFLOW_TEXT))
        with self.assertRaisesRegex(ValueError, "recipe_job_unavailable"):
            recipe_job(WORKFLOW_TEXT.replace(f"  {RECIPE_JOB}:", "  renamed:"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
