"""Positive and negative tests for the read-only rollback-set verifier."""
import json
import unittest
from pathlib import Path

import verify_rollback_components as check

APP = "mpmmvldtd18vko7ipxyapb6g"
PREVIOUS_TAG = "2" * 40
CURRENT_TAG = "4" * 40
PREVIOUS = {"proxy": "sha256:" + "1" * 64,
            "backend": "sha256:" + "2" * 64,
            "access_guard": "sha256:" + "3" * 64}
CURRENT = {"proxy": "sha256:" + "4" * 64,
           "backend": "sha256:" + "5" * 64,
           "access_guard": "sha256:" + "6" * 64}
SERVICES = {"proxy": "proxy-candidate",
            "backend": "opik-mcp-candidate",
            "access_guard": "access-guard-candidate"}
ROW = {
    "service": "opik-mcp",
    "production_coolify_uuid": APP,
    "component_runtime_image_ids": CURRENT,
    "rollback_artifact_contract": {
        "complete_component_set": sorted(PREVIOUS),
        "component_coolify_service_names": SERVICES,
        "previous_release": {
            "native_tag": PREVIOUS_TAG,
            "deployment_id": "previousdeploymentid01",
            "component_image_ids": PREVIOUS,
        },
        "native_rollback_list": {"state": "verified",
                                 "observed_tag": PREVIOUS_TAG},
    },
}
MANIFEST = {"native_git_migrations": [ROW]}


def inventory(*components, tag=PREVIOUS_TAG, image_id=None, separator="-"):
    lines = []
    for name in components:
        lines.append("#".join([f"{APP}{separator}{SERVICES[name]}", tag,
                               "sha256:" + "a" * 64,
                               (image_id or {}).get(name, PREVIOUS[name])]))
    return check.parse_images("\n".join(lines))


def verify(images, row=ROW, tag=PREVIOUS_TAG, active=()):
    return check.verify(row, images, active_deployments=set(active),
                        native_rollback_tag=tag)


class RollbackSetTests(unittest.TestCase):
    def test_complete_previous_set(self):
        result = verify(inventory("proxy", "backend", "access_guard"))
        self.assertEqual(result["verdict"], "complete_previous_exact")
        self.assertEqual(result["components"]["proxy"]["repository"],
                         f"{APP}-proxy-candidate")
        self.assertEqual(result["components"]["proxy"]["tags"], [PREVIOUS_TAG])

    def test_coolify_underscore_repository_also_accepted(self):
        result = verify(inventory("proxy", "backend", "access_guard",
                                  separator="_"))
        self.assertEqual(result["verdict"], "complete_previous_exact")
        self.assertEqual(result["components"]["proxy"]["repository"],
                         f"{APP}_proxy-candidate")

    def test_cleanup_removed_one_component(self):
        result = verify(inventory("proxy", "backend"))
        self.assertEqual(result["verdict"], "incomplete")
        self.assertEqual(result["components"]["access_guard"]["state"], "missing")

    def test_cleanup_removed_everything(self):
        result = verify([])
        self.assertEqual(result["verdict"], "incomplete")
        self.assertEqual({c["state"] for c in result["components"].values()},
                         {"missing"})

    def test_same_repository_rebuild_is_not_the_artifact(self):
        result = verify(inventory("proxy", "backend", "access_guard",
                                  tag="unrelated-tag",
                                  image_id={name: "sha256:" + "9" * 64
                                            for name in PREVIOUS}))
        self.assertEqual(result["verdict"], "git_rebuild")
        self.assertEqual(result["components"]["backend"]["state"], "git_rebuild")
        self.assertNotIn(PREVIOUS["backend"],
                         result["components"]["backend"]["tags"])

    def test_current_release_is_not_the_previous_set(self):
        result = verify(inventory("proxy", "backend", "access_guard",
                                  tag=CURRENT_TAG, image_id=CURRENT))
        self.assertEqual(result["verdict"], "current_only")
        self.assertEqual({c["state"] for c in result["components"].values()},
                         {"current_only"})

    def test_mixed_tags_fail_closed(self):
        images = (inventory("proxy", "backend")
                  + inventory("access_guard", tag=CURRENT_TAG,
                              image_id=CURRENT))
        result = verify(images)
        self.assertEqual(result["verdict"], "mixed_tags")
        self.assertEqual(result["components"]["access_guard"]["state"],
                         "current_only")

    def test_wrong_ids_under_native_tag(self):
        result = verify(inventory("proxy", "backend", "access_guard",
                                  image_id={name: "sha256:" + "9" * 64
                                            for name in PREVIOUS}))
        self.assertEqual(result["verdict"], "wrong_ids")

    def test_previous_ids_under_another_tag_are_stale(self):
        # The old verifier accepted any tag carrying the exact ID. The native
        # previous tag is the only tag that proves the previous deployment.
        result = verify(inventory("proxy", "backend", "access_guard",
                                  tag="some-older-tag"))
        self.assertEqual(result["verdict"], "stale_evidence")
        self.assertEqual(result["components"]["proxy"]["state"],
                         "stale_evidence")

    def test_missing_native_previous_tag(self):
        images = inventory("proxy", "backend", "access_guard")
        self.assertEqual(verify(images, tag=None)["verdict"],
                         "missing_native_previous_tag")
        self.assertEqual(verify(images, tag="f" * 40)["verdict"],
                         "missing_native_previous_tag")

    def test_current_identity_reused_as_previous_fails_closed(self):
        row = json.loads(json.dumps(ROW))
        row["rollback_artifact_contract"]["previous_release"][
            "component_image_ids"]["proxy"] = CURRENT["proxy"]
        result = verify(inventory("proxy", "backend", "access_guard"),
                        row=row)
        self.assertEqual(result["verdict"], "wrong_ids")

    def test_defer_while_deployment_is_active(self):
        result = verify(inventory("proxy"), active={APP})
        self.assertEqual(result["verdict"], "deferred_active_deployment")

    def test_malformed_inventory_rejected(self):
        for text in ("repo#tag#digest", "repo#tag##id", "###"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    check.parse_images(text)

    def test_real_opik_contract_binds_previous_release(self):
        manifest = json.loads((Path(check.ROOT) / "ops" / "release-lanes.json")
                              .read_text(encoding="utf-8"))
        row = check.lane(manifest, "opik-mcp")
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
