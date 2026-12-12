"""Adversarial Ed25519 COO grant tests; all keys are ephemeral fixtures."""
import copy
import subprocess
import tempfile
import unittest
from pathlib import Path

import coo_premerge_grant as gate

HEAD = "a" * 40
UUIDS = ["uuidalpha001", "uuidbeta0002"]
NOW = "2026-12-11T18:00:00Z"
CHECKS = {"PR baseline": True, "Verify GitHub PR and main checkout": True}


def _test_keys():
    private = subprocess.check_output(["openssl", "genpkey", "-algorithm", "ED25519"])
    public = subprocess.check_output(
        ["openssl", "pkey", "-in", "/dev/stdin", "-pubout"], input=private)
    return private, public


PRIVATE_KEY, PUBLIC_KEY = _test_keys()
TRUSTED_SIGNERS = {
    "test-coo-key-1": {
        "role": "COO",
        "identity": "coo-agent-identity",
        "public_key_pem": PUBLIC_KEY,
    }
}


def fixture(**changes):
    payload = {
        "schema_version": 2,
        "grant_id": "grant-v2-unique-001",
        "issuer_role": "COO",
        "issuer": "coo-agent-identity",
        "key_id": "test-coo-key-1",
        "signature_algorithm": "Ed25519",
        "repository": gate.REPOSITORY,
        "pr": 462,
        "head_sha": HEAD,
        "watched_uuids": UUIDS.copy(),
        "reviewer_identity": "independent-cho",
        "approved_sha": HEAD,
        "required_checks": CHECKS.copy(),
        "not_before": "2026-12-11T17:59:00Z",
        "expires_at": "2026-12-11T18:04:00Z",
    }
    payload.update(changes)
    return gate.sign_grant(payload, PRIVATE_KEY)


def verify(payload=None, **overrides):
    args = dict(
        expected_repository=gate.REPOSITORY, expected_pr=462,
        expected_head_sha=HEAD, watched_uuids=UUIDS,
        reviewer_identity="independent-cho", approved_sha=HEAD,
        signer_role="COO", signer_identity="coo-agent-identity", now=NOW,
        trusted_signers=TRUSTED_SIGNERS, revoked_ids=(),
        required_checks=CHECKS, security_hold=False,
    )
    args.update(overrides)
    return gate.verify(fixture() if payload is None else payload, **args)


class Ed25519GrantVerifierTests(unittest.TestCase):
    def denied(self, reason, payload=None, **kwargs):
        with self.assertRaises(gate.Denied) as caught:
            verify(payload, **kwargs)
        self.assertEqual(str(caught.exception), reason)

    def test_exact_asymmetric_grant_admits(self):
        result = verify()
        self.assertTrue(result["admit"])
        self.assertEqual(result["head_sha"], HEAD)
        self.assertEqual(result["watched_uuids"], UUIDS)

    def test_tampered_signature_head_or_uuid_denied(self):
        payload = fixture()
        payload["head_sha"] = "b" * 40
        self.denied("signature_invalid", payload)
        payload = fixture()
        payload["watched_uuids"] = ["service-other"]
        self.denied("signature_invalid", payload)
        self.denied("watched_uuids_mismatch", watched_uuids=["service-other"])

    def test_missing_or_untrusted_key_and_wrong_appended_identity_denied(self):
        self.denied("trust_key_unavailable", trusted_signers=None)
        self.denied("trust_key_unavailable", trusted_signers={})
        self.denied("wrong_issuer", signer_identity="other-coo")
        self.denied("wrong_issuer", trusted_signers={
            "test-coo-key-1": {"role": "COO", "identity": "other-coo", "public_key_pem": PUBLIC_KEY}
        })

    def test_expired_revoked_wrong_revision_and_hold_denied(self):
        self.denied("grant_not_current", fixture(expires_at="2026-12-11T17:59:59Z"))
        self.denied("grant_revoked", revoked_ids=["grant-v2-unique-001"])
        self.denied("revision_mismatch", expected_revision=1)
        self.denied("security_hold_active_or_unknown", security_hold=None)
        self.denied("security_hold_active_or_unknown", security_hold=True)

    def test_noncanonical_or_invalid_signature_denied(self):
        payload = fixture()
        payload["signature"] = "not-base64"
        self.denied("signature_missing_or_malformed", payload)
        payload = fixture()
        first = "B" if payload["signature"][0] == "A" else "A"
        payload["signature"] = first + payload["signature"][1:]
        self.denied("signature_invalid", payload)


if __name__ == "__main__":
    unittest.main()
