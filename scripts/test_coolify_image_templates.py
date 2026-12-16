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


def assert_template_contract(service_id, source):
    """Assert one non-secret, pinned template. Raises AssertionError on violation."""
    data = yaml.safe_load(source)
    assert isinstance(data, dict), (service_id, "template must be a mapping")
    assert {"services", "networks"} <= set(data), (service_id, "missing services/networks")
    assert set(data) <= {"services", "networks", "volumes"}, (service_id, "unexpected top-level key")
    assert list(data["services"]) == [service_id], (service_id, "service name mismatch")
    service = data["services"][service_id]
    assert service["image"] == PLACEHOLDER, (service_id, "image must be the approved placeholder")
    assert source.count(PLACEHOLDER) == 1, (service_id, "exactly one image placeholder")
    assert service["pull_policy"] == "missing", (service_id, "pull_policy must be missing")
    assert "build" not in service, (service_id, "build context is forbidden")
    assert not re.search(r"(?m)^\s+(?:build|context):", source), (service_id, "build/context key")
    assert not re.search(r":latest\b|:HEAD\b|@sha256:", source), (service_id, "mutable image")
    assert not re.search(SECRET.pattern, source), (service_id, "literal secret")
    for name, value in (service.get("environment") or {}).items():
        assert isinstance(value, str), (service_id, name, "environment value must be a string")
        assert VARIABLE.match(value) or value in NON_SECRET_LITERALS, (
            service_id, name, "literal must be a variable reference or a known non-secret")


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
                assert_template_contract(row["id"], source)

    def test_render_substitutes_only_the_approved_image(self):
        digest = "sha256:" + "a" * 64
        image = "127.0.0.1:5000/harness-playwright-mcp@" + digest
        source = (ROOT / "ops/coolify/playwright-mcp.compose.yaml").read_text(encoding="utf-8")
        rendered = yaml.safe_load(source.replace(PLACEHOLDER, image))
        self.assertEqual(rendered["services"]["playwright-mcp"]["image"], image)
        self.assertEqual(rendered["services"]["playwright-mcp"]["pull_policy"], "missing")
        self.assertEqual(rendered["services"]["playwright-mcp"]["ports"],
                         ["127.0.0.1:18932:8932"])


class NegativeTemplateRegressionTests(unittest.TestCase):
    """Prove the template contract fails closed on unsafe mutations."""

    @classmethod
    def setUpClass(cls):
        cls.source = (ROOT / "ops/coolify/playwright-mcp.compose.yaml").read_text(encoding="utf-8")

    def mutated(self, old, new):
        self.assertEqual(self.source.count(old), 1, old)
        return self.source.replace(old, new, 1)

    def test_rejects_mutable_image_reference(self):
        source = self.mutated(
            "image: '__APPROVED_IMAGE__'",
            "image: '127.0.0.1:5000/harness-playwright-mcp:latest'",
        )
        with self.assertRaises(AssertionError):
            assert_template_contract("playwright-mcp", source)

    def test_rejects_build_context(self):
        source = self.mutated("image: '__APPROVED_IMAGE__'", "build: .\n    image: '__APPROVED_IMAGE__'")
        with self.assertRaises(AssertionError):
            assert_template_contract("playwright-mcp", source)

    def test_rejects_unpinned_pull_policy(self):
        source = self.mutated("pull_policy: missing", "pull_policy: never")
        with self.assertRaises(AssertionError):
            assert_template_contract("playwright-mcp", source)

    def test_rejects_literal_secret(self):
        # Built at runtime so the repository never contains a scanner-shaped token.
        fake = "ghp" + "_" + "not-a-real-token"
        source = self.mutated(
            "MCP_AUTH_TOKEN: '${PLAYWRIGHT_MCP_TOKEN:-}'",
            "MCP_AUTH_TOKEN: '" + fake + "'",
        )
        with self.assertRaises(AssertionError):
            assert_template_contract("playwright-mcp", source)

    def test_rejects_unknown_environment_literal(self):
        source = self.mutated("IDLE_SECONDS: '600'", "IDLE_SECONDS: '601'")
        with self.assertRaises(AssertionError):
            assert_template_contract("playwright-mcp", source)


if __name__ == "__main__":
    unittest.main()
