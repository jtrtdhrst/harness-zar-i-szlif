"""MCP source build contract after RepoWise retirement."""
import json
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
class McpSourceBuildContract(unittest.TestCase):
    def test_owned_mcp_source_roots_and_dockerfiles_exist(self):
        data = json.loads((ROOT / "ops/service-build-roots.json").read_text(encoding="utf-8"))
        rows = data["resources"]
        self.assertGreaterEqual(len(rows), 13)
        for row in rows:
            with self.subTest(service=row["id"]):
                self.assertTrue((ROOT / row["source_root"]).is_dir())
                self.assertTrue((ROOT / row["build_dockerfile"]).is_file())
    def test_repowise_source_and_catalog_removed(self):
        self.assertFalse((ROOT / "ops/repowise").exists())
        self.assertFalse((ROOT / "apps/repowise").exists())
        self.assertNotIn("repowise", (ROOT / "ops/service-build-roots.json").read_text(encoding="utf-8").lower())
        self.assertNotIn("repowise", (ROOT / "ops/mcp-images/catalog.json").read_text(encoding="utf-8").lower())
    def test_retired_qdrant_mcp_stays_absent(self):
        self.assertFalse((ROOT / "mcp/qdrant-mcp").exists())
        self.assertFalse((ROOT / "ops/repowise").exists())
if __name__ == "__main__":
    unittest.main()
