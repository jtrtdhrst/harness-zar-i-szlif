"""Verify narrowly scoped, signed HOLD observations without reading host files.

This is a dormant verifier, not a producer or transport. Callers must supply
only the trusted issuer key from protected runtime configuration; user- or
PR-supplied keys/envelopes are not trusted inputs. No endpoint is activated by
this module.
"""
from datetime import datetime, timezone
import base64
import binascii
import json
import os
from pathlib import Path
import subprocess
import tempfile

TRUSTED_ISSUER = "harness-hold-attestor"
ROOT_HOLD_SOURCE = "/usr/local/libexec/security-hold.json"
SERVICE_HOLD_SOURCE = "coolify:service.release_hold"
MAX_TTL_SECONDS = 300
MAX_PUBLIC_KEY_BYTES = 4096
_ALLOWED_ROLES = {"coo", "ui_qa"}
_FIELDS = {
    "schema_version", "issuer", "audience", "service_uuid", "root_source",
    "service_source", "root_hold", "service_hold", "issued_at", "expires_at",
}


class AttestationDenied(ValueError):
    """The observation cannot safely establish current HOLD state."""


def _timestamp(value):
    if not isinstance(value, str) or not value.endswith("Z"):
        raise AttestationDenied("timestamp_invalid")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        raise AttestationDenied("timestamp_invalid") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise AttestationDenied("timestamp_invalid")
    return parsed.astimezone(timezone.utc)


def _canonical(value):
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                          allow_nan=False).encode("ascii")
    except (TypeError, ValueError, UnicodeError):
        raise AttestationDenied("payload_invalid") from None


def _verify_signature(message, signature, trusted_public_key):
    if (not isinstance(trusted_public_key, bytes) or not trusted_public_key
            or len(trusted_public_key) > MAX_PUBLIC_KEY_BYTES
            or not trusted_public_key.startswith(b"-----BEGIN PUBLIC KEY-----")):
        raise AttestationDenied("trusted_issuer_key_unavailable")
    try:
        raw_signature = base64.b64decode(signature, validate=True)
    except (ValueError, binascii.Error):
        raise AttestationDenied("signature_invalid") from None
    if len(raw_signature) != 64:
        raise AttestationDenied("signature_invalid")
    try:
        with tempfile.TemporaryDirectory(prefix="hold-attestation-") as directory:
            root = Path(directory)
            key_path = root / "issuer-public.pem"
            message_path = root / "payload.json"
            signature_path = root / "signature.bin"
            key_path.write_bytes(trusted_public_key)
            message_path.write_bytes(message)
            signature_path.write_bytes(raw_signature)
            os.chmod(key_path, 0o600)
            os.chmod(message_path, 0o600)
            os.chmod(signature_path, 0o600)
            result = subprocess.run(
                ["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(key_path),
                 "-rawin", "-in", str(message_path), "-sigfile", str(signature_path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=5, check=False,
            )
    except (OSError, subprocess.TimeoutExpired):
        raise AttestationDenied("signature_verifier_unavailable") from None
    if result.returncode != 0:
        raise AttestationDenied("signature_invalid")


def verify_hold_attestation(envelope, trusted_public_key, *, service_uuid, role, now=None):
    """Verify a fresh producer-signed root+service HOLD snapshot.

    A valid snapshot reports either CLEAR or DENY. Any missing, malformed,
    expired, mismatched, or unauthenticated input raises AttestationDenied.
    This function does not authenticate the caller; ``role`` must come from
    the caller's already-authenticated runtime identity.
    """
    if not isinstance(role, str) or role not in _ALLOWED_ROLES:
        raise AttestationDenied("caller_role_denied")
    if not isinstance(service_uuid, str) or not service_uuid:
        raise AttestationDenied("service_uuid_invalid")
    if not isinstance(envelope, dict) or set(envelope) != {"payload", "signature"}:
        raise AttestationDenied("envelope_invalid")
    payload = envelope["payload"]
    signature = envelope["signature"]
    if not isinstance(payload, dict) or set(payload) != _FIELDS:
        raise AttestationDenied("payload_invalid")
    if not isinstance(signature, str) or len(signature) > 128:
        raise AttestationDenied("signature_invalid")
    _verify_signature(_canonical(payload), signature, trusted_public_key)

    if (type(payload["schema_version"]) is not int or payload["schema_version"] != 1
            or payload["issuer"] != TRUSTED_ISSUER):
        raise AttestationDenied("issuer_or_schema_invalid")
    if payload["audience"] != f"multica:release-hold:{role}":
        raise AttestationDenied("audience_mismatch")
    if payload["service_uuid"] != service_uuid:
        raise AttestationDenied("service_uuid_mismatch")
    if payload["root_source"] != ROOT_HOLD_SOURCE or payload["service_source"] != SERVICE_HOLD_SOURCE:
        raise AttestationDenied("source_mismatch")
    if type(payload["root_hold"]) is not bool or type(payload["service_hold"]) is not bool:
        raise AttestationDenied("hold_state_invalid")

    issued = _timestamp(payload["issued_at"])
    expires = _timestamp(payload["expires_at"])
    current = now if now is not None else datetime.now(timezone.utc)
    if not isinstance(current, datetime) or current.tzinfo is None or current.utcoffset() is None:
        raise AttestationDenied("verification_time_invalid")
    current = current.astimezone(timezone.utc)
    ttl = (expires - issued).total_seconds()
    if ttl <= 0 or ttl > MAX_TTL_SECONDS or issued > current or expires <= current:
        raise AttestationDenied("attestation_stale_or_invalid")

    root_hold = payload["root_hold"]
    service_hold = payload["service_hold"]
    return {
        "decision": "DENY" if root_hold or service_hold else "CLEAR",
        "issuer": TRUSTED_ISSUER,
        "role": role,
        "service_uuid": service_uuid,
        "root_source": ROOT_HOLD_SOURCE,
        "service_source": SERVICE_HOLD_SOURCE,
        "root_hold": root_hold,
        "service_hold": service_hold,
        "issued_at": payload["issued_at"],
        "expires_at": payload["expires_at"],
    }
