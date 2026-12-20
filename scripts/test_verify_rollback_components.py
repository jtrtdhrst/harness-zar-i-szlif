"""Positive and negative tests for the read-only rollback-set verifier."""
import json
import unittest
from pathlib import Path

import verify_rollback_components as check

APP = "mpmmvldtd18vko7ipxyapb6g"
IDS = {"proxy": "sha256:" + "1" * 64,
       "backend": "sha256:" + "2" * 64,
       "access_guard": "sha256:" + "3" * 64}
SERVICES = {"proxy": "proxy-candidate",
            "backend": "opik-mcp-candidate",
            "access_guard": "access-guard-candidate"}
ROW = {
    "service": "opik-mcp",
    "production_coolify_uuid": APP,
    "component_runtime_image_ids": IDS,
    "rollback_artifact_contract": {
        "complete_component_set": sorted(IDS),
        "component_coolify_service_names": SERVICES,
    },
}
MANIFEST = {"native_git_migrations": [ROW]}


def inventory(*components, tag="u8as9m4bugbctl3otwdldbac", image_id=None,
              separator="-"):
    lines = []
    for name in components:
        lines.append("#".join([f"{APP}{separator}{SERVICES[name]}", tag,
                               "sha256:" + "a" * 64,
                               (image_id or {}).get(name, IDS[name])]))
    return check.parse_images("\n".join(lines))


class RollbackSetTests(unittest.TestCase):
    def test_complete_exact_set(self):
        result = check.verify(ROW, inventory("proxy", "backend", "access_guard"))
        self.assertEqual(result["verdict"], "complete_exact")
        self.assertEqual(result["components"]["proxy"]["repository"],
                         f"{APP}-proxy-candidate")
        self.assertEqual(result["components"]["proxy"]["tags"],
                         ["u8as9m4bugbctl3otwdldbac"])

    def test_coolify_underscore_repository_also_accepted(self):
        result = check.verify(ROW, inventory("proxy", "backend", "access_guard",
                                             separator="_"))
        self.assertEqual(result["verdict"], "complete_exact")
        self.assertEqual(result["components"]["proxy"]["repository"],
                         f"{APP}_proxy-candidate")

    def test_cleanup_removed_one_component(self):
        result = check.verify(ROW, inventory("proxy", "backend"))
        self.assertEqual(result["verdict"], "incomplete")
        self.assertEqual(result["components"]["access_guard"]["state"], "missing")

    def test_cleanup_removed_everything(self):
        result = check.verify(ROW, [])
        self.assertEqual(result["verdict"], "incomplete")
        self.assertEqual({c["state"] for c in result["components"].values()},
                         {"missing"})

    def test_same_repository_rebuild_is_not_the_artifact(self):
        result = check.verify(ROW, inventory("proxy", "backend", "access_guard",
                                             image_id={"backend": "sha256:" + "9" * 64}))
        self.assertEqual(result["verdict"], "git_rebuild")
        self.assertEqual(result["components"]["backend"]["state"], "git_rebuild")
        self.assertNotIn(IDS["backend"],
                         result["components"]["backend"]["observed"])

    def test_exact_image_under_another_tag_still_counts(self):
        result = check.verify(ROW, inventory("proxy", "backend", "access_guard",
                                             tag="previous-release"))
        self.assertEqual(result["verdict"], "complete_exact")

    def test_defer_while_deployment_is_active(self):
        result = check.verify(ROW, inventory("proxy"), active_deployments={APP})
        self.assertEqual(result["verdict"], "deferred_active_deployment")

    def test_malformed_inventory_rejected(self):
        for text in ("repo#tag#digest", "repo#tag##id", "###"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    check.parse_images(text)

    def test_real_opik_contract_is_a_complete_set(self):
        manifest = json.loads((Path(check.ROOT) / "ops" / "release-lanes.json")
                              .read_text(encoding="utf-8"))
        row = check.lane(manifest, "opik-mcp")
        contract = row["rollback_artifact_contract"]
        self.assertEqual(sorted(contract["complete_component_set"]),
                         sorted(row["component_runtime_image_ids"]))
        self.assertEqual(sorted(contract["component_coolify_service_names"]),
                         sorted(row["component_runtime_image_ids"]))


if __name__ == "__main__":
    unittest.main()
