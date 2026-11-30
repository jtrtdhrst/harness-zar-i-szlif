"""Fail-closed validation for native, per-role Hermes Docker configuration."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent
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
    ),
    "ui-qa": (
        "MULTICA_AGENT_ID",
        "MULTICA_TASK_ID",
        "MULTICA_TOKEN",
        "MULTICA_WORKSPACE_ID",
    ),
}
ROLES = tuple(ROLE_FORWARD)
PUBLIC_ENV = {
    "MULTICA_CLI_PATH": "/usr/local/bin/multica",
    "MULTICA_SERVER_URL": "https://multica.zariszlif.pl",
}
BOT_GIT_ENV = {
    "GIT_AUTHOR_NAME": '"coolify-zar-i-szlif[bot]"',
    "GIT_AUTHOR_EMAIL": '"345433663+coolify-zar-i-szlif[bot]@users.noreply.github.com"',
    "GIT_COMMITTER_NAME": '"coolify-zar-i-szlif[bot]"',
    "GIT_COMMITTER_EMAIL": '"345433663+coolify-zar-i-szlif[bot]@users.noreply.github.com"',
}


class NativeTaskConfigTest(unittest.TestCase):
    def test_role_scoped_docker_config(self):
        for role in ROLES:
            with self.subTest(role=role):
                config = (ROOT / f"{role}.config.yaml").read_text()
                self.assertIn("  provider: openai-codex\n", config)
                self.assertIn("gpt-6-luna", config)
                self.assertIn("  backend: docker\n", config)
                self.assertIn("  docker_image_pinned: true\n", config)
                self.assertIn("  docker_mount_cwd_to_workspace: true\n", config)
                self.assertIn("  docker_volumes: []\n", config)
                self.assertIn("  docker_extra_args: []\n", config)
                self.assertIn("  container_persistent: false\n", config)
                self.assertNotIn("docker_shared_container_key:", config)
                m = re.search(
                    r"(?m)^  docker_forward_env:\n((?:    - [A-Z_]+\n)+)",
                    config,
                )
                self.assertIsNotNone(m)
                actual = tuple(
                    line.strip()[2:].strip() for line in m.group(1).splitlines()
                )
                self.assertEqual(actual, ROLE_FORWARD[role])
                e = re.search(
                    r"(?m)^  docker_env:\n((?:    [A-Z_]+: [^\n]+\n)+)",
                    config,
                )
                self.assertIsNotNone(e)
                env = dict(
                    line.strip().split(": ", 1)
                    for line in e.group(1).splitlines()
                )
                self.assertEqual(
                    env,
                    {**PUBLIC_ENV, **(BOT_GIT_ENV if role == "harness-engineer" else {})},
                )
                if role == "harness-engineer":
                    # Production currently runs hermes_otel with 34 hooks.
                    # Keep its exact plugin ID across profile projection.
                    self.assertIn("  - hermes_otel\n", config)
                    self.assertIn("    hermes_otel:\n", config)
                    self.assertNotIn("traceverse_hermes_otel", config)
                # Static bot identity is permitted only in the Harness writer profile.
                self.assertEqual(
                    sorted(k for k in env if k.startswith("GIT_")),
                    sorted(BOT_GIT_ENV) if role == "harness-engineer" else [],
                )
                self.assertNotRegex(
                    config,
                    r"(?i)(gh[spu]_[a-z0-9]{15,}|github_pat_[a-z0-9]+)",
                )
                self.assertNotRegex(
                    config,
                    r"(?im)^\s*(?:GH_TOKEN|GITHUB_TOKEN|PASSWORD|API_KEY):\s*\S",
                )

    def test_exact_expected_role_profiles(self):
        names = sorted(path.name for path in ROOT.glob("*.config.yaml"))
        self.assertEqual(names, sorted(f"{role}.config.yaml" for role in ROLES))

    def test_read_only_roles_never_receive_github_token(self):
        for role in ("ui-qa", "mcp-engineer"):
            config = (ROOT / f"{role}.config.yaml").read_text()
            self.assertNotIn("GH_TOKEN", config)
            self.assertNotIn("GITHUB_TOKEN", config)


if __name__ == "__main__":
    unittest.main()
