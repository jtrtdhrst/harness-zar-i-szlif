"""Source-only regression for the existing Coolify-managed Hermes gateway config.

Never starts or modifies a production service. Run: python3 -m unittest -v
ops/hermes/test_gateway_foreground.py
"""
import json
import pathlib
import unittest

CONFIG = json.loads((pathlib.Path(__file__).with_name("gateway-foreground.json")).read_text())

class GatewayForegroundConfigTests(unittest.TestCase):
    def test_scoped_to_existing_service(self):
        r = CONFIG["resource"]
        self.assertEqual((r["platform"], r["type"]), ("coolify", "service"))
        self.assertEqual(r["uuid"], "fpe7gmkwires5abh6byx2os5")
        self.assertEqual(r["compose_service"], "hermes")

    def test_preserves_pinned_image_and_adds_only_supported_foreground_flag(self):
        b = CONFIG["baseline"]
        d = CONFIG["desired"]
        self.assertEqual(b["image"], "nousresearch/hermes-agent:v0.22.5")
        self.assertEqual(b["image_id"], "sha256:9c5561579f3ffdf333401797094ac3a743738d6c25d40f4331c7bf77b694238d")
        self.assertEqual(b["command"], ["gateway", "run"])
        self.assertEqual(d["command"], b["command"] + ["--no-supervise"])

    def test_independent_release_gate_cannot_be_waived(self):
        a = CONFIG["admission"]
        self.assertTrue(all(a.values()), a)
        self.assertIn("require_coo_exact_sha_uuid_hold", a)

    def test_recovery_is_exact_and_never_automatically_reenables_old_behavior(self):
        self.assertEqual(CONFIG["rollback"]["restore_only_command"], CONFIG["baseline"]["command"])
        self.assertEqual(CONFIG["rollback"]["mode"], "native_coolify_service_configuration")
        self.assertTrue(CONFIG["rollback"]["never_bypass_hold"])

    def test_live_acceptance_is_explicit_not_ci_proxy(self):
        v = CONFIG["verification"]
        self.assertTrue(all(value is True for key,value in v.items() if isinstance(value,bool)))
        self.assertIn("two consecutive", v["health"])
        self.assertTrue(v["native_hermes_gateway_live"])

if __name__ == "__main__":
    unittest.main()
