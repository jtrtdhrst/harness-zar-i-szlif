#!/usr/bin/env python3
"""Fail-closed native Coolify Git-build release for held Harness applications.

ZARI-545/ZARI-544 git-backed slice: triggers a Coolify Git build for an existing
Coolify GitHub App application at an approved exact main SHA. No image-service
migration, no unguarded webhook, no auto-deploy.

Admission is mandatory before any mutation (exact reviewed SHA, independent
review, revocable per-UUID COO grant, hold gate, UUID/kind/repo/branch binding).
The trigger pins the application git_commit_sha via PATCH, then POSTs /deploy
with the explicit UUID (no sha param; Coolify 4.7.5 deploy controller ignores
sha). Deployment identity/completion and independent runtime source proof are
required; config git_commit_sha alone is not proof.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
from pathlib import Path

import harness_native_delivery as delivery
from harness_release_admission import (COOLIFY_UUID, Denied, SHA, evaluate_build,
                                       load_gate_file)

REPO = "jtrtdhrst/harness-zar-i-szlif"
COOLIFY_DEFAULT_BASE = "http://127.0.0.1:8001/api/v1"
COOLIFY_TOKEN_DEFAULT = Path("/root/coolify-secrets/coolify_api_token")
POLL_SECONDS = 6
HEALTH_DEADLINE = 300
ALLOWED_GIT_APP_ROUTES = frozenset({"coolify_reviewed_git_manual"})
DEPLOYMENT_UUID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}\Z")


def _service_entry(manifest, service):
    from harness_release_admission import manifest_entry
    entry = manifest_entry(manifest, service)
    if entry.get("coolify_kind") != "application":
        raise Denied("git_release_requires_application")
    if entry.get("release_route") not in ALLOWED_GIT_APP_ROUTES:
        raise Denied("release_route_not_git_manual")
    if entry.get("auto_deploy_expected") is not False:
        raise Denied("auto_deploy_forbidden")
    repo = entry.get("repository") or entry.get("source_repository")
    if repo != REPO:
        raise Denied("service_not_in_harness_repository")
    if entry.get("git_branch") != "main":
        raise Denied("unauthorized_release_branch")
    uuid = entry.get("coolify_uuid")
    if not (isinstance(uuid, str) and COOLIFY_UUID.fullmatch(uuid)):
        raise Denied("invalid_coolify_uuid")
    return entry


def load_request(path):
    return load_gate_file(path, "request")


def load_grant(path):
    return load_gate_file(path, "grant")


def admit_release(manifest, request, grant, *, expected_source_sha, now=None):
    entry = _service_entry(manifest, request.get("service"))
    record = evaluate_build(manifest, request, grant=grant, now=now,
                           expected_source_sha=expected_source_sha)
    if record["coolify_uuid"] != entry["coolify_uuid"]:
        raise Denied("coolify_uuid_mismatch")
    if record["coolify_kind"] != "application":
        raise Denied("git_release_requires_application")
    return record


def trusted_origin(base_url):
    # Production deploys only to the trusted local Coolify endpoint.
    allowed = {COOLIFY_DEFAULT_BASE}
    if base_url not in allowed:
        raise Denied("untrusted_coolify_origin")


def make_host(*, base_url=COOLIFY_DEFAULT_BASE, token_path=str(COOLIFY_TOKEN_DEFAULT)):
    trusted_origin(base_url)
    token_path = Path(token_path)
    # Reuse existing trusted token reader constraints by passing through Host.
    # Disallow arbitrary token file overrides in deploy mode.
    if token_path != COOLIFY_TOKEN_DEFAULT:
        raise Denied("untrusted_coolify_token_path")
    return delivery.Host(coolify_base=base_url, coolify_token=token_path)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError("coolify_redirect_denied")


def coolify_json(host, method, path, body=None):
    """Reuse Host credential/trusted-path model; fail closed on redirects/non-JSON.

    Uses the same root-owned token reader as harness_native_delivery.Host.
    """
    from harness_release_admission import read_trusted_bytes
    trusted_origin(host.coolify_base)
    token = read_trusted_bytes(host.coolify_token, "coolify_token", require_root=True).decode().strip()
    if not token:
        raise Denied("coolify_token_missing")
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        host.coolify_base + path, data=data, method=method,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json",
                 "Accept": "application/json"})
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(req, timeout=120) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw) if raw else {}
        except Exception:
            payload = {}
        return exc.code, payload


def get_application(host, uuid):
    status, body = coolify_json(host, "GET", f"/applications/{urllib.parse.quote(uuid)}")
    if status != 200 or not isinstance(body, dict):
        raise RuntimeError(f"coolify_application_read_http_{status}")
    return body


def patch_application(host, uuid, payload):
    status, body = coolify_json(host, "PATCH", f"/applications/{urllib.parse.quote(uuid)}", payload)
    if status not in (200, 201):
        raise RuntimeError(f"coolify_application_patch_http_{status}")
    return body


def post_deploy(host, uuid):
    status, body = coolify_json(host, "POST", "/deploy", {"uuid": uuid, "force": False})
    if status not in (200, 201):
        raise RuntimeError(f"coolify_deploy_http_{status}")
    return body


def get_deployment(host, deployment_uuid):
    if not isinstance(deployment_uuid, str) or not DEPLOYMENT_UUID_RE.fullmatch(deployment_uuid):
        raise RuntimeError("invalid_deployment_uuid")
    status, body = coolify_json(host, "GET", f"/deployments/{urllib.parse.quote(deployment_uuid)}")
    if status != 200 or not isinstance(body, dict):
        raise RuntimeError(f"coolify_deployment_read_http_{status}")
    return body


def extract_deployment_uuid(body):
    if not isinstance(body, dict):
        raise RuntimeError("missing_deployment_uuid")
    deployments = body.get("deployments")
    if isinstance(deployments, list) and len(deployments) == 1 and isinstance(deployments[0], dict):
        value = deployments[0].get("deployment_uuid")
        if isinstance(value, str) and DEPLOYMENT_UUID_RE.fullmatch(value):
            return value
    for key in ("deployment_uuid",):
        value = body.get(key)
        if isinstance(value, str) and DEPLOYMENT_UUID_RE.fullmatch(value):
            return value
    raise RuntimeError("missing_deployment_uuid")


def deployment_status_text(dep):
    for key in ("status", "deployment_status"):
        value = dep.get(key)
        if isinstance(value, str) and value:
            return value.lower()
    return ""


def wait_for_deployment(host, deployment_uuid, *, deadline_seconds=None, sleep_seconds=POLL_SECONDS):
    deadline = time.monotonic() + (HEALTH_DEADLINE if deadline_seconds is None else deadline_seconds)
    last = ""
    while True:
        dep = get_deployment(host, deployment_uuid)
        status = deployment_status_text(dep)
        last = status
        if status in {"finished", "success", "succeeded"}:
            return dep
        if status in {"failed", "error", "cancelled", "canceled", "failed:health_check", "failed:deployment"}:
            raise RuntimeError(f"deployment_failed:{status}")
        if time.monotonic() >= deadline:
            raise RuntimeError(f"deployment_timeout:{last}")
        time.sleep(sleep_seconds)


def _running_containers(host, uuid):
    # Try both labels; Coolify applications may expose applicationUuid.
    ids = []
    for label in (f"coolify.applicationUuid={uuid}", f"coolify.serviceUuid={uuid}"):
        try:
            out = host.docker("ps", "--filter", f"label={label}", "--format", "{{.ID}}")
        except Exception:
            continue
        for line in out.splitlines():
            line = line.strip()
            if line and line not in ids:
                ids.append(line)
    return ids


def _inspect(host, container_id, fmt):
    return host.docker("inspect", "--format", fmt, container_id)


def runtime_evidence(host, uuid):
    containers = _running_containers(host, uuid)
    if len(containers) != 1:
        return {"status": "unverified", "reason": "container_count", "containers": containers}
    cid = containers[0]
    image_id = _inspect(host, cid, "{{.Image}}")
    status = _inspect(host, cid, "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}")
    labels = _inspect(host, cid, "{{json .Config.Labels}}")
    try:
        labels_obj = json.loads(labels) if labels else {}
    except Exception:
        labels_obj = {}
    source_commit = labels_obj.get("org.opencontainers.image.revision") or labels_obj.get("coolify.gitCommitSha") or ""
    env = _inspect(host, cid, "{{json .Config.Env}}")
    try:
        env_obj = json.loads(env) if env else []
    except Exception:
        env_obj = []
    if not source_commit:
        for item in env_obj:
            if isinstance(item, str) and item.startswith("SOURCE_COMMIT="):
                source_commit = item.split("=", 1)[1]
                break
            if isinstance(item, str) and item.startswith("GIT_COMMIT_SHA="):
                source_commit = item.split("=", 1)[1]
                break
    return {"status": "ok" if status == "healthy" else "unhealthy", "container_id": cid,
            "image_id": image_id, "source_commit": source_commit, "health": status}


def _mcp_http_post(url, payload, headers=None, timeout=20):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        return resp.status, (json.loads(raw) if raw else {})


def mcp_functional_smoke(url, *, token=None):
    """Fail-closed MCP smoke: initialize + tools/list must succeed."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    status, init = _mcp_http_post(url, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "harness-release-smoke", "version": "1"}}
    }, headers=headers)
    if status != 200 or not isinstance(init, dict) or "result" not in init:
        raise RuntimeError("mcp_initialize_failed")
    status, tools = _mcp_http_post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, headers=headers)
    if status != 200 or not isinstance(tools, dict):
        raise RuntimeError("mcp_tools_list_failed")
    result = tools.get("result") or {}
    tool_list = result.get("tools")
    if not isinstance(tool_list, list):
        raise RuntimeError("mcp_tools_list_invalid")
    return {"initialize": True, "tools_count": len(tool_list)}


def verify_runtime(host, uuid, source_sha, *, smoke_url=None, smoke_token=None):
    app = get_application(host, uuid)
    app_status = str(app.get("status") or "")
    evidence = runtime_evidence(host, uuid)
    commit = evidence.get("source_commit")
    healthy = evidence.get("status") == "ok" and app_status.startswith("running:healthy")
    if not healthy:
        raise RuntimeError(f"runtime_unhealthy:{app_status}:{evidence.get('health')}")
    if not isinstance(commit, str) or not SHA.fullmatch(commit):
        raise RuntimeError("runtime_source_sha_missing")
    if commit != source_sha:
        raise RuntimeError("runtime_source_sha_mismatch")
    out = {"application_status": app_status, "runtime": evidence}
    if smoke_url:
        out["mcp_smoke"] = mcp_functional_smoke(smoke_url, token=smoke_token)
    return out


def get_rollback_images(host, uuid):
    status, body = coolify_json(host, "GET", f"/applications/{urllib.parse.quote(uuid)}/rollback-images")
    if status != 200:
        raise RuntimeError(f"coolify_rollback_images_http_{status}")
    return body


def _pick_rollback_commit(rollback_images, previous_runtime_source_commit):
    # Real Coolify shape: {"current": "<sha>", "images": [{"tag": "<sha>", ...}, ...]}
    items = []
    if isinstance(rollback_images, dict):
        raw = rollback_images.get("images")
        if isinstance(raw, list):
            items = raw
    elif isinstance(rollback_images, list):
        items = rollback_images
    candidates = []
    for item in items:
        if isinstance(item, str) and SHA.fullmatch(item):
            candidates.append(item)
            continue
        if not isinstance(item, dict):
            continue
        for key in ("tag", "commit", "git_commit_sha", "sha", "image_tag"):
            value = item.get(key)
            if isinstance(value, str) and SHA.fullmatch(value):
                candidates.append(value)
                break
    # Only return a candidate that is actually present in rollback images.
    if isinstance(previous_runtime_source_commit, str) and SHA.fullmatch(previous_runtime_source_commit):
        if previous_runtime_source_commit in candidates:
            return previous_runtime_source_commit
    return None


def validate_live_target(app, entry):
    expected_repo = entry.get("source_repository") or entry.get("repository")
    expected_branch = entry.get("git_branch")
    repo = app.get("git_repository")
    branch = app.get("git_branch")
    if expected_repo and repo and str(repo).rstrip('/').lower() != str(expected_repo).rstrip('/').lower():
        # tolerate full URL forms
        if not str(repo).lower().endswith(str(expected_repo).lower()):
            raise RuntimeError("live_target_repo_mismatch")
    if expected_branch and branch and branch != expected_branch:
        raise RuntimeError("live_target_branch_mismatch")


def capture_previous(host, uuid):
    app = get_application(host, uuid)
    prev = {
        "git_commit_sha": app.get("git_commit_sha"),
        "git_branch": app.get("git_branch"),
        "git_repository": app.get("git_repository"),
        "docker_compose_raw": app.get("docker_compose_raw"),
        "status": app.get("status"),
    }
    prev["runtime"] = runtime_evidence(host, uuid)
    try:
        prev["rollback_images"] = get_rollback_images(host, uuid)
    except Exception as exc:
        prev["rollback_images_error"] = type(exc).__name__
        prev["rollback_images"] = None
    prev["rollback_commit"] = _pick_rollback_commit(prev.get("rollback_images"), (prev.get("runtime") or {}).get("source_commit"))
    return prev


def preflight_rollback(previous):
    runtime = previous.get("runtime") or {}
    prev_sha = previous.get("git_commit_sha")
    rollback_commit = previous.get("rollback_commit")
    has_runtime_identity = isinstance(runtime.get("image_id"), str) and bool(runtime.get("image_id"))
    has_sha_rollback = isinstance(prev_sha, str) and bool(SHA.fullmatch(prev_sha))
    has_rollback_image = isinstance(rollback_commit, str) and bool(SHA.fullmatch(rollback_commit))
    if not has_runtime_identity:
        raise RuntimeError("rollback_preflight_missing_runtime_identity")
    if not (has_sha_rollback or has_rollback_image):
        raise RuntimeError("rollback_preflight_unavailable")


def _restore_previous_config(host, uuid, previous):
    prev_config_sha = previous.get("git_commit_sha")
    if not isinstance(prev_config_sha, str) or not prev_config_sha:
        raise RuntimeError("rollback_missing_previous_config")
    patch_application(host, uuid, {"git_commit_sha": prev_config_sha})
    app = get_application(host, uuid)
    if app.get("git_commit_sha") != prev_config_sha:
        raise RuntimeError("rollback_config_restore_failed")
    return prev_config_sha


def rollback(host, uuid, previous, *, reason, target_source_sha=None):
    prev_config_sha = previous.get("git_commit_sha")
    rollback_commit = previous.get("rollback_commit")
    if isinstance(rollback_commit, str) and SHA.fullmatch(rollback_commit):
        if target_source_sha and rollback_commit == target_source_sha:
            rollback_commit = None
    if isinstance(rollback_commit, str) and SHA.fullmatch(rollback_commit):
        status, body = coolify_json(host, "POST", f"/applications/{urllib.parse.quote(uuid)}/rollback",
                                    {"commit": rollback_commit})
        if status not in (200, 201):
            raise RuntimeError(f"coolify_rollback_http_{status}")
        dep_uuid = extract_deployment_uuid(body)
        wait_for_deployment(host, dep_uuid)
        observed = verify_runtime(host, uuid, rollback_commit)
        restored = _restore_previous_config(host, uuid, previous)
        return {"rolled_back": True, "reason": reason, "deployment_uuid": dep_uuid,
                "rollback_mode": "coolify_rollback_endpoint", "rollback_commit": rollback_commit,
                "restored_git_commit_sha": restored, "observed": observed}
    if isinstance(prev_config_sha, str) and SHA.fullmatch(prev_config_sha):
        patch_application(host, uuid, {"git_commit_sha": prev_config_sha})
        body = post_deploy(host, uuid)
        dep_uuid = extract_deployment_uuid(body)
        wait_for_deployment(host, dep_uuid)
        observed = verify_runtime(host, uuid, prev_config_sha)
        return {"rolled_back": True, "reason": reason, "deployment_uuid": dep_uuid,
                "rollback_mode": "git_commit_sha_redeploy", "rollback_commit": prev_config_sha,
                "restored_git_commit_sha": prev_config_sha, "observed": observed}
    raise RuntimeError(f"rollback_missing_previous_sha:{reason}")


def deploy(host, uuid, source_sha, *, deadline_seconds=None, entry=None, smoke_url=None, smoke_token=None):
    previous = capture_previous(host, uuid)
    if entry is not None:
        # validate live target before mutation
        app = get_application(host, uuid)
        validate_live_target(app, entry)
    preflight_rollback(previous)
    try:
        patch_application(host, uuid, {"git_commit_sha": source_sha})
        app = get_application(host, uuid)
        if app.get("git_commit_sha") != source_sha:
            raise RuntimeError("git_commit_sha_pin_failed")
        body = post_deploy(host, uuid)
        dep_uuid = extract_deployment_uuid(body)
        wait_for_deployment(host, dep_uuid, deadline_seconds=deadline_seconds)
        observed = verify_runtime(host, uuid, source_sha, smoke_url=smoke_url, smoke_token=smoke_token)
        return {"deployment_uuid": dep_uuid, "observed": observed, "previous": {
            "git_commit_sha": previous.get("git_commit_sha"),
            "image_id": (previous.get("runtime") or {}).get("image_id"),
            "source_commit": (previous.get("runtime") or {}).get("source_commit"),
            "rollback_commit": previous.get("rollback_commit"),
        }}
    except Exception as exc:
        try:
            rb = rollback(host, uuid, previous, reason=type(exc).__name__, target_source_sha=source_sha)
        except Exception as rb_exc:
            raise RuntimeError(f"deploy_failed_and_rollback_failed:{type(exc).__name__}:{type(rb_exc).__name__}") from exc
        raise RuntimeError(f"rolled_back_after:{type(exc).__name__}:{json.dumps(rb.get('observed',{}).get('runtime',{}), sort_keys=True)}") from exc


def plan(manifest, request, grant=None, *, expected_source_sha, now=None):
    entry = _service_entry(manifest, request.get("service"))
    record = admit_release(manifest, request, grant, expected_source_sha=expected_source_sha, now=now)
    return {"service": entry["id"], "coolify_uuid": entry["coolify_uuid"],
            "source_sha": record["source_sha"], "pr": record["pr"],
            "admitted": True, "mode": "git_build_release",
            "release_route": entry.get("release_route"), "promotion_state": entry.get("promotion_state")}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fail-closed native Coolify Git-build release")
    parser.add_argument("--manifest", default="ops/release-lanes.json")
    parser.add_argument("--service", required=True)
    parser.add_argument("--request", required=True)
    parser.add_argument("--grant", required=True)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--coolify-base", default=COOLIFY_DEFAULT_BASE)
    parser.add_argument("--coolify-token-file", default=str(COOLIFY_TOKEN_DEFAULT))
    parser.add_argument("--mode", choices=["plan", "deploy"], default="plan")
    parser.add_argument("--health-deadline", type=int, default=HEALTH_DEADLINE)
    parser.add_argument("--smoke-url", default=os.environ.get("HARNESS_MCP_SMOKE_URL"))
    parser.add_argument("--smoke-token-env", default="HARNESS_MCP_SMOKE_TOKEN")
    args = parser.parse_args(argv)

    manifest = load_gate_file(args.manifest, "manifest")
    request = load_request(args.request)
    grant = load_grant(args.grant)
    if request.get("service") != args.service:
        raise Denied("service_mismatch")
    expected_source_sha = args.source_sha
    if not (isinstance(expected_source_sha, str) and SHA.fullmatch(expected_source_sha)):
        raise Denied("invalid_expected_source_sha")

    if args.mode == "plan":
        report = plan(manifest, request, grant, expected_source_sha=expected_source_sha)
        print(json.dumps(report, sort_keys=True))
        return 0

    # Deploy mode: fail-closed admission, trusted origin/token only.
    record = admit_release(manifest, request, grant, expected_source_sha=expected_source_sha)
    host = make_host(base_url=args.coolify_base, token_path=args.coolify_token_file)
    uuid = _service_entry(manifest, args.service)["coolify_uuid"]
    entry = _service_entry(manifest, args.service)
    smoke_token = os.environ.get(args.smoke_token_env) if args.smoke_url else None
    result = deploy(host, uuid, record["source_sha"], deadline_seconds=args.health_deadline, entry=entry,
                    smoke_url=args.smoke_url, smoke_token=smoke_token)
    print(json.dumps({"admitted": True, "deployed": True, "service": args.service,
                      "coolify_uuid": uuid, "source_sha": record["source_sha"],
                      **result}, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Denied as exc:
        print(json.dumps({"admitted": False, "reason": str(exc)}, sort_keys=True), file=sys.stderr)
        raise SystemExit(2)
    except Exception as exc:
        print(json.dumps({"admitted": False, "reason": f"error:{type(exc).__name__}", "detail": str(exc)[:200]},
                         sort_keys=True), file=sys.stderr)
        raise SystemExit(1)
