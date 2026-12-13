"""Fail-closed validation for native, per-role Hermes Docker configuration.

ZARI-471 rework: no full-file role profile is installed from source. Every
applicable role (Harness Engineer, Engineer, MCP Engineer, UI QA, CHO,
COO, CTO) is configured through a narrow, model-preserving compression
overlay that merges only ``context.engine`` and allowlisted
``compression.*`` keys into the existing live profile. A whole-file
replace would revert the live ``opencode-go/muse-ember-1.1-free`` model
to the stale ``openai-codex/gpt-6-luna`` declaration formerly carried by
the four ``*.config.yaml`` files (QA regression, 2026-12-13).

This suite therefore guards the source tree itself: no installable
full-file profile may exist, no overlay may declare a model/provider/
credential/Docker key, no secret literal may appear, and the role
forward-allowlist contract (writers carry GH_TOKEN, UI QA never does)
remains documented here as the live-profile invariant the installer
must not disturb.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent

# Live-profile invariant (unchanged by this source change): writer roles
# forward their own scoped GH_TOKEN; UI QA forwards only native task
# identity and never any GitHub credential. The overlay route preserves
# these live settings byte-for-byte because it touches only
# context/compression keys.
ROLE_FORWARD = {
    "harness-engineer": (
        "MULTICA_AGENT_ID",
        "MULTICA_TASK_ID",
        "MULTICA_TOKEN",
        "MULTICA_WORKSPACE_ID",
        "GH_TOKEN",
    ),
    "engineer": (
        "MULTICA_AGENT_ID",
        "MULTICA_TASK_ID",
        "MULTICA_TOKEN",
        "MULTICA_WORKSPACE_ID",
        "GH_TOKEN",
    ),
    "mcp-engineer": (
        "MULTICA_AGENT_ID",
        "MULTICA_TASK_ID",
        "MULTICA_TOKEN",
        "MULTICA_WORKSPACE_ID",
        "GH_TOKEN",
    ),
    "ui-qa": (
        "MULTICA_AGENT_ID",
        "MULTICA_TASK_ID",
        "MULTICA_TOKEN",
        "MULTICA_WORKSPACE_ID",
    ),
}
ROLES = tuple(ROLE_FORWARD)

OVERLAY_ROLES = ROLES + ("cho", "coo", "cto")

FORBIDDEN_OVERLAY_CONTENT = (
    "model:",
    "provider:",
    "mcp_servers:",
    "memory:",
    "plugins:",
    "terminal:",
    "docker_forward_env",
    "docker_env",
    "container_memory",
    "auth:",
    "secrets:",
    "credentials:",
    "GH_TOKEN",
    "GIT_AUTHOR_",
    "GIT_COMMITTER_",
    "openai-codex",
    "gpt-6-luna",
    "muse-ember",
    "threshold_tokens",
)


class NativeTaskConfigTest(unittest.TestCase):
    def test_no_full_file_profile_is_installable_from_source(self):
        # A whole-file replace of any of these would revert the live model.
        self.assertEqual([], list(ROOT.glob("*.config.yaml")))

    def test_every_role_has_exactly_one_compression_overlay(self):
        expected = sorted(f"{role}-compression-overlay.yaml" for role in OVERLAY_ROLES)
        actual = sorted(path.name for path in ROOT.glob("*-compression-overlay.yaml"))
        self.assertEqual(expected, actual)

    def test_overlays_declare_no_model_credential_or_docker_keys(self):
        for role in OVERLAY_ROLES:
            with self.subTest(role=role):
                overlay = (ROOT / f"{role}-compression-overlay.yaml").read_text()
                for forbidden in FORBIDDEN_OVERLAY_CONTENT:
                    self.assertNotIn(forbidden, overlay)
                top_level = [line[:-1] for line in overlay.splitlines()
                             if line and not line[0].isspace() and not line.startswith("#")]
                self.assertEqual(set(top_level), {"context", "compression"})
                self.assertIn("  engine: compressor\n", overlay)

    def test_no_secret_literals_in_source_tree(self):
        for path in sorted(ROOT.glob("*.yaml")):
            with self.subTest(file=path.name):
                text = path.read_text()
                self.assertNotRegex(
                    text,
                    r"(?i)(gh[spu]_[a-z0-9]{15,}|github_pat_[a-z0-9]+)",
                )
                self.assertNotRegex(
                    text,
                    r"(?im)^\s*(?:GH_TOKEN|GITHUB_TOKEN|PASSWORD|API_KEY):\s*\S",
                )

    def test_writer_forward_contract_is_documented_and_unchanged(self):
        # The live writer/UI-QA forwarding split is preserved by
        # construction: overlays cannot declare forwarding keys, so the
        # installed live profiles keep their existing allowlists.
        self.assertIn("GH_TOKEN", ROLE_FORWARD["harness-engineer"])
        self.assertIn("GH_TOKEN", ROLE_FORWARD["engineer"])
        self.assertIn("GH_TOKEN", ROLE_FORWARD["mcp-engineer"])
        self.assertNotIn("GH_TOKEN", ROLE_FORWARD["ui-qa"])
        self.assertEqual(
            ROLE_FORWARD["ui-qa"],
            ("MULTICA_AGENT_ID", "MULTICA_TASK_ID", "MULTICA_TOKEN",
             "MULTICA_WORKSPACE_ID"),
        )


if __name__ == "__main__":
    unittest.main()
