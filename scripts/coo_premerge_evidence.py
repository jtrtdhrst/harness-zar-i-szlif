#!/usr/bin/env python3
"""Trusted read-only evidence provider for the COO pre-merge publisher.

This module is executed only from protected default-branch source. It reads
the exact PR, changed paths, reviews, required check runs, the active ruleset,
the protected security-HOLD record and the revocation list through a
read-only GitHub REST client and repository files. Every input is bound to
the exact PR head; missing, stale, ambiguous or foreign evidence denies. It
never executes PR-controlled code and never writes to GitHub.
"""
import json
import urllib.parse
from datetime import datetime, timezone

import coo_premerge_publisher as publisher
from coo_premerge_grant import Denied

REPOSITORY = publisher.REPOSITORY
SHA = publisher.SHA
RULESET_ID = 27806176
HOLD_PATH = "ops/harness/release/security-hold.json"
REVOCATIONS_PATH = "scripts/coo_premerge_revocations.json"


def _deny(reason):
    raise Denied(reason)


class GitHubReadClient:
    """Narrow GET-only client limited to the publisher evidence surface."""

    def __init__(self, token, *, request=None):
        if not isinstance(token, str) or not token.strip():
            _deny("evidence_reader_token_unavailable")
        self._token = token.strip()
        self._request = request or self._http_request

    def get_json(self, path):
        parsed = urllib.parse.urlsplit(path)
        prefix = f"/repos/{REPOSITORY}"
        allowed = (
            parsed.path in (
                f"{prefix}/pulls/{{pr}}", f"{prefix}/pulls/{{pr}}/files",
                f"{prefix}/pulls/{{pr}}/reviews",
                f"{prefix}/rulesets/{RULESET_ID}",
            )
            or (parsed.path.startswith(prefix + "/commits/")
                and parsed.path.endswith("/check-runs"))
            or (parsed.path.startswith(prefix + "/contents/")
                and parsed.path.endswith("/check-runs"))
        )
        if not allowed or parsed.scheme or parsed.netloc:
            _deny("evidence_api_scope_denied")
        return self._request("GET", path)

    def _http_request(self, method, path):
        import urllib.error
        import urllib.request
        request = urllib.request.Request(
            "https://api.github.com" + path, method=method,
            headers={"Accept": "application/vnd.github+json",
                     "Authorization": "Bearer " + self._token,
                     "X-GitHub-Api-Version": "2022-11-28",
                     "User-Agent": "harness-coo-premerge-evidence"})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            _deny(f"evidence_api_http_{error.code}")
        except (OSError, TimeoutError, json.JSONDecodeError):
            _deny("evidence_api_transport_error")


def _required_contexts(ruleset):
    if not isinstance(ruleset, dict) or ruleset.get("enforcement") != "active":
        _deny("required_contexts_mismatch")
    if ruleset.get("bypass_actors"):
        _deny("required_contexts_mismatch")
    found = None
    for rule in ruleset.get("rules") or []:
        if not isinstance(rule, dict) or rule.get("type") != "required_status_checks":
            continue
        params = rule.get("parameters") or {}
        if params.get("strict_required_status_checks_policy") is not True:
            _deny("required_contexts_mismatch")
        if found is not None:
            _deny("required_contexts_mismatch")
        found = params.get("required_status_checks")
    if not isinstance(found, list) or not found:
        _deny("required_contexts_mismatch")
    contexts = []
    for item in found:
        if not isinstance(item, dict):
            _deny("required_contexts_mismatch")
        contexts.append({"context": item.get("context"),
                         "integration_id": item.get("integration_id")})
    return contexts


def _changed_paths(client, pr):
    path = f"/repos/{REPOSITORY}/pulls/{pr}/files?per_page=100"
    files = client.get_json(path)
    if not isinstance(files, list):
        _deny("changed_paths_unavailable")
    paths = []
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get("filename"), str):
            _deny("changed_paths_unavailable")
        paths.append(item["filename"])
    if not paths or len(paths) != len(set(paths)):
        _deny("changed_paths_unavailable")
    return paths


def _reviewer(client, pr, head_sha):
    path = f"/repos/{REPOSITORY}/pulls/{pr}/reviews?per_page=100"
    reviews = client.get_json(path)
    if not isinstance(reviews, list):
        _deny("independent_review_missing_or_self_authored")
    approved = [
        review for review in reviews
        if isinstance(review, dict) and review.get("state") == "APPROVED"
        and isinstance(review.get("commit_id"), str)
        and review["commit_id"] == head_sha
        and isinstance(review.get("user"), dict)
        and isinstance(review["user"].get("login"), str)
        and review["user"]["login"]
    ]
    if len(approved) != 1:
        _deny("independent_review_missing_or_self_authored")
    return approved[0]["user"]["login"]


def _check_runs(client, head_sha):
    quoted = urllib.parse.quote(publisher.CHECK_NAME, safe="")
    path = (f"/repos/{REPOSITORY}/commits/{head_sha}/check-runs"
            f"?per_page=100")
    payload = client.get_json(path)
    if not isinstance(payload, dict) or not isinstance(payload.get("check_runs"), list):
        _deny("required_checks_unavailable")
    runs = []
    for run in payload["check_runs"]:
        if not isinstance(run, dict):
            _deny("required_checks_unavailable")
        app = run.get("app") if isinstance(run.get("app"), dict) else {}
        runs.append({"name": run.get("name"), "head_sha": run.get("head_sha"),
                     "status": run.get("status"),
                     "conclusion": run.get("conclusion"),
                     "app": {"id": app.get("id")}})
    return runs


def _security_hold(read_file):
    raw = read_file(HOLD_PATH)
    try:
        record = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, AttributeError):
        _deny("security_hold_active_or_unknown")
    if not isinstance(record, dict) or record.get("active") is not False:
        _deny("security_hold_active_or_unknown")
    return False


def _revoked_ids(read_file):
    raw = read_file(REVOCATIONS_PATH)
    try:
        record = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, AttributeError):
        _deny("revocations_unavailable")
    if not isinstance(record, dict) or record.get("repository") != REPOSITORY:
        _deny("revocations_unavailable")
    revoked = record.get("revoked_grant_ids")
    if (not isinstance(revoked, list)
            or not all(isinstance(item, str) and item for item in revoked)
            or len(revoked) != len(set(revoked))):
        _deny("revocations_unavailable")
    return revoked


class GitHubEvidenceProvider:
    """Build exact-head evidence from trusted GitHub reads and repo files.

    ``grant_loader`` is a code-supplied callable returning the signed COO
    grant payload for the exact target, or ``None`` when no grant exists.
    It is never resolved from the workflow event or PR data.
    """

    def __init__(self, client, *, read_file, inventory_loader, lanes_loader,
                 grant_loader, clock=None):
        self._client = client
        self._read_file = read_file
        self._inventory_loader = inventory_loader
        self._lanes_loader = lanes_loader
        self._grant_loader = grant_loader
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def __call__(self, target):
        if not isinstance(target, dict):
            _deny("premerge_evidence_unavailable")
        pr = target.get("pr")
        head_sha = target.get("head_sha")
        if (isinstance(pr, bool) or not isinstance(pr, int) or pr < 1
                or not isinstance(head_sha, str) or not SHA.fullmatch(head_sha)):
            _deny("premerge_evidence_unavailable")

        pr_path = f"/repos/{REPOSITORY}/pulls/{pr}"
        pull = self._client.get_json(pr_path)
        if not isinstance(pull, dict) or pull.get("state") != "open":
            _deny("premerge_evidence_target_or_completeness_mismatch")
        head = pull.get("head") if isinstance(pull.get("head"), dict) else {}
        base = pull.get("base") if isinstance(pull.get("base"), dict) else {}
        head_repo = head.get("repo") if isinstance(head.get("repo"), dict) else {}
        if (head.get("sha") != head_sha or base.get("ref") != "main"
                or head_repo.get("full_name") != REPOSITORY
                or not isinstance(base.get("sha"), str)
                or not SHA.fullmatch(base["sha"])):
            _deny("premerge_evidence_target_or_completeness_mismatch")

        changed_paths = _changed_paths(self._client, pr)
        reviewer_identity = _reviewer(self._client, pr, head_sha)
        check_runs = _check_runs(self._client, head_sha)
        contexts = _required_contexts(self._client.get_json(
            f"/repos/{REPOSITORY}/rulesets/{RULESET_ID}"))
        security_hold = _security_hold(self._read_file)
        revoked_ids = _revoked_ids(self._read_file)
        inventory = self._inventory_loader()
        release_lanes = self._lanes_loader()
        watched = publisher.compute_watched_uuids(
            changed_paths, inventory, release_lanes, now=self._clock())
        grant_payload = self._grant_loader(target)
        if not isinstance(grant_payload, dict):
            _deny("premerge_evidence_unavailable")
        return {
            "repository": REPOSITORY, "pr": pr, "head_sha": head_sha,
            "base_sha": base["sha"], "changed_paths_complete": True,
            "changed_paths": changed_paths, "inventory": inventory,
            "release_lanes": release_lanes, "watched_uuids": watched,
            "reviewer_identity": reviewer_identity, "approved_sha": head_sha,
            "required_contexts": contexts, "check_runs": check_runs,
            "security_hold": security_hold, "revoked_ids": revoked_ids,
            "grant_payload": grant_payload,
        }
