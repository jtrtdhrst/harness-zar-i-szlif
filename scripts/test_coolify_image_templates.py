"""Non-secret native image-only Coolify templates: structural controls only.

This is NOT live deployment proof and NOT release authorization. It fails
closed if a template gains a build context, a mutable image, a literal secret
or loses the reconciled `pull_policy: missing` / exact UUID mapping.
"""
import json
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "ops/coolify/image-services.json"
LANES = ROOT / "ops/release-lanes.json"
PLACEHOLDER = "__APPROVED_IMAGE__"
SECRET = re.compile(
    r"ghp_|github_pat_|xox[baprs]-|-----BEGIN [A-Z ]*PRIVATE KEY"
    r"|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}",
)
VARIABLE = re.compile(r"^\$\{[A-Z][A-Z0-9_]*(?::-?[^}]*)?\}$")
# Literals already present in the operator-reconciled live definition. They
# are not credentials: ports, paths, a model schema hash and a mode.
NON_SECRET_LITERALS = {
    "0.0.0.0", "3100", "/mcp", "600", "-706852506", "production",
    "/ms-playwright", "8932,8761", "/home/node", "8090",
    "/app/node_modules/@emailens/mcp/dist/index.js",
}


def manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def lane_rows():
    data = json.loads(LANES.read_text(encoding="utf-8"))
    return {row["id"]: row for row in data["other_resources"]}


class ImageServiceTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = manifest()["services"]
        cls.lanes = lane_rows()

    def test_exact_six_uuids_match_release_contract(self):
        expected = {
            "emailens-mcp": "16qnapdkj0qqqmeokepdechk",
            "plasmic-mcp": "a6ci2beifbinzckfnneiqnjd",
            "supabase-mcp": "tjit4c8m0kjh8brkmdhyvkde",
            "ubuntu-mcp": "lcnjb3vreec7saihkhan6akh",
            "mantic-mcp": "bioufw4uxwuhmr51ueyahf0u",
            "playwright-mcp": "9e4fzsodixl4qzzap4zg0ntp",
        }
        self.assertEqual({row["id"]: row["coolify_uuid"] for row in self.rows}, expected)
        self.assertEqual(len({row["coolify_uuid"] for row in self.rows}), 6)
        for row in self.rows:
            with self.subTest(service=row["id"]):
                lane = self.lanes[row["id"]]
                self.assertEqual(lane["coolify_uuid"], row["coolify_uuid"])
                self.assertEqual(lane["platform"], "coolify")
                self.assertEqual(lane["coolify_kind"], "service")
                self.assertTrue(lane["exact_image_digest_required"])
                self.assertTrue(lane["review_required"])
                self.assertTrue((ROOT / row["template"]).is_file())

    def test_templates_are_non_secret_pinned_and_raw_agreed(self):
        for row in self.rows:
            with self.subTest(service=row["id"]):
                source = (ROOT / row["template"]).read_text(encoding="utf-8")
                data = yaml.safe_load(source)
                self.assertTrue({"services", "networks"} <= set(data))
                self.assertLessEqual(set(data), {"services", "networks", "volumes"})
                self.assertEqual(list(data["services"]), [row["id"]])
                service = data["services"][row["id"]]
                self.assertEqual(service["image"], PLACEHOLDER)
                self.assertEqual(source.count(PLACEHOLDER), 1)
                self.assertEqual(service["pull_policy"], "missing")
                self.assertNotIn("build", service)
                self.assertFalse(re.search(r"(?m)^\s+(?:build|context):", source))
                self.assertNotRegex(source, r":latest\b|:HEAD\b|@sha256:")
                self.assertNotRegex(source, SECRET.pattern)
                for name, value in (service.get("environment") or {}).items():
                    with self.subTest(service=row["id"], variable=name):
                        self.assertIsInstance(value, str)
                        self.assertTrue(
                            VARIABLE.match(value) or value in NON_SECRET_LITERALS,
                            (name, "literal must be a variable reference or a known non-secret"),
                        )

    def test_render_substitutes_only_the_approved_image(self):
        digest = "sha256:" + "a" * 64
        image = "127.0.0.1:5000/harness-playwright-mcp@" + digest
        source = (ROOT / "ops/coolify/playwright-mcp.compose.yaml").read_text(encoding="utf-8")
        rendered = yaml.safe_load(source.replace(PLACEHOLDER, image))
        self.assertEqual(rendered["services"]["playwright-mcp"]["image"], image)
        self.assertEqual(rendered["services"]["playwright-mcp"]["pull_policy"], "missing")
        self.assertEqual(rendered["services"]["playwright-mcp"]["ports"],
                         ["127.0.0.1:18932:8932"])


if __name__ == "__main__":
    unittest.main()
