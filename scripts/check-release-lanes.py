#!/usr/bin/env python3
"""Structural release contract and fail-closed negative cases; NOT live deployment proof."""
import argparse
import copy
import json
import re
from pathlib import Path

# Exact per-target cutover evidence from the ZARI-562 operator/COO/QA receipts
# (2026-12-17). The manifest records it; these pins make a manifest-only edit
# unable to retarget a service, reuse a stale SHA/digest/deployment or invent
# an authorization. Updating any value is a reviewed source change.
NATIVE_GIT_CUTOVERS = {
    "emailens-mcp": {
        "production_uuid": "b9kopl6rohgzvt4xe2n1nb2g",
        "rollback_uuid": "16qnapdkj0qqqmeokepdechk",
        "source_sha": "1462d09c11ef3718a751a891a10392eae64707ff",
        "runtime_image_id": "sha256:26b653de3f956fe5e14b63c885adecd4d85045d3aa304c81fc1053df5aa7f4e2",
        "deployment_id": "zzoxngonoofuh3h8nkclngsz",
        "deployment_trigger": "manual",
        "post_activation_webhook_verified": False,
        "rollback_image_id": "sha256:c835c9c5886cc50184d631f56115543c036476d74bb478ff48e755007502de1e",
        "auto_main_authorized": True,
    },
    "plasmic-mcp": {
        "production_uuid": "tsuax1haqlunwut2nsw8oou5",
        "rollback_uuid": "a6ci2beifbinzckfnneiqnjd",
        "source_sha": "040239566f6a01a18e56f0be13194358bc6708ff",
        "runtime_image_id": "sha256:f73de3b645c62590994987c55de54d3fb8b4dbab2fb133b9cb385616e6ee49e4",
        "deployment_id": "oyidqprtwtxwwcmqz8v7j9cu",
        "deployment_trigger": "pre_activation",
        "post_activation_webhook_verified": False,
        "rollback_image_id": "sha256:d5a633c8653b51a9729938fc65ae4c878a741d7067cd58922c27e7eeb40e9574",
        "auto_main_authorized": True,
    },
    "supabase-mcp": {
        "production_uuid": "j2cgtpvno54pjdchn9jvmte0",
        "rollback_uuid": "tjit4c8m0kjh8brkmdhyvkde",
        "source_sha": "6448f9913a1e25bda070c1bc392d295f2051ce10",
        "runtime_image_id": "sha256:b74323fb75d7701a980d583f8c2537b8806750a22b7cf3ed7fd9bf25160f3b81",
        "deployment_id": "hyhcuhpdwe3hjco0y8jdyswt",
        "deployment_trigger": "pre_activation",
        "post_activation_webhook_verified": False,
        "rollback_image_id": "sha256:7479c75f55348913d34ed59062841547ac464d2afbce79140cc08d61f4599ccc",
        "auto_main_authorized": True,
    },
    "ubuntu-mcp": {
        "production_uuid": "mq7dlbs5kdrytj81tmqth984",
        "rollback_uuid": "lcnjb3vreec7saihkhan6akh",
        "source_sha": "1462d09c11ef3718a751a891a10392eae64707ff",
        "runtime_image_id": "sha256:402f8101abecda101a1898167fde33a3c3097a9c9a584123e5d294fb30cf5235",
        "deployment_id": "2r9ilq2glxzxbsivckge07bl",
        "deployment_trigger": "manual",
        "post_activation_webhook_verified": False,
        "rollback_image_id": "sha256:2e77fb4ebb59ea882b60c863afd653d4f0a69a1aef231868172c30d5e208e2a3",
        "auto_main_authorized": True,
    },
    "mantic-mcp": {
        "production_uuid": "oolcak2xzdboybjcm6fv2egk",
        "rollback_uuid": "bioufw4uxwuhmr51ueyahf0u",
        "source_sha": "00ea5071f382d882dca5bac8844199a439197495",
        "runtime_image_id": "sha256:f41095ef927c758797411b165599dddf8f636cb186b38b9d00505d8a8cf63021",
        "deployment_id": "phdj9oqryvhmwxz3hrnmrlyk",
        "deployment_trigger": "webhook",
        "post_activation_webhook_verified": True,
        "rollback_image_id": "sha256:a902447beb41cefa82f4f3cc9fcf99fc27fdd356fc8451193c37c34066b6de1d",
        "auto_main_authorized": True,
    },
    "playwright-mcp": {
        "production_uuid": "too8t4yimvuyue1gsuffqfay",
        "rollback_uuid": "9e4fzsodixl4qzzap4zg0ntp",
        "source_sha": "040239566f6a01a18e56f0be13194358bc6708ff",
        "runtime_image_id": "sha256:35724984446b14155182ad548590ea87542c9f872bba06348c7f0c79ca1a99df",
        "deployment_id": "zgzuvs8hykdfox13e3iuu6gh",
        "deployment_trigger": "pre_activation",
        "post_activation_webhook_verified": False,
        "rollback_image_id": "sha256:98bca6ddfd29cc106e0b64bea7b1463675d77deec560cb4e5ed342cd300acc3b",
        "auto_main_authorized": True,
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

def check(data):
    def must(ok, message):
        if not ok:
            raise ValueError(message)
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
                must(lane.get("watch_paths") == [target["source_root"] + "/**"], f"{name}: watch paths must be the exact gateway root")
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
            must(r.get("source_root") == source_root and r.get("build_dockerfile") == source_root + "/Dockerfile" and r.get("watch_paths") == [source_root + "/**"], f"{name}: watched-path or build-root mismatch")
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
        elif name == "coolify-mcp" and route == "coolify_reviewed_digest_manual" and r.get("promotion_state") == "approved":
            # One owner-authorized, single-digest release. Never turn this
            # source-owned service into an automatic or blanket release lane.
            must(uuid == "f7smgdueq8frlex9lfhp9iji", "coolify-mcp: wrong approved UUID")
            must(r.get("approval_scope") == "single_exact_digest" and r.get("release_ticket") == "ZARI-355", "coolify-mcp: missing scoped release grant")
            must(r.get("auto_deploy_expected") is False and r.get("review_required") is True and r.get("reviewer_role") == "CHO", "coolify-mcp: unsafe release mode")
            must(r.get("exact_image_digest_required") is True and r.get("source_commit_required_when_source_built") is True, "coolify-mcp: provenance controls removed")
            must(r.get("evidence_state") == "staging_verified", "coolify-mcp: falsely claimed production E2E")
            must(re.fullmatch(r"[a-f0-9]{40}", str(r.get("approved_source_sha", ""))) is not None, "coolify-mcp: invalid reviewed source SHA")
            must(r.get("approved_source_sha") == "ab98ce4ce3e825245bf08c044e5d174d265bf364", "coolify-mcp: source outside this approval")
            image = r.get("approved_image_ref", "")
            rollback = r.get("rollback_image_ref", "")
            must(re.fullmatch(r"ghcr[.]io/jtrtdhrst/coolify-mcp@sha256:[a-f0-9]{64}", str(image)) is not None, "coolify-mcp: non-immutable image")
            must(image == "ghcr.io/jtrtdhrst/coolify-mcp@sha256:cf268fda8f00c4c5a66fb5a2027edc76caea9dcd6366988b574709bb03b95e67", "coolify-mcp: digest outside this approval")
            must(rollback == "ghcr.io/jtrtdhrst/coolify-mcp@sha256:3680d1b58fbc6c5097ac3f525e9e1b0aaec390be0a05ab5580eba322f70d734d", "coolify-mcp: rollback changed")
            must(r.get("observed_image_ref") == rollback, "coolify-mcp: unverified previous image")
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
    must(isinstance(migrations, list) and len(migrations) == len(auto_main_services),
         "native Git migration inventory incomplete")
    by_id = {entry["id"]: entry for entry in list(lanes) + list(other)}
    seen_services, seen_production = set(), set()
    for migration in migrations:
        must(isinstance(migration, dict), "native Git migration malformed")
        service = migration.get("service")
        must(service in auto_main_services and service not in seen_services,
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
        must(migration.get("watch_paths") == [root + "/**"],
             f"{service}: watch paths must be the exact service root")
        must(migration.get("preserved_template") == f"ops/coolify/{service}.compose.yaml",
             f"{service}: preserved configuration template mismatch")
        # Ubuntu is delivered as a native Git-backed Docker Compose application;
        # the Compose file must stay inside the service root (and therefore the
        # watch path) and every other service must not invent one.
        compose_candidate = migration.get("native_compose_candidate")
        if service == "ubuntu-mcp":
            must(compose_candidate == root + "/compose.candidate.yml",
                 f"{service}: native Compose candidate missing or outside the service root")
            must(Path(compose_candidate).is_file(),
                 f"{service}: native Compose candidate file does not exist")
        else:
            must(compose_candidate is None,
                 f"{service}: unexpected native Compose candidate")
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
        must(migration.get("runtime_observed_at") == "2026-12-17T19:36Z",
             f"{service}: runtime identity observation is not the verified readback")
        must(not migration.get("post_activation_webhook_verified")
             or migration.get("deployment_trigger") == "webhook",
             f"{service}: webhook proof requires a webhook deployment")
        must(migration.get("anonymous_negative") == "pass",
             f"{service}: anonymous/invalid negative not verified")
        positive = migration.get("authenticated_positive")
        must(positive == ("pass_synthetic_jwt" if service == "supabase-mcp" else "pass"),
             f"{service}: authenticated positive evidence mismatch")
        must(migration.get("coo_acceptance") in ("accepted", "open"),
             f"{service}: invalid COO acceptance state")
        must(migration.get("qa_acceptance") in ("accepted", "eligible", "pending", "open"),
             f"{service}: invalid QA acceptance state")
        if authorized:
            must(migration.get("source_sha") is not None
                 and migration.get("rollback_image_id") is not None,
                 f"{service}: auto_main authorization lacks exact positive evidence")
            must(migration.get("coo_acceptance") == "accepted"
                 and migration.get("qa_acceptance") in ("accepted", "eligible"),
                 f"{service}: auto_main authorization lacks COO/QA acceptance")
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
    must(seen_services == auto_main_services,
         "native Git migrations must cover exactly the auto-main image services")

    # Pending native Git migrations: owner-authorized moves that are NOT cut
    # over yet. They record only the mapping from the existing production
    # service to its named Git-backed candidate and stay held with the push
    # trigger off. A verified cutover moves the service into
    # `native_git_migrations` with exact runtime evidence in one reviewed
    # change; this record must never carry cutover evidence by itself.
    pending = data.get("native_git_pending_migrations")
    must(isinstance(pending, list) and len(pending) == 1,
         "pending native Git migration inventory incomplete")
    pending_services = {"coolify-mcp"}
    seen_pending_services, seen_pending_targets = set(), set()
    for migration in pending:
        must(isinstance(migration, dict), "pending native Git migration malformed")
        service = migration.get("service")
        must(service in pending_services and service not in seen_pending_services,
             f"pending native Git migration service invalid: {service}")
        seen_pending_services.add(service)
        lane = by_id.get(service, {})
        source_uuid = migration.get("from_coolify_uuid")
        must(source_uuid == lane.get("coolify_uuid") == "f7smgdueq8frlex9lfhp9iji",
             f"{service}: pending migration must start from its existing production service")
        candidate = migration.get("to_coolify_uuid")
        must(migration.get("to_coolify_kind") == "application",
             f"{service}: pending migration target must be a Coolify application")
        must(candidate == "gmhjl0et6iq9jqcwyatpmbbb",
             f"{service}: pending migration candidate UUID mismatch")
        must(source_uuid != candidate and candidate not in uuids
             and candidate not in seen_production and candidate not in seen_pending_targets,
             f"{service}: pending migration candidate collides")
        seen_pending_targets.add(candidate)
        must(migration.get("source_repository") == "jtrtdhrst/harness-zar-i-szlif",
             f"{service}: pending migration source repository mismatch")
        must(migration.get("git_branch") == "main",
             f"{service}: pending migration must track main")
        root = "mcp/" + service
        must(migration.get("source_root") == root,
             f"{service}: pending migration source root mismatch")
        must(migration.get("build_dockerfile") == root + "/Dockerfile",
             f"{service}: pending migration Dockerfile mismatch")
        must(migration.get("watch_paths") == [root + "/**"],
             f"{service}: pending migration watch paths must be the exact service root")
        must(migration.get("state") == "authorized_pending_cutover",
             f"{service}: pending migration state must stay authorized_pending_cutover")
        must(migration.get("promotion_state") == "hold"
             and migration.get("auto_deploy_expected") is False,
             f"{service}: pending migration must stay held with auto deploy off")
        must(migration.get("auto_main_authorized") is not True,
             f"{service}: pending migration cannot be authorized before cutover")
        for field in ("source_sha", "runtime_image_id", "deployment_id",
                      "rollback_image_id", "cutover_observed_at",
                      "authenticated_positive", "anonymous_negative",
                      "coo_acceptance", "qa_acceptance"):
            must(field not in migration,
                 f"{service}: pending migration must not claim cutover evidence ({field})")
        must(isinstance(migration.get("hold_reason"), str)
             and len(migration["hold_reason"]) >= 40,
             f"{service}: pending migration must record why it stays held")
        must(str(migration.get("mapping_evidence", "")).startswith(
                 "owner_authorization_2026-12-17"),
             f"{service}: pending migration mapping evidence missing")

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
    return len(lanes), len(other), len(workers), len(migrations), len(pending)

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
    # The released service is one exact resource, source SHA and image digest,
    # not a general exception to the fail-closed inventory policy.
    def approved_coolify(x):
        return next(r for r in x["other_resources"] if r["id"] == "coolify-mcp")
    reject("coolify-approval-broadened", lambda x: approved_coolify(x).update(approval_scope="all"))
    reject("coolify-approval-source-drift", lambda x: approved_coolify(x).update(approved_source_sha="0" * 40))
    reject("coolify-approval-digest-drift", lambda x: approved_coolify(x).update(approved_image_ref=approved_coolify(x)["rollback_image_ref"]))
    reject("coolify-approval-forged-production-e2e", lambda x: approved_coolify(x).update(evidence_state="production_verified"))
    reject("coolify-approval-autodeploy", lambda x: approved_coolify(x).update(auto_deploy_expected=True))
    reject("coolify-approval-review-dropped", lambda x: approved_coolify(x).update(review_required=False))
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
    # A pending migration is a mapping plus a hold, never a cutover receipt.
    def pending(x):
        return x["native_git_pending_migrations"][0]
    reject("pending-native-migration-missing", lambda x: x["native_git_pending_migrations"].pop())
    reject("pending-native-migration-duplicated", lambda x: x["native_git_pending_migrations"].append(copy.deepcopy(pending(x))))
    reject("pending-native-service-retargeted", lambda x: pending(x).update(service="opik-mcp"))
    reject("pending-native-from-uuid-drift", lambda x: pending(x).update(from_coolify_uuid="wronguuidwronguuidwrong"))
    reject("pending-native-candidate-remapped", lambda x: pending(x).update(to_coolify_uuid="anothercandidateuuid1234"))
    reject("pending-native-candidate-is-current-production", lambda x: pending(x).update(to_coolify_uuid=pending(x)["from_coolify_uuid"]))
    reject("pending-native-candidate-collides-with-managed", lambda x: pending(x).update(to_coolify_uuid=x["other_resources"][0]["coolify_uuid"]))
    reject("pending-native-candidate-collides-with-cutover", lambda x: pending(x).update(to_coolify_uuid=x["native_git_migrations"][0]["production_coolify_uuid"]))
    reject("pending-native-kind-invented", lambda x: pending(x).update(to_coolify_kind="service"))
    reject("pending-native-state-invented", lambda x: pending(x).update(state="cutover_complete"))
    reject("pending-native-hold-cleared", lambda x: pending(x).update(promotion_state="auto_main"))
    reject("pending-native-auto-deploy-flip", lambda x: pending(x).update(auto_deploy_expected=True))
    reject("pending-native-authorization-invented", lambda x: pending(x).update(auto_main_authorized=True))
    reject("pending-native-cutover-evidence-invented", lambda x: pending(x).update(source_sha="0" * 40))
    reject("pending-native-acceptance-invented", lambda x: pending(x).update(coo_acceptance="accepted"))
    reject("pending-native-watch-widened", lambda x: pending(x).update(watch_paths=["mcp/**"]))
    reject("pending-native-root-drift", lambda x: pending(x).update(source_root="mcp/other"))
    reject("pending-native-branch-drift", lambda x: pending(x).update(git_branch="feature"))
    reject("pending-native-mapping-evidence-missing", lambda x: pending(x).pop("mapping_evidence"))
    reject("pending-native-hold-reason-missing", lambda x: pending(x).pop("hold_reason"))
    print(f"PASS: {len(rejected)} fail-closed structural regressions (not live deploy/rollback tests)")

if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    arg.add_argument("--self-test", action="store_true")
    options = arg.parse_args()
    manifest = json.loads(Path("ops/release-lanes.json").read_text(encoding="utf-8"))
    a, b, c, d, e = check(manifest)
    print(f"PASS: {a} release lanes + {b} Coolify hold/inactive resources + {c} existing Workers + {d} native Git migrations + {e} pending native Git migration (dated structural inventory)")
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
                        "test_harness_install_preflight.py", "test_harness_release_parity.py"):
            suite.addTests(TestLoader().discover("scripts", pattern=pattern))
        result = TextTestRunner(verbosity=2).run(suite)
        if not result.wasSuccessful():
            raise SystemExit(1)
