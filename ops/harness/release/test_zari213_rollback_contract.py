"""Owner-local rollback contract regression checks for native Git migration rows."""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MANIFEST = ROOT / "ops/release-lanes.json"


class RollbackArtifactContractTests(unittest.TestCase):
    def test_opik_contract_binds_previous_release(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        rows = [row for row in manifest.get("native_git_migrations", [])
                if isinstance(row, dict) and row.get("rollback_artifact_contract")]
        by_service = {row.get("service"): row for row in rows}
        self.assertIn("opik-mcp", by_service)
        row = by_service["opik-mcp"]
        contract = row["rollback_artifact_contract"]
        previous = contract["previous_release"]
        current = row["component_runtime_image_ids"]
        retained = contract["retained_component_set"]
        self.assertEqual(sorted(contract["complete_component_set"]),
                         sorted(previous["component_image_ids"]))
        self.assertEqual(sorted(contract["component_coolify_service_names"]),
                         sorted(previous["component_image_ids"]))
        self.assertEqual(sorted(previous["component_image_ids"]), sorted(current))
        for name, image_id in previous["component_image_ids"].items():
            self.assertNotEqual(image_id, current[name])
        self.assertEqual(contract["native_rollback_list"]["observed_tag"],
                         previous["native_tag"])
        self.assertNotEqual(contract["native_rollback_list"]["current_tag"],
                            previous["native_tag"])
        self.assertEqual(retained["component_image_ids"],
                         previous["component_image_ids"])
        self.assertEqual(retained["deployment_state_at_verification"], "idle")


if __name__ == "__main__":
    unittest.main()
