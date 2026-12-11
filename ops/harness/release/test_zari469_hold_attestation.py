"""Fail-closed tests for signed, fresh, role-scoped HOLD observations."""
import base64
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import tempfile
import unittest

MODULE = Path(__file__).with_name("hold_attestation.py")
spec = importlib.util.spec_from_file_location("zari469_hold_attestation", MODULE)
attestation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(attestation)

SERVICE = "t09dqe2eppn2eiqmhzlf8xzp"
NOW = datetime(2026, 12, 11, 21, 0, tzinfo=timezone.utc)
TEMP = tempfile.TemporaryDirectory(prefix="zari469-test-")
ROOT = Path(TEMP.name)
PRIVATE_KEY = ROOT / "issuer-private.pem"
PUBLIC_KEY = ROOT / "issuer-public.pem"
OTHER_PRIVATE_KEY = ROOT / "other-private.pem"
OTHER_PUBLIC_KEY = ROOT / "other-public.pem"


def setUpModule():
    subprocess.run(["openssl", "genpkey", "-algorithm", "Ed25519", "-out", str(PRIVATE_KEY)],
                   check=True, capture_output=True)
    subprocess.run(["openssl", "pkey", "-in", str(PRIVATE_KEY), "-pubout", "-out", str(PUBLIC_KEY)],
                   check=True, capture_output=True)
    subprocess.run(["openssl", "genpkey", "-algorithm", "Ed25519", "-out", str(OTHER_PRIVATE_KEY)],
                   check=True, capture_output=True)
    subprocess.run(["openssl", "pkey", "-in", str(OTHER_PRIVATE_KEY), "-pubout", "-out", str(OTHER_PUBLIC_KEY)],
                   check=True, capture_output=True)


def tearDownModule():
    TEMP.cleanup()


def signed(payload, key=PRIVATE_KEY):
    message_path = ROOT / "signed-payload.json"
    signature_path = ROOT / "signed-payload.sig"
    message_path.write_bytes(attestation._canonical(payload))
    subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", str(key), "-rawin",
                    "-in", str(message_path), "-out", str(signature_path)],
                   check=True, capture_output=True)
    return {"payload": payload, "signature": base64.b64encode(signature_path.read_bytes()).decode("ascii")}


def payload(**overrides):
    issued = NOW - timedelta(seconds=30)
    value = {
        "schema_version": 1,
        "issuer": attestation.TRUSTED_ISSUER,
        "audience": "multica:release-hold:coo",
        "service_uuid": SERVICE,
        "root_source": attestation.ROOT_HOLD_SOURCE,
        "service_source": attestation.SERVICE_HOLD_SOURCE,
        "root_hold": False,
        "service_hold": False,
        "issued_at": issued.isoformat().replace("+00:00", "Z"),
        "expires_at": (issued + timedelta(seconds=120)).isoformat().replace("+00:00", "Z"),
    }
    value.update(overrides)
    return value


class HoldAttestationTests(unittest.TestCase):
    def verify(self, envelope, key=PUBLIC_KEY):
        return attestation.verify_hold_attestation(
            envelope, key.read_bytes() if key else None,
            service_uuid=SERVICE, role="coo", now=NOW,
        )

    def test_accepts_current_signed_clear_state_for_authorized_service_role(self):
        result = self.verify(signed(payload()))
        self.assertEqual(result["decision"], "CLEAR")
        self.assertEqual(result["service_uuid"], SERVICE)
        self.assertEqual(result["issuer"], attestation.TRUSTED_ISSUER)
        self.assertEqual(result["issued_at"], "2026-12-11T20:59:30Z")
        self.assertEqual(result["expires_at"], "2026-12-11T21:01:30Z")

    def test_signed_active_hold_is_reported_as_deny(self):
        result = self.verify(signed(payload(root_hold=True)))
        self.assertEqual(result["decision"], "DENY")
        self.assertTrue(result["root_hold"])

    def test_accepts_role_bound_qa_audience(self):
        envelope = signed(payload(audience="multica:release-hold:ui_qa"))
        result = attestation.verify_hold_attestation(
            envelope, PUBLIC_KEY.read_bytes(), service_uuid=SERVICE, role="ui_qa", now=NOW
        )
        self.assertEqual(result["role"], "ui_qa")
        self.assertEqual(result["decision"], "CLEAR")

    def test_rejects_missing_or_malformed_attestation(self):
        cases = (None, {}, {"payload": {}, "signature": "x"},
                 {"payload": payload(), "signature": "0" * 64, "extra": True})
        for envelope in cases:
            with self.subTest(envelope=envelope), self.assertRaises(attestation.AttestationDenied):
                self.verify(envelope)

    def test_rejects_forgery_tampering_and_missing_trusted_key(self):
        valid = signed(payload())
        bad_sig = dict(valid, signature=base64.b64encode(b"0" * 64).decode("ascii"))
        forged = signed(payload(), key=OTHER_PRIVATE_KEY)
        for envelope, key in ((bad_sig, PUBLIC_KEY), (forged, PUBLIC_KEY), (valid, None)):
            with self.subTest(key=key), self.assertRaises(attestation.AttestationDenied):
                self.verify(envelope, key)
        tampered = signed(payload())
        tampered["payload"]["service_hold"] = True
        with self.assertRaises(attestation.AttestationDenied):
            self.verify(tampered)

    def test_rejects_mismatched_role_service_and_untrusted_sources(self):
        for changes, role in (
            ({"audience": "multica:release-hold:ui_qa"}, "coo"),
            ({"service_uuid": "foreign-service"}, "coo"),
            ({"root_source": "/tmp/hold.json"}, "coo"),
            ({"service_source": "user-input"}, "coo"),
            ({}, "engineer"),
        ):
            with self.subTest(changes=changes, role=role), self.assertRaises(attestation.AttestationDenied):
                envelope = signed(payload(**changes))
                attestation.verify_hold_attestation(
                    envelope, PUBLIC_KEY.read_bytes(), service_uuid=SERVICE, role=role, now=NOW
                )

    def test_rejects_expired_future_and_overlong_claims(self):
        cases = (
            {"issued_at": (NOW - timedelta(minutes=6)).isoformat().replace("+00:00", "Z"),
             "expires_at": (NOW - timedelta(minutes=1)).isoformat().replace("+00:00", "Z")},
            {"issued_at": (NOW + timedelta(seconds=1)).isoformat().replace("+00:00", "Z"),
             "expires_at": (NOW + timedelta(minutes=1)).isoformat().replace("+00:00", "Z")},
            {"issued_at": NOW.isoformat().replace("+00:00", "Z"),
             "expires_at": (NOW + timedelta(minutes=6)).isoformat().replace("+00:00", "Z")},
        )
        for changes in cases:
            with self.subTest(changes=changes), self.assertRaises(attestation.AttestationDenied):
                self.verify(signed(payload(**changes)))

    def test_rejects_unknown_fields_and_non_boolean_hold_values(self):
        for changes in ({"user_claim": "looks clear"}, {"root_hold": 0},
                        {"service_hold": "false"}, {"schema_version": True}):
            with self.subTest(changes=changes), self.assertRaises(attestation.AttestationDenied):
                self.verify(signed(payload(**changes)))

    def test_rejects_unhashable_caller_role(self):
        with self.assertRaises(attestation.AttestationDenied):
            attestation.verify_hold_attestation(
                signed(payload()), PUBLIC_KEY.read_bytes(), service_uuid=SERVICE,
                role=["coo"], now=NOW,
            )


if __name__ == "__main__":
    unittest.main()
