#!/usr/bin/env python3
"""Structural release contract and fail-closed negative cases; NOT live deployment proof."""
import argparse
import copy
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_watch_paths  # noqa: E402

# Exact per-target cutover evidence from the ZARI-562 operator/COO/QA receipts
# (2026-12-17). The manifest records it; these pins make a manifest-only edit
# unable to retarget a service, reuse a stale SHA/digest/deployment or invent
# an authorization. Updating any value is a reviewed source change.
NATIVE_GIT_CUTOVERS = {
    # ZARI-607: the native Coolify webhook for the ZARI-598 Emailens fix
    # deployed merge d2784cd1. GitHub deployment 8692329824 finished success
    # at 2026-12-19T19:09:54Z; the Coolify deployment id and running image are
    # the operator's 2026-12-19T19:16Z readback accepted by the ZARI-598
    # Production QA receipt. The preserved rollback identity is unchanged.
    "emailens-mcp": {
        "production_uuid": "b9kopl6rohgzvt4xe2n1nb2g",
        "rollback_uuid": "16qnapdkj0qqqmeokepdechk",
        "source_sha": "d2784cd10a3dfd2cece09487419b5e28c65591c8",
        "runtime_image_id": "sha256:eb16551d9bf4dc899f18c5a7e79ddbc2b5b281c9c1621c2abe8183036b8770f2",
        "deployment_id": "nt1dtthfb1u5x0pkyoii4vgs",
        "deployment_trigger": "webhook",
        "post_activation_webhook_verified": True,
        "rollback_image_id": "sha256:c835c9c5886cc50184d631f56115543c036476d74bb478ff48e755007502de1e",
        "auto_main_authorized": True,
        "runtime_observed_at": "2026-12-19T19:16Z",
    },
    # ZARI-715: webhook h2bcnloh deployed fb490ff9 (QA independently observed
    # the webhook) and the operator's 2026-12-22T21:19Z Docker readback reports
    # image 5cf4fa27.... The recorded rollback identity d5a633c8... still
    # exists. The image/tag correlation is operator-observed only, never a
    # build attestation.
    "plasmic-mcp": {
        "production_uuid": "tsuax1haqlunwut2nsw8oou5",
        "rollback_uuid": "a6ci2beifbinzckfnneiqnjd",
        "source_sha": "fb490ff93be58a360b9302a4a866f6e280cea215",
        "runtime_image_id": "sha256:5cf4fa2735d14754a198ba93fc75fdec6916d404d431098e9c47ce17fb07d4fb",
        "deployment_id": "h2bcnlohphjb0pkj55dljsum",
        "deployment_trigger": "webhook",
        "post_activation_webhook_verified": True,
        "rollback_image_id": "sha256:d5a633c8653b51a9729938fc65ae4c878a741d7067cd58922c27e7eeb40e9574",
        "auto_main_authorized": True,
        "runtime_observed_at": "2026-12-22T21:19Z",
    },
    # ZARI-720: webhook khpuljv3 deployed f1d1c604 (native webhook, finished)
    # and the 2026-12-23 root readbacks report image 839d7445... on that exact
    # source tree. The authorized user-session positive passed in ZARI-639 via
    # the scoped QA probe; service_role HTTP JWT admission remains
    # NOT_VERIFIED and is pinned as such. rollback_image_id stays the canonical
    # old-service image 7479c75f..., distinct from the immediately previous
    # native image bf8491e3... recorded in zari-716-runtime.json.
    "supabase-mcp": {
        "production_uuid": "j2cgtpvno54pjdchn9jvmte0",
        "rollback_uuid": "tjit4c8m0kjh8brkmdhyvkde",
        "source_sha": "f1d1c604109ad1ca1e25ce120680a9d4c94a336f",
        "runtime_image_id": "sha256:839d744558fc6d2553fb6142614ae3caeeeba6e97cf7dff0a17951081adbe2fe",
        "deployment_id": "khpuljv3muejw80n1k0d4uji",
        "deployment_trigger": "webhook",
        "post_activation_webhook_verified": True,
        "rollback_image_id": "sha256:7479c75f55348913d34ed59062841547ac464d2afbce79140cc08d61f4599ccc",
        "auto_main_authorized": True,
        "runtime_observed_at": "2026-12-23T13:17Z",
        "authenticated_positive": "pass",
        "service_role_http_admission": "not_verified",
    },
    # ZARI-607: the native Coolify webhook for the ZARI-600 Ubuntu OAuth fix
    # deployed merge 9ca2c347. GitHub deployment 8691691348 finished success
    # at 2026-12-19T18:21:25Z; the Coolify deployment id and running image are
    # the operator's 2026-12-19T18:37Z readback accepted by the ZARI-600
    # Production QA receipt. The preserved rollback identity is unchanged.
    "ubuntu-mcp": {
        "production_uuid": "mq7dlbs5kdrytj81tmqth984",
        "rollback_uuid": "lcnjb3vreec7saihkhan6akh",
        "source_sha": "9ca2c34771ae43e388acf5cbbfb2004da953038e",
        "runtime_image_id": "sha256:ffc3faea9470452cbadcd7de5b9961c2a4cc8a8593e42837f57bfbc3dac4bd0e",
        "deployment_id": "e5otzzxtzjag9bb6qupbz8yi",
        "deployment_trigger": "webhook",
        "post_activation_webhook_verified": True,
        "rollback_image_id": "sha256:2e77fb4ebb59ea882b60c863afd653d4f0a69a1aef231868172c30d5e208e2a3",
        "auto_main_authorized": True,
        "native_compose_candidate": "mcp/ubuntu-mcp/compose.candidate.yml",
        "runtime_observed_at": "2026-12-19T18:37Z",
    },
    # ZARI-592: the ZARI-586 main merge 839c1aeb changed only mcp/mantic-mcp/**
    # and its native GitHub deployment 8690129327 (mantic-mcp-native) finished
    # success on 2026-12-19T16:26Z. The Coolify deployment id and the running
    # image are the operator's 2026-12-19T16:53Z readback (this role has no
    # Coolify credential); the preserved rollback identity is unchanged.
    # The authenticated positive covers initialize, tools/list and
    # list_campaigns only: list_projects still fails closed on the user-bound
    # OAuth prerequisite tracked in ZARI-586, so no record may claim it.
    "mantic-mcp": {
        "production_uuid": "oolcak2xzdboybjcm6fv2egk",
        "rollback_uuid": "bioufw4uxwuhmr51ueyahf0u",
        "source_sha": "839c1aebb9aa92db468d42d375542a7c8a853cee",
        "runtime_image_id": "sha256:97352519108d14e70cd8bfafa4bd62ebdc1a0f16987c15854fb27017eb77a01a",
        "deployment_id": "rno3yhywurv2th9s1ypcejw2",
        "deployment_trigger": "webhook",
        "post_activation_webhook_verified": True,
        "rollback_image_id": "sha256:a902447beb41cefa82f4f3cc9fcf99fc27fdd356fc8451193c37c34066b6de1d",
        "auto_main_authorized": True,
        "runtime_observed_at": "2026-12-19T16:53Z",
        "authenticated_positive_scope": "initialize+tools/list+list_campaigns",
        "project_oauth_verified": False,
    },
    # ZARI-715: the genuine delivery for e43f0c83 was redelivered once as
    # webhook gm0ir0fp (QA accepted it, GitHub deployment 8767542478), and the
    # operator's 2026-12-22T21:19Z readback reports image dd3aa0c7.... The
    # rollback identity 98bca6dd... is unchanged; the image/tag correlation is
    # operator-observed only.
    "playwright-mcp": {
        "production_uuid": "too8t4yimvuyue1gsuffqfay",
        "rollback_uuid": "9e4fzsodixl4qzzap4zg0ntp",
        "source_sha": "e43f0c83ad15a8b52fad36796fbb2ce6a631cc80",
        "runtime_image_id": "sha256:dd3aa0c7358184e92d768b701338d989207b4000530998ae07b89cd6e7138209",
        "deployment_id": "gm0ir0fp5ig9zm0rg0dqavtr",
        "deployment_trigger": "webhook",
        "post_activation_webhook_verified": True,
        "rollback_image_id": "sha256:98bca6ddfd29cc106e0b64bea7b1463675d77deec560cb4e5ed342cd300acc3b",
        "auto_main_authorized": True,
        "runtime_observed_at": "2026-12-22T21:19Z",
    },
    # ZARI-577: COO-accepted cutover of the source-owned Coolify MCP. The
    # deployment and running digest are owner-attested (no role could read
    # them back), so the positive is pinned as owner-attested, never "pass".
    # No non-secret Compose template exists for the preserved old service.
    "coolify-mcp": {
        "production_uuid": "gmhjl0et6iq9jqcwyatpmbbb",
        "rollback_uuid": "f7smgdueq8frlex9lfhp9iji",
        "source_sha": "076eaeddbba60b86341d86609314a7bc5df2e50b",
        "runtime_image_id": "sha256:a4c975f4408d42cdd024c8f3051d6444ad48ae9be05914a111380d5ff9e452ff",
        "deployment_id": "vf0igwz1h5ptj815gr0mzubt",
        "deployment_trigger": "manual",
        "post_activation_webhook_verified": False,
        "runtime_observed_at": "2026-12-17T19:26Z",
        "rollback_image_id": "sha256:46c9b8d6bdfdded4df1337cfc179c5c2a5bc0938fb4029f3f376afeed0e3ffd6",
        "auto_main_authorized": True,
        "preserved_template": None,
        "authenticated_positive": "pass_owner_attested",
    },
    # ZARI-575: COO-accepted cutover of the ComfyUI MCP to its native Git-backed
    # application. The candidate runs reviewed main with auto-deploy disabled;
    # the old service is the rollback identity. No non-secret Compose template
    # was captured, so the rollback raw stays live in Coolify.
    "comfy-mcp": {
        "production_uuid": "5mumw6f62yi5dc9sfap52bvc",
        "rollback_uuid": "kkhfw0napmeaqewgdirwhc1h",
        "source_sha": "93365b0aae2c44c86aeaa946537edd751edf770a",
        "runtime_image_id": "sha256:4851d7ea6033c1c2d465e03187e9e7f2bf246c3dc52daa967531560cc8f6e66c",
        "deployment_id": "1vvtcx2dn6ohihcvlaicr648",
        "deployment_trigger": "manual",
        "post_activation_webhook_verified": False,
        "runtime_observed_at": "2026-12-17T19:41Z",
        "rollback_image_id": "sha256:b50bb75a2a1aafb806d76653fa28262f337be02724907a600152be0a4a709cfd",
        "auto_main_authorized": True,
        "preserved_template": None,
        "authenticated_positive": "pass_owner_attested",
    },
    # ZARI-576: owner-authorized migration of the guarded Opik MCP Compose
    # stack to its Git-backed application. The authenticated positive, the
    # rollback E2E and the later webhook deployment identities were executed
    # or read back by the operator/owner through an existing connected client;
    # neither COO nor QA executed or can read them, so the positive stays
    # owner-attested and QA acceptance stays pending. The anonymous/forged-JWT
    # denial is independently verified. The image service is preserved as
    # rollback only.
    # ZARI-626: the 2026-12-20T14:21Z owner-authorized Coolify connector
    # readback (via Caddy; anonymous initialize returned 401) while the
    # application was idle. The running release and the previous native
    # deployment are recorded separately: the rollback target is the previous
    # tag's component set, never the current runtime identities. The preserved
    # legacy image service stays a separate rollback identity.
    "opik-mcp": {
        "production_uuid": "mpmmvldtd18vko7ipxyapb6g",
        "rollback_uuid": "egasedqaofxnzcqppuxi805h",
        "source_sha": "4aca2e36236e33a7d629bd42126ce0946f81d824",
        "runtime_image_id": "sha256:d43051a1803966964cf86d749413f3f6f1c39c3eadf31fa27befac0c75ad31cd",
        "component_runtime_image_ids": {
            "proxy": "sha256:d43051a1803966964cf86d749413f3f6f1c39c3eadf31fa27befac0c75ad31cd",
            "backend": "sha256:2e9e38cc288dacc263df915bd1fca47552da455abffe4ad94a2f8e67937fcde7",
            "access_guard": "sha256:0db86e34a67a4f330552edd48ebee59012c974608ec7a7cdf45df845c68fa0ad",
        },
        "deployment_id": "xu7espoiqfekjeexkjzewas7",
        "deployment_trigger": "not_verified",
        "post_activation_webhook_verified": False,
        "runtime_observed_at": "2026-12-20T14:21Z",
        "rollback_image_id": "sha256:7fc0fb4af7bf006aeb31aea88069976060f8f0a0a86b667126742cc17f4e31ae",
        "component_rollback_image_ids": {
            "proxy": "sha256:7fc0fb4af7bf006aeb31aea88069976060f8f0a0a86b667126742cc17f4e31ae",
            "backend": "sha256:e00739ac124fe30a953d232df492f39b84dcc615949c3cca4a012047a1e5838f",
            "access_guard": "sha256:067259608dbe6e46104f32b2e5c8e742b0ee879c80ec06ff65da5ce098606393",
        },
        "previous_release": {
            "native_tag": "2f2939276cb149220a1bdad866959cc9e7eca47d",
            "deployment_id": "vioceun55l55ri8eziwidlvs",
            "component_image_ids": {
                "proxy": "sha256:70e4e5f9ef5cd1bf7a30d0ce0abe7bfc0ccea88893caa9126db096e65637e0e0",
                "backend": "sha256:d8dc529283d50165f55ea572c06d1ac40baa0efbf25c204bbf18b631e78133df",
                "access_guard": "sha256:b6ea28ed5bc647ad7e68a31d1f552012cfeab1ef5af6db2afeaae0250e807b3c",
            },
        },
        "legacy_rollback_state": "not_verified",
        "auto_main_authorized": True,
        "preserved_template": None,
        "native_compose_candidate": "mcp/opik-mcp/compose.native.yml",
        "authenticated_positive": "pass_owner_attested",
        "qa_acceptance": "pending",
    },
}

# Exact operator-read target evidence for the owner-authorized Hermes Gateway
# auto-main migration (ZARI-578, 2026-12-17). The running image and its rollback
# were read back live; source-to-image provenance is NOT attested, so the
# manifest may not claim it. A manifest-only edit cannot retarget the lane.
HERMES_GATEWAY_AUTO_MAIN = {
    "uuid": "2sganhxhhnioiqh4an9g2f4k",
    "source_root": "integrations/hermes-paperclip/gateway",
    "ci_workflow": ".github/workflows/hermes-gateway-image.yml",
    "runtime_image_id": "sha256:67e3bd539c684ee5306c7d672218aed81897e4cc006ea9faf189c17bf495a0b1",
    "rollback_image_id": "sha256:73d618590367d0cce8e37f86dbdcd441ddd1807dddbfedee573985a8c49d53dd",
    "runtime_volume": "2sganhxhhnioiqh4an9g2f4k-hermes-gateway-poc-v2-data:/opt/data",
    "release_ticket": "ZARI-578",
}

# Coolify 4.7.5 source-audited retention behavior (commit
# 378ce3735c4522ebb6b68e93b909b0511f278763, app/Actions/Server/CleanupDocker.php
# and app/Jobs/ApplicationDeploymentJob.php): cleanup keeps N images per
# *component repository*. Compose v2 names those `{application_uuid}-{service}`
# (hyphen); Coolify's rollback-images endpoint queries `{application_uuid}_
# {service}` (underscore), a Coolify-side assumption rather than the Docker
# naming. Generic prune spares the application repositories and
# container-referenced images, and the endpoint lists tags rather than a
# complete component set. A tag, a healthy current deployment or one surviving
# component is therefore not rollback proof for a multi-component Git Compose
# application.
COOLIFY_ROLLBACK_RETENTION = {
    "version": "4.7.5",
    "source_commit": "378ce3735c4522ebb6b68e93b909b0511f278763",
}
ROLLBACK_STATES = ("not_verified", "verified")
ROLLBACK_RETRIEVAL_STATES = ("not_verified", "published")
IMMUTABLE_REF = re.compile(r"[A-Za-z0-9._:/-]+@sha256:[a-f0-9]{64}\Z")


def must_rollback_contract(must, service, migration, expected=None):
    """A multi-component rollback set needs exact, complete, fail-closed proof."""
    contract = migration.get("rollback_artifact_contract")
    must(isinstance(contract, dict),
         f"{service}: rollback artifact contract missing")
    components = migration.get("component_runtime_image_ids")
    must(isinstance(components, dict) and len(components) > 1,
         f"{service}: rollback contract needs the recorded component set")
    complete = contract.get("complete_component_set")
    must(isinstance(complete, list) and sorted(complete) == sorted(components),
         f"{service}: rollback component set is incomplete")
    names = contract.get("component_coolify_service_names")
    must(isinstance(names, dict) and sorted(names) == sorted(components)
         and all(isinstance(v, str) and v and "/" not in v and ":" not in v
                 for v in names.values()),
         f"{service}: rollback component service mapping invalid")
    # The rollback target is the previous native deployment, recorded and
    # checked independently of the current runtime identities. A current image,
    # the current tag/deployment or an incomplete set can never stand in for it.
    previous = contract.get("previous_release")
    must(isinstance(previous, dict),
         f"{service}: previous rollback release identity missing")
    previous_components = previous.get("component_image_ids")
    must(isinstance(previous_components, dict)
         and sorted(previous_components) == sorted(components)
         and all(isinstance(v, str)
                 and re.fullmatch(r"sha256:[a-f0-9]{64}", v)
                 for v in previous_components.values()),
         f"{service}: previous rollback component identities incomplete")
    must(all(previous_components[name] != components[name]
             for name in components),
         f"{service}: current runtime identity reused as rollback")
    previous_tag = previous.get("native_tag")
    must(isinstance(previous_tag, str)
         and re.fullmatch(r"[0-9a-f]{40}", previous_tag) is not None,
         f"{service}: native previous tag missing")
    must(previous_tag != migration.get("source_sha"),
         f"{service}: previous tag is the current release")
    previous_deployment = previous.get("deployment_id")
    must(isinstance(previous_deployment, str) and previous_deployment
         and previous_deployment != migration.get("deployment_id"),
         f"{service}: previous deployment is the current deployment")
    if expected is not None and "previous_release" in expected:
        must(previous == expected["previous_release"],
             f"{service}: previous release identity is not the verified readback")
    native = contract.get("coolify_native")
    must(isinstance(native, dict)
         and native.get("version") == COOLIFY_ROLLBACK_RETENTION["version"]
         and native.get("source_commit") == COOLIFY_ROLLBACK_RETENTION["source_commit"],
         f"{service}: Coolify retention evidence is not the audited source")
    keep = native.get("docker_images_to_keep_min")
    must(isinstance(keep, int) and not isinstance(keep, bool) and keep >= 2,
         f"{service}: native image retention below one previous complete set")
    must(native.get("application_image_retention_required") is True,
         f"{service}: server application image retention may be disabled")
    must(native.get("registry_image_name_must_not_replace_compose_repositories") is True,
         f"{service}: registry image name could displace compose repositories")
    must(native.get("cleanup_skips_active_deployment") is True,
         f"{service}: cleanup may race a deployment")
    listed = contract.get("native_rollback_list")
    retained = contract.get("retained_component_set")
    for label, state in (("native_rollback_list", listed),
                         ("retained_component_set", retained)):
        must(isinstance(state, dict) and state.get("state") in ROLLBACK_STATES,
             f"{service}: {label} state invalid")
    if listed["state"] == "verified":
        must(all(isinstance(listed.get(k), str) and listed[k]
                 for k in ("observed_tag", "current_tag", "observed_at",
                           "verifier")),
             f"{service}: rollback list verified without exact evidence")
        must(listed["observed_tag"] == previous_tag,
             f"{service}: rollback list tag is not the previous release")
        must(listed["current_tag"] == migration.get("source_sha"),
             f"{service}: rollback list current tag is not the running release")
        must(listed["observed_tag"] != listed["current_tag"],
             f"{service}: rollback list only shows the current release")
        must(listed["observed_at"] == migration.get("runtime_observed_at"),
             f"{service}: rollback list evidence is stale")
    else:
        must(listed.get("observed_tag") is None
             and listed.get("current_tag") is None,
             f"{service}: unverified rollback tag claimed")
    if retained["state"] == "verified":
        must(listed["state"] == "verified",
             f"{service}: retained set verified without the native rollback list")
        must(retained.get("deployment_state_at_verification") == "idle",
             f"{service}: retained set verified during a deployment")
        must(retained.get("component_image_ids") == previous_components,
             f"{service}: retained identities are not the previous release")
    else:
        must(retained.get("component_image_ids") is None,
             f"{service}: unverified retained identities claimed")
    retrieval = contract.get("immutable_retrieval")
    must(isinstance(retrieval, dict)
         and retrieval.get("state") in ROLLBACK_RETRIEVAL_STATES,
         f"{service}: immutable retrieval state invalid")
    if retrieval["state"] == "published":
        route = retrieval.get("route")
        must(isinstance(route, str) and route
             and (route.startswith("127.0.0.1:5000/harness-")
                  or (route.startswith(".github/workflows/") and Path(route).is_file())),
             f"{service}: immutable retrieval must reuse an existing publisher")
        refs = retrieval.get("component_refs")
        must(isinstance(refs, dict) and sorted(refs) == sorted(components)
             and all(isinstance(ref, str) and IMMUTABLE_REF.fullmatch(ref)
                     for ref in refs.values()),
             f"{service}: immutable component references incomplete or mutable")
    else:
        must(retrieval.get("route") is None
             and retrieval.get("component_refs") is None,
             f"{service}: unverified retrieval references claimed")
    must(contract.get("legacy_rollback_service_uuid")
         == migration.get("rollback_coolify_uuid"),
         f"{service}: legacy rollback service UUID drifted")
    must(contract.get("legacy_rollback_state") in ROLLBACK_STATES,
         f"{service}: legacy rollback state invalid")
    if expected is not None and "legacy_rollback_state" in expected:
        must(contract.get("legacy_rollback_state")
             == expected["legacy_rollback_state"],
             f"{service}: legacy rollback state is not the verified readback")
    must(contract.get("git_rebuild_is_rollback") is False,
         f"{service}: a Git rebuild cannot be the original artifact")
    must(isinstance(contract.get("owner"), str) and len(contract["owner"]) >= 2,
         f"{service}: rollback contract has no owner")
    must(isinstance(contract.get("reentry_condition"), str)
         and len(contract["reentry_condition"]) >= 40,
         f"{service}: rollback contract has no measurable re-entry")


def check(data):
    def must(ok, message):
        if not ok:
            raise ValueError(message)

    def must_watch_contract(service, watch_paths):
        # The narrowed native watch list is validated against the reviewed
        # per-application audit: exact root first, then exclusions of proven
        # non-inputs only. A widened or over-narrowed list fails here.
        try:
            native_watch_paths.validate_app(service, watch_paths)
        except native_watch_paths.WatchPathContractError as error:
            must(False, str(error))
    must(data.get("schema_version") == 1 and data.get("owner") == "CHO", "schema/owner")
    lanes, other, workers = data.get("lanes"), data.get("other_resources"), data.get("cloudflare_workers")
    snap = data.get("scope_snapshot", {})
    must(all(isinstance(x, list) and len(x) for x in (lanes, other, workers)), "incomplete inventory arrays")
    must(snap.get("coolify_applications") == 7 and snap.get("coolify_services") == 25 and snap.get("coolify_total") == 32, "incomplete Coolify declared scope")
    must(snap.get("cloudflare_workers") == 3 == len(workers), "incomplete Workers snapshot")
    allowed = {"git_main", "git_canary_manual", "git_canary_auto", "manual_pinned", "upstream_pinned"}
    ids, uuids, counts = set(), set(), {"application": 0, "service": 0}
    for lane in lanes:
        name, uuid = lane.get("id"), lane.get("coolify_uuid")
        must(bool(name) and name not in ids, f"duplicate/missing lane id: {name}")
        must(isinstance(uuid, str) and len(uuid) >= 12 and uuid not in uuids, f"duplicate/missing Coolify UUID: {name}")
        ids.add(name)
        uuids.add(uuid)
        kind = lane.get("coolify_kind")
        must(kind in counts, f"{name}: wrong kind")
        counts[kind] += 1
        must(lane.get("environment") in ("canary", "production"), f"{name}: invalid environment")
        must(lane.get("mode") in allowed, f"{name}: wrong mode")
        must(isinstance(lane.get("repository"), str) and "/" in lane["repository"], f"{name}: source missing")
        must(lane.get("review_required") is True and lane.get("exact_sha_required") is True, f"{name}: missing review/provenance gate")
        expected_reviewer = "CTO" if lane["repository"] == "jtrtdhrst/zar-i-szlif" else "CHO"
        must(lane.get("reviewer_role") == expected_reviewer, f"{name}: wrong review owner")
        must(bool(lane.get("observed_baseline")), f"{name}: missing observed baseline")
        if lane["mode"] == "git_main":
            must(lane["environment"] == "production" and kind == "application", f"{name}: wrong native Git deployment target")
            must(lane.get("git_branch") == "main" and "release_ref" not in lane, f"{name}: separate promotion ref is retired")
            if name == "product-panel":
                must(lane["repository"] == "jtrtdhrst/zar-i-szlif" and uuid == "k0vwdsjazxguvgmh4qixjgxn", f"{name}: wrong native Product target")
                must(lane.get("integration_ref") == "main", f"{name}: native Product target must track main")
                must(lane.get("auto_deploy_expected") is True and bool(lane.get("ci_workflow")) and bool(lane.get("production_readback")), f"{name}: incomplete native Git release observation")
            elif name == "hermes-gateway":
                target = HERMES_GATEWAY_AUTO_MAIN
                must(lane["repository"] == "jtrtdhrst/harness-zar-i-szlif" and uuid == target["uuid"], f"{name}: wrong native Harness target")
                must(lane.get("integration_ref") == "main", f"{name}: native Harness target must track main")
                state = lane.get("promotion_state")
                must(state in ("hold", "auto_main"), f"{name}: invalid native Git promotion state")
                must(lane.get("auto_deploy_expected") is (state == "auto_main"), f"{name}: auto deploy expectation must match the authorized state")
                must(lane.get("source_root") == target["source_root"], f"{name}: build root mismatch")
                must(lane.get("build_dockerfile") == target["source_root"] + "/Dockerfile", f"{name}: Dockerfile outside the gateway root")
                must(lane.get("watch_paths"), f"{name}: missing watch paths")
                must_watch_contract(name, lane.get("watch_paths"))
                must(lane.get("ci_workflow") == target["ci_workflow"], f"{name}: wrong gateway CI workflow")
                must(lane.get("runtime_image_id") == target["runtime_image_id"], f"{name}: running image drift")
                must(lane.get("runtime_source_verified") is False, f"{name}: unattested source-to-image claim")
                must(lane.get("rollback_image_id") == target["rollback_image_id"], f"{name}: rollback image drift")
                must(lane.get("runtime_volume") == target["runtime_volume"], f"{name}: persistent volume identity drift")
                must(lane.get("release_ticket") == target["release_ticket"], f"{name}: missing release ticket")
                contract = str(lane.get("release_contract", "")).lower()
                must("auto-main" in contract and "protected main" in contract
                     and "required ci" in contract and "coo" in contract
                     and "rollback" in contract and "no unguarded webhook" in contract
                     and "no custom controller" in contract,
                     f"{name}: missing gated native Git auto-main release boundary")
            else:
                must(False, f"{name}: unexpected native Git main lane")
        elif lane["mode"] == "git_canary_manual":
            must(lane["environment"] == "canary" and lane.get("auto_deploy_expected") is False and bool(lane.get("candidate_ref")), f"{name}: unsafe canary")
        elif lane["mode"] == "git_canary_auto":
            must(lane["environment"] == "canary" and lane.get("auto_deploy_expected") is True, f"{name}: wrong auto canary")
            must(bool(lane.get("candidate_ref")) and lane.get("production_auto_promotion") is False, f"{name}: must not auto promote to prod")
            must(lane.get("observed_no_public_host_ports") is True and lane.get("network_isolation_verified") is False, f"{name}: unsupported isolation claim")
        else:
            must(lane.get("auto_deploy_expected") is False, f"{name}: pinned image autopromotes")
    auto_main_services = {
        "emailens-mcp", "mantic-mcp", "plasmic-mcp",
        "playwright-mcp", "supabase-mcp", "ubuntu-mcp",
    }
    # Live Git-backed applications remain inventory-only until trusted per-UUID
    # admission is enforced. Source-build inventory stays release_eligible=false.
    # Rollback identities are the operator-preserved 2026-12-17 images
    # (ZARI-580 preflight: the historical IDs were gone from the host, so the
    # healthy running images were tagged rollback-before-auto-* with verified
    # OCI archives). They are owner-supplied evidence, not remeasured here.
    inactive_native_git_apps = {
        "github-ops-mcp": ("t09dqe2eppn2eiqmhzlf8xzp", "mcp/github-mcp",
            "sha256:143dbd0d52827483dfac212b11ee7adadce1eec79cd94c1f8292c3b85f9151c3"),
        "multica-mcp": ("5o4edyfjo0wftfg08mtkknir", "mcp/multica-mcp",
            "sha256:83dfd0283ee2351a0e5e37771ebfef96df2663bcb4ac0493256fd4161fd325b1"),
    }
    for r in other:
        name, uuid, kind = r.get("id"), r.get("coolify_uuid"), r.get("coolify_kind")
        must(bool(name) and isinstance(uuid, str) and uuid not in uuids and len(uuid) >= 12, f"missing/duplicate resource: {name}")
        must(r.get("platform") == "coolify" and kind in counts, f"{name}: wrong platform/kind")
        route = r.get("release_route")
        must(route in ("coolify_reviewed_digest_manual", "inactive_no_promotion",
                       "coolify_auto_main_digest", "coolify_reviewed_git_manual",
                       "coolify_auto_main_git"), f"{name}: unsafe release route")
        if name in inactive_native_git_apps:
            expected_uuid, source_root, rollback_id = inactive_native_git_apps[name]
            # Auto deploy follows the explicit authorization state: a held
            # target keeps the native push trigger disabled (live readback
            # 2026-12-17), while an explicitly authorized auto-main target may
            # expect it. The owner authorization is recorded separately from
            # the activation state, so a manifest-only flip without it fails.
            state = r.get("promotion_state")
            must(state in ("hold", "auto_main"),
                 f"{name}: native Git promotion state must be hold or auto_main")
            must(r.get("auto_main_authorized") is True,
                 f"{name}: native Git auto-main authorization missing")
            must(r.get("auto_deploy_expected") is (state == "auto_main"),
                 f"{name}: auto deploy expectation must match the held/authorized state")
            must(route == "coolify_auto_main_git",
                 f"{name}: native Git auto-main route changed")
            must(kind == "application" and uuid == expected_uuid, f"{name}: native app UUID/kind mismatch")
            must(r.get("source_repository") == "jtrtdhrst/harness-zar-i-szlif" and r.get("git_branch") == "main", f"{name}: untrusted Git source")
            must(r.get("source_root") == source_root and r.get("build_dockerfile") == source_root + "/Dockerfile", f"{name}: build-root mismatch")
            must_watch_contract(name, r.get("watch_paths"))
            must(r.get("rollback_image_id") == rollback_id and re.fullmatch(r"sha256:[a-f0-9]{64}", str(rollback_id)) is not None, f"{name}: unproven prior rollback image")
            contract = str(r.get("release_contract", "")).lower()
            must(r.get("release_ticket") == "ZARI-382"
                 and "auto-main" in contract
                 and "protected main" in contract
                 and "required ci" in contract
                 and "coo status" in contract
                 and "hold" in contract
                 and "no unguarded webhook" in contract
                 and "no custom controller" in contract,
                 f"{name}: missing gated native git auto-main release boundary")
            must(r.get("review_required") is True and r.get("reviewer_role") == "CHO", f"{name}: wrong review policy")
            must(r.get("exact_image_digest_required") is True and r.get("source_commit_required_when_source_built") is True, f"{name}: source/digest mismatch unguarded")
        elif route == "coolify_auto_main_digest":
            # Explicit, reviewed automatic lane: merge to trusted main is the
            # release authorization; exact source/digest/health/rollback remain.
            must(name in auto_main_services, f"{name}: auto lane not allowlisted")
            if r.get("post_cutover_role") is not None:
                # After the native Git cutover the image service is the
                # preserved rollback identity, never the active target.
                must(r.get("post_cutover_role") == "rollback_only"
                     and r.get("promotion_state") == "hold"
                     and r.get("auto_deploy_expected") is False,
                     f"{name}: migrated service must stay held for rollback only")
            else:
                must(r.get("promotion_state") == "auto_main", f"{name}: auto lane not declared")
                must(r.get("auto_deploy_expected") is True, f"{name}: auto lane not automatic")
            must(r.get("review_required") is True, f"{name}: auto lane lost review policy")
            must(r.get("reviewer_role") == "CHO" and "CHO + CTO" not in str(r.get("release_contract", "")), f"{name}: duplicate/wrong Harness review")
            must(r.get("exact_image_digest_required") is True and r.get("source_commit_required_when_source_built") is True, f"{name}: source/digest mismatch unguarded")
        elif name == "coolify-mcp" and route == "coolify_reviewed_digest_manual":
            # After the 2026-12-17 native Git cutover the old image service is
            # the preserved rollback identity only; it must never promote.
            must(uuid == "f7smgdueq8frlex9lfhp9iji", "coolify-mcp: wrong rollback UUID")
            must(r.get("post_cutover_role") == "rollback_only"
                 and r.get("promotion_state") == "hold"
                 and r.get("auto_deploy_expected") is False,
                 "coolify-mcp: rollback lane must stay held")
            must(r.get("review_required") is True and r.get("reviewer_role") == "CHO",
                 "coolify-mcp: unsafe release mode")
            must(r.get("exact_image_digest_required") is True
                 and r.get("source_commit_required_when_source_built") is True,
                 "coolify-mcp: provenance controls removed")
            rollback = r.get("rollback_image_ref", "")
            must(rollback == "127.0.0.1:5000/harness-coolify-mcp@sha256:46c9b8d6bdfdded4df1337cfc179c5c2a5bc0938fb4029f3f376afeed0e3ffd6",
                 "coolify-mcp: rollback identity drift")
            must(r.get("observed_image_ref") == rollback,
                 "coolify-mcp: unverified rollback image")
            must(r.get("evidence_state") == "open",
                 "coolify-mcp: falsely claimed production E2E")
        else:
            must(r.get("promotion_state") == "hold" and r.get("evidence_state") == "open", f"{name}: false attestation")
            must(r.get("auto_deploy_expected") is False and r.get("review_required") is True, f"{name}: unreviewed/automatic release")
            must(r.get("reviewer_role") == "CHO" and "CHO + CTO" not in str(r.get("release_contract", "")), f"{name}: duplicate/wrong Harness review")
            must(r.get("exact_image_digest_required") is True and r.get("source_commit_required_when_source_built") is True, f"{name}: source/digest mismatch unguarded")
        must(all(r.get(k) for k in ("observed_status", "observed_image_ref", "release_contract")), f"{name}: missing evidence/contract")
        uuids.add(uuid)
        counts[kind] += 1
    qdrant = next((x for x in other if x.get("id") == "qdrant"), None)
    must(qdrant is not None and qdrant.get("coolify_uuid") == "eciprwgeyol4znmdd0dpu3xc" and qdrant.get("promotion_state") == "hold" and qdrant.get("auto_deploy_expected") is False, "retained Qdrant DB missing or improperly promoted")
    must(not any(x.get("id") == "qdrant-mcp" for x in other), "retired Qdrant MCP must remain absent")

    # Native Git migration records: the owner-authorized move of the six
    # image-only services to their named Git-backed Coolify applications. All
    # six cutovers are verified live (2026-12-17): the Git-backed application
    # is production and the original image service is preserved as rollback.
    # Every lane stays held with its native push trigger unchanged.
    # `auto_main_authorized` is the explicit per-target authorization the COO
    # may act on after independent review and protected merge; it is not a
    # trigger enablement and never clears `promotion_state: hold` in source.
    migrations = data.get("native_git_migrations")
    migration_services = auto_main_services | {"coolify-mcp", "comfy-mcp", "opik-mcp"}
    must(isinstance(migrations, list) and len(migrations) == len(migration_services),
         "native Git migration inventory incomplete")
    by_id = {entry["id"]: entry for entry in list(lanes) + list(other)}
    seen_services, seen_production = set(), set()
    for migration in migrations:
        must(isinstance(migration, dict), "native Git migration malformed")
        service = migration.get("service")
        must(service in migration_services and service not in seen_services,
             f"native Git migration service invalid: {service}")
        seen_services.add(service)
        expected = NATIVE_GIT_CUTOVERS[service]
        rollback = migration.get("rollback_coolify_uuid")
        must(rollback == by_id[service].get("coolify_uuid") == expected["rollback_uuid"],
             f"{service}: rollback UUID must be the preserved original service")
        production = migration.get("production_coolify_uuid")
        must(production == expected["production_uuid"],
             f"{service}: active Git-backed production UUID mismatch")
        must(production != rollback and production not in uuids and production not in seen_production,
             f"{service}: production UUID collides")
        seen_production.add(production)
        must(migration.get("production_coolify_kind") == "application",
             f"{service}: production must be a Coolify application")
        must(migration.get("source_repository") == "jtrtdhrst/harness-zar-i-szlif",
             f"{service}: untrusted migration source")
        must(migration.get("git_branch") == "main", f"{service}: migration must track main")
        root = migration.get("source_root")
        must(root == "mcp/" + service, f"{service}: migration source root mismatch")
        dockerfile = migration.get("build_dockerfile")
        must(isinstance(dockerfile, str) and dockerfile.startswith(root + "/")
             and ".." not in dockerfile, f"{service}: migration Dockerfile outside root")
        must_watch_contract(service, migration.get("watch_paths"))
        template = expected.get("preserved_template", f"ops/coolify/{service}.compose.yaml")
        if template is None:
            # No non-secret Compose template was ever captured for this service;
            # the rollback configuration stays live in Coolify plus its /data.
            must(migration.get("preserved_template") is None,
                 f"{service}: invented preserved configuration template")
        else:
            must(migration.get("preserved_template") == template,
                 f"{service}: preserved configuration template mismatch")
        # Native Git-backed Docker Compose applications keep their Compose file
        # inside the service root (and therefore the watch path). The exact file
        # is pinned per service; every other service must not invent one.
        compose_candidate = migration.get("native_compose_candidate")
        expected_compose = expected.get("native_compose_candidate")
        if expected_compose is None:
            must(compose_candidate is None,
                 f"{service}: unexpected native Compose candidate")
        else:
            must(compose_candidate == expected_compose,
                 f"{service}: native Compose candidate missing or outside its pinned path")
            must(Path(compose_candidate).is_file(),
                 f"{service}: native Compose candidate file does not exist")
        must(migration.get("state") == "cutover_complete",
             f"{service}: migration state not cutover_complete")
        promotion = migration.get("promotion_state")
        must(promotion in ("hold", "auto_main"),
             f"{service}: migration promotion state must be hold or auto_main")
        must(migration.get("auto_deploy_expected") is (promotion == "auto_main"),
             f"{service}: auto deploy expectation must match the activation state")
        authorized = migration.get("auto_main_authorized")
        must(isinstance(authorized, bool) and authorized is expected["auto_main_authorized"],
             f"{service}: auto_main authorization does not match the reviewed evidence")
        if promotion == "auto_main":
            must(authorized is True,
                 f"{service}: auto_main activation requires the COO authorization")
        must(migration.get("cutover_observed_at") == "2026-12-17",
             f"{service}: cutover evidence is not the verified observation")
        for field in ("source_sha", "runtime_image_id", "deployment_id",
                      "rollback_image_id", "deployment_trigger",
                      "post_activation_webhook_verified"):
            must(migration.get(field) == expected[field],
                 f"{service}: {field} does not match the verified cutover evidence")
        must(migration.get("runtime_observed_at") == expected.get(
                 "runtime_observed_at", "2026-12-17T19:36Z"),
             f"{service}: runtime identity observation is not the verified readback")
        for field in ("authenticated_positive_scope", "project_oauth_verified",
                      "service_role_http_admission"):
            if field in expected:
                must(migration.get(field) == expected[field],
                     f"{service}: {field} does not match the verified scope")
        for field in ("component_runtime_image_ids", "component_rollback_image_ids"):
            if field in expected:
                must(migration.get(field) == expected[field],
                     f"{service}: {field} does not match the verified component evidence")
        if "component_runtime_image_ids" in expected:
            must(migration.get("runtime_image_id")
                 in expected["component_runtime_image_ids"].values(),
                 f"{service}: primary runtime identity is not a verified component")
            must(migration.get("rollback_image_id")
                 in expected["component_rollback_image_ids"].values(),
                 f"{service}: primary rollback identity is not a verified component")
        if "component_runtime_image_ids" in migration:
            # Multi-component Git Compose apps need a complete-set retention
            # contract: Coolify's native per-component retention is not one.
            must_rollback_contract(must, service, migration, expected)
        must(not migration.get("post_activation_webhook_verified")
             or migration.get("deployment_trigger") == "webhook",
             f"{service}: webhook proof requires a webhook deployment")
        must(migration.get("anonymous_negative") == "pass",
             f"{service}: anonymous/invalid negative not verified")
        positive = migration.get("authenticated_positive")
        expected_positive = expected.get("authenticated_positive", "pass")
        must(positive == expected_positive,
             f"{service}: authenticated positive evidence mismatch")
        must(migration.get("coo_acceptance") in ("accepted", "open"),
             f"{service}: invalid COO acceptance state")
        qa_acceptance = migration.get("qa_acceptance")
        must(qa_acceptance in ("accepted", "eligible", "pending", "open"),
             f"{service}: invalid QA acceptance state")
        pinned_qa = expected.get("qa_acceptance")
        if pinned_qa is not None:
            must(qa_acceptance == pinned_qa,
                 f"{service}: QA acceptance is not the recorded state")
        if authorized:
            must(migration.get("source_sha") is not None
                 and migration.get("rollback_image_id") is not None,
                 f"{service}: auto_main authorization lacks exact positive evidence")
            must(migration.get("coo_acceptance") == "accepted",
                 f"{service}: auto_main authorization lacks COO acceptance")
            if pinned_qa is None:
                must(qa_acceptance in ("accepted", "eligible"),
                     f"{service}: auto_main authorization lacks QA acceptance")
            must(migration.get("hold_reason") is None,
                 f"{service}: authorized target still records a hold reason")
        else:
            must(promotion == "hold",
                 f"{service}: unauthorized target cannot be activated")
            must(isinstance(migration.get("hold_reason"), str)
                 and len(migration["hold_reason"]) >= 40,
                 f"{service}: unverified target must record why it stays held")
        must(isinstance(migration.get("mapping_evidence"), str)
             and migration["mapping_evidence"].startswith("owner_authorization_2026-12-17"),
             f"{service}: migration mapping evidence missing")
    must(seen_services == migration_services,
         "native Git migrations must cover exactly the managed migration services")

    must(counts == {"application": snap["coolify_applications"], "service": snap["coolify_services"]}, f"Coolify coverage: {counts}")
    must(len(uuids) == snap["coolify_total"], "Coolify UUID coverage")
    names = set()
    for w in workers:
        name = w.get("id")
        must(bool(name) and name not in names and w.get("platform") == "cloudflare-workers", "Worker missing/duplicate")
        names.add(name)
        must(w.get("release_route") == "cloudflare_reviewed_version_manual", f"{name}: unsafe Worker release")
        must(w.get("promotion_state") == "hold" and w.get("auto_deploy_expected") is False and w.get("review_required") is True, f"{name}: unsafe Worker promotion")
        must(w.get("reviewer_role") == "CHO", f"{name}: wrong Worker release reviewer")
        must(w.get("source_provenance_verified") is False, f"{name}: invented source provenance")
        must(all(w.get(k) for k in ("deployment_id", "version_id", "deployment_at", "release_contract")), f"{name}: missing Worker version/rollback route")
    must(names == {"paperclip-mcp", "stronaglowna", "zariszlif-prawne"}, "existing Worker lost")
    must("product-panel" in ids, "product release lane absent")
    core = next((x for x in lanes if x["id"] == "paperclip-core"), None)
    must(core is not None and core.get("repository") == "jtrtdhrst/harness-zar-i-szlif" and core.get("upstream_base_repository") == "paperclipai/paperclip" and core.get("upstream_base_ref") == "ghcr.io/paperclipai/paperclip:2026.1023.0", "upstream Paperclip identity incorrect")
    must(re.fullmatch(r"[0-9a-f]{40}", str(core.get("overlay_source_sha", ""))) is not None, "missing immutable Core overlay SHA")
    must(re.fullmatch(r"sha256:[0-9a-f]{64}", str(core.get("runtime_image_id", ""))) is not None, "missing immutable Core runtime image digest")
    must(str(core.get("artifact_source_ref", "")).startswith("local/paperclip-core-h03-candidate:"), "Paperclip Core runtime source reference incorrect")
    must(core.get("overlay_source_to_runtime_digest_verified") is False, "unverified source/digest attestation claimed")
    return len(lanes), len(other), len(workers), len(migrations)

def downgrade_opik_rollback(manifest):
    """Drop the proof so the positive case exercises the verifying transition."""
    row = next(m for m in manifest["native_git_migrations"] if m["service"] == "opik-mcp")
    contract = row["rollback_artifact_contract"]
    contract["native_rollback_list"] = {"state": "not_verified"}
    contract["retained_component_set"] = {"state": "not_verified"}


def mark_opik_rollback_verified(manifest):
    """The only accepted proof shape: native previous tag plus its exact set."""
    row = next(m for m in manifest["native_git_migrations"] if m["service"] == "opik-mcp")
    contract = row["rollback_artifact_contract"]
    previous = contract["previous_release"]
    contract["native_rollback_list"].update(
        state="verified", observed_tag=previous["native_tag"],
        current_tag=row["source_sha"], observed_at=row["runtime_observed_at"],
        verifier="independent QA")
    contract["retained_component_set"].update(
        state="verified", deployment_state_at_verification="idle",
        component_image_ids=dict(previous["component_image_ids"]))


def positive_cases(manifest):
    """The observed and explicitly authorized held/auto-main states pass."""
    accepted = []
    def accept(label, edit, prepare=None):
        x = copy.deepcopy(manifest)
        if prepare is not None:
            prepare(x)
        edit(x)
        check(x)
        accepted.append(label)
    def native_git_app(x, name):
        return next(r for r in x["other_resources"] if r["id"] == name)
    def hold_native_git_apps(x):
        for name in ("github-ops-mcp", "multica-mcp"):
            native_git_app(x, name).update(promotion_state="hold",
                                          auto_deploy_expected=False)
    accept("held-native-git-auto-deploy-disabled",
           lambda x: native_git_app(x, "github-ops-mcp").update(
               promotion_state="hold", auto_deploy_expected=False))
    accept("authorized-native-git-auto-deploy-enabled",
           lambda x: native_git_app(x, "multica-mcp").update(
               promotion_state="auto_main", auto_deploy_expected=True),
           prepare=hold_native_git_apps)
    def migration(x, name):
        return next(m for m in x["native_git_migrations"] if m["service"] == name)
    def hold_migrations(x):
        for m in x["native_git_migrations"]:
            m.update(promotion_state="hold", auto_deploy_expected=False)
    accept("authorized-migration-activation",
           lambda x: migration(x, "emailens-mcp").update(
               promotion_state="auto_main", auto_deploy_expected=True),
           prepare=hold_migrations)
    accept("authorized-migration-returned-to-hold",
           lambda x: migration(x, "emailens-mcp").update(
               promotion_state="hold", auto_deploy_expected=False))
    accept("coolify-migration-trigger-returned-to-hold",
           lambda x: migration(x, "coolify-mcp").update(
               promotion_state="hold", auto_deploy_expected=False))

    accept("opik-rollback-complete-set-verified", mark_opik_rollback_verified,
           prepare=downgrade_opik_rollback)
    def hermes_lane(x):
        return next(a for a in x["lanes"] if a["id"] == "hermes-gateway")
    accept("hermes-gateway-authorized-auto-main-returned-to-hold",
           lambda x: hermes_lane(x).update(
               promotion_state="hold", auto_deploy_expected=False))
    print(f"PASS: {len(accepted)} explicit held/authorized native Git and migration cases")

def negative_cases(manifest):
    rejected = []
    def reject(label, edit):
        x = copy.deepcopy(manifest)
        edit(x)
        try:
            check(x)
        except (ValueError, KeyError, TypeError):
            rejected.append(label)
            return
        raise RuntimeError(f"FAIL OPEN: {label} incorrectly accepted")
    reject("missing-Coolify-service", lambda x: x["other_resources"].pop())
    reject("missing-retained-qdrant-db", lambda x: x["other_resources"].remove(next(r for r in x["other_resources"] if r["id"] == "qdrant")))
    reject("retired-qdrant-mcp-reintroduced", lambda x: next(r for r in x["other_resources"] if r["id"] == "opik-mcp").update(id="qdrant-mcp"))
    reject("duplicate-UUID", lambda x: x["other_resources"][0].update(coolify_uuid=x["lanes"][0]["coolify_uuid"]))
    reject("unreviewed-image-release", lambda x: x["other_resources"][0].update(review_required=False))
    reject("automatic-unproved-image-release", lambda x: x["other_resources"][0].update(auto_deploy_expected=True))
    reject("false-approved-state", lambda x: x["other_resources"][0].update(promotion_state="approved"))
    def native_git_app(x, name):
        return next(r for r in x["other_resources"] if r["id"] == name)
    reject("github-ops-native-uuid-drift", lambda x: native_git_app(x, "github-ops-mcp").update(coolify_uuid="another-uuid-not-allowed"))
    reject("multica-native-watch-drift", lambda x: native_git_app(x, "multica-mcp").update(watch_paths=["other/**"]))
    reject("github-ops-rollback-forged", lambda x: native_git_app(x, "github-ops-mcp").update(rollback_image_id="sha256:" + "0" * 64))
    reject("multica-native-review-dropped", lambda x: native_git_app(x, "multica-mcp").update(review_required=False))
    reject("github-ops-native-authorization-missing", lambda x: native_git_app(x, "github-ops-mcp").pop("release_ticket"))
    reject("github-ops-native-auto-main-authorization-dropped", lambda x: native_git_app(x, "github-ops-mcp").update(auto_main_authorized=False))
    reject("multica-native-auto-main-authorization-dropped", lambda x: native_git_app(x, "multica-mcp").pop("auto_main_authorized"))
    reject("github-ops-native-route-retargeted", lambda x: native_git_app(x, "github-ops-mcp").update(release_route="coolify_auto_main_digest", promotion_state="auto_main", auto_deploy_expected=True))
    reject("multica-native-route-retargeted", lambda x: native_git_app(x, "multica-mcp").update(release_route="coolify_auto_main_digest", promotion_state="auto_main", auto_deploy_expected=True))
    reject("github-ops-native-hold-dropped", lambda x: native_git_app(x, "github-ops-mcp").update(promotion_state="approved"))
    # Auto deploy must match the authorization state: held targets keep the
    # push trigger off, and an authorized target cannot lose it silently.
    reject("github-ops-native-held-with-auto-deploy", lambda x: native_git_app(x, "github-ops-mcp").update(promotion_state="hold"))
    reject("multica-native-held-with-auto-deploy", lambda x: native_git_app(x, "multica-mcp").update(promotion_state="hold"))
    reject("multica-native-authorized-auto-deploy-disabled", lambda x: native_git_app(x, "multica-mcp").update(promotion_state="auto_main", auto_deploy_expected=False))
    reject("github-ops-native-route-drift", lambda x: native_git_app(x, "github-ops-mcp").update(release_route="inactive_no_promotion"))

    reject("missing-source-gate", lambda x: x["other_resources"][0].update(source_commit_required_when_source_built=False))
    reject("production-direct-integration-ref", lambda x: x["lanes"][0].update(release_ref=x["lanes"][0]["integration_ref"]))
    reject("unverified-Worker-promoted", lambda x: x["cloudflare_workers"][0].update(promotion_state="approved"))
    reject("missing-Worker", lambda x: x["cloudflare_workers"].pop())
    reject("invented-Worker-source", lambda x: x["cloudflare_workers"][0].update(source_provenance_verified=True))
    reject("wrong-upstream-repo", lambda x: next(a for a in x["lanes"] if a["id"] == "paperclip-core").update(repository="miloszspyrka-code/paperclip"))
    reject("auto-canary-to-production", lambda x: next(a for a in x["lanes"] if a["id"] == "hermes-gateway-git-release-candidate").update(production_auto_promotion=True))
    reject("false-overlay-source-attestation", lambda x: next(a for a in x["lanes"] if a["id"] == "paperclip-core").update(overlay_source_to_runtime_digest_verified=True))
    reject("legacy-product-promotion-ref", lambda x: next(a for a in x["lanes"] if a["id"] == "product-panel").update(release_ref="ci-approved"))
    reject("wrong-product-git-branch", lambda x: next(a for a in x["lanes"] if a["id"] == "product-panel").update(git_branch="feature"))
    reject("wrong-product-reviewer", lambda x: next(a for a in x["lanes"] if a["id"] == "product-panel").update(reviewer_role="CHO"))
    reject("wrong-harness-reviewer", lambda x: next(a for a in x["lanes"] if a["id"] == "paperclip-mcp").update(reviewer_role="CTO"))
    # The Hermes Gateway auto-main lane is one exact target. A manifest-only
    # edit cannot retarget it, widen the watched path, claim unattested
    # source-to-image provenance or desynchronize the hold from the trigger.
    def hermes(x):
        return next(a for a in x["lanes"] if a["id"] == "hermes-gateway")
    reject("hermes-gateway-uuid-drift", lambda x: hermes(x).update(coolify_uuid="anotheruuidanotheruuid"))
    reject("hermes-gateway-source-root-drift", lambda x: hermes(x).update(source_root="integrations/other"))
    reject("hermes-gateway-watch-widened", lambda x: hermes(x).update(watch_paths=["integrations/**"]))
    reject("hermes-gateway-dockerfile-outside-root", lambda x: hermes(x).update(build_dockerfile="/etc/passwd"))
    reject("hermes-gateway-branch-drift", lambda x: hermes(x).update(git_branch="feature"))
    reject("hermes-gateway-release-ref-invented", lambda x: hermes(x).update(release_ref="ci-approved"))
    reject("hermes-gateway-ci-workflow-drift", lambda x: hermes(x).update(ci_workflow=".github/workflows/other.yml"))
    reject("hermes-gateway-runtime-image-drift", lambda x: hermes(x).update(runtime_image_id="sha256:" + "0" * 64))
    reject("hermes-gateway-rollback-image-drift", lambda x: hermes(x).update(rollback_image_id="sha256:" + "0" * 64))
    reject("hermes-gateway-volume-drift", lambda x: hermes(x).update(runtime_volume="other-volume:/opt/data"))
    reject("hermes-gateway-source-attestation-invented", lambda x: hermes(x).update(runtime_source_verified=True))
    reject("hermes-gateway-hold-with-auto-deploy", lambda x: hermes(x).update(promotion_state="hold"))
    reject("hermes-gateway-auto-main-without-auto-deploy", lambda x: hermes(x).update(auto_deploy_expected=False))
    reject("hermes-gateway-release-ticket-missing", lambda x: hermes(x).pop("release_ticket"))
    reject("hermes-gateway-contract-dropped", lambda x: hermes(x).pop("release_contract"))
    reject("hermes-gateway-mode-regressed", lambda x: hermes(x).update(mode="manual_pinned"))
    reject("unexpected-git-main-lane", lambda x: next(a for a in x["lanes"] if a["id"] == "hermes-gateway-canary").update(mode="git_main"))
    reject("duplicate-reviewers-for-manual-MCP", lambda x: next(a for a in x["other_resources"] if a["id"] == "opik-mcp").update(release_contract="CHO + CTO approved digest"))
    def migration(x, service="emailens-mcp"):
        return next(m for m in x["native_git_migrations"] if m["service"] == service)
    reject("native-git-migration-missing", lambda x: x["native_git_migrations"].pop())
    reject("native-git-production-uuid-remapped", lambda x: migration(x).update(production_coolify_uuid=migration(x, "plasmic-mcp")["production_coolify_uuid"]))
    reject("native-git-production-is-rollback", lambda x: migration(x).update(production_coolify_uuid=migration(x)["rollback_coolify_uuid"]))
    reject("native-git-rollback-uuid-drift", lambda x: migration(x).update(rollback_coolify_uuid="wronguuidwronguuidwrong"))
    reject("native-git-migration-root-drift", lambda x: migration(x).update(source_root="mcp/other"))
    reject("native-git-migration-watch-widened", lambda x: migration(x).update(watch_paths=["mcp/**"]))
    reject("native-git-migration-readme-reincluded", lambda x: migration(x).update(
        watch_paths=[p for p in migration(x)["watch_paths"] if p != "!mcp/emailens-mcp/*.md"]))
    reject("native-git-migration-exclusion-only", lambda x: migration(x).update(
        watch_paths=["!mcp/emailens-mcp/tests/**"]))
    reject("multica-native-input-excluded", lambda x: native_git_app(x, "multica-mcp").update(
        watch_paths=native_git_app(x, "multica-mcp")["watch_paths"] + ["!mcp/multica-mcp/server.mjs"]))
    reject("native-git-migration-template-drift", lambda x: migration(x).update(preserved_template="ops/coolify/other.compose.yaml"))
    reject("native-git-migration-hold-with-auto-deploy", lambda x: migration(x).update(promotion_state="hold"))
    reject("native-git-migration-auto-deploy-disabled", lambda x: migration(x).update(auto_deploy_expected=False))
    reject("native-git-migration-activation-without-authorization", lambda x: migration(x).update(
        auto_main_authorized=False, promotion_state="auto_main", auto_deploy_expected=True))
    reject("native-git-migration-state-invented", lambda x: migration(x).update(state="cutover"))
    reject("native-git-migration-state-regressed", lambda x: migration(x).update(state="authorized_pending_cutover"))
    reject("native-git-migration-branch-drift", lambda x: migration(x).update(git_branch="feature"))
    reject("native-git-migration-repository-drift", lambda x: migration(x).update(source_repository="other/repo"))
    reject("native-git-migration-dockerfile-outside-root", lambda x: migration(x).update(build_dockerfile="/etc/passwd"))
    reject("native-git-migration-evidence-missing", lambda x: migration(x).pop("mapping_evidence"))
    reject("native-git-runtime-digest-drift", lambda x: migration(x).update(runtime_image_id="sha256:" + "0" * 64))
    reject("native-git-source-sha-stale", lambda x: migration(x).update(source_sha="cbe496160029b75beef0efa7cbe30884da8063d2"))
    reject("native-git-deployment-drift", lambda x: migration(x).update(deployment_id="wrongdeploymentidwrong"))
    reject("native-git-rollback-image-drift", lambda x: migration(x).update(rollback_image_id="sha256:" + "0" * 64))
    reject("native-git-evidence-date-stale", lambda x: migration(x).update(cutover_observed_at="2026-12-16"))
    reject("native-git-unapproved-auto-main-authorization", lambda x: migration(x).update(auto_main_authorized=False))
    reject("native-git-authorized-evidence-missing", lambda x: migration(x).update(source_sha=None))
    reject("native-git-authorized-qa-dropped", lambda x: migration(x).update(qa_acceptance="open"))
    reject("native-git-synthetic-jwt-broadened", lambda x: migration(x).update(authenticated_positive="pass_synthetic_jwt"))
    reject("native-git-hold-reason-invented", lambda x: migration(x).update(hold_reason="held after all"))
    reject("native-git-ubuntu-compose-dropped", lambda x: migration(x, "ubuntu-mcp").pop("native_compose_candidate"))
    reject("native-git-ubuntu-compose-outside-root", lambda x: migration(x, "ubuntu-mcp").update(native_compose_candidate="mcp/other/compose.candidate.yml"))
    reject("native-git-compose-invented", lambda x: migration(x, "emailens-mcp").update(native_compose_candidate="mcp/emailens-mcp/compose.candidate.yml"))
    # The Mantic native-webhook reconciliation (ZARI-592): the running identity
    # is the ZARI-586 deployment, and the authenticated positive stays scoped
    # to initialize/tools-list/list_campaigns - project OAuth is not verified.
    reject("native-git-mantic-source-sha-stale", lambda x: migration(x, "mantic-mcp").update(source_sha="00ea5071f382d882dca5bac8844199a439197495"))
    reject("native-git-mantic-runtime-digest-drift", lambda x: migration(x, "mantic-mcp").update(runtime_image_id="sha256:" + "0" * 64))
    reject("native-git-mantic-deployment-drift", lambda x: migration(x, "mantic-mcp").update(deployment_id="phdj9oqryvhmwxz3hrnmrlyk"))
    reject("native-git-mantic-runtime-observed-stale", lambda x: migration(x, "mantic-mcp").update(runtime_observed_at="2026-12-17T19:36Z"))
    reject("native-git-mantic-webhook-without-trigger", lambda x: migration(x, "mantic-mcp").update(deployment_trigger="manual"))
    reject("native-git-mantic-project-oauth-invented", lambda x: migration(x, "mantic-mcp").update(project_oauth_verified=True))
    reject("native-git-mantic-positive-scope-broadened", lambda x: migration(x, "mantic-mcp").update(authenticated_positive_scope="initialize+tools/list+list_campaigns+list_projects"))
    reject("native-git-mantic-rollback-drift", lambda x: migration(x, "mantic-mcp").update(rollback_image_id="sha256:" + "0" * 64))
    # The Emailens/Ubuntu native-webhook reconciliation (ZARI-607): each row is
    # pinned to its ZARI-598 / ZARI-600 webhook deployment and running identity.
    # A manifest-only edit cannot restore the stale manual receipt or drop the
    # webhook proof while keeping the trigger.
    reject("native-git-emailens-source-sha-stale", lambda x: migration(x, "emailens-mcp").update(source_sha="1462d09c11ef3718a751a891a10392eae64707ff"))
    reject("native-git-emailens-runtime-digest-drift", lambda x: migration(x, "emailens-mcp").update(runtime_image_id="sha256:" + "0" * 64))
    reject("native-git-emailens-deployment-drift", lambda x: migration(x, "emailens-mcp").update(deployment_id="zzoxngonoofuh3h8nkclngsz"))
    reject("native-git-emailens-runtime-observed-stale", lambda x: migration(x, "emailens-mcp").update(runtime_observed_at="2026-12-17T19:36Z"))
    reject("native-git-emailens-webhook-without-trigger", lambda x: migration(x, "emailens-mcp").update(deployment_trigger="manual"))
    reject("native-git-ubuntu-source-sha-stale", lambda x: migration(x, "ubuntu-mcp").update(source_sha="1462d09c11ef3718a751a891a10392eae64707ff"))
    reject("native-git-ubuntu-runtime-digest-drift", lambda x: migration(x, "ubuntu-mcp").update(runtime_image_id="sha256:" + "0" * 64))
    reject("native-git-ubuntu-deployment-drift", lambda x: migration(x, "ubuntu-mcp").update(deployment_id="2r9ilq2glxzxbsivckge07bl"))
    reject("native-git-ubuntu-runtime-observed-stale", lambda x: migration(x, "ubuntu-mcp").update(runtime_observed_at="2026-12-17T19:36Z"))
    reject("native-git-ubuntu-webhook-without-trigger", lambda x: migration(x, "ubuntu-mcp").update(deployment_trigger="manual"))
    # The ZARI-715 release-inventory reconciliation: each row is pinned to its
    # genuine webhook deployment and the operator-observed running image. A
    # manifest-only edit cannot restore the stale pre-activation receipt or
    # drop the webhook proof while keeping the trigger.
    for service, stale_sha, stale_deployment in (
        ("plasmic-mcp", "040239566f6a01a18e56f0be13194358bc6708ff", "oyidqprtwtxwwcmqz8v7j9cu"),
        ("supabase-mcp", "6448f9913a1e25bda070c1bc392d295f2051ce10", "hyhcuhpdwe3hjco0y8jdyswt"),
        ("playwright-mcp", "040239566f6a01a18e56f0be13194358bc6708ff", "zgzuvs8hykdfox13e3iuu6gh"),
    ):
        reject(f"{service}-source-sha-stale", lambda x, s=service, v=stale_sha: migration(x, s).update(source_sha=v))
        reject(f"{service}-runtime-digest-drift", lambda x, s=service: migration(x, s).update(runtime_image_id="sha256:" + "0" * 64))
        reject(f"{service}-deployment-drift", lambda x, s=service, v=stale_deployment: migration(x, s).update(deployment_id=v))
        reject(f"{service}-runtime-observed-stale", lambda x, s=service: migration(x, s).update(runtime_observed_at="2026-12-17T19:36Z"))
        reject(f"{service}-webhook-without-trigger", lambda x, s=service: migration(x, s).update(deployment_trigger="manual"))
    # ZARI-639 verified the authorized user-session positive, but service_role
    # HTTP JWT admission was explicitly NOT_VERIFIED. A manifest-only edit
    # cannot turn that boundary into a pass.
    reject("native-git-supabase-service-role-http-invented", lambda x: migration(x, "supabase-mcp").update(service_role_http_admission="pass"))
    # The Opik MCP cutover (ZARI-576): exact target, component evidence and the
    # open QA acceptance, with the owner-attested positive never broadened.
    reject("native-git-opik-production-is-rollback", lambda x: migration(x, "opik-mcp").update(production_coolify_uuid=migration(x, "opik-mcp")["rollback_coolify_uuid"]))
    reject("native-git-opik-compose-outside-root", lambda x: migration(x, "opik-mcp").update(native_compose_candidate="mcp/other/compose.native.yml"))
    reject("native-git-opik-qa-invented", lambda x: migration(x, "opik-mcp").update(qa_acceptance="eligible"))
    reject("native-git-opik-owner-attested-broadened", lambda x: migration(x, "opik-mcp").update(authenticated_positive="pass"))
    reject("native-git-opik-component-digest-drift", lambda x: migration(x, "opik-mcp")["component_runtime_image_ids"].update(backend="sha256:" + "0" * 64))
    reject("native-git-opik-auto-deploy-disabled", lambda x: migration(x, "opik-mcp").update(auto_deploy_expected=False))
    reject("native-git-opik-webhook-without-trigger", lambda x: migration(x, "opik-mcp").update(deployment_trigger="manual"))
    reject("native-git-opik-runtime-observed-stale", lambda x: migration(x, "opik-mcp").update(runtime_observed_at="2026-12-17T19:27Z"))
    reject("native-git-opik-source-sha-stale", lambda x: migration(x, "opik-mcp").update(source_sha="c4fcbf9210dba7f902c27352c6b06a4ebe6b97b8"))
    # Coolify 4.7.5 retains per component repository and the native rollback
    # endpoint lists tags, so a partial set, a drifted identity or a same-SHA
    # rebuild must never be recorded as verified rollback proof.
    def opik_contract(x):
        return migration(x, "opik-mcp")["rollback_artifact_contract"]
    reject("opik-rollback-component-dropped", lambda x: opik_contract(x)["complete_component_set"].remove("proxy"))
    reject("opik-rollback-retention-lowered", lambda x: opik_contract(x)["coolify_native"].update(docker_images_to_keep_min=1))
    reject("opik-rollback-retention-disabled", lambda x: opik_contract(x)["coolify_native"].update(application_image_retention_required=False))
    reject("opik-rollback-registry-name-shadows-compose", lambda x: opik_contract(x)["coolify_native"].update(registry_image_name_must_not_replace_compose_repositories=False))
    reject("opik-rollback-cleanup-races-deployment", lambda x: opik_contract(x)["coolify_native"].update(cleanup_skips_active_deployment=False))
    reject("opik-rollback-retention-source-invented", lambda x: opik_contract(x)["coolify_native"].update(source_commit="0" * 40))
    reject("opik-rollback-list-verified-without-evidence", lambda x: opik_contract(x)["native_rollback_list"].update(state="verified", observed_tag=None, current_tag=None, observed_at=None, verifier=None))
    reject("opik-rollback-list-tag-not-previous", lambda x: opik_contract(x)["native_rollback_list"].update(observed_tag="0" * 40))
    reject("opik-rollback-list-current-only", lambda x: opik_contract(x)["native_rollback_list"].update(observed_tag=opik_contract(x)["native_rollback_list"]["current_tag"]))
    reject("opik-rollback-list-current-tag-drift", lambda x: opik_contract(x)["native_rollback_list"].update(current_tag="0" * 40))
    reject("opik-rollback-list-observed-stale", lambda x: opik_contract(x)["native_rollback_list"].update(observed_at="2026-12-17T21:38Z"))
    reject("opik-rollback-set-verified-without-list", lambda x: (downgrade_opik_rollback(x), opik_contract(x)["retained_component_set"].update(state="verified", deployment_state_at_verification="idle", component_image_ids=opik_contract(x)["previous_release"]["component_image_ids"])))
    reject("opik-rollback-set-verified-during-deployment", lambda x: opik_contract(x)["retained_component_set"].update(deployment_state_at_verification="active"))
    reject("opik-rollback-set-uses-current-runtime", lambda x: opik_contract(x)["retained_component_set"].update(component_image_ids=migration(x, "opik-mcp")["component_runtime_image_ids"]))
    reject("opik-rollback-set-verified-id-drift", lambda x: opik_contract(x)["retained_component_set"]["component_image_ids"].update(proxy="sha256:" + "0" * 64))
    reject("opik-rollback-previous-tag-missing", lambda x: opik_contract(x)["previous_release"].pop("native_tag"))
    reject("opik-rollback-previous-tag-is-current", lambda x: opik_contract(x)["previous_release"].update(native_tag=migration(x, "opik-mcp")["source_sha"]))
    reject("opik-rollback-previous-deployment-is-current", lambda x: opik_contract(x)["previous_release"].update(deployment_id=migration(x, "opik-mcp")["deployment_id"]))
    reject("opik-rollback-previous-component-incomplete", lambda x: opik_contract(x)["previous_release"]["component_image_ids"].pop("proxy"))
    reject("opik-rollback-previous-component-reuses-runtime", lambda x: opik_contract(x)["previous_release"]["component_image_ids"].update(proxy=migration(x, "opik-mcp")["component_runtime_image_ids"]["proxy"]))
    reject("opik-rollback-previous-id-malformed", lambda x: opik_contract(x)["previous_release"]["component_image_ids"].update(proxy="sha256:short"))
    reject("opik-rollback-legacy-state-invented", lambda x: opik_contract(x).update(legacy_rollback_state="verified"))
    reject("opik-rollback-git-rebuild-equivalent", lambda x: opik_contract(x).update(git_rebuild_is_rollback=True))
    reject("opik-rollback-mutable-retrieval", lambda x: opik_contract(x)["immutable_retrieval"].update(state="published", route=".github/workflows/mcp-images-ghcr.yml", component_refs={name: "ghcr.io/jtrtdhrst/opik:" + name for name in ("access_guard", "backend", "proxy")}))
    reject("opik-rollback-retrieval-invented-publisher", lambda x: opik_contract(x)["immutable_retrieval"].update(state="published", route=".github/workflows/not-a-publisher.yml", component_refs={name: "ghcr.io/jtrtdhrst/opik-" + name + "@sha256:" + "a" * 64 for name in ("access_guard", "backend", "proxy")}))
    reject("opik-rollback-legacy-uuid-drift", lambda x: opik_contract(x).update(legacy_rollback_service_uuid="anotheruuidanotheruuid"))
    reject("opik-rollback-owner-dropped", lambda x: opik_contract(x).update(owner=""))
    reject("opik-rollback-reentry-dropped", lambda x: opik_contract(x).update(reentry_condition="later"))
    reject("opik-rollback-lane-promoted", lambda x: next(r for r in x["other_resources"] if r["id"] == "opik-mcp").update(promotion_state="approved"))
    # The accepted Coolify MCP cutover (ZARI-577): exact target, evidence and
    # rollback lane, with the owner-attested positive never broadened.
    def coolify_lane(x):
        return next(r for r in x["other_resources"] if r["id"] == "coolify-mcp")
    reject("coolify-cutover-production-is-rollback", lambda x: migration(x, "coolify-mcp").update(production_coolify_uuid=migration(x, "coolify-mcp")["rollback_coolify_uuid"]))
    reject("coolify-cutover-source-drift", lambda x: migration(x, "coolify-mcp").update(source_sha="0" * 40))
    reject("coolify-cutover-runtime-drift", lambda x: migration(x, "coolify-mcp").update(runtime_image_id="sha256:" + "0" * 64))
    reject("coolify-cutover-deployment-drift", lambda x: migration(x, "coolify-mcp").update(deployment_id="wrongdeploymentidwrong"))
    reject("coolify-cutover-runtime-observed-stale", lambda x: migration(x, "coolify-mcp").update(runtime_observed_at="2026-12-17T19:36Z"))
    reject("coolify-cutover-webhook-invented", lambda x: migration(x, "coolify-mcp").update(post_activation_webhook_verified=True))
    reject("coolify-cutover-rollback-drift", lambda x: migration(x, "coolify-mcp").update(rollback_image_id="sha256:" + "0" * 64))
    reject("coolify-cutover-template-invented", lambda x: migration(x, "coolify-mcp").update(preserved_template="ops/coolify/emailens-mcp.compose.yaml"))
    reject("coolify-owner-attested-broadened", lambda x: migration(x, "coolify-mcp").update(authenticated_positive="pass"))
    reject("coolify-cutover-qa-dropped", lambda x: migration(x, "coolify-mcp").update(qa_acceptance="open"))
    reject("coolify-cutover-coo-dropped", lambda x: migration(x, "coolify-mcp").update(coo_acceptance="open"))
    reject("coolify-cutover-trigger-mismatch", lambda x: migration(x, "coolify-mcp").update(auto_deploy_expected=False))
    reject("coolify-rollback-lane-promoted", lambda x: coolify_lane(x).update(promotion_state="approved"))
    reject("coolify-rollback-lane-auto-deploy", lambda x: coolify_lane(x).update(auto_deploy_expected=True))
    reject("coolify-rollback-lane-role-dropped", lambda x: coolify_lane(x).pop("post_cutover_role"))
    reject("coolify-rollback-digest-drift", lambda x: coolify_lane(x).update(rollback_image_ref="ghcr.io/jtrtdhrst/coolify-mcp@sha256:3680d1b58fbc6c5097ac3f525e9e1b0aaec390be0a05ab5580eba322f70d734d"))
    reject("coolify-rollback-review-dropped", lambda x: coolify_lane(x).update(review_required=False))
    reject("coolify-rollback-forged-production-e2e", lambda x: coolify_lane(x).update(evidence_state="production_verified"))
    print(f"PASS: {len(rejected)} fail-closed structural regressions (not live deploy/rollback tests)")

if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    arg.add_argument("--self-test", action="store_true")
    options = arg.parse_args()
    manifest = json.loads(Path("ops/release-lanes.json").read_text(encoding="utf-8"))
    a, b, c, d = check(manifest)
    print(f"PASS: {a} release lanes + {b} Coolify hold/inactive resources + {c} existing Workers + {d} native Git migrations (dated structural inventory)")
    if options.self_test:
        positive_cases(manifest)
        negative_cases(manifest)

    # Use the already-enabled release-lanes-policy workflow. The GitHub App
    # cannot create/update a new .github/workflows file without workflows scope.
    # These checks run in the existing workflow's --self-test invocation.
    from check_service_coverage import check as check_service_coverage
    from unittest import TestLoader, TextTestRunner
    classified, targeted = check_service_coverage()
    print(f"PASS: {classified} root folders classified, {targeted} targeted CI roots")
    if options.self_test:
        suite = TestLoader().discover("scripts", pattern="test_check_service_coverage.py")
        # ZARI-240: the fail-closed release admission gate and the root-invoked
        # local-CI attester must run in the same PR-time lane as the structural
        # release contract, so a hold/attestation regression cannot merge.
        for pattern in ("test_harness_release_admission.py", "test_harness_local_ci_attest.py",
                        "test_harness_delivery_controller.py", "test_harness_native_delivery.py",
                        "test_harness_install_preflight.py", "test_harness_release_parity.py",
                        "test_native_watch_paths.py"):
            suite.addTests(TestLoader().discover("scripts", pattern=pattern))
        result = TextTestRunner(verbosity=2).run(suite)
        if not result.wasSuccessful():
            raise SystemExit(1)
