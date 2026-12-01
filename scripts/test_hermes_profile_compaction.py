"""ZARI-434: fail-closed native Hermes Harness Engineer profile contract.

Uses only stdlib to keep this required PR gate independent from PyYAML/network.
This tests declared source configuration, NOT a live Hermes session.
"""
from pathlib import Path
import unittest

PROFILE = (Path(__file__).resolve().parents[1] /
           "ops/harness/runtime/hermes-profiles/harness-engineer.config.yaml")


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


def violations(document):
    errors = []
    required = {
        ("model", "provider"): "openai-codex",
        ("model", "default"): "gpt-6-luna",
        ("context", "engine"): "compressor",
        ("compression", "enabled"): "true",
        ("compression", "tail_mode"): "lean",
        ("memory", "provider"): "none",
        ("terminal", "backend"): "docker",
        ("terminal", "docker_image_pinned"): "true",
        ("terminal", "docker_volumes"): "[]",
        ("terminal", "docker_extra_args"): "[]",
    }
    for (section, key), expected in required.items():
        if scalar(document, section, key) != expected:
            errors.append(f"{section}.{key}: expected {expected}")
    for key, lower, upper in (("threshold", 0.2, 0.50),
                              ("target_ratio", 0.05, 0.20)):
        try:
            value = float(scalar(document, "compression", key))
            if not lower <= value <= upper:
                errors.append(f"compression.{key}: unsafe budget")
        except (ValueError, TypeError):
            errors.append(f"compression.{key}: missing/invalid")
    for key, minimum in (("max_attempts", 3), ("protect_last_n", 1)):
        try:
            if int(scalar(document, "compression", key)) < minimum:
                errors.append(f"compression.{key}: unsafe setting")
        except (ValueError, TypeError):
            errors.append(f"compression.{key}: missing/invalid")
    if "llmslim" in document.lower():
        errors.append("llmslim must not shadow the native compressor")
    if "  - hermes_otel" not in document:
        errors.append("existing telemetry plugin must remain enabled")
    return errors


class HarnessHermesCompressionGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = PROFILE.read_text(encoding="utf-8")

    def test_allowed_profile(self):
        self.assertEqual([], violations(self.profile))

    def test_deny_unsafe_profile_changes(self):
        negative_cases = {
            "old_llmslim_engine": ("engine: compressor", "engine: llmslim"),
            "model_fallback": ("default: gpt-6-luna", "default: opencode-go"),
            "disabled_compression": ("enabled: true", "enabled: false"),
            "late_compression": ("threshold: 0.48", "threshold: 0.96"),
            "oversized_compaction_tail": ("target_ratio: 0.2", "target_ratio: 0.95"),
            "unsafe_volume": ("docker_volumes: []", "docker_volumes: ['/host:/container']"),
            "telemetry_disabled": ("  - hermes_otel", "  - other_plugin"),
        }
        for name, (before, after) in negative_cases.items():
            with self.subTest(case=name):
                self.assertIn(before, self.profile)
                self.assertTrue(violations(self.profile.replace(before, after, 1)))


if __name__ == "__main__":
    unittest.main()
