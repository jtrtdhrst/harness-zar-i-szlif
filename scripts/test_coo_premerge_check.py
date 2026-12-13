"""Adversarial tests for the dormant trusted-check decision layer."""
import json
import unittest
from pathlib import Path

import coo_premerge_check as check
from test_coo_premerge_grant import CHECKS, HEAD, NOW, TRUSTED_SIGNERS, UUIDS, fixture
from coo_premerge_grant import Denied


class CheckDecisionTests(unittest.TestCase):
    def evidence(self, **changes):
        args = {
            "payload": fixture(),
            "expected_repository": "jtrtdhrst/harness-zar-i-szlif",
            "expected_pr": 464,
            "expected_head_sha": HEAD,
            "watched_uuids": UUIDS,
            "reviewer_identity": "independent-cho",
            "approved_sha": HEAD,
            "signer_role": "COO",
            "signer_identity": "coo-agent-identity",
            "now": NOW,
            "trusted_signers": TRUSTED_SIGNERS,
            "revoked_ids": (),
            "required_checks": CHECKS,
            "security_hold": False,
            "publisher_integration_id": 24680,
            "expected_publisher_integration_id": 24680,
            "publisher_source_sha": "f" * 40,
            "trusted_base_sha": "f" * 40,
            "pr_code_executed": False,
        }
        args.update(changes)
        return args

    def test_exact_trusted_evidence_is_decision_only_not_emission(self):
        decision = check.evaluate(**self.evidence())
        self.assertEqual(decision["decision"], "ADMIT_FOR_TRUSTED_PUBLISHER")
        self.assertEqual(decision["grant"]["head_sha"], HEAD)
        self.assertFalse(decision["live_check_armed"])
        self.assertTrue(check.LIVE_CHECK_NOT_ARMED)

    def test_missing_or_shared_publisher_identity_denied(self):
        for identity in (None, 15368, True):
            with self.subTest(identity=identity):
                with self.assertRaisesRegex(Denied, "trusted_publisher"):
                    check.evaluate(**self.evidence(publisher_integration_id=identity))

    def test_wrong_publisher_or_unpinned_source_denied(self):
        with self.assertRaisesRegex(Denied, "trusted_publisher"):
            check.evaluate(**self.evidence(expected_publisher_integration_id=24681))
        with self.assertRaisesRegex(Denied, "publisher_source_unpinned"):
            check.evaluate(**self.evidence(publisher_source_sha="e" * 40))

    def test_pr_controlled_execution_and_missing_signer_denied(self):
        with self.assertRaisesRegex(Denied, "untrusted_pr_code"):
            check.evaluate(**self.evidence(pr_code_executed=True))
        with self.assertRaisesRegex(Denied, "trust_key_unavailable"):
            check.evaluate(**self.evidence(trusted_signers=None))

    def test_stale_head_and_active_hold_denied(self):
        with self.assertRaisesRegex(Denied, "head_sha_mismatch"):
            check.evaluate(**self.evidence(expected_head_sha="a" * 39 + "b"))
        with self.assertRaisesRegex(Denied, "security_hold"):
            check.evaluate(**self.evidence(security_hold=True))

    def test_activation_manifest_is_explicitly_unarmed_and_preserves_baseline(self):
        manifest_path = Path(__file__).with_name("coo_premerge_activation_manifest.json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "NOT_ARMED")
        # Pinned to the verified dedicated publisher App (checks:write);
        # the context is not yet required in the ruleset.
        self.assertEqual(manifest["required_check"]["integration_id"], 5398752)
        self.assertEqual(manifest["trusted_publisher"]["integration_id"], 5398752)
        self.assertEqual(manifest["bypass_actors"], [])
        self.assertEqual(manifest["pull_request_policy"]["required_approving_review_count"], 1)
        self.assertEqual(len(manifest["preserve_required_checks"]), 2)


if __name__ == "__main__":
    unittest.main()
