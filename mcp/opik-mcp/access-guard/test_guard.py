import base64
import hashlib
import hmac
import json
import os
import subprocess
import sys
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
import jwt
from jwt import PyJWKClientError
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from guard import verify_assertion

GUARD_DIRECTORY = Path(__file__).resolve().parent
STARTUP_PROBE = """
import guard

class FakeServer:
    def __init__(self, *args, **kwargs):
        pass
    def serve_forever(self, poll_interval=0.5):
        pass

guard.ThreadingHTTPServer = FakeServer
guard.PyJWKClient = lambda *args, **kwargs: object()
guard.main()
print("started")
"""

class LocalKeys:
    def __init__(self, public_key):
        self.public_key = public_key
    def get_signing_key_from_jwt(self, token):
        return SimpleNamespace(key=self.public_key)

class UnavailableKeys:
    def __init__(self, error):
        self.error = error
    def get_signing_key_from_jwt(self, token):
        raise self.error

class TestJwtGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.pub = LocalKeys(cls.key.public_key())
        cls.public_der = cls.key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        cls.issuer = "https://example.cloudflareaccess.com"
        cls.aud = "access-app-aud-only"
    def claims(self, **changes):
        now = datetime.now(timezone.utc)
        c = {"iss": self.issuer, "aud": [self.aud], "iat": now,
             "exp": now + timedelta(minutes=5), "sub": "user", "email": "tester@example.test"}
        c.update(changes)
        return c
    def token(self, **changes):
        return jwt.encode(self.claims(**changes), self.key, algorithm="RS256")
    @staticmethod
    def b64(raw):
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    def hs256_with_public_key(self, claims):
        """Assemble the classic confusion token: HS256 keyed with the trusted
        RSA public key. PyJWT's encoder refuses asymmetric material as an HMAC
        secret, so an attacker would build this by hand."""
        header = self.b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
        payload = self.b64(json.dumps(
            claims, default=lambda value: int(value.timestamp())).encode())
        signing_input = f"{header}.{payload}".encode()
        signature = self.b64(hmac.new(
            self.public_der, signing_input, hashlib.sha256).digest())
        return f"{header}.{payload}.{signature}"
    def test_good(self):
        self.assertTrue(verify_assertion(self.token(), self.pub, self.issuer, self.aud))
    def test_no_or_invalid_token(self):
        for t in ("", "a.b.c", "none", "x" * 20000):
            self.assertFalse(verify_assertion(t, self.pub, self.issuer, self.aud))
    def test_wrong_issuer(self):
        self.assertFalse(verify_assertion(self.token(iss="https://evil.example"), self.pub, self.issuer, self.aud))
    def test_wrong_audience(self):
        self.assertFalse(verify_assertion(self.token(aud=["not-this-app"]), self.pub, self.issuer, self.aud))
    def test_expired(self):
        self.assertFalse(verify_assertion(self.token(exp=datetime.now(timezone.utc)-timedelta(minutes=30)), self.pub, self.issuer, self.aud))
    def test_wrong_signature(self):
        evil = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        t = self.token()
        c = jwt.decode(t, options={"verify_signature":False})
        self.assertFalse(verify_assertion(jwt.encode(c, evil, algorithm="RS256"), self.pub, self.issuer, self.aud))
    def test_missing_human_identity(self):
        self.assertFalse(verify_assertion(self.token(email=""), self.pub, self.issuer, self.aud))
    def test_required_claims_are_enforced(self):
        for claim in ("exp", "iss", "aud", "sub", "iat"):
            with self.subTest(claim=claim):
                c = self.claims()
                del c[claim]
                self.assertFalse(verify_assertion(
                    jwt.encode(c, self.key, algorithm="RS256"),
                    self.pub, self.issuer, self.aud))
    def test_future_not_before_rejected(self):
        nbf = datetime.now(timezone.utc) + timedelta(minutes=5)
        self.assertFalse(verify_assertion(
            self.token(nbf=nbf), self.pub, self.issuer, self.aud))
        self.assertTrue(verify_assertion(self.token(), self.pub, self.issuer, self.aud))
    def test_algorithm_confusion_rejected(self):
        claims = self.claims()
        forged = self.hs256_with_public_key(claims)
        self.assertEqual(forged.count("."), 2)
        self.assertEqual(jwt.get_unverified_header(forged)["alg"], "HS256")
        header, payload, signature = forged.split(".")
        self.assertEqual(signature, self.b64(hmac.new(
            self.public_der, f"{header}.{payload}".encode(), hashlib.sha256).digest()))
        self.assertFalse(verify_assertion(forged, self.pub, self.issuer, self.aud))
        unsigned = jwt.encode(claims, None, algorithm="none")
        self.assertFalse(verify_assertion(unsigned, self.pub, self.issuer, self.aud))
        wrong_rsa = jwt.encode(claims, self.key, algorithm="RS512")
        self.assertFalse(verify_assertion(wrong_rsa, self.pub, self.issuer, self.aud))
        self.assertTrue(verify_assertion(self.token(), self.pub, self.issuer, self.aud))
    def test_unavailable_key_provider_fails_closed(self):
        for error in (PyJWKClientError("JWKS endpoint unavailable"),
                      ConnectionError("key provider unreachable")):
            with self.subTest(error=type(error).__name__):
                self.assertFalse(verify_assertion(
                    self.token(), UnavailableKeys(error), self.issuer, self.aud))


class TestGuardStartup(unittest.TestCase):
    """main() must refuse a malformed issuer/audience under python -O too."""

    def probe(self, optimize, issuer, audience):
        command = [sys.executable]
        if optimize:
            command.append("-O")
        command += ["-c", STARTUP_PROBE]
        environment = dict(os.environ, CF_ACCESS_ISSUER=issuer,
                           CF_ACCESS_AUD=audience)
        return subprocess.run(command, capture_output=True, text=True,
                              timeout=120, cwd=GUARD_DIRECTORY, env=environment)

    def test_invalid_issuer_refused_in_both_modes(self):
        for optimize in (False, True):
            for issuer in ("http://invalid.example", "https://evil.example"):
                with self.subTest(optimize=optimize, issuer=issuer):
                    result = self.probe(optimize, issuer, "a" * 24)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn("opik_access_guard_ready", result.stdout)

    def test_short_audience_refused_in_both_modes(self):
        for optimize in (False, True):
            with self.subTest(optimize=optimize):
                result = self.probe(
                    optimize, "https://example.cloudflareaccess.com", "short")
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("opik_access_guard_ready", result.stdout)

    def test_valid_configuration_starts_in_both_modes(self):
        for optimize in (False, True):
            with self.subTest(optimize=optimize):
                result = self.probe(
                    optimize, "https://example.cloudflareaccess.com", "a" * 32)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("opik_access_guard_ready", result.stdout)

if __name__ == "__main__":
    unittest.main()
