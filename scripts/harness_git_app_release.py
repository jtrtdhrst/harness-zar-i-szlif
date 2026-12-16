#!/usr/bin/env python3
"""Fail-closed native Coolify Git-build release for held Harness applications.

This is the ZARI-545/ZARI-544 git-backed slice: it triggers a Coolify Git
build for an existing Coolify GitHub App application at an approved exact main
SHA. It never migrates an app to an image service and never enables or calls an
unguarded webhook.

Admission is mandatory before any mutation: the reviewed manifest entry, the
independent exact-SHA review, the revocable per-UUID operator grant, the
immutable merged source SHA, and (for full release) the root-owned local-CI
attestation are required through harness_release_admission. A hold without a
valid per-UUID grant denies. A missing/invalid credential denies before deploy.

The only provider mutation is one authenticated Coolify deploy request for the
explicit UUID with the explicit approved SHA. No secret is read at import time.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from harness_delivery_controller import load_artifacts
from harness_release_admission import (COOLIFY_UUID, DIGEST, Denied, SHA, evaluate,
                                       evaluate_build, load_gate_file, manifest_entry,
                                       read_trusted_bytes)

REPO = "jtrtdhrst/harness-zar-i-szlif"
COOLIFY_DEFAULT_BASE = "http://127.0.0.1:8001/api/v1"
# Root-owned secret path; never committed, never logged.
COOLIFY_TOKEN_DEFAULT = Path("/root/coolify-secrets/coolify_api_token")
POLL_SECONDS = 6
HEALTH_DEADLINE = 300

ALLOWED_GIT_APP_ROUTES = frozenset({"coolify_reviewed_git_manual"})


def _service_entry(manifest, service):
    entry = manifest_entry(manifest, service)
    if entry.get("coolify_kind") != "application":
        raise Denied("git_release_requires_application")
    route = entry.get("release_route")
    if route not in ALLOWED_GIT_APP_ROUTES:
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


def admit_release(manifest, request, grant, *, expected_source_sha):
    """Admit a native Coolify Git-build deploy.

    Uses build-stage admission (exact reviewed SHA, independent review, per-UUID
    grant, hold gate, UUID/kind/repo/branch binding). A Git-backed Coolify app is
    built by Coolify from the approved exact source SHA; there is no pre-built
    image digest to attest before the build. The live readback verifies the
    deployed exact SHA after the trigger.
    """
    entry = _service_entry(manifest, request.get("service"))
    record = evaluate_build(manifest, request, grant=grant,
                           expected_source_sha=expected_source_sha)
    if record["coolify_uuid"] != entry["coolify_uuid"]:
        raise Denied("coolify_uuid_mismatch")
    if record["coolify_kind"] != "application":
        raise Denied("git_release_requires_application")
    return record


def admit_build_only(manifest, request, grant, *, expected_source_sha):
    """Plan/build-stage admission check (no attestation/digest) for dry validation."""
    entry = _service_entry(manifest, request.get("service"))
    record = evaluate_build(manifest, request, grant=grant,
                            expected_source_sha=expected_source_sha)
    if record["coolify_uuid"] != entry["coolify_uuid"]:
        raise Denied("coolify_uuid_mismatch")
    return record


class CoolifyGitApp:
    def __init__(self, base_url=COOLIFY_DEFAULT_BASE, token_path=COOLIFY_TOKEN_DEFAULT,
                 token_env="COOLIFY_TOKEN"):
        self.base_url = base_url.rstrip("/")
        self.token_path = token_path
        self.token_env = token_env

    def _token(self):
        # Prefer explicit env only when non-empty; otherwise root-owned file.
        env = os.environ.get(self.token_env)
        if env is not None and env.strip():
            return env.strip()
        raw = read_trusted_bytes(self.token_path, "coolify_token", require_root=True)
        token = raw.decode().strip()
        if not token:
            raise Denied("coolify_token_missing")
        return token

    def request(self, method, path, body=None):
        token = self._token()
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(
            self.base_url + path, data=data, method=method,
            headers={"Authorization": "Bearer " + token,
                     "Content-Type": "application/json",
                     "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as response:
                raw = response.read()
                return response.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                payload = json.loads(raw) if raw else {}
            except Exception:
                payload = {"raw": raw.decode("utf-8", "replace")[:200]}
            return exc.code, payload

    def deploy_application(self, uuid, source_sha):
        if not (isinstance(uuid, str) and COOLIFY_UUID.fullmatch(uuid)):
            raise Denied("invalid_coolify_uuid")
        if not (isinstance(source_sha, str) and SHA.fullmatch(source_sha)):
            raise Denied("invalid_source_sha")
        # Native Coolify deploy endpoint for an existing application, pinned to
        # exact commit SHA. force=false preserves normal build semantics.
        status, body = self.request("GET", f"/deploy?uuid={urllib.parse.quote(uuid)}&sha={urllib.parse.quote(source_sha)}&force=false")
        if status not in (200, 201):
            raise RuntimeError(f"coolify_deploy_http_{status}")
        return body

    def get_application(self, uuid):
        status, body = self.request("GET", f"/applications/{urllib.parse.quote(uuid)}")
        if status != 200:
            raise RuntimeError(f"coolify_application_read_http_{status}")
        return body

    def get_deployment(self, deployment_uuid):
        if not isinstance(deployment_uuid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", deployment_uuid):
            raise RuntimeError("invalid_deployment_uuid")
        status, body = self.request("GET", f"/deployments/{urllib.parse.quote(deployment_uuid)}")
        if status != 200:
            raise RuntimeError(f"coolify_deployment_read_http_{status}")
        return body


def _deployment_uuid(body):
    if not isinstance(body, dict):
        return None
    for key in ("deployment_uuid", "uuid"):
        value = body.get(key)
        if isinstance(value, str) and value:
            return value
    deployments = body.get("deployments")
    if isinstance(deployments, list) and deployments:
        first = deployments[0]
        if isinstance(first, dict):
            for key in ("deployment_uuid", "uuid", "message"):
                value = first.get(key)
                if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{8,64}", value):
                    return value
    return None


def _extract_git_commit(app):
    if not isinstance(app, dict):
        return None
    for key in ("git_commit_sha", "git_commit", "commit", "commit_sha", "source_commit"):
        value = app.get(key)
        if isinstance(value, str) and SHA.fullmatch(value):
            return value
    return None


def wait_for_deploy(client, uuid, source_sha, *, deadline_seconds=HEALTH_DEADLINE,
                    sleep_seconds=POLL_SECONDS, deployment_uuid=None):
    deadline = time.monotonic() + deadline_seconds
    last = {}
    while time.monotonic() < deadline:
        if deployment_uuid:
            try:
                dep = client.get_deployment(deployment_uuid)
                last["deployment"] = dep
            except Exception as exc:
                last["deployment_error"] = type(exc).__name__
        app = client.get_application(uuid)
        last["application"] = {"status": app.get("status"), "git_commit_sha": _extract_git_commit(app)}
        status = str(app.get("status") or "")
        commit = _extract_git_commit(app)
        # Require healthy/running status AND exact commit SHA when exposed.
        healthy = status.startswith("running:healthy") or status.startswith("running:")
        if healthy and commit == source_sha:
            return {"status": "ok", "application_status": status, "source_sha": commit,
                    "deployment_uuid": deployment_uuid}
        if healthy and commit is None:
            # Fail closed: no SHA proof. Keep polling until deadline.
            last["reason"] = "running_but_source_sha_unverified"
        time.sleep(sleep_seconds)
    raise RuntimeError("deploy_not_verified:" + json.dumps(last.get("application", {}), sort_keys=True))


def plan(manifest, request, grant=None, *, expected_source_sha):
    entry = _service_entry(manifest, request.get("service"))
    record = admit_release(manifest, request, grant, expected_source_sha=expected_source_sha)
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

    # Deploy mode: fail-closed admission, then one authenticated Coolify deploy.
    record = admit_release(manifest, request, grant, expected_source_sha=expected_source_sha)
    client = CoolifyGitApp(base_url=args.coolify_base, token_path=Path(args.coolify_token_file))
    entry = _service_entry(manifest, args.service)
    uuid = entry["coolify_uuid"]
    # Defense in depth: use manifest UUID (admission already bound it).
    body = client.deploy_application(uuid, record["source_sha"])
    deployment_uuid = _deployment_uuid(body)
    observed = wait_for_deploy(client, uuid, record["source_sha"],
                               deadline_seconds=args.health_deadline,
                               deployment_uuid=deployment_uuid)
    print(json.dumps({"admitted": True, "deployed": True, "service": args.service,
                      "coolify_uuid": uuid, "source_sha": record["source_sha"],
                      "deployment_uuid": deployment_uuid, "observed": observed}, sort_keys=True))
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
