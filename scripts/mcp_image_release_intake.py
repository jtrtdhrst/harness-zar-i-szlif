#!/usr/bin/env python3
"""Bind one trusted-main MCP OCI publication to its exact Coolify release target.

The trusted-main publisher (``.github/workflows/mcp-images-ghcr.yml``) builds
and pushes an immutable image for one changed MCP service and emits
``release.json`` with ``release_authorized: false``. That evidence is
deliberately non-authorizing, and nothing consumed it: the six image-only
Coolify services marked ``auto_main`` had a reviewed Compose template and a
reviewed admission gate, but no reviewed step that turns a publisher digest
into a per-UUID promotion request.

This module is that intake step. It stays on the evidence side of the release
boundary:

* it accepts only a service whose ``ops/release-lanes.json`` entry is the
  ``coolify_auto_main_digest`` route with ``promotion_state: auto_main``,
  ``auto_deploy_expected: true`` and an exact Coolify UUID that agrees with
  ``ops/coolify/image-services.json``;
* it requires publisher evidence for this repository, this exact service and
  the merged main SHA the caller verified, with the exact source root and one
  immutable digest shared by the GHCR and local-registry consumers - a
  divergent digest means the attested image is not the one Coolify pulls;
* it binds the independent CHO approval to the reviewed PR head, never
  accepts a self-review, and renders only the reviewed template;
* it emits the exact per-UUID Coolify operations, the rollback identity that
  must be captured first, and the per-UUID admission request consumed by
  :mod:`harness_release_admission`.

It never deploys, never reads a credential and never issues a grant or an
attestation: those remain COO/root-owned. A produced plan is therefore
``release_authorized: false`` until the existing admission gate admits it with
a live per-UUID grant and an HMAC-verified root-owned local-CI attestation.
"""
import argparse
import base64
import json
import re
import sys
from pathlib import Path

from harness_release_admission import (Denied, evaluate, evaluate_build,
                                       load_gate_file, read_trusted_bytes,
                                       verified_attestation)
from harness_source_roots import source_path_prefix

REPO = "jtrtdhrst/harness-zar-i-szlif"
GHCR = "ghcr.io/jtrtdhrst"
LOCAL_REGISTRY = "127.0.0.1:5000"
BASE_REF = "main"
PLACEHOLDER = "__APPROVED_IMAGE__"
EVIDENCE_SCHEMA = 1
PUBLISHER_WORKFLOW = ".github/workflows/mcp-images-ghcr.yml"

SHA = re.compile(r"[a-f0-9]{40}\Z")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}\Z")
SERVICE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")
UUID = re.compile(r"[a-z0-9]{20,32}\Z")


def _deny(reason):
    raise Denied(reason)


def _text(value, reason):
    if not isinstance(value, str) or not value or len(value) > 200 or "\x00" in value:
        _deny(reason)
    return value


def _sha(value, reason):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        _deny(reason)
    return value


def _digest(value, reason):
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        _deny(reason)
    return value


def _positive_int(value, reason):
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        _deny(reason)
    return value


def load_json_file(path, label):
    """Read one non-secret JSON document; a missing/unreadable file denies."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError:
        _deny(label + "_unavailable")
    try:
        data = json.loads(raw)
    except ValueError:
        _deny(label + "_invalid_json")
    if not isinstance(data, dict):
        _deny(label + "_invalid_shape")
    return data


def _manifest_entries(manifest):
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        _deny("manifest_schema_invalid")
    entries = []
    for key in ("lanes", "other_resources"):
        rows = manifest.get(key, [])
        if not isinstance(rows, list):
            _deny("manifest_schema_invalid")
        entries.extend(rows)
    return entries


def target_contract(manifest, image_services, service):
    """Resolve exactly one reviewed image-only auto-main target.

    Refuses any other service class: a Git-backed application, a held lane, a
    manual digest lane or a UUID that disagrees between the release contract
    and the template map is never promoted by this intake.
    """
    if not isinstance(service, str) or not SERVICE.fullmatch(service):
        _deny("invalid_service_id")
    matched = [entry for entry in _manifest_entries(manifest)
               if isinstance(entry, dict) and entry.get("id") == service]
    if not matched:
        _deny("unknown_service")
    if len(matched) != 1:
        _deny("ambiguous_service")
    lane = matched[0]
    if lane.get("platform", "coolify") != "coolify" or lane.get("coolify_kind") != "service":
        _deny("unsupported_target_kind")
    if lane.get("release_route") != "coolify_auto_main_digest":
        _deny("release_route_not_image_auto_main")
    if lane.get("promotion_state") != "auto_main":
        _deny("release_lane_on_hold")
    if lane.get("auto_deploy_expected") is not True:
        _deny("auto_deploy_not_expected")
    if lane.get("review_required") is not True:
        _deny("manifest_review_gate_missing")
    if lane.get("reviewer_role") != "CHO":
        _deny("wrong_reviewer_role")
    if lane.get("exact_image_digest_required") is not True:
        _deny("immutable_digest_gate_missing")
    if lane.get("source_commit_required_when_source_built") is not True:
        _deny("source_commit_gate_missing")
    uuid = lane.get("coolify_uuid")
    if not isinstance(uuid, str) or not UUID.fullmatch(uuid):
        _deny("invalid_coolify_uuid")

    if not isinstance(image_services, dict) or image_services.get("schema_version") != 1:
        _deny("image_services_schema_invalid")
    rows = image_services.get("services")
    if not isinstance(rows, list):
        _deny("image_services_schema_invalid")
    by_id = [row for row in rows if isinstance(row, dict) and row.get("id") == service]
    by_uuid = [row for row in rows if isinstance(row, dict) and row.get("coolify_uuid") == uuid]
    if len(by_id) != 1 or len(by_uuid) != 1 or by_id[0] is not by_uuid[0]:
        _deny("image_service_mapping_ambiguous")
    row = by_id[0]
    if row.get("coolify_uuid") != uuid:
        _deny("coolify_uuid_mismatch")
    template = row.get("template")
    if not isinstance(template, str) or not template.startswith("ops/coolify/"):
        _deny("template_path_invalid")
    if template.endswith("/") or "/../" in template or not template.endswith(".compose.yaml"):
        _deny("template_path_invalid")
    return lane, row


def validate_evidence(evidence, service, source_sha):
    """Require exact publisher evidence for this service and merged main SHA."""
    if not isinstance(evidence, dict) or evidence.get("schema_version") != EVIDENCE_SCHEMA:
        _deny("publisher_evidence_schema_invalid")
    if evidence.get("service") != service:
        _deny("publisher_service_mismatch")
    if evidence.get("source_repository") != REPO:
        _deny("publisher_repository_mismatch")
    _sha(source_sha, "invalid_source_sha")
    if evidence.get("source_sha") != source_sha:
        _deny("publisher_source_sha_mismatch")
    root = source_path_prefix(service).rstrip("/")
    if evidence.get("source_root") != root:
        _deny("publisher_source_root_mismatch")
    dockerfile = evidence.get("dockerfile")
    if (not isinstance(dockerfile, str) or not dockerfile.startswith(root + "/")
            or "/../" in dockerfile or dockerfile.startswith("/")):
        _deny("publisher_dockerfile_mismatch")
    image = evidence.get("image")
    local_image = evidence.get("local_registry_image")
    if image != f"{GHCR}/harness-{service}":
        _deny("publisher_image_mismatch")
    if local_image != f"{LOCAL_REGISTRY}/harness-{service}":
        _deny("publisher_local_image_mismatch")
    digest = _digest(evidence.get("image_digest"), "publisher_digest_missing")
    local_digest = _digest(evidence.get("local_registry_digest"),
                           "publisher_local_digest_missing")
    # Two consumers must agree on one immutable identity. When the registries
    # disagree, the digest an attester verified in GHCR is not provably the
    # digest Coolify would pull, so the release is ambiguous and refused.
    if digest != local_digest:
        _deny("publisher_digest_ambiguous")
    if evidence.get("subject") != image + "@" + digest:
        _deny("publisher_subject_mismatch")
    if evidence.get("local_registry_subject") != local_image + "@" + local_digest:
        _deny("publisher_local_subject_mismatch")
    # The publisher explicitly certifies that it authorizes nothing. Evidence
    # claiming otherwise is not a stronger input, it is a contract violation.
    if evidence.get("release_authorized") is not False:
        _deny("publisher_evidence_claims_authorization")
    if evidence.get("production_verified") is not False:
        _deny("publisher_evidence_claims_production")
    return {"source_root": root, "dockerfile": dockerfile, "image": image,
            "local_image": local_image, "digest": digest}


def render_template(template_text, service, image_ref):
    """Render only the approved image into the reviewed non-secret template."""
    if not isinstance(template_text, str) or not template_text.strip():
        _deny("template_unavailable")
    if template_text.count(PLACEHOLDER) != 1:
        _deny("template_placeholder_count")
    if re.search(r"(?m)^\s+(?:build|context):", template_text):
        _deny("template_build_context")
    rendered = template_text.replace(PLACEHOLDER, image_ref)
    images = [match.strip().strip("'\"") for match in
              re.findall(r"(?m)^\s+image:\s*(.+?)\s*$", rendered)]
    if images != [image_ref]:
        _deny("template_image_mismatch")
    if not re.search(rf"(?m)^  {re.escape(service)}:\s*$", rendered):
        _deny("template_service_missing")
    return rendered


def build_request(lane, service, source_sha, pr, head_sha, digest,
                  reviewer_agent_id, producer_agent_id, reviewer_role):
    """Build the exact admission request, binding review to the PR head."""
    _positive_int(pr, "invalid_pr")
    _sha(head_sha, "invalid_head_sha")
    reviewer = _text(reviewer_agent_id, "review_identity_missing")
    producer = _text(producer_agent_id, "review_identity_missing")
    if reviewer == producer:
        _deny("self_review_forbidden")
    if reviewer_role != lane.get("reviewer_role"):
        _deny("wrong_reviewer_role")
    return {
        "service": service,
        "coolify_uuid": lane["coolify_uuid"],
        "coolify_kind": "service",
        "pr": pr,
        "base_ref": BASE_REF,
        "head_sha": head_sha,
        "source_sha": source_sha,
        "merge_sha": source_sha,
        "image_digest": digest,
        "approval": {
            "reviewer_role": reviewer_role,
            "reviewer_agent_id": reviewer,
            "producer_agent_id": producer,
            "approved_sha": head_sha,
        },
    }


def intake(evidence, manifest, image_services, template_text, *, source_sha, pr,
           head_sha, reviewer_agent_id, producer_agent_id, reviewer_role="CHO"):
    """Return a non-authorizing promotion plan for one exact target."""
    service = evidence.get("service") if isinstance(evidence, dict) else None
    lane, row = target_contract(manifest, image_services, service)
    published = validate_evidence(evidence, service, source_sha)
    uuid = lane["coolify_uuid"]
    release_image = published["local_image"] + "@" + published["digest"]
    rendered = render_template(template_text, service, release_image)
    request = build_request(lane, service, source_sha, pr, head_sha,
                            published["digest"], reviewer_agent_id,
                            producer_agent_id, reviewer_role)
    operations = [
        {"method": "GET", "path": f"/api/v1/services/{uuid}",
         "purpose": "capture docker_compose_raw and the running image digest as rollback identity"},
        {"method": "PATCH", "path": f"/api/v1/services/{uuid}",
         "body": {"docker_compose_raw_base64":
                  base64.b64encode(rendered.encode()).decode()},
         "purpose": "apply only the reviewed template for this exact UUID"},
        {"method": "POST", "path": "/api/v1/deploy", "body": {"uuid": uuid},
         "purpose": "start only this Coolify service"},
    ]
    return {
        "schema_version": 1,
        "service": service,
        "coolify_uuid": uuid,
        "coolify_kind": "service",
        "repository": REPO,
        "base_ref": BASE_REF,
        "source_sha": source_sha,
        "pr": pr,
        "head_sha": head_sha,
        "publisher": {
            "workflow": PUBLISHER_WORKFLOW,
            "source_root": published["source_root"],
            "dockerfile": published["dockerfile"],
            "ghcr_image": published["image"],
            "ghcr_digest": published["digest"],
            "local_registry_image": published["local_image"],
            "local_registry_digest": published["digest"],
        },
        "release_image": release_image,
        "template": row["template"],
        "rendered_compose": rendered,
        "request": request,
        "coolify_operations": operations,
        "post_deploy_verification": [
            "read back docker_compose_raw equals the rendered template",
            "running image digest equals the release digest",
            "running org.opencontainers.image.revision equals the source SHA",
            "Coolify service status is running:healthy",
            "authenticated MCP initialize/tools-list/authorized action pass and an unauthorized call is denied",
            "rollback restores the captured raw Compose and running digest with verified availability",
        ],
        "required_external_evidence": {
            "independent_review": "CHO approval bound to the reviewed PR head",
            "per_uuid_grant": "COO-issued, revocable, unexpired grant for this UUID and source SHA",
            "local_ci_attestation": "root-owned HMAC attestation for this service/SHA/digest",
            "rollback_identity": "previous raw Compose and running image digest captured before PATCH",
        },
        "release_authorized": False,
        "production_verified": False,
    }


def check_admissible(plan, manifest, grant, attestation=None):
    """Reuse the native admission gate on the produced request.

    Never a second policy: this calls exactly :func:`evaluate_build` or
    :func:`evaluate` with the request this plan would submit.
    """
    if attestation is None:
        return evaluate_build(manifest, plan["request"], grant=grant,
                              expected_source_sha=plan["source_sha"])
    return evaluate(manifest, plan["request"], grant=grant,
                    attestation=attestation,
                    expected_source_sha=plan["source_sha"])


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Non-authorizing MCP image publication -> Coolify release intake")
    parser.add_argument("--evidence", required=True,
                        help="publisher release.json for one service")
    parser.add_argument("--source-sha", required=True,
                        help="exact merged main SHA verified by the caller")
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--head-sha", required=True, help="reviewed PR head")
    parser.add_argument("--reviewer-agent-id", required=True)
    parser.add_argument("--producer-agent-id", required=True)
    parser.add_argument("--reviewer-role", default="CHO")
    parser.add_argument("--manifest", default="ops/release-lanes.json")
    parser.add_argument("--image-services", default="ops/coolify/image-services.json")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--grant", help="root-owned per-UUID grant to check admission")
    parser.add_argument("--attestation", help="root-owned signed local-CI attestation")
    parser.add_argument("--attestation-key")
    args = parser.parse_args(argv)
    try:
        evidence = load_json_file(args.evidence, "evidence")
        service = evidence.get("service")
        manifest = load_gate_file(args.manifest, "manifest", require_root=False)
        image_services = load_json_file(args.image_services, "image_services")
        # Resolve the template through the reviewed contract before reading it:
        # no caller-supplied path is ever opened.
        _, row = target_contract(manifest, image_services, service)
        template_text = Path(row["template"]).read_text(encoding="utf-8")
        plan = intake(evidence, manifest, image_services, template_text,
                      source_sha=args.source_sha, pr=args.pr,
                      head_sha=args.head_sha,
                      reviewer_agent_id=args.reviewer_agent_id,
                      producer_agent_id=args.producer_agent_id,
                      reviewer_role=args.reviewer_role)
        admission = None
        if args.grant:
            grant = load_gate_file(args.grant, "grant", require_root=True)
            attestation = None
            if args.attestation:
                if not args.attestation_key:
                    _deny("attestation_key_missing")
                artifact = load_gate_file(args.attestation, "attestation", require_root=True)
                key = read_trusted_bytes(args.attestation_key, "attestation_key",
                                         require_root=True)
                attestation = verified_attestation(artifact, key)
            admission = check_admissible(plan, manifest, grant, attestation)
        out = Path(args.out_dir)
        _write(out / f"{service}-request.json",
                       json.dumps(plan["request"], indent=2, sort_keys=True) + "\n")
        _write(out / f"{service}-compose.yaml", plan["rendered_compose"])
        summary = {key: value for key, value in plan.items() if key != "rendered_compose"}
        summary["admission"] = admission
        _write(out / f"{service}-promotion-plan.json",
                       json.dumps(summary, indent=2, sort_keys=True) + "\n")
        print(json.dumps({
            "service": service,
            "coolify_uuid": plan["coolify_uuid"],
            "source_sha": plan["source_sha"],
            "release_image": plan["release_image"],
            "admission": admission,
            "release_authorized": False,
            "production_verified": False,
        }, sort_keys=True))
        return 0
    except Denied as exc:
        print(json.dumps({"result": "denied", "reason": str(exc),
                          "release_authorized": False}), file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(json.dumps({"result": "error", "reason": str(exc)[:300],
                          "release_authorized": False}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
