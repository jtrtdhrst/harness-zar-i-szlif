"""ZARI-471: source-managed native Hermes compression profile contract.

Uses only stdlib to keep the required PR gate independent from PyYAML/network.
This validates declared source configuration, NOT a live Hermes session.
"""
from pathlib import Path
import unittest

PROFILE_ROOT = (Path(__file__).resolve().parents[1] /
                "ops/harness/runtime/hermes-profiles")
CONTEXT_LIMIT_TOKENS = 272_000
OBSERVED_OVERFLOW_TOKENS = 278_887
ABSOLUTE_THRESHOLD_TOKENS = 180_000

ROLE_PROFILES = {
    "harness-engineer": {
        "file": "harness-engineer.config.yaml",
        "container_memory": "2048",
        "protect_last_n": "8",
        "plugins": ["hermes_otel"],
        "forward_env": ["MULTICA_AGENT_ID", "MULTICA_TASK_ID",
                         "MULTICA_TOKEN", "MULTICA_WORKSPACE_ID", "GH_TOKEN"],
        "writer": True,
    },
    "engineer": {
        "file": "engineer.config.yaml",
        "container_memory": "1024",
        "protect_last_n": "12",
        "plugins": ["llmslim", "hermes_otel"],
        "forward_env": ["MULTICA_AGENT_ID", "MULTICA_TASK_ID",
                         "MULTICA_TOKEN", "MULTICA_WORKSPACE_ID", "GH_TOKEN"],
        "writer": True,
    },
    "mcp-engineer": {
        "file": "mcp-engineer.config.yaml",
        "container_memory": "1024",
        "protect_last_n": "12",
        "plugins": ["llmslim", "traceverse_hermes_otel"],
        "forward_env": ["MULTICA_AGENT_ID", "MULTICA_TASK_ID",
                         "MULTICA_TOKEN", "MULTICA_WORKSPACE_ID", "GH_TOKEN"],
        "writer": True,
    },
    "ui-qa": {
        "file": "ui-qa.config.yaml",
        "container_memory": "1024",
        "protect_last_n": "12",
        "plugins": ["llmslim", "traceverse_hermes_otel"],
        "forward_env": ["MULTICA_AGENT_ID", "MULTICA_TASK_ID",
                         "MULTICA_TOKEN", "MULTICA_WORKSPACE_ID"],
        "writer": False,
    },
}

ROLE_OVERLAYS = {
    role: {
        "file": f"{role}-compression-overlay.yaml",
        "protect_last_n": "12",
    }
    for role in ("cho", "coo")
}


def scalar(document, section, key):
    in_section = False
    for line in document.splitlines():
        if line == section + ":":
            in_section = True
            continue
        if in_section and line and not line.startswith((" ", "#")):
            break
        if in_section and line.startswith("  " + key + ":"):
            return line.split(":", 1)[1].split(" #", 1)[0].strip().strip('"')
    return None


def list_items(document, section, key):
    in_section = False
    lines = document.splitlines()
    for index, line in enumerate(lines):
        if line == section + ":":
            in_section = True
            continue
        if in_section and line and not line.startswith(" "):
            break
        if in_section and line == "  " + key + ":":
            base_indent = len(line) - len(line.lstrip())
            values = []
            for candidate in lines[index + 1:]:
                if not candidate.strip():
                    continue
                indent = len(candidate) - len(candidate.lstrip())
                if candidate.strip().startswith("- "):
                    if indent < base_indent:
                        break
                    values.append(candidate.strip()[2:].strip().strip('"'))
                elif indent <= base_indent:
                    break
            return values
    return []


def violations(document, role, spec):
    errors = []
    required = {
        ("model", "provider"): "openai-codex",
        ("model", "default"): "gpt-6-luna",
        ("context", "engine"): "compressor",
        ("compression", "enabled"): "true",
        ("compression", "threshold"): "0.48",
        ("compression", "threshold_tokens"): str(ABSOLUTE_THRESHOLD_TOKENS),
        ("compression", "target_ratio"): "0.2",
        ("compression", "tail_mode"): "lean",
        ("compression", "protect_first_n"): "3",
        ("compression", "protect_last_n"): spec["protect_last_n"],
        ("compression", "min_tail_user_messages"): "1",
        ("compression", "max_attempts"): "3",
        ("compression", "idle_compact_after_seconds"): "1800",
        ("compression", "proactive_prune_tokens"): "160000",
        ("compression", "proactive_prune_min_result_chars"): "8000",
        ("compression", "proactive_prune_min_reclaim_tokens"): "4096",
        ("memory", "provider"): "none",
        ("terminal", "backend"): "docker",
        ("terminal", "docker_image_pinned"): "true",
        ("terminal", "docker_mount_cwd_to_workspace"): "true",
        ("terminal", "docker_run_as_host_user"): "false",
        ("terminal", "container_memory"): spec["container_memory"],
        ("terminal", "container_persistent"): "false",
        ("terminal", "docker_persist_across_processes"): "false",
        ("terminal", "docker_volumes"): "[]",
        ("terminal", "docker_extra_args"): "[]",
    }
    for (section, key), expected in required.items():
        if scalar(document, section, key) != expected:
            errors.append(f"{role}: {section}.{key} must be {expected}")

    try:
        if int(scalar(document, "compression", "threshold_tokens")) >= min(
                CONTEXT_LIMIT_TOKENS * 0.75, OBSERVED_OVERFLOW_TOKENS):
            errors.append(f"{role}: absolute threshold does not precede overflow")
    except (ValueError, TypeError):
        pass  # The missing/invalid scalar is reported above.

    if list_items(document, "plugins", "enabled") != spec["plugins"]:
        errors.append(f"{role}: role-specific plugin set changed")
    if list_items(document, "terminal", "docker_forward_env") != spec["forward_env"]:
        errors.append(f"{role}: role-specific forwarded credentials changed")

    git_identity_keys = (
        "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0",
        "GIT_CONFIG_VALUE_0",
    )
    if spec["writer"]:
        if "GH_TOKEN" not in spec["forward_env"]:
            errors.append(f"{role}: writer role lost its scoped token forwarding")
        if any(f"    {key}:" not in document for key in git_identity_keys):
            errors.append(f"{role}: managed writer Git identity/config changed")
    elif "GH_TOKEN" in spec["forward_env"] or any(
            f"    {key}:" in document for key in git_identity_keys):
        errors.append(f"{role}: read-only role gained writer credentials")

    return errors


class HermesProfileCompressionGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profiles = {
            role: (PROFILE_ROOT / spec["file"]).read_text(encoding="utf-8")
            for role, spec in ROLE_PROFILES.items()
        }

    def test_only_the_four_authorized_source_profiles_are_in_scope(self):
        expected = {spec["file"] for spec in ROLE_PROFILES.values()}
        actual = {path.name for path in PROFILE_ROOT.glob("*.config.yaml")}
        self.assertEqual(expected, actual)

    def test_cho_and_coo_use_narrow_native_overlays(self):
        expected = {spec["file"] for spec in ROLE_OVERLAYS.values()}
        actual = {path.name for path in PROFILE_ROOT.glob("*-compression-overlay.yaml")}
        self.assertEqual(expected, actual)
        for role, spec in ROLE_OVERLAYS.items():
            with self.subTest(role=role):
                document = (PROFILE_ROOT / spec["file"]).read_text(encoding="utf-8")
                top_level = [line[:-1] for line in document.splitlines()
                             if line and not line[0].isspace() and not line.startswith("#")]
                self.assertEqual(top_level.count("context"), 1)
                self.assertEqual(top_level.count("compression"), 1)
                self.assertEqual(set(top_level), {"context", "compression"})
                self.assertEqual(scalar(document, "context", "engine"), "compressor")
                expected = {
                    "enabled": "true", "threshold": "0.48", "threshold_tokens": "180000",
                    "target_ratio": "0.2", "tail_mode": "lean", "protect_first_n": "3",
                    "protect_last_n": spec["protect_last_n"], "min_tail_user_messages": "1",
                    "max_attempts": "3", "idle_compact_after_seconds": "1800",
                    "proactive_prune_tokens": "160000", "proactive_prune_min_result_chars": "8000",
                    "proactive_prune_min_reclaim_tokens": "4096",
                }
                for key, value in expected.items():
                    self.assertEqual(scalar(document, "compression", key), value)
                for forbidden in ("model:", "mcp_servers:", "memory:", "plugins:", "terminal:",
                                  "auth:", "secrets:", "credentials:", "fallback_providers:",
                                  "fallback_chain:", "fallback_model:", "credential_pool:",
                                  "credential_ref:", "api_key:", "provider_retry:", "retry_after:",
                                  "GH_TOKEN", "openai-codex"):
                    self.assertNotIn(forbidden, document)

    def test_every_supported_role_uses_native_pre_overflow_compression(self):
        for role, spec in ROLE_PROFILES.items():
            with self.subTest(role=role):
                self.assertEqual([], violations(self.profiles[role], role, spec))

    def test_unsafe_compression_and_role_scope_changes_are_denied(self):
        profile = self.profiles["harness-engineer"]
        negatives = {
            "llmslim_context_engine": ("engine: compressor", "engine: llmslim"),
            "model_fallback": ("default: gpt-6-luna", "default: opencode-go"),
            "disabled_compression": ("enabled: true", "enabled: false"),
            "late_absolute_threshold": (
                "threshold_tokens: 180000", "threshold_tokens: 272001"),
            "too_frequent_prune": (
                "proactive_prune_tokens: 160000", "proactive_prune_tokens: 48000"),
            "oversized_compaction_tail": ("target_ratio: 0.2", "target_ratio: 0.95"),
            "drop_recent_user_instruction": (
                "min_tail_user_messages: 1", "min_tail_user_messages: 0"),
            "prune_small_results": (
                "proactive_prune_min_result_chars: 8000",
                "proactive_prune_min_result_chars: 200"),
            "prompt_cache_churn": (
                "proactive_prune_min_reclaim_tokens: 4096",
                "proactive_prune_min_reclaim_tokens: 0"),
            "unsafe_volume": ("docker_volumes: []", "docker_volumes: ['/host:/container']"),
        }
        for name, (before, after) in negatives.items():
            with self.subTest(case=name):
                self.assertIn(before, profile)
                self.assertTrue(violations(
                    profile.replace(before, after, 1),
                    "harness-engineer", ROLE_PROFILES["harness-engineer"]))

        ui_qa = self.profiles["ui-qa"].replace(
            "    - MULTICA_WORKSPACE_ID",
            "    - MULTICA_WORKSPACE_ID\n    - GH_TOKEN", 1)
        self.assertTrue(violations(ui_qa, "ui-qa", ROLE_PROFILES["ui-qa"]))


if __name__ == "__main__":
    unittest.main()
