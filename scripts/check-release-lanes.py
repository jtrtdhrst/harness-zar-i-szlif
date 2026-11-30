#!/usr/bin/env python3
"""Structural release contract and fail-closed negative cases; NOT live deployment proof."""
import argparse
import copy
import fnmatch
import json
import re
from pathlib import Path

NATIVE_GIT_AUTO_MAIN_APPS = {
    "github-ops-mcp": {
        "uuid": "t09dqe2eppn2eiqmhzlf8xzp",
        "source_root": "mcp/github-mcp",
        "rollback_source_sha": "0fea6c3665f150c481bbb0e74826958bbd4abe58",
        "rollback_image_id": "sha256:21bcba88b6718ae4297a0888e465d516272d77de0cf1d5ad2c576b65311c4ab5",
    },
    "multica-mcp": {
        "uuid": "5o4edyfjo0wftfg08mtkknir",
        "source_root": "mcp/multica-mcp",
        "rollback_source_sha": "ba1b57607dd32f11e7c69edfbae4bd9da670a94c",
        "rollback_image_id": "sha256:db1b35e7f91b6caac213a1880aaf8c790c8f4dc4d8d3ec579e3852893949f865",
    },
}


def native_watch_matches(entry, changed_paths):
    """Apply the deliberately narrow per-app Coolify watch-root policy."""
    return any(fnmatch.fnmatchcase(path, pattern)
               for path in changed_paths if isinstance(path, str)
               for pattern in entry.get("coolify_watch_paths", []))

def check(data):
    def must(ok, message):
        if not ok:
            raise ValueError(message)
    must(data.get("schema_version") == 1 and data.get("owner") == "CHO", "schema/owner")
    lanes, other, workers = data.get("lanes"), data.get("other_resources"), data.get("cloudflare_workers")
    snap = data.get("scope_snapshot", {})
    must(all(isinstance(x, list) and len(x) for x in (lanes, other, workers)), "incomplete inventory arrays")
    must(snap.get("coolify_applications") == 7 and snap.get("coolify_services") == 25 and snap.get("coolify_total") == 32, "incomplete Coolify snapshot")
    must(snap.get("cloudflare_workers") == 3 == len(workers), "incomplete Workers snapshot")
    allowed = {"git_promoted", "git_canary_manual", "git_canary_auto", "manual_pinned", "upstream_pinned"}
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
        if lane["mode"] == "git_promoted":
            must(lane["environment"] == "production", "canary cannot be promoted")
            must(all(lane.get(k) for k in ("integration_ref", "release_ref", "ci_workflow", "production_readback")), f"{name}: incomplete git promotion")
            must(lane["integration_ref"] != lane["release_ref"], f"{name}: integration branch deployed directly")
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
    } | set(NATIVE_GIT_AUTO_MAIN_APPS)
    for r in other:
        name, uuid, kind = r.get("id"), r.get("coolify_uuid"), r.get("coolify_kind")
        must(bool(name) and isinstance(uuid, str) and uuid not in uuids and len(uuid) >= 12, f"missing/duplicate resource: {name}")
        must(r.get("platform") == "coolify" and kind in counts, f"{name}: wrong platform/kind")
        route = r.get("release_route")
        must(route in ("coolify_reviewed_digest_manual", "inactive_no_promotion",
                       "coolify_auto_main_digest"), f"{name}: unsafe release route")
        if route == "coolify_auto_main_digest":
            # Explicit, reviewed automatic lane: merge to trusted main is the
            # release authorization; exact source/digest/health/rollback remain.
            must(name in auto_main_services, f"{name}: auto lane not allowlisted")
            must(r.get("promotion_state") == "auto_main", f"{name}: auto lane not declared")
            must(r.get("auto_deploy_expected") is True, f"{name}: auto lane not automatic")
            must(r.get("review_required") is True, f"{name}: auto lane lost review policy")
            must(r.get("reviewer_role") == "CHO" and "CHO + CTO" not in str(r.get("release_contract", "")), f"{name}: duplicate/wrong Harness review")
            must(r.get("exact_image_digest_required") is True and r.get("source_commit_required_when_source_built") is True, f"{name}: source/digest mismatch unguarded")
            if name in NATIVE_GIT_AUTO_MAIN_APPS:
                native = NATIVE_GIT_AUTO_MAIN_APPS[name]
                root = native["source_root"]
                rollback = r.get("rollback_anchor", {})
                must(kind == "application" and uuid == native["uuid"], f"{name}: wrong native application UUID/kind")
                must(r.get("repository") == "jtrtdhrst/harness-zar-i-szlif" and r.get("branch") == "main", f"{name}: wrong native source")
                must(r.get("source_root") == root and r.get("dockerfile") == root + "/Dockerfile", f"{name}: wrong owned build context")
                must(r.get("coolify_base_directory") == "/" + root and r.get("coolify_watch_paths") == [root + "/**"], f"{name}: watch scope broadened or drifted")
                must(r.get("build_workflow") == ".github/workflows/owned-runtime-images-ghcr.yml", f"{name}: missing exact-SHA OCI workflow")
                must(r.get("owner_release_admission") == "ZARI-382: this UUID and declared main watch root only", f"{name}: owner admission missing/broadened")
                must(rollback.get("source_sha") == native["rollback_source_sha"] and re.fullmatch(r"[a-f0-9]{40}", str(rollback.get("source_sha", ""))) is not None, f"{name}: rollback source missing/stale")
                must(rollback.get("runtime_image_id") == native["rollback_image_id"] and re.fullmatch(r"sha256:[a-f0-9]{64}", str(rollback.get("runtime_image_id", ""))) is not None, f"{name}: rollback image identity missing/stale")
                must(r.get("observed_image_ref") == "container-image-id:" + rollback.get("runtime_image_id", ""), f"{name}: rollback anchor differs from observed runtime image")
                must(rollback.get("rollback_exercised") is False and r.get("evidence_state") == "runtime_baseline_observed", f"{name}: rollback/live release evidence overstated")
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
    return len(lanes), len(other), len(workers)

def negative_cases(manifest):
    def reject(label, edit):
        x = copy.deepcopy(manifest)
        edit(x)
        try:
            check(x)
        except (ValueError, KeyError, TypeError):
            return
        raise RuntimeError(f"FAIL OPEN: {label} incorrectly accepted")
    def first_held_resource(x):
        return next(r for r in x["other_resources"] if r.get("promotion_state") == "hold")
    reject("missing-Coolify-service", lambda x: x["other_resources"].pop())
    reject("missing-retained-qdrant-db", lambda x: x["other_resources"].remove(next(r for r in x["other_resources"] if r["id"] == "qdrant")))
    reject("retired-qdrant-mcp-reintroduced", lambda x: next(r for r in x["other_resources"] if r["id"] == "opik-mcp").update(id="qdrant-mcp"))
    reject("duplicate-UUID", lambda x: x["other_resources"][0].update(coolify_uuid=x["lanes"][0]["coolify_uuid"]))
    def native_app(x, name):
        return next(r for r in x["other_resources"] if r["id"] == name)
    reject("native-auto-main-wrong-UUID", lambda x: native_app(x, "multica-mcp").update(coolify_uuid="0" * 24))
    reject("native-auto-main-broadened-watch", lambda x: native_app(x, "multica-mcp").update(coolify_watch_paths=["**"]))
    reject("native-auto-main-missing-owner-admission", lambda x: native_app(x, "multica-mcp").update(owner_release_admission=""))
    reject("native-auto-main-missing-rollback", lambda x: native_app(x, "multica-mcp")["rollback_anchor"].update(runtime_image_id=""))
    reject("native-auto-main-stale-rollback-source", lambda x: native_app(x, "multica-mcp")["rollback_anchor"].update(source_sha="0" * 40))
    reject("native-auto-main-missing-OCI-check", lambda x: native_app(x, "multica-mcp").update(build_workflow=""))
    reject("native-auto-main-false-provenance", lambda x: native_app(x, "multica-mcp").update(source_commit_required_when_source_built=False))
    reject("native-auto-main-held-without-authorization", lambda x: native_app(x, "multica-mcp").update(promotion_state="hold"))
    reject("unreviewed-image-release", lambda x: first_held_resource(x).update(review_required=False))
    reject("automatic-unproved-image-release", lambda x: first_held_resource(x).update(auto_deploy_expected=True))
    reject("false-approved-state", lambda x: first_held_resource(x).update(promotion_state="approved"))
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

    reject("missing-source-gate", lambda x: first_held_resource(x).update(source_commit_required_when_source_built=False))
    reject("production-direct-integration-ref", lambda x: x["lanes"][0].update(release_ref=x["lanes"][0]["integration_ref"]))
    reject("unverified-Worker-promoted", lambda x: x["cloudflare_workers"][0].update(promotion_state="approved"))
    reject("missing-Worker", lambda x: x["cloudflare_workers"].pop())
    reject("invented-Worker-source", lambda x: x["cloudflare_workers"][0].update(source_provenance_verified=True))
    reject("wrong-upstream-repo", lambda x: next(a for a in x["lanes"] if a["id"] == "paperclip-core").update(repository="miloszspyrka-code/paperclip"))
    reject("auto-canary-to-production", lambda x: next(a for a in x["lanes"] if a["id"] == "hermes-gateway-git-release-candidate").update(production_auto_promotion=True))
    reject("false-overlay-source-attestation", lambda x: next(a for a in x["lanes"] if a["id"] == "paperclip-core").update(overlay_source_to_runtime_digest_verified=True))
    reject("wrong-product-reviewer", lambda x: next(a for a in x["lanes"] if a["id"] == "product-panel").update(reviewer_role="CHO"))
    reject("wrong-harness-reviewer", lambda x: next(a for a in x["lanes"] if a["id"] == "paperclip-mcp").update(reviewer_role="CTO"))
    reject("duplicate-reviewers-for-manual-MCP", lambda x: next(a for a in x["other_resources"] if a["id"] == "opik-mcp").update(release_contract="CHO + CTO approved digest"))
    for name, policy in NATIVE_GIT_AUTO_MAIN_APPS.items():
        entry = next(r for r in manifest["other_resources"] if r["id"] == name)
        root = policy["source_root"]
        if not native_watch_matches(entry, [root + "/src/main.ts"]):
            raise RuntimeError(f"FAIL CLOSED: {name} rejected its positive source watch path")
        if native_watch_matches(entry, ["ops/docs/release-notes.md"]):
            raise RuntimeError(f"FAIL OPEN: {name} accepted an unrelated path")
    print("PASS: fail-closed structural, UUID, rollback, CI and watch-path regressions (not live deploy/rollback tests)")

if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    arg.add_argument("--self-test", action="store_true")
    options = arg.parse_args()
    manifest = json.loads(Path("ops/release-lanes.json").read_text(encoding="utf-8"))
    a, b, c = check(manifest)
    print(f"PASS: {a} release lanes + {b} Coolify hold/inactive resources + {c} existing Workers (dated structural inventory)")
    if options.self_test:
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
