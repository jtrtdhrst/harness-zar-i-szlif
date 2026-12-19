"""Prove the image catalog covers MCP services without conflating image IDs and production releases."""
import hashlib
import json
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parent.parent

class ImageCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog=json.loads((ROOT/"ops/mcp-images/catalog.json").read_text())
        cls.registry=json.loads((ROOT/"ops/coolify-service-registry.json").read_text())

    def test_complete_unique_coolify_mcp_coverage(self):
        expected={x["uuid"] for x in self.registry["resources"]
                  if ("mcp" in x["name"].lower() or x["name"]=="hermes-gateway")
                  and x.get("source") not in ("owned-image","retired-runtime","unverified-candidate","unverified-external","production-git-app")}
        actual=[x["coolify_uuid"] for x in self.catalog["items"]]
        self.assertEqual(set(actual),expected)
        self.assertEqual(len(actual),len(set(actual)))

    def test_unverified_candidates_are_not_mcp_image_catalog_entries(self):
        unverified={x["uuid"] for x in self.registry["resources"]
                    if x.get("source") in ("unverified-candidate","unverified-external")}
        actual={x["coolify_uuid"] for x in self.catalog["items"]}
        self.assertTrue(unverified)
        self.assertTrue(unverified.isdisjoint(actual))
    def test_native_git_production_apps_are_not_image_catalog_entries(self):
        native={x["uuid"] for x in self.registry["resources"]
                if x.get("source")=="production-git-app"}
        actual={x["coolify_uuid"] for x in self.catalog["items"]}
        self.assertEqual(len(native),7)
        self.assertIn("too8t4yimvuyue1gsuffqfay",native)
        self.assertIn("5mumw6f62yi5dc9sfap52bvc",native)
        self.assertTrue(native.isdisjoint(actual))

    def test_external_otel_service_is_not_an_mcp_image_catalog_entry(self):
        row=next(x for x in self.registry["resources"]
                 if x["uuid"]=="rx47jgk75jsv6rkawnodjwhz")
        self.assertEqual(row["name"],"multica-opik-otel")
        self.assertEqual(row["source"],"vendor-image")
        self.assertNotIn(row["uuid"],{x["coolify_uuid"] for x in self.catalog["items"]})

    def test_unknown_proxy_is_recorded_without_claiming_source_or_release(self):
        rows=[x for x in self.catalog["items"]
              if x["coolify_uuid"]=="coptyslkstj2g2s9rttshkoi"]
        self.assertEqual(len(rows),1)
        proxy=rows[0]
        self.assertEqual(proxy["service"],"hermes-openpost-mcp-proxy")
        self.assertEqual(proxy["coolify_type"],"service")
        self.assertEqual(proxy["source_kind"],"local-image-unknown-source")
        self.assertIsNone(proxy["source_root"])
        self.assertIsNone(proxy["dockerfile"])
        self.assertEqual(proxy["observed_at"],"2026-12-13")
        self.assertEqual(proxy["observed_status"],"running:healthy")
        self.assertEqual(proxy["configured_images"],[{"name":"proxy","image":"node:24-alpine"}])
        self.assertEqual(proxy["compose_build_keys"],[])
        self.assertEqual(proxy["running_containers"],[])
        self.assertFalse(proxy["source_build_ready"])
        self.assertFalse(proxy["release_eligible"])
        self.assertIsNone(proxy["last_published_ghcr_tag"])
        self.assertIsNone(proxy["last_published_sha"])
        self.assertIsNone(proxy["verified_remote_oci_digest"])
        self.assertIsNone(proxy["verified_production_source_sha"])
        self.assertFalse(proxy["verified_production_e2e"])

    def test_all_source_roots_exist_and_release_evidence_is_fail_closed(self):
        for x in self.catalog["items"]:
            with self.subTest(service=x["service"]):
                self.assertIsNone(x["verified_remote_oci_digest"])
                self.assertIsNone(x["verified_production_source_sha"])
                self.assertFalse(x["verified_production_e2e"])
                if x["source_root"]:
                    self.assertTrue((ROOT/x["source_root"]).is_dir())
                if x["dockerfile"]:
                    self.assertTrue((ROOT/x["dockerfile"]).is_file())
                for container in x["running_containers"]:
                    self.assertRegex(container["image_id"],r"^sha256:[a-f0-9]{64}$")
                if x["last_published_ghcr_tag"]:
                    self.assertRegex(x["last_published_ghcr_tag"],r"^ghcr.io/jtrtdhrst/harness-[a-z0-9-]+:sha-[a-f0-9]{40}$")

    def test_unregistered_mcp_has_no_mcp_build_artifact(self):
        self.assertNotIn("unregistered-fixture-mcp",[x["service"] for x in self.catalog["items"]])
        self.assertFalse((ROOT/"mcp/unregistered-fixture-mcp").exists())


if __name__=="__main__":
    unittest.main()
