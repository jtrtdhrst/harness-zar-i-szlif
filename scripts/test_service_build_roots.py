"""Fail-closed inventory checks for Harness owned Coolify build roots after RepoWise retirement."""
import json
import re
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "ops" / "service-build-roots.json"
PARENT_COPY = re.compile(r"(?im)^\s*(?:ADD|COPY)\s+[^\n]*\.\.\/")
class HarnessBuildRootsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(MANIFEST.read_text(encoding="utf-8"))
        cls.rows = cls.data["resources"]
    def test_exactly_14_in_repo_build_root_resources(self):
        self.assertEqual(self.data["schema_version"], 1)
        self.assertEqual(self.data["repo"], "jtrtdhrst/harness-zar-i-szlif")
        self.assertEqual(len(self.rows), 14)
        self.assertEqual(len({r["id"] for r in self.rows}), 14)
        self.assertEqual(len({r["uuid"] for r in self.rows}), 14)
    def test_repowise_retired_from_inventory(self):
        raw = MANIFEST.read_text(encoding="utf-8").lower()
        self.assertNotIn("repowise", raw)
        self.assertNotIn("ops/repowise", raw)
        self.assertFalse((ROOT / "ops/repowise").exists())
        self.assertFalse((ROOT / "apps/repowise").exists())
    def test_every_source_root_is_non_root_and_explicit(self):
        for r in self.rows:
            with self.subTest(service=r["id"]):
                self.assertRegex(r["uuid"], r"^[a-z0-9]{24}")
                path = r["source_root"]
                self.assertNotIn(path, ("", ".", "/"))
                self.assertNotIn("..", Path(path).parts)
                self.assertFalse(Path(path).is_absolute())
                self.assertTrue(r.get("source_build_ready") is True or r.get("source_build_ready") is False)
                if not r["source_build_ready"]:
                    self.assertGreater(len(r.get("reason", "")), 30)
    def test_ready_dockerfiles_exist_inside_owned_context(self):
        ready = [r for r in self.rows if r["source_build_ready"]]
        self.assertGreaterEqual(len(ready), 10)
        for r in ready:
            with self.subTest(service=r["id"]):
                folder = (ROOT / r["source_root"]).resolve()
                dockerfile = (ROOT / r["build_dockerfile"]).resolve()
                self.assertTrue(folder.is_dir())
                self.assertTrue(dockerfile.is_file())
                self.assertTrue(dockerfile.is_relative_to(folder))
                self.assertNotRegex(dockerfile.read_text(encoding="utf-8"), PARENT_COPY)
    def test_inventory_counts_and_plasmic_release_preflight_source(self):
        inv = self.data["coolify_inventory"]
        self.assertEqual(inv["counts"], {"applications": 27, "services": 30})
        plasmic = next(row for row in inv["resources"] if row["id"] == "plasmic-mcp")
        self.assertEqual(plasmic["source_root"], "mcp/plasmic-mcp")
        self.assertEqual(plasmic["build_dockerfile"], "mcp/plasmic-mcp/Dockerfile")
        self.assertEqual(len(inv["resources"]), 14)
        self.assertFalse(any(row["id"].startswith("repowise") for row in inv["resources"]))
if __name__ == "__main__":
    unittest.main()
