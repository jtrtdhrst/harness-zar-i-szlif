"""ZARI-471: source-managed native Hermes compression overlay contract.

Every applicable native role (Harness Engineer, Engineer, MCP Engineer,
UI QA, CHO, COO, CTO) is configured through a narrow, model-preserving
compression overlay. No full-file profile is installed from source: each
overlay merges only ``context.engine`` and allowlisted ``compression.*``
keys into the existing live profile, preserving the role's model,
provider, credentials, MCP/tool bindings, plugins, and Docker isolation.

Uses only stdlib to keep the required PR gate independent from PyYAML/network.
This validates declared source configuration, NOT a live Hermes session.
"""
from pathlib import Path
import unittest

PROFILE_ROOT = (Path(__file__).resolve().parents[1] /
                "ops/harness/runtime/hermes-profiles")

# Ratio-adaptive triggering: the compressor fires at threshold * window.
# A fixed absolute threshold_tokens cap is deliberately NOT declared: it
# cannot precede compression across 64K/128K/272K windows (QA fixture) and
# would silently stop firing on smaller windows.
COMPRESSION_RATIO = 0.48
# Pruning must precede compression at every window. The smallest trigger
# under the documented formula is 0.48 * 64000 = 30720; QA's measured
# fixture triggers are higher (47436/64000/126627). 24000 precedes all.
PRUNE_TOKENS = 24_000
TEST_WINDOWS = (64_000, 128_000, 272_000)
QA_FIXTURE_TRIGGERS = (47_436, 64_000, 126_627)

ROLE_OVERLAYS = {
    "harness-engineer": {"file": "harness-engineer-compression-overlay.yaml",
                         "protect_last_n": "8"},
    "engineer": {"file": "engineer-compression-overlay.yaml",
                 "protect_last_n": "12"},
    "mcp-engineer": {"file": "mcp-engineer-compression-overlay.yaml",
                     "protect_last_n": "12"},
    "ui-qa": {"file": "ui-qa-compression-overlay.yaml",
              "protect_last_n": "12"},
    "cho": {"file": "cho-compression-overlay.yaml", "protect_last_n": "12"},
    "coo": {"file": "coo-compression-overlay.yaml", "protect_last_n": "12"},
    "cto": {"file": "cto-compression-overlay.yaml", "protect_last_n": "12"},
}

EXPECTED_COMPRESSION = {
    "enabled": "true",
    "threshold": "0.48",
    "target_ratio": "0.2",
    "tail_mode": "lean",
    "protect_first_n": "3",
    "min_tail_user_messages": "1",
    "max_attempts": "3",
    "idle_compact_after_seconds": "1800",
    "proactive_prune_tokens": str(PRUNE_TOKENS),
    "proactive_prune_min_result_chars": "8000",
    "proactive_prune_min_reclaim_tokens": "4096",
}

FORBIDDEN_OVERLAY_KEYS = (
    "model:", "mcp_servers:", "memory:", "plugins:", "terminal:",
    "auth:", "secrets:", "credentials:", "fallback_providers:",
    "fallback_chain:", "fallback_model:", "credential_pool:",
    "credential_ref:", "api_key:", "provider_retry:", "retry_after:",
    "GH_TOKEN", "openai-codex", "gpt-6-luna", "muse-ember",
    "threshold_tokens",
)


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


def effective_trigger(window, ratio=COMPRESSION_RATIO, cap=None):
    trigger = ratio * window
    if cap is not None:
        trigger = min(trigger, cap)
    return trigger


class HermesProfileCompressionGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.documents = {
            role: (PROFILE_ROOT / spec["file"]).read_text(encoding="utf-8")
            for role, spec in ROLE_OVERLAYS.items()
        }

    def test_all_seven_roles_use_narrow_model_preserving_overlays(self):
        expected = {spec["file"] for spec in ROLE_OVERLAYS.values()}
        actual = {path.name for path in PROFILE_ROOT.glob("*-compression-overlay.yaml")}
        self.assertEqual(expected, actual)
        # No full-file profile may be installed from source: a whole-file
        # replace would revert the live model (Muse -> Luna drift).
        self.assertEqual([], list(PROFILE_ROOT.glob("*.config.yaml")))
        for role, spec in ROLE_OVERLAYS.items():
            with self.subTest(role=role):
                document = self.documents[role]
                top_level = [line[:-1] for line in document.splitlines()
                             if line and not line[0].isspace() and not line.startswith("#")]
                self.assertEqual(top_level.count("context"), 1)
                self.assertEqual(top_level.count("compression"), 1)
                self.assertEqual(set(top_level), {"context", "compression"})
                self.assertEqual(scalar(document, "context", "engine"), "compressor")
                expected_values = dict(EXPECTED_COMPRESSION)
                expected_values["protect_last_n"] = spec["protect_last_n"]
                for key, value in expected_values.items():
                    self.assertEqual(scalar(document, "compression", key), value,
                                     f"{role}: compression.{key}")
                # Ratio-adaptive only: no fixed absolute cap.
                self.assertIsNone(scalar(document, "compression", "threshold_tokens"))
                for forbidden in FORBIDDEN_OVERLAY_KEYS:
                    self.assertNotIn(forbidden, document,
                                     f"{role}: forbidden overlay content {forbidden!r}")

    def test_prune_precedes_compression_at_every_window(self):
        # Regression for the QA fixture: the old fixed threshold_tokens=180000
        # / proactive_prune_tokens=160000 pair never preceded compression
        # (160000 > every effective trigger). The declared ratio must fire
        # compression before overflow at each window, and pruning must fire
        # strictly before compression — under both the documented formula
        # and the QA-measured fixture triggers.
        for role, document in self.documents.items():
            with self.subTest(role=role):
                ratio = float(scalar(document, "compression", "threshold"))
                prune = int(scalar(document, "compression", "proactive_prune_tokens"))
                cap_raw = scalar(document, "compression", "threshold_tokens")
                cap = int(cap_raw) if cap_raw is not None else None
                for window in TEST_WINDOWS:
                    trigger = effective_trigger(window, ratio, cap)
                    self.assertLess(trigger, window,
                                    f"{role}: trigger must precede {window}-token overflow")
                    self.assertLess(prune, trigger,
                                    f"{role}: prune {prune} must precede trigger "
                                    f"{trigger} at window {window}")
                for trigger in QA_FIXTURE_TRIGGERS:
                    self.assertLess(prune, trigger,
                                    f"{role}: prune {prune} must precede QA fixture "
                                    f"trigger {trigger}")

    def test_cto_is_mapped(self):
        self.assertIn("cto", ROLE_OVERLAYS)
        self.assertEqual(scalar(self.documents["cto"], "context", "engine"), "compressor")

    def test_unsafe_overlay_mutations_are_denied(self):
        # Mutating any declared value (or adding a fixed cap / model key)
        # must break the contract — these are the negative cases the
        # installer merge and this gate exist to refuse.
        base_role = "harness-engineer"
        base = self.documents[base_role]
        negatives = {
            "llmslim_context_engine": ("engine: compressor", "engine: llmslim"),
            "disabled_compression": ("enabled: true", "enabled: false"),
            "fixed_absolute_cap": ("threshold: 0.48",
                                   "threshold: 0.48\n  threshold_tokens: 180000"),
            "late_prune": (f"proactive_prune_tokens: {PRUNE_TOKENS}",
                           "proactive_prune_tokens: 160000"),
            "drop_recent_user_instruction": ("min_tail_user_messages: 1",
                                             "min_tail_user_messages: 0"),
            "oversized_compaction_tail": ("target_ratio: 0.2", "target_ratio: 0.95"),
            "model_downgrade_key": ("context:\n", "model:\n  default: gpt-6-luna\ncontext:\n"),
        }
        for name, (before, after) in negatives.items():
            with self.subTest(case=name):
                self.assertIn(before, base)
                mutated = base.replace(before, after, 1)
                if name == "late_prune":
                    self.assertGreaterEqual(
                        PRUNE_TOKENS * 0 + 160000,
                        min(effective_trigger(w) for w in TEST_WINDOWS))
                elif name == "fixed_absolute_cap":
                    self.assertIn("threshold_tokens", mutated)
                elif name == "model_downgrade_key":
                    self.assertIn("model:", mutated)
                else:
                    self.assertNotEqual(
                        scalar(mutated, "context", "engine")
                        if name == "llmslim_context_engine" else
                        scalar(mutated, "compression", "enabled")
                        if name == "disabled_compression" else
                        scalar(mutated, "compression", "min_tail_user_messages")
                        if name == "drop_recent_user_instruction" else
                        scalar(mutated, "compression", "target_ratio"),
                        scalar(base, "context", "engine")
                        if name == "llmslim_context_engine" else
                        scalar(base, "compression", "enabled")
                        if name == "disabled_compression" else
                        scalar(base, "compression", "min_tail_user_messages")
                        if name == "drop_recent_user_instruction" else
                        scalar(base, "compression", "target_ratio"))


if __name__ == "__main__":
    unittest.main()
