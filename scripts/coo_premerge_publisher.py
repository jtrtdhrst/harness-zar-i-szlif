"""Trusted, fail-closed publication of an exact-head COO admission check.

The workflow caller must run this file from protected default-branch source and
must never check out or execute PR-controlled code. Its GitHub token is
read-only; only the separate root-issued checks token can create/update this
check. No token is requested or published by this module when absent.
"""
from datetime import datetime, timezone
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from coo_premerge_check import evaluate
from coo_premerge_grant import Denied
from required_check_policy import latest_check_run

REPOSITORY = "jtrtdhrst/harness-zar-i-szlif"
MAIN_REF = "refs/heads/main"
BASELINE_WORKFLOW_ID = 426228938
BASELINE_WORKFLOW_PATH = ".github/workflows/pr-merge-gate.yml"
PUBLISHER_APP_ID = 5398752
CHECK_NAME = "COO pre-merge release admission"
REQUIRED_CHECKS = {
    "PR baseline": 15368,
    "Verify GitHub PR and main checkout": 15368,
}
SHA = re.compile(r"[a-f0-9]{40}\Z")
UUID = re.compile(r"[a-z0-9]{12,64}\Z")
PROTECTED_POLICY_PATHS = (
    ".github/workflows/",
    "ops/harness/release/",
    "ops/release-lanes.json",
    "ops/service-build-roots.json",
    "scripts/coo_premerge_",
    "scripts/select_mcp_builds.py",
    "scripts/select_owned_runtime_builds.py",
    "scripts/check-release-lanes.py",
)


def deny(reason):
    raise Denied(reason)


def select_pr_from_workflow_run(event, *, repository, github_repository,
                                github_ref, github_sha, event_name="workflow_run"):
    """Prove the publisher runs on main and consumes one exact PR baseline run."""
    if (event_name != "workflow_run" or repository != REPOSITORY
            or github_repository != REPOSITORY or github_ref != MAIN_REF
            or not isinstance(github_sha, str) or not SHA.fullmatch(github_sha)):
        deny("publisher_source_untrusted")
    if (not isinstance(event, dict) or event.get("action") != "completed"
            or not isinstance(event.get("repository"), dict)
            or event["repository"].get("full_name") != REPOSITORY):
        deny("workflow_run_event_invalid")
    run = event.get("workflow_run")
    if not isinstance(run, dict):
        deny("workflow_run_event_invalid")
    path = str(run.get("path", "")).split("@", 1)[0]
    repository_data = run.get("repository")
    head_repository = run.get("head_repository")
    if (run.get("name") != "PR Merge Gate" or path != BASELINE_WORKFLOW_PATH
            or run.get("workflow_id") != BASELINE_WORKFLOW_ID
            or run.get("event") != "pull_request" or run.get("status") != "completed"
            or run.get("conclusion") != "success"):
        deny("workflow_run_untrusted")
    if (not isinstance(run.get("head_sha"), str) or not SHA.fullmatch(run["head_sha"])
            or not isinstance(repository_data, dict)
            or repository_data.get("full_name") != REPOSITORY
            or not isinstance(head_repository, dict)
            or head_repository.get("full_name") != REPOSITORY):
        deny("workflow_run_repository_or_head_mismatch")
    prs = run.get("pull_requests")
    if not isinstance(prs, list) or len(prs) != 1 or not isinstance(prs[0], dict):
        deny("workflow_run_pr_ambiguous")
    pr = prs[0]
    base, head = pr.get("base"), pr.get("head")
    if not isinstance(base, dict) or not isinstance(head, dict):
        deny("workflow_run_pr_mismatch")
    base_repo, head_repo = base.get("repo"), head.get("repo")
    number = pr.get("number")
    pr_head_sha = head.get("sha")
    if (isinstance(number, bool) or not isinstance(number, int) or number < 1
            or base.get("ref") != "main" or not isinstance(base_repo, dict)
            or base_repo.get("full_name") != REPOSITORY
            or not isinstance(head_repo, dict) or head_repo.get("full_name") != REPOSITORY
            or not isinstance(pr_head_sha, str) or not SHA.fullmatch(pr_head_sha)):
        deny("workflow_run_pr_mismatch")
    run_id = run.get("id")
    if isinstance(run_id, bool) or not isinstance(run_id, int) or run_id < 1:
        deny("workflow_run_id_invalid")
    # Pull-request workflow runs may execute the synthetic merge SHA. The PR
    # association carries the source head; the evidence provider re-reads the
    # current PR and exact-head checks before publication.
    return {"pr": number, "head_sha": pr_head_sha, "run_id": run_id}


def compute_watched_uuids(changed_paths, inventory, release_lanes, *, now=None):
    """Map paths to the complete, mutually consistent source-backed UUID set."""
    if not isinstance(changed_paths, (list, tuple)) or not changed_paths:
        deny("changed_path_set_invalid")
    paths = []
    for path in changed_paths:
        if (not isinstance(path, str) or not path or path.startswith("/")
                or "\\" in path or any(part in ("", ".", "..")
                                      for part in path.split("/"))):
            deny("changed_path_invalid")
        if any(path.startswith(prefix) for prefix in PROTECTED_POLICY_PATHS):
            deny("protected_policy_change")
        paths.append(path)
    if len(paths) != len(set(paths)):
        deny("changed_path_set_invalid")
    if all(path.lower().endswith((".md", ".markdown")) for path in paths):
        return []

    if not isinstance(inventory, dict) or inventory.get("repo") != REPOSITORY or inventory.get("branch") != "main":
        deny("coolify_inventory_untrusted")
    snapshot = inventory.get("coolify_inventory")
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("resources"), list):
        deny("coolify_inventory_incomplete")
    current = now or datetime.now(timezone.utc)
    if isinstance(current, str):
        try:
            current = datetime.fromisoformat(current.replace("Z", "+00:00"))
        except ValueError:
            deny("trusted_time_invalid")
    if not isinstance(current, datetime) or current.tzinfo is None:
        deny("trusted_time_invalid")
    current = current.astimezone(timezone.utc)
    for observed in (snapshot.get("observed_at"),):
        if not isinstance(observed, str):
            deny("coolify_inventory_stale_or_unknown")
        try:
            timestamp = datetime.fromisoformat(observed.replace("Z", "+00:00"))
        except ValueError:
            deny("coolify_inventory_stale_or_unknown")
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        age = (current - timestamp.astimezone(timezone.utc)).total_seconds()
        if age < 0 or age > 24 * 60 * 60:
            deny("coolify_inventory_stale_or_unknown")
    resources = snapshot["resources"]
    counts = snapshot.get("counts")
    if (not isinstance(counts, dict) or type(counts.get("applications")) is not int
            or type(counts.get("services")) is not int
            or counts["applications"] + counts["services"] != len(resources)):
        deny("coolify_inventory_incomplete")

    if (not isinstance(release_lanes, dict)
            or not isinstance(release_lanes.get("lanes"), list)
            or not isinstance(release_lanes.get("other_resources"), list)):
        deny("coolify_inventory_incomplete")
    lane_uuids = []
    for item in release_lanes["lanes"] + release_lanes["other_resources"]:
        if not isinstance(item, dict):
            deny("coolify_inventory_incomplete")
        value = item.get("coolify_uuid")
        if not isinstance(value, str) or not UUID.fullmatch(value):
            deny("coolify_inventory_incomplete")
        lane_uuids.append(value)
    scope = release_lanes.get("scope_snapshot", {})
    if (not isinstance(scope, dict) or len(lane_uuids) != len(set(lane_uuids))
            or type(scope.get("coolify_total")) is not int
            or scope["coolify_total"] != len(lane_uuids)):
        deny("coolify_inventory_incomplete")
    observed_scope = scope.get("observed_at")
    if not isinstance(observed_scope, str):
        deny("coolify_inventory_stale_or_unknown")
    try:
        scope_timestamp = datetime.fromisoformat(observed_scope.replace("Z", "+00:00"))
    except ValueError:
        deny("coolify_inventory_stale_or_unknown")
    if scope_timestamp.tzinfo is None:
        scope_timestamp = scope_timestamp.replace(tzinfo=timezone.utc)
    scope_age = (current - scope_timestamp.astimezone(timezone.utc)).total_seconds()
    if scope_age < 0 or scope_age > 24 * 60 * 60:
        deny("coolify_inventory_stale_or_unknown")

    resource_uuids = []
    roots = []
    for item in resources:
        if not isinstance(item, dict):
            deny("coolify_inventory_incomplete")
        value = item.get("uuid")
        if not isinstance(value, str) or not UUID.fullmatch(value):
            deny("coolify_inventory_incomplete")
        resource_uuids.append(value)
        if item.get("source") in ("owned-code", "owned-image"):
            root = item.get("source_root") or item.get("origin_root")
            if not isinstance(root, str) or not root or root.startswith("/") or ".." in root.split("/"):
                deny("coolify_inventory_incomplete")
            roots.append((root.rstrip("/"), value))
    if (len(resource_uuids) != len(set(resource_uuids))
            or len(resource_uuids) != len(lane_uuids)
            or set(resource_uuids) != set(lane_uuids)):
        deny("coolify_inventory_mismatch")

    selected = set()
    for path in paths:
        if path.lower().endswith((".md", ".markdown")):
            continue
        matches = {value for root, value in roots
                   if path == root or path.startswith(root + "/")}
        if not matches:
            deny("unmapped_changed_path")
        selected.update(matches)
    return sorted(selected)


def verify_hold_attestations(watched_uuids, attestations, trusted_public_key,
                             verifier, *, now):
    """Require a fresh trusted CLEAR attestation for every affected UUID."""
    if not isinstance(watched_uuids, list) or watched_uuids != sorted(set(watched_uuids)):
        deny("watched_uuids_invalid")
    if not watched_uuids:
        if attestations not in ({}, None):
            deny("hold_attestation_set_mismatch")
        return True
    if not isinstance(trusted_public_key, bytes) or not trusted_public_key or not callable(verifier):
        deny("hold_attestation_key_unavailable")
    if not isinstance(attestations, dict) or set(attestations) != set(watched_uuids):
        deny("hold_attestation_set_mismatch")
    for service_uuid in watched_uuids:
        try:
            result = verifier(attestations[service_uuid], trusted_public_key,
                              service_uuid=service_uuid, role="coo", now=now)
        except Exception:
            deny("security_hold_active_or_unknown")
        if not isinstance(result, dict) or result.get("decision") != "CLEAR":
            deny("security_hold_active_or_unknown")
    return True


def verify_required_check_runs(required_contexts, check_runs, head_sha):
    """Authenticate every active required context on the exact PR head.

    The current protected contexts are pinned to the shared Actions App. The
    publisher's own context may be added later, but is not an input to itself.

    A context can carry several check runs for one head (an obsolete failed run
    from an earlier event and the current run of the same workflow). GitHub
    evaluates only the latest check suite for each workflow, so the latest run
    per context is the one that decides; an obsolete duplicate must neither
    block nor satisfy the gate.
    """
    if not isinstance(required_contexts, list) or not isinstance(check_runs, list):
        deny("required_checks_unavailable")
    expected = dict(REQUIRED_CHECKS)
    allowed = {frozenset(expected.items()),
               frozenset({**expected, CHECK_NAME: PUBLISHER_APP_ID}.items())}
    observed = {}
    for item in required_contexts:
        if not isinstance(item, dict):
            deny("required_contexts_mismatch")
        name, app_id = item.get("context"), item.get("integration_id")
        if (not isinstance(name, str) or isinstance(app_id, bool)
                or not isinstance(app_id, int) or name in observed):
            deny("required_contexts_mismatch")
        observed[name] = app_id
    if frozenset(observed.items()) not in allowed:
        deny("required_contexts_mismatch")

    result = {}
    for name, app_id in expected.items():
        current = latest_check_run(
            [run for run in check_runs if isinstance(run, dict)
             and run.get("name") == name and run.get("head_sha") == head_sha])
        if (current is None
                or not isinstance(current.get("app"), dict)
                or current["app"].get("id") != app_id
                or current.get("status") != "completed"
                or current.get("conclusion") != "success"):
            deny("required_checks_missing_or_failed")
        result[name] = True
    return result


class GitHubChecksClient:
    """Small REST client; a write token is required before any network call."""
    def __init__(self, token, *, request=None):
        if not isinstance(token, str) or not token.strip():
            deny("publisher_token_unavailable")
        self._token = token.strip()
        self._request = request or self._http_request

    def request(self, method, path, body=None):
        if not isinstance(method, str) or not isinstance(path, str):
            deny("github_api_scope_denied")
        parsed = urllib.parse.urlsplit(path)
        prefix = f"/repos/{REPOSITORY}"
        allowed = False
        if method == "GET" and re.fullmatch(
                prefix + r"/commits/[a-f0-9]{40}/check-runs", parsed.path):
            query = urllib.parse.parse_qs(parsed.query, strict_parsing=True)
            allowed = query == {"check_name": [CHECK_NAME], "per_page": ["100"]}
        elif method == "POST" and parsed.path == prefix + "/check-runs" and not parsed.query:
            allowed = (isinstance(body, dict) and body.get("name") == CHECK_NAME
                       and isinstance(body.get("head_sha"), str)
                       and SHA.fullmatch(body["head_sha"]) is not None
                       and body.get("status") == "in_progress")
        elif method == "PATCH" and re.fullmatch(prefix + r"/check-runs/[1-9][0-9]*", parsed.path):
            allowed = (not parsed.query and isinstance(body, dict)
                       and body.get("name") == CHECK_NAME
                       and body.get("status") == "completed"
                       and body.get("conclusion") in {"success", "failure"})
        if not allowed:
            deny("github_api_scope_denied")
        return self._request(method, path, body)

    def _http_request(self, method, path, body):
        data = None if body is None else json.dumps(body, separators=(",", ":")).encode()
        request = urllib.request.Request(
            "https://api.github.com" + path, data=data, method=method,
            headers={"Accept": "application/vnd.github+json",
                     "Authorization": "Bearer " + self._token,
                     "X-GitHub-Api-Version": "2022-11-28",
                     "User-Agent": "harness-coo-premerge-publisher"})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            deny(f"github_api_http_{error.code}")
        except (OSError, TimeoutError, json.JSONDecodeError):
            deny("github_api_transport_error")


class TrustedCheckPublisher:
    """Verify signed evidence in trusted code, then publish through GitHub REST.

    ``evidence_provider`` inputs must be fetched by protected base-only code;
    this publisher never accepts a precomputed string/dict "allow" decision.
    """
    def __init__(self, client, *, trusted_signers=None, trusted_hold_public_key=None,
                 hold_verifier=None, clock=None):
        self.client = client
        self.trusted_signers = trusted_signers
        self.trusted_hold_public_key = trusted_hold_public_key
        self.hold_verifier = hold_verifier
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def publish_workflow_run(self, event, *, repository, github_repository,
                             github_ref, github_sha, evidence_provider,
                             event_name="workflow_run"):
        """Entry point for a default-branch workflow_run publisher.

        The provider must read the exact PR, required ruleset contexts, CI,
        review, UUID scope, revocations and HOLD state through trusted sources.
        PR-head source is data only: this method never checks it out or executes
        it. The evidence is fetched again immediately before success.
        """
        target = select_pr_from_workflow_run(
            event, repository=repository, github_repository=github_repository,
            github_ref=github_ref, github_sha=github_sha, event_name=event_name)
        if not callable(evidence_provider):
            deny("premerge_evidence_provider_unavailable")

        def current_evidence():
            supplied = evidence_provider(target)
            if not isinstance(supplied, dict):
                deny("premerge_evidence_unavailable")
            evidence = dict(supplied)
            evidence["publisher_source_sha"] = github_sha
            evidence["trusted_base_sha"] = github_sha
            return evidence

        initial = current_evidence()
        grant = initial.pop("grant_payload", None)
        return self.publish(
            repository=repository, pr=target["pr"], head_sha=target["head_sha"],
            grant_payload=grant, evidence=initial, revalidate=current_evidence)

    def publish(self, *, repository, pr, head_sha, grant_payload, evidence, revalidate):
        if (repository != REPOSITORY or isinstance(pr, bool) or not isinstance(pr, int)
                or pr < 1 or not isinstance(head_sha, str) or not SHA.fullmatch(head_sha)):
            deny("publisher_target_invalid")
        admission = self._evaluate(grant_payload, evidence, pr=pr, head_sha=head_sha)
        grant_id = admission["grant"]["grant_id"]
        if not callable(revalidate):
            deny("premerge_revalidation_missing")

        path = (f"/repos/{REPOSITORY}/commits/{head_sha}/check-runs"
                f"?check_name={urllib.parse.quote(CHECK_NAME)}&per_page=100")
        current = self.client.request("GET", path)
        runs = current.get("check_runs") if isinstance(current, dict) else None
        if (not isinstance(runs, list) or type(current.get("total_count")) is not int
                or current["total_count"] != len(runs)):
            deny("existing_check_runs_incomplete")
        if any(run.get("external_id") == grant_id for run in runs if isinstance(run, dict)):
            deny("grant_replayed")

        body = {"name": CHECK_NAME, "head_sha": head_sha, "status": "in_progress",
                "external_id": grant_id,
                "output": {"title": "COO admission evidence validated",
                           "summary": "Admission remains pending while live evidence is revalidated."}}
        created = self.client.request("POST", f"/repos/{REPOSITORY}/check-runs", body)
        try:
            self._assert_run(created, head_sha, grant_id, require_pending=True)
        except Denied:
            if isinstance(created, dict) and type(created.get("id")) is int and created["id"] > 0:
                self._finish_failure(created["id"], head_sha, grant_id)
            raise
        run_id = created["id"]
        try:
            fresh = self._evaluate(grant_payload, revalidate(), pr=pr, head_sha=head_sha)
            if (fresh["grant"]["grant_id"] != grant_id
                    or fresh["grant"]["head_sha"] != head_sha):
                self._finish_failure(run_id, head_sha, grant_id)
                deny("premerge_evidence_changed")
        except Denied:
            self._finish_failure(run_id, head_sha, grant_id)
            raise
        except Exception:
            self._finish_failure(run_id, head_sha, grant_id)
            deny("premerge_revalidation_failed")

        completed = self.client.request("PATCH", f"/repos/{REPOSITORY}/check-runs/{run_id}", {
            "name": CHECK_NAME, "status": "completed", "conclusion": "success",
            "completed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "external_id": grant_id,
            "output": {"title": "COO pre-merge admission passed",
                       "summary": "Exact PR head, signed grant, required checks and HOLD evidence revalidated."},
        })
        self._assert_run(completed, head_sha, grant_id, require_pending=False)
        if completed.get("conclusion") != "success":
            deny("check_run_completion_unverified")
        return completed

    def _evaluate(self, payload, evidence, *, pr, head_sha):
        if not isinstance(evidence, dict):
            deny("premerge_evidence_unavailable")
        if (evidence.get("repository") != REPOSITORY or evidence.get("pr") != pr
                or evidence.get("head_sha") != head_sha
                or evidence.get("base_sha") != evidence.get("trusted_base_sha")
                or evidence.get("publisher_source_sha") != evidence.get("trusted_base_sha")
                or evidence.get("changed_paths_complete") is not True):
            deny("premerge_evidence_target_or_completeness_mismatch")
        computed_uuids = compute_watched_uuids(
            evidence.get("changed_paths"), evidence.get("inventory"),
            evidence.get("release_lanes"), now=self.clock())
        if evidence.get("watched_uuids") != computed_uuids:
            deny("watched_uuids_mismatch")
        if evidence.get("security_hold") is not False:
            deny("security_hold_active_or_unknown")
        verify_hold_attestations(
            computed_uuids, evidence.get("hold_attestations"),
            self.trusted_hold_public_key, self.hold_verifier, now=self.clock())
        required_checks = verify_required_check_runs(
            evidence.get("required_contexts"), evidence.get("check_runs"), head_sha)
        key_id = payload.get("key_id") if isinstance(payload, dict) else None
        signer = self.trusted_signers.get(key_id) if isinstance(self.trusted_signers, dict) else None
        signer_identity = signer.get("identity") if isinstance(signer, dict) else None
        return evaluate(
            payload=payload, expected_repository=REPOSITORY, expected_pr=pr,
            expected_head_sha=head_sha, watched_uuids=evidence.get("watched_uuids"),
            reviewer_identity=evidence.get("reviewer_identity"),
            approved_sha=evidence.get("approved_sha"), signer_role="COO",
            signer_identity=signer_identity, now=self.clock().astimezone(timezone.utc).isoformat(),
            trusted_signers=self.trusted_signers,
            revoked_ids=evidence.get("revoked_ids", ()), required_checks=required_checks,
            security_hold=evidence.get("security_hold"),
            publisher_integration_id=PUBLISHER_APP_ID,
            expected_publisher_integration_id=PUBLISHER_APP_ID,
            publisher_source_sha=evidence.get("publisher_source_sha"),
            trusted_base_sha=evidence.get("trusted_base_sha"), pr_code_executed=False,
        )

    def _assert_run(self, run, head_sha, grant_id, *, require_pending):
        if (not isinstance(run, dict) or isinstance(run.get("id"), bool)
                or not isinstance(run.get("id"), int) or run.get("id") < 1
                or run.get("name") != CHECK_NAME or run.get("head_sha") != head_sha
                or run.get("external_id") != grant_id
                or not isinstance(run.get("app"), dict)
                or run["app"].get("id") != PUBLISHER_APP_ID):
            deny("publisher_app_identity_mismatch")
        if require_pending and run.get("status") != "in_progress":
            deny("check_run_pending_state_invalid")
        if not require_pending and run.get("status") != "completed":
            deny("check_run_completion_unverified")

    def _finish_failure(self, run_id, head_sha, grant_id):
        try:
            self.client.request("PATCH", f"/repos/{REPOSITORY}/check-runs/{run_id}", {
                "name": CHECK_NAME, "status": "completed", "conclusion": "failure",
                "completed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "external_id": grant_id,
                "output": {"title": "COO pre-merge admission denied",
                           "summary": "Fresh evidence no longer matches the signed admission."},
            })
        except Exception:
            return
