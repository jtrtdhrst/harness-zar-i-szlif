"""Pure fail-closed verification of COO pre-merge grants (ZARI-464).

The caller must supply trusted key material through a separate, non-PR-controlled
interface. This module never loads secrets, calls providers, or activates a gate.
"""
import hashlib
import hmac
import json
import re
from datetime import datetime, timezone

REPOSITORY = "jtrtdhrst/harness-zar-i-szlif"
COO_ROLE = "COO"
SHA = re.compile(r"[a-f0-9]{40}\Z")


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


def sign_for_test(payload, key):
    """Create fixture signatures; production callers must use a trusted signer."""
    return hmac.new(key, canonical_grant_bytes(payload), hashlib.sha256).hexdigest()


def verify(payload, *, expected_repository, expected_pr, expected_head_sha,
           watched_uuids, reviewer_identity, approved_sha, signer_role,
           signer_identity, now, trust_key=None, revoked_ids=(),
           required_checks=None, security_hold=False, expected_revision=1):
    """Return a decision only for a valid exact-head grant; otherwise deny.

    ``trust_key`` must originate outside PR-controlled data. Missing key always
    denies. Payload claims alone never establish signer authority.
    """
    if not isinstance(trust_key, bytes) or not trust_key:
        _deny("trust_key_unavailable")
    if not isinstance(payload, dict):
        _deny("grant_malformed")
    signature = payload.get("signature")
    if not isinstance(signature, str) or not re.fullmatch(r"[a-f0-9]{64}", signature):
        _deny("signature_missing_or_malformed")
    expected_signature = hmac.new(trust_key, canonical_grant_bytes(payload), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected_signature):
        _deny("signature_invalid")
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
    if starts >= expires:
        _deny("grant_window_invalid")
    if current < starts or current >= expires:
        _deny("grant_not_current")
    return {"admit": True, "grant_id": grant_id, "repository": expected_repository,
            "pr": expected_pr, "head_sha": expected_head_sha,
            "watched_uuids": list(watched_uuids), "reviewer_identity": reviewer_identity}
