"""Adversarial unit tests for the dormant COO pre-merge grant verifier."""
import copy
import unittest

import coo_premerge_grant as gate

KEY = b"fixture-only-secret-key-not-for-production"
HEAD = "a" * 40
UUIDS = ["service-alpha", "service-beta"]
NOW = "2026-12-11T18:00:00Z"
CHECKS = {"PR baseline": True, "Verify GitHub PR and main checkout": True}


def fixture(**changes):
    payload = {
        "schema_version": 1,
        "grant_id": "grant-464-unique-001",
        "issuer_role": "COO",
        "issuer": "coo-agent-identity",
        "repository": gate.REPOSITORY,
        "pr": 464,
        "head_sha": HEAD,
        "watched_uuids": UUIDS.copy(),
        "approved_sha": HEAD,
        "required_checks": CHECKS.copy(),
        "not_before": "2026-12-11T17:00:00Z",
        "expires_at": "2026-12-11T19:00:00Z",
    }
    payload.update(changes)
    payload["signature"] = gate.sign_for_test(payload, KEY)
    return payload


def verify(payload=None, **overrides):
    args = dict(
        expected_repository=gate.REPOSITORY, expected_pr=464,
        expected_head_sha=HEAD, watched_uuids=UUIDS,
        reviewer_identity="independent-cho", approved_sha=HEAD,
        signer_role="COO", signer_identity="coo-agent-identity", now=NOW,
        trust_key=KEY, revoked_ids=(), required_checks=CHECKS,
        security_hold=False,
    )
    args.update(overrides)
    return gate.verify(fixture() if payload is None else payload, **args)


class GrantVerifierTests(unittest.TestCase):
    def denied(self, reason, payload=None, **kwargs):
        with self.assertRaises(gate.Denied) as caught:
            verify(payload, **kwargs)
        self.assertEqual(str(caught.exception), reason)

    def test_valid_exact_signed_contract_admits(self):
        result = verify()
        self.assertTrue(result["admit"])
        self.assertEqual(result["head_sha"], HEAD)
        self.assertEqual(result["watched_uuids"], UUIDS)

    def test_signature_is_canonical_and_constant_time_checked(self):
        payload = fixture()
        payload["untrusted_comment"] = "unsigned user/agent comment cannot authorize"
        self.denied("signature_invalid", payload)

    def test_missing_or_forged_signature_denied(self):
        payload = fixture()
        payload.pop("signature")
        self.denied("signature_missing_or_malformed", payload)
        payload = fixture()
        payload["signature"] = "0" * 64
        self.denied("signature_invalid", payload)

    def test_missing_key_denied_without_fallback(self):
        self.denied("trust_key_unavailable", trust_key=None)
        self.denied("trust_key_unavailable", trust_key=b"")

    def test_modified_head_repository_pr_or_uuids_denied(self):
        self.denied("head_sha_mismatch", expected_head_sha="b" * 40)
        self.denied("repository_mismatch", expected_repository="other/repo")
        self.denied("pr_mismatch", expected_pr=465)
        self.denied("watched_uuids_mismatch", watched_uuids=["service-alpha"])

    def test_duplicate_or_unsorted_uuid_contract_denied(self):
        payload = fixture(watched_uuids=["service-alpha", "service-alpha"])
        self.denied("watched_uuids_mismatch", payload, watched_uuids=["service-alpha", "service-alpha"])
        self.denied("watched_uuids_mismatch", watched_uuids=["service-beta", "service-alpha"])

    def test_wrong_or_stale_issuer_denied(self):
        self.denied("wrong_issuer_role", signer_role="Harness Engineer")
        self.denied("wrong_issuer", signer_identity="other-coo")
        payload = fixture(issuer="stale-coo")
        self.denied("wrong_issuer", payload)

    def test_expiry_window_and_revocation_denied(self):
        payload = fixture(expires_at="2026-12-11T17:59:59Z")
        self.denied("grant_not_current", payload)
        payload = fixture(not_before="2026-12-11T18:00:00Z")
        self.denied("grant_not_current", payload, now="2026-12-11T17:59:59Z")
        self.denied("grant_revoked", revoked_ids=["grant-464-unique-001"])

    def test_stale_or_self_review_denied(self):
        self.denied("independent_review_stale_or_missing", approved_sha="b" * 40)
        self.denied("independent_review_missing_or_self_authored", reviewer_identity="coo-agent-identity")
        payload = fixture(approved_sha="b" * 40)
        self.denied("independent_review_stale_or_missing", payload)

    def test_missing_failed_or_forged_required_checks_denied(self):
        self.denied("required_checks_missing_or_failed", required_checks=None)
        self.denied("required_checks_missing_or_failed", required_checks={"PR baseline": False})
        payload = fixture(required_checks={"Paperclip Review": True})
        self.denied("required_checks_mismatch", payload)

    def test_security_hold_and_wrong_revision_deny(self):
        self.denied("security_hold_active_or_unknown", security_hold=True)
        self.denied("security_hold_active_or_unknown", security_hold=None)
        self.denied("revision_mismatch", expected_revision=2)

    def test_signed_boolean_schema_version_is_not_integer_one(self):
        payload = fixture(schema_version=True)
        self.denied("revision_mismatch", payload)

    def test_signed_boolean_pr_is_not_integer_one(self):
        payload = fixture(pr=True)
        self.denied("pr_mismatch", payload, expected_pr=1)

    def test_malformed_and_naive_timestamps_deny(self):
        self.denied("timestamp_must_be_utc", fixture(not_before="2026-12-11T17:00:00"))

    def test_modified_signed_field_denied_even_when_claims_remain(self):
        payload = fixture()
        payload["head_sha"] = "c" * 40
        self.denied("signature_invalid", payload)


if __name__ == "__main__":
    unittest.main()
