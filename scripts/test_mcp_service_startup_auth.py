"""Run the service-local MCP startup/auth regression suites.

Each suite lives inside its own service root and is also runnable alone:

    cd mcp/<service> && node --test <file>

A service may keep more than one focused suite (Emailens also owns the bridge
request queue/lifecycle regression). This module only invokes them; it is not a
release controller, needs no credential and touches no Coolify resource. It
fails closed when a suite is missing, when it is not covered by the service
watch path, or when a suite loses its embedded negative controls.
"""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LANES = ROOT / "ops/release-lanes.json"
sys.path.insert(0, str(ROOT / "scripts"))
import native_watch_paths as watch_contract  # noqa: E402

# Observed startup/auth requirement per service, covered by the named suite.
# A service may keep more than one focused suite (Emailens also owns the
# request queue/lifecycle regression).
SERVICE_SUITES = {
    "emailens-mcp": ("tests/startup-auth.test.mjs", "tests/queue-lifecycle.test.mjs"),
    "mantic-mcp": ("tests/startup-auth.test.mjs",),
    "plasmic-mcp": ("tests/startup-config.test.mjs",),
    "playwright-mcp": ("tests/startup-config.test.mjs",),
    "supabase-mcp": ("tests/startup-auth.test.mjs",),
    "ubuntu-mcp": ("tests/compose-candidate.test.mjs",),
}


def migrations():
    """Only the six image-service migrations carry a service-local suite."""
    data = json.loads(LANES.read_text(encoding="utf-8"))
    image_services = {row["id"] for row in json.loads(
        (ROOT / "ops/coolify/image-services.json").read_text(encoding="utf-8"))["services"]}
    return {row["service"]: row for row in data["native_git_migrations"]
            if row["service"] in image_services}


class McpServiceStartupAuthTests(unittest.TestCase):
    def test_exactly_the_authorized_services_have_a_local_suite(self):
        self.assertEqual(set(SERVICE_SUITES), set(migrations()))

    def test_each_suite_is_inside_its_service_and_covered_by_the_watch_path(self):
        for service, relatives in SERVICE_SUITES.items():
            for relative in relatives:
                with self.subTest(service=service, suite=relative):
                    root = ROOT / "mcp" / service
                    suite = root / relative
                    self.assertTrue(suite.is_file(), f"{service}: missing {relative}")
                    self.assertTrue(suite.resolve().is_relative_to(root.resolve()))
                    watch_paths = migrations()[service]["watch_paths"]
                    watch_contract.validate_app(service, watch_paths)
                    relative_suite = str(suite.relative_to(ROOT))
                    self.assertEqual(
                        watch_contract.match_paths([relative_suite], watch_paths),
                        [relative_suite],
                        f"{service}: suite outside its watch path")

    def test_each_suite_keeps_negative_controls_and_no_credential(self):
        # The suites contain scanner *patterns*; only a real-shaped credential
        # value (or a private-key block) is rejected.
        secret_value = re.compile(
            r"(?:ghp_|github_pat_)[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}"
            r"|sk-[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----")
        for service, relatives in SERVICE_SUITES.items():
            for relative in relatives:
                with self.subTest(service=service, suite=relative):
                    text = (ROOT / "mcp" / service / relative).read_text(encoding="utf-8")
                    self.assertIn("negative controls", text.lower())
                    self.assertIsNone(secret_value.search(text), service)

    def test_every_suite_passes_with_node(self):
        for service, relatives in SERVICE_SUITES.items():
            for relative in relatives:
                with self.subTest(service=service, suite=relative):
                    root = ROOT / "mcp" / service
                    result = subprocess.run(
                        ["node", "--test", relative],
                        cwd=root, capture_output=True, text=True, timeout=180,
                    )
                    self.assertEqual(
                        result.returncode, 0,
                        f"{service}:{relative}\n{result.stdout}\n{result.stderr}")


if __name__ == "__main__":
    unittest.main()
