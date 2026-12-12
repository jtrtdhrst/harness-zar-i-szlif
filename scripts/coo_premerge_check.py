"""Dormant decision layer for a trusted COO pre-merge check (ZARI-465).

This module deliberately has no GitHub client and never emits a check run. Its
inputs must eventually come from a reviewed default-branch-only publisher; the
caller must not pass PR-controlled workflow output as trusted evidence.
"""
from coo_premerge_grant import Denied, verify as verify_grant

SHARED_GITHUB_ACTIONS_INTEGRATION_ID = 15368
CHECK_NAME = "COO pre-merge release admission"
LIVE_CHECK_NOT_ARMED = True


def evaluate(*, payload, expected_repository, expected_pr, expected_head_sha,
             watched_uuids, reviewer_identity, approved_sha, signer_role,
             signer_identity, now, trusted_signers=None, revoked_ids=(),
             required_checks=None, security_hold=None, publisher_integration_id=None,
             expected_publisher_integration_id=None, publisher_source_sha=None,
             trusted_base_sha=None, pr_code_executed=None):
    """Return a fail-closed decision; this is not a GitHub check publication.

    Evidence/authentication is a caller responsibility. Missing provenance,
    shared Actions identity, PR-code execution, or an unpinned source denies.
    """
    if (isinstance(publisher_integration_id, bool)
            or not isinstance(publisher_integration_id, int)
            or publisher_integration_id <= 0
            or publisher_integration_id == SHARED_GITHUB_ACTIONS_INTEGRATION_ID
            or publisher_integration_id != expected_publisher_integration_id):
        raise Denied("trusted_publisher_unavailable_or_mismatched")
    if (not isinstance(publisher_source_sha, str) or not publisher_source_sha
            or publisher_source_sha != trusted_base_sha):
        raise Denied("publisher_source_unpinned")
    if pr_code_executed is not False:
        raise Denied("untrusted_pr_code_may_have_executed")
    result = verify_grant(
        payload, expected_repository=expected_repository, expected_pr=expected_pr,
        expected_head_sha=expected_head_sha, watched_uuids=watched_uuids,
        reviewer_identity=reviewer_identity, approved_sha=approved_sha,
        signer_role=signer_role, signer_identity=signer_identity, now=now,
        trusted_signers=trusted_signers, revoked_ids=revoked_ids,
        required_checks=required_checks, security_hold=security_hold,
    )
    return {"decision": "ADMIT_FOR_TRUSTED_PUBLISHER",
            "check_name": CHECK_NAME, "live_check_armed": False,
            "grant": result}
