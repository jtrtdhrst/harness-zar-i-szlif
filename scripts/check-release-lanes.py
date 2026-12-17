#!/usr/bin/env python3
"""Structural release contract and fail-closed negative cases; NOT live deployment proof."""
import argparse
import copy
import json
import re
from pathlib import Path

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
            must(name == "product-panel" and lane["repository"] == "jtrtdhrst/zar-i-szlif" and uuid == "k0vwdsjazxguvgmh4qixjgxn", f"{name}: wrong native Product target")
            must(lane["environment"] == "production" and kind == "application", f"{name}: wrong native Git deployment target")
            must(lane.get("integration_ref") == "main" and lane.get("git_branch") == "main" and "release_ref" not in lane, f"{name}: separate promotion ref is retired")
            must(lane.get("auto_deploy_expected") is True and bool(lane.get("ci_workflow")) and bool(lane.get("production_readback")), f"{name}: incomplete native Git release observation")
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
    inactive_native_git_apps = {
        "github-ops-mcp": ("t09dqe2eppn2eiqmhzlf8xzp", "mcp/github-mcp",
            "sha256:21bcba88b6718ae4297a0888e465d516272d77de0cf1d5ad2c576b65311c4ab5"),
        "multica-mcp": ("5o4edyfjo0wftfg08mtkknir", "mcp/multica-mcp",
            "sha256:db1b35e7f91b6caac213a1880aaf8c790c8f4dc4d8d3ec579e3852893949f865"),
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
            # expect it. Enabling it requires target approval and a reviewed
            # source reconciliation of this contract, never a silent flip.
            state = r.get("promotion_state")
            must(state in ("hold", "auto_main"),
                 f"{name}: native Git promotion state must be hold or auto_main")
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
    # image-only services to their named Git-backed applications. The original
    # service is preserved as the rollback identity; the active Git application
    # is the production target. A target may only carry auto_main when its
    # cutover is accepted and the owner/COO/QA approval evidence is recorded.
    migrations = data.get("native_git_migrations")
    must(isinstance(migrations, list) and len(migrations) == len(auto_main_services),
         "native Git migration inventory incomplete")
    by_id = {entry["id"]: entry for entry in list(lanes) + list(other)}
    comment_id = re.compile(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")

    def complete_enablement_evidence(value):
        return (isinstance(value, dict)
                and all(isinstance(value.get(key), str)
                        and comment_id.fullmatch(value.get(key)) is not None
                        for key in ("owner_direction", "coo_decision", "qa_receipt")))

    seen_services, seen_candidates = set(), set()
    for migration in migrations:
        must(isinstance(migration, dict), "native Git migration malformed")
        service = migration.get("service")
        must(service in auto_main_services and service not in seen_services,
             f"native Git migration service invalid: {service}")
        seen_services.add(service)
        must(by_id[service].get("post_cutover_role") == "rollback_only",
             f"{service}: original service must be recorded as rollback only")
        must(migration.get("rollback_coolify_uuid") == by_id[service].get("coolify_uuid"),
             f"{service}: rollback UUID must be the preserved production service")
        must(migration.get("rollback_coolify_kind") == "service",
             f"{service}: rollback identity must stay a Coolify service")
        candidate = migration.get("active_coolify_uuid")
        must(isinstance(candidate, str) and re.fullmatch(r"[a-z0-9]{20,32}", candidate) is not None,
             f"{service}: invalid active UUID")
        must(candidate not in uuids and candidate not in seen_candidates,
             f"{service}: active UUID collides")
        seen_candidates.add(candidate)
        must(migration.get("active_coolify_kind") == "application",
             f"{service}: active target must be a Coolify application")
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
        state = migration.get("state")
        must(state in ("cutover_live_pending_qa", "cutover_accepted"),
             f"{service}: unknown migration state")
        promotion = migration.get("promotion_state")
        must(promotion in ("hold", "auto_main"),
             f"{service}: migration promotion state must be hold or auto_main")
        must(migration.get("auto_deploy_expected") is (promotion == "auto_main"),
             f"{service}: auto deploy expectation must match the migration state")
        evidence = migration.get("enablement_evidence")
        if promotion == "auto_main":
            must(state == "cutover_accepted",
                 f"{service}: auto_main requires an accepted cutover")
            must(complete_enablement_evidence(evidence),
                 f"{service}: auto_main requires owner/COO/QA enablement evidence")
        else:
            # Eligibility may be recorded while the target stays held for the
            # COO's per-target decision, but never before the cutover is
            # accepted and never as a partial claim.
            must(evidence is None or (state == "cutover_accepted"
                                     and complete_enablement_evidence(evidence)),
                 f"{service}: enablement evidence requires an accepted cutover")
        must(isinstance(migration.get("mapping_evidence"), str)
             and migration["mapping_evidence"].startswith("owner_authorization_2026-12-17"),
             f"{service}: migration mapping evidence missing")
    must(seen_services == auto_main_services,
         "native Git migrations must cover exactly the auto-main image services")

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

def positive_cases(manifest):
    """The reconciled held and explicitly authorized native Git pairs pass."""
    accepted = []
    def accept(label, edit):
        x = copy.deepcopy(manifest)
        edit(x)
        check(x)
        accepted.append(label)
    def native_git_app(x, name):
        return next(r for r in x["other_resources"] if r["id"] == name)
    def migration(x, name):
        return next(m for m in x["native_git_migrations"] if m["service"] == name)
    accept("held-native-git-auto-deploy-disabled",
           lambda x: native_git_app(x, "github-ops-mcp").update(
               promotion_state="hold", auto_deploy_expected=False))
    accept("authorized-native-git-auto-deploy-enabled",
           lambda x: native_git_app(x, "multica-mcp").update(
               promotion_state="auto_main", auto_deploy_expected=True))
    accept("migration-held-target-accepted",
           lambda x: migration(x, "supabase-mcp").update(
               state="cutover_live_pending_qa", promotion_state="hold",
               auto_deploy_expected=False, approval=None))
    accept("migration-evidence-recorded-while-held",
           lambda x: migration(x, "emailens-mcp").update(
               state="cutover_accepted", promotion_state="hold",
               auto_deploy_expected=False,
               enablement_evidence={"owner_direction": "01a2849b-3587-7677-909a-907391d0737e",
                                    "coo_decision": "01a28496-3fa9-7cb5-a39c-5676c02707c2",
                                    "qa_receipt": "01a2849a-1b17-75c9-b828-f2157bd2cff5"}))
    accept("migration-approved-target-accepted",
           lambda x: migration(x, "supabase-mcp").update(
               state="cutover_accepted", promotion_state="auto_main",
               auto_deploy_expected=True,
               enablement_evidence={"owner_direction": "01a2849b-3587-7677-909a-907391d0737e",
                                    "coo_decision": "01a28496-3fa9-7cb5-a39c-5676c02707c2",
                                    "qa_receipt": "01a2849a-1b17-75c9-b828-f2157bd2cff5"}))
    accept("migration-eligible-target-returned-to-pending",
           lambda x: migration(x, "emailens-mcp").update(
               state="cutover_live_pending_qa", promotion_state="hold",
               auto_deploy_expected=False, enablement_evidence=None))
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
    reject("github-ops-native-auto-main-enabled", lambda x: native_git_app(x, "github-ops-mcp").update(release_route="coolify_auto_main_digest", promotion_state="auto_main", auto_deploy_expected=True))
    reject("multica-native-auto-main-enabled", lambda x: native_git_app(x, "multica-mcp").update(release_route="coolify_auto_main_digest", promotion_state="auto_main", auto_deploy_expected=True))
    reject("github-ops-native-hold-dropped", lambda x: native_git_app(x, "github-ops-mcp").update(promotion_state="approved"))
    # Auto deploy must match the authorization state: held targets keep the
    # push trigger off, and an authorized target cannot lose it silently.
    # Explicit enablement is a separate reviewed change (target approval plus
    # source reconciliation), so a manifest-only flip fails closed here.
    reject("github-ops-native-held-auto-deploy-enabled", lambda x: native_git_app(x, "github-ops-mcp").update(auto_deploy_expected=True))
    reject("multica-native-held-auto-deploy-enabled", lambda x: native_git_app(x, "multica-mcp").update(auto_deploy_expected=True))
    reject("multica-native-authorized-auto-deploy-disabled", lambda x: native_git_app(x, "multica-mcp").update(promotion_state="auto_main", auto_deploy_expected=False))
    reject("github-ops-native-route-drift", lambda x: native_git_app(x, "github-ops-mcp").update(release_route="inactive_no_promotion"))
    reject("multica-native-auto-main-without-auto-deploy", lambda x: native_git_app(x, "multica-mcp").update(promotion_state="auto_main"))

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
    reject("duplicate-reviewers-for-manual-MCP", lambda x: next(a for a in x["other_resources"] if a["id"] == "opik-mcp").update(release_contract="CHO + CTO approved digest"))
    def migration(x, service="emailens-mcp"):
        return next(m for m in x["native_git_migrations"] if m["service"] == service)
    complete_evidence = {"owner_direction": "01a2849b-3587-7677-909a-907391d0737e",
                         "coo_decision": "01a28496-3fa9-7cb5-a39c-5676c02707c2",
                         "qa_receipt": "01a2849a-1b17-75c9-b828-f2157bd2cff5"}
    reject("native-git-migration-missing", lambda x: x["native_git_migrations"].pop())
    reject("native-git-active-duplicated", lambda x: migration(x).update(active_coolify_uuid=migration(x, "plasmic-mcp")["active_coolify_uuid"]))
    reject("native-git-active-is-rollback", lambda x: migration(x).update(active_coolify_uuid=migration(x)["rollback_coolify_uuid"]))
    reject("native-git-rollback-uuid-drift", lambda x: migration(x).update(rollback_coolify_uuid="wronguuidwronguuidwrong"))
    reject("native-git-rollback-kind-drift", lambda x: migration(x).update(rollback_coolify_kind="application"))
    reject("native-git-migration-root-drift", lambda x: migration(x).update(source_root="mcp/other"))
    reject("native-git-migration-watch-widened", lambda x: migration(x).update(watch_paths=["mcp/**"]))
    reject("native-git-migration-template-drift", lambda x: migration(x).update(preserved_template="ops/coolify/other.compose.yaml"))
    reject("native-git-migration-hold-cleared", lambda x: migration(x, "supabase-mcp").update(promotion_state="auto_main", auto_deploy_expected=True))
    reject("native-git-migration-auto-deploy-without-hold-clear", lambda x: migration(x, "supabase-mcp").update(auto_deploy_expected=True))
    reject("native-git-migration-auto-without-evidence", lambda x: migration(x, "supabase-mcp").update(
        state="cutover_accepted", promotion_state="auto_main", auto_deploy_expected=True, enablement_evidence=None))
    reject("native-git-migration-auto-before-qa", lambda x: migration(x, "supabase-mcp").update(
        promotion_state="auto_main", auto_deploy_expected=True, enablement_evidence=complete_evidence))
    reject("native-git-migration-incomplete-evidence", lambda x: migration(x).update(
        enablement_evidence={"owner_direction": complete_evidence["owner_direction"], "coo_decision": "x"}))
    reject("native-git-migration-evidence-before-qa", lambda x: migration(x, "supabase-mcp").update(
        enablement_evidence=complete_evidence))
    reject("native-git-rollback-service-not-held", lambda x: next(r for r in x["other_resources"] if r["id"] == "emailens-mcp").update(promotion_state="auto_main", auto_deploy_expected=True))
    reject("native-git-migration-state-invented", lambda x: migration(x).update(state="cutover"))
    reject("native-git-migration-branch-drift", lambda x: migration(x).update(git_branch="feature"))
    reject("native-git-migration-repository-drift", lambda x: migration(x).update(source_repository="other/repo"))
    reject("native-git-migration-dockerfile-outside-root", lambda x: migration(x).update(build_dockerfile="/etc/passwd"))
    reject("native-git-migration-evidence-missing", lambda x: migration(x).pop("mapping_evidence"))
    reject("native-git-ubuntu-compose-dropped", lambda x: migration(x, "ubuntu-mcp").pop("native_compose_candidate"))
    reject("native-git-ubuntu-compose-outside-root", lambda x: migration(x, "ubuntu-mcp").update(native_compose_candidate="mcp/other/compose.candidate.yml"))
    reject("native-git-compose-invented", lambda x: migration(x, "emailens-mcp").update(native_compose_candidate="mcp/emailens-mcp/compose.candidate.yml"))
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
                        "test_harness_install_preflight.py", "test_harness_release_parity.py"):
            suite.addTests(TestLoader().discover("scripts", pattern=pattern))
        result = TextTestRunner(verbosity=2).run(suite)
        if not result.wasSuccessful():
            raise SystemExit(1)
