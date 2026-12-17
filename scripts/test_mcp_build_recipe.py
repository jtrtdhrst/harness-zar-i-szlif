"""Only a real build-input edit may trigger a full fleet rebuild."""
import unittest
from pathlib import Path

from mcp_build_recipe import RECIPE_JOB, WORKFLOW, recipe_changed

ROOT = Path(__file__).resolve().parent.parent
MCP_TEXT = (ROOT / WORKFLOW).read_text(encoding="utf-8")
OWNED_WORKFLOW = ".github/workflows/owned-runtime-images-ghcr.yml"
OWNED_JOB = "publish"
OWNED_TEXT = (ROOT / OWNED_WORKFLOW).read_text(encoding="utf-8")

# Exercises shapes that line-based header parsing used to miss.
SYNTHETIC = """\
name: semantic fixture
on: push
env: &shared {FOO: a}
permissions: *shared
jobs:
  publish:
    runs-on: ubuntu-latest
    env:
      MULTILINE: {
        A: a
      }
      BLOCK: |
        #literal
    steps:
      - run: echo ok
"""


class RecipeComparisonTests(unittest.TestCase):
    def test_identical_workflow_is_unchanged(self):
        self.assertFalse(recipe_changed(MCP_TEXT, MCP_TEXT))
        self.assertFalse(recipe_changed(OWNED_TEXT, OWNED_TEXT, job_id=OWNED_JOB))
        self.assertFalse(recipe_changed(SYNTHETIC, SYNTHETIC, job_id="publish"))

    def test_metadata_only_edits_are_not_recipe_changes(self):
        for text, job in ((MCP_TEXT, RECIPE_JOB), (OWNED_TEXT, OWNED_JOB)):
            first_line = text.splitlines()[0]
            edits = (
                "# metadata comment\n" + text,
                text.replace(first_line, first_line + " (edited)", 1),
                text.replace("    paths:\n",
                             "    paths:\n      - 'docs/**'\n", 1),
                text.replace("    branches: [main]\n",
                             "    branches: [main, release]\n", 1),
                text.replace("          - all\n",
                             "          - all\n          - extra\n", 1),
                # Another job on the same workflow is not the publish recipe.
                text.replace("timeout-minutes: 5", "timeout-minutes: 6", 1),
            )
            for edited in edits:
                with self.subTest(job=job, edited=edited[:50]):
                    self.assertNotEqual(edited, text)
                    self.assertFalse(recipe_changed(text, edited, job_id=job))

    def test_real_recipe_edits_are_detected(self):
        edits = (
            (MCP_TEXT, RECIPE_JOB, MCP_TEXT.replace(
                "buildah bud --pull=newer", "buildah bud --pull=missing", 1)),
            (MCP_TEXT, RECIPE_JOB, MCP_TEXT.replace(
                "      max-parallel: 3", "      max-parallel: 4", 1)),
            (OWNED_TEXT, OWNED_JOB, OWNED_TEXT.replace(
                "timeout-minutes: 60", "timeout-minutes: 61", 1)),
            (OWNED_TEXT, OWNED_JOB, OWNED_TEXT.replace(
                "          push: true\n", "          push: false\n", 1)),
        )
        for before, job, after in edits:
            with self.subTest(job=job, after=after[:50]):
                self.assertNotEqual(before, after)
                self.assertTrue(recipe_changed(before, after, job_id=job))

    def test_top_level_build_affecting_settings_are_detected(self):
        for text, job in ((MCP_TEXT, RECIPE_JOB), (OWNED_TEXT, OWNED_JOB)):
            edits = (
                text.replace("\npermissions:\n  contents: read\n",
                             "\npermissions:\n  contents: write\n", 1),
                text.replace("\njobs:\n",
                             "\nenv:\n  EXTRA: value\n\njobs:\n", 1),
                text.replace("\njobs:\n",
                             "\ndefaults:\n  run:\n    shell: bash\n\njobs:\n", 1),
                text.replace("\njobs:\n",
                             "\nconcurrency:\n  group: extra\n\njobs:\n", 1),
            )
            for edited in edits:
                with self.subTest(job=job, edited=edited[:50]):
                    self.assertNotEqual(edited, text)
                    self.assertTrue(recipe_changed(text, edited, job_id=job))

    def test_resolved_aliases_multiline_flow_and_block_scalars_are_semantic(self):
        cases = (
            SYNTHETIC.replace("FOO: a", "FOO: b", 1),       # anchor content
            SYNTHETIC.replace("A: a", "A: b", 1),           # multiline flow value
            SYNTHETIC.replace("#literal", "#changed", 1),   # block scalar data
        )
        for edited in cases:
            with self.subTest(edited=edited[:40]):
                self.assertNotEqual(edited, SYNTHETIC)
                self.assertTrue(recipe_changed(SYNTHETIC, edited, job_id="publish"))
        # The same resolved value written through an alias is not a change.
        resolved = SYNTHETIC.replace(
            "permissions: *shared", "permissions: {FOO: a}", 1)
        self.assertNotEqual(resolved, SYNTHETIC)
        self.assertFalse(recipe_changed(SYNTHETIC, resolved, job_id="publish"))

    def test_missing_or_invalid_input_fails_safe(self):
        for other in (None, "", "on: push\n", "jobs: [\n",
                      "jobs:\n  other:\n    runs-on: x\n"):
            with self.subTest(other=other):
                self.assertTrue(recipe_changed(other, MCP_TEXT))
                self.assertTrue(recipe_changed(MCP_TEXT, other))
        renamed = MCP_TEXT.replace(f"  {RECIPE_JOB}:", "  renamed:", 1)
        self.assertNotEqual(renamed, MCP_TEXT)
        self.assertTrue(recipe_changed(MCP_TEXT, renamed))


if __name__ == "__main__":
    unittest.main(verbosity=2)
