"""Fail-closed Ed25519 verification of exact-head COO pre-merge grants.

Public signer records must come from protected source/configuration. Private
signing keys are never loaded here; the caller must not execute PR-controlled
code with signing or publisher credentials.
"""
import base64
import binascii
import copy
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPOSITORY = "jtrtdhrst/harness-zar-i-szlif"
COO_ROLE = "COO"
SHA = re.compile(r"[a-f0-9]{40}\Z")
MAX_GRANT_TTL_SECONDS = 300


class Denied(Exception):
    """Stable fail-closed decision reason."""


def _deny(reason):
    raise Denied(reason)


def _utc(value):
    if not isinstance(value, str) or not value:
        _deny("timestamp_invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        _deny("timestamp_invalid")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        _deny("timestamp_must_be_utc")
    return parsed.astimezone(timezone.utc)


def canonical_grant_bytes(payload):
    """Serialize signed fields deterministically, excluding the signature."""
    if not isinstance(payload, dict):
        _deny("grant_malformed")
    signed = {key: value for key, value in payload.items() if key != "signature"}
    try:
        return json.dumps(signed, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        _deny("grant_malformed")


def sign_grant(payload, private_key_pem):
    """Sign a grant with Ed25519; callers must hold the key in a protected role."""
    if not isinstance(payload, dict) or not isinstance(private_key_pem, bytes) or not private_key_pem:
        _deny("signing_key_unavailable")
    signed = copy.deepcopy(payload)
    signed.pop("signature", None)
    if signed.get("signature_algorithm") != "Ed25519":
        _deny("signature_algorithm_invalid")
    if not isinstance(signed.get("key_id"), str) or not signed["key_id"]:
        _deny("key_id_missing")
    try:
        with tempfile.TemporaryDirectory(prefix="coo-grant-sign-") as directory:
            message_path = Path(directory) / "grant.json"
            message_path.write_bytes(canonical_grant_bytes(signed))
            os.chmod(message_path, 0o600)
            result = subprocess.run(
                ["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", "/dev/stdin",
                 "-in", str(message_path)], input=private_key_pem,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=5, check=False,
            )
    except (OSError, subprocess.TimeoutExpired):
        _deny("signature_signer_unavailable")
    if result.returncode != 0 or len(result.stdout) != 64:
        _deny("signature_signing_failed")
    signed["signature"] = base64.b64encode(result.stdout).decode("ascii")
    return signed


def _verify_signature(payload, trusted_signers, signer_role, signer_identity):
    if not isinstance(trusted_signers, dict) or not trusted_signers:
        _deny("trust_key_unavailable")
    key_id = payload.get("key_id")
    if not isinstance(key_id, str) or not key_id:
        _deny("key_id_missing")
    signer = trusted_signers.get(key_id)
    if not isinstance(signer, dict):
        _deny("trust_key_unavailable")
    public_key = signer.get("public_key_pem")
    if isinstance(public_key, str):
        public_key = public_key.encode("ascii", errors="ignore")
    if (not isinstance(public_key, bytes) or not public_key or len(public_key) > 4096
            or not public_key.startswith(b"-----BEGIN PUBLIC KEY-----")):
        _deny("trust_key_unavailable")
    if signer_role != COO_ROLE or payload.get("issuer_role") != COO_ROLE:
        _deny("wrong_issuer_role")
    if (signer.get("role") != COO_ROLE or signer.get("identity") != signer_identity
            or payload.get("issuer") != signer_identity):
        _deny("wrong_issuer")
    if payload.get("signature_algorithm") != "Ed25519":
        _deny("signature_algorithm_invalid")
    signature = payload.get("signature")
    if not isinstance(signature, str) or len(signature) > 128:
        _deny("signature_missing_or_malformed")
    try:
        raw_signature = base64.b64decode(signature, validate=True)
    except (ValueError, binascii.Error):
        _deny("signature_missing_or_malformed")
    if len(raw_signature) != 64:
        _deny("signature_missing_or_malformed")
    try:
        with tempfile.TemporaryDirectory(prefix="coo-grant-verify-") as directory:
            root = Path(directory)
            key_path = root / "trusted-public.pem"
            message_path = root / "grant.json"
            signature_path = root / "signature.bin"
            key_path.write_bytes(public_key)
            message_path.write_bytes(canonical_grant_bytes(payload))
            signature_path.write_bytes(raw_signature)
            for path in (key_path, message_path, signature_path):
                os.chmod(path, 0o600)
            result = subprocess.run(
                ["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(key_path),
                 "-rawin", "-in", str(message_path), "-sigfile", str(signature_path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=5, check=False,
            )
    except (OSError, subprocess.TimeoutExpired):
        _deny("signature_verifier_unavailable")
    if result.returncode != 0:
        _deny("signature_invalid")


def verify(payload, *, expected_repository, expected_pr, expected_head_sha,
           watched_uuids, reviewer_identity, approved_sha, signer_role,
           signer_identity, now, trusted_signers=None, revoked_ids=(),
           required_checks=None, security_hold=False, expected_revision=2):
    """Return a decision only for a valid exact-head grant; otherwise deny.

    The selected public key and its role/identity binding must originate outside
    PR-controlled data. Missing key always denies; HMAC/shared-key fallback is
    intentionally unsupported.
    """
    if not isinstance(payload, dict):
        _deny("grant_malformed")
    _verify_signature(payload, trusted_signers, signer_role, signer_identity)
    if security_hold is not False:
        _deny("security_hold_active_or_unknown")
    schema_version = payload.get("schema_version")
    if (not isinstance(schema_version, int) or isinstance(schema_version, bool)
            or schema_version != expected_revision):
        _deny("revision_mismatch")
    if payload.get("issuer_role") != COO_ROLE or signer_role != COO_ROLE:
        _deny("wrong_issuer_role")
    if not isinstance(signer_identity, str) or not signer_identity or payload.get("issuer") != signer_identity:
        _deny("wrong_issuer")
    if payload.get("repository") != expected_repository or expected_repository != REPOSITORY:
        _deny("repository_mismatch")
    payload_pr = payload.get("pr")
    if (isinstance(expected_pr, bool) or not isinstance(expected_pr, int) or expected_pr < 1
            or isinstance(payload_pr, bool) or not isinstance(payload_pr, int)
            or payload_pr != expected_pr):
        _deny("pr_mismatch")
    if not isinstance(expected_head_sha, str) or not SHA.fullmatch(expected_head_sha) or payload.get("head_sha") != expected_head_sha:
        _deny("head_sha_mismatch")
    uuids = payload.get("watched_uuids")
    if (not isinstance(watched_uuids, (list, tuple)) or
            list(watched_uuids) != sorted(set(watched_uuids)) or
            not all(isinstance(item, str) and item for item in watched_uuids) or
            uuids != list(watched_uuids) or len(set(uuids)) != len(uuids)):
        _deny("watched_uuids_mismatch")
    if not isinstance(reviewer_identity, str) or not reviewer_identity or reviewer_identity == signer_identity:
        _deny("independent_review_missing_or_self_authored")
    if payload.get("reviewer_identity") != reviewer_identity:
        _deny("independent_review_identity_mismatch")
    if approved_sha != expected_head_sha or payload.get("approved_sha") != expected_head_sha:
        _deny("independent_review_stale_or_missing")
    checks = required_checks
    if not isinstance(checks, dict) or not checks or any(value is not True for value in checks.values()):
        _deny("required_checks_missing_or_failed")
    if payload.get("required_checks") != checks:
        _deny("required_checks_mismatch")
    grant_id = payload.get("grant_id")
    if not isinstance(grant_id, str) or not grant_id:
        _deny("grant_id_missing")
    if grant_id in set(revoked_ids):
        _deny("grant_revoked")
    current = _utc(now)
    starts = _utc(payload.get("not_before"))
    expires = _utc(payload.get("expires_at"))
    if starts >= expires or (expires - starts).total_seconds() > MAX_GRANT_TTL_SECONDS:
        _deny("grant_window_invalid")
    if current < starts or current >= expires:
        _deny("grant_not_current")
    return {"admit": True, "grant_id": grant_id, "repository": expected_repository,
            "pr": expected_pr, "head_sha": expected_head_sha,
            "watched_uuids": list(watched_uuids), "reviewer_identity": reviewer_identity}
