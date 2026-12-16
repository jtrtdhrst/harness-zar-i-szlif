#!/usr/bin/env python3
"""Reuse an exact-head source build when a review event reruns PR baseline.

A ``pull_request_review`` event reruns the full ``PR baseline`` job for the
same unchanged PR head, including every changed-root Docker build. A completed
successful ``PR baseline`` check at that exact head, emitted by the shared
GitHub Actions App from the trusted gate workflow on a normal pull_request
event, is native read-only evidence that the source build already passed.

This module only decides whether the Docker build step can be skipped. It
never authorizes a merge, never replaces the current-head approval freshness
check, and never trusts a check from another head, provider, repository or
run. It fails closed: missing, malformed, failed, in-progress, foreign or stale
evidence (the base branch advanced after the build) returns ``reuse=false`` so
the full build runs.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request

from pr_review_freshness import parse_timestamp

REPOSITORY = "jtrtdhrst/harness-zar-i-szlif"
CHECK_NAME = "PR baseline"
ACTIONS_APP_ID = 15368
WORKFLOW_PATH = ".github/workflows/pr-merge-gate.yml"
_SHA = re.compile(r"[a-f0-9]{40}\Z")
_DETAILS = re.compile(
    r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/actions/runs/([1-9][0-9]*)/job/[1-9][0-9]*\Z")


def parse_details_run_id(value, repository=REPOSITORY):
    """Return the Actions run id from one exact job details URL, else None."""
    if not isinstance(value, str):
        return None
    match = _DETAILS.fullmatch(value)
    if not match or match.group(1) != repository:
        return None
    return int(match.group(2))


def candidate_runs(check_runs, *, head_sha, current_run_id, repository=REPOSITORY):
    """Return exact-head successful baseline checks from other runs."""
    if (not isinstance(check_runs, list) or not isinstance(head_sha, str)
            or not _SHA.fullmatch(head_sha)):
        return []
    rows = []
    for run in check_runs:
        if not isinstance(run, dict):
            continue
        if run.get("name") != CHECK_NAME or run.get("head_sha") != head_sha:
            continue
        if run.get("status") != "completed" or run.get("conclusion") != "success":
            continue
        app = run.get("app")
        if not isinstance(app, dict) or app.get("id") != ACTIONS_APP_ID:
            continue
        run_id = parse_details_run_id(run.get("details_url"), repository)
        if run_id is None or run_id == current_run_id:
            continue
        rows.append({"run_id": run_id, "completed_at": run.get("completed_at")})
    return sorted(rows, key=lambda row: row["run_id"], reverse=True)


def evaluate_source_run(run, *, head_sha, pr_number, completed_at,
                        base_committed_at, repository=REPOSITORY):
    """Return ``(ok, reason)`` for one candidate Actions run record."""
    if not isinstance(run, dict):
        return False, "source_run_unavailable"
    run_id = run.get("id")
    if isinstance(run_id, bool) or not isinstance(run_id, int) or run_id < 1:
        return False, "source_run_id_invalid"
    path = str(run.get("path", "")).split("@", 1)[0]
    if path != WORKFLOW_PATH:
        return False, "source_run_workflow_mismatch"
    if run.get("event") != "pull_request":
        return False, "source_run_event_untrusted"
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        return False, "source_run_not_successful"
    run_repo = run.get("repository")
    head_repo = run.get("head_repository")
    if (not isinstance(run_repo, dict) or run_repo.get("full_name") != repository
            or not isinstance(head_repo, dict)
            or head_repo.get("full_name") != repository):
        return False, "source_run_repository_mismatch"
    if run.get("head_sha") != head_sha:
        return False, "source_run_head_mismatch"
    pull_requests = run.get("pull_requests")
    if not isinstance(pull_requests, list) or len(pull_requests) != 1:
        return False, "source_run_pr_ambiguous"
    pull = pull_requests[0]
    if not isinstance(pull, dict) or pull.get("number") != pr_number:
        return False, "source_run_pr_mismatch"
    base = pull.get("base")
    head = pull.get("head")
    if (not isinstance(base, dict) or base.get("ref") != "main"
            or not isinstance(base.get("repo"), dict)
            or base["repo"].get("full_name") != repository
            or not isinstance(head, dict) or head.get("sha") != head_sha
            or not isinstance(head.get("repo"), dict)
            or head["repo"].get("full_name") != repository):
        return False, "source_run_pr_mismatch"
    built_at = parse_timestamp(completed_at)
    base_at = parse_timestamp(base_committed_at)
    if built_at is None or base_at is None:
        return False, "staleness_evidence_unavailable"
    if base_at > built_at:
        return False, "base_advanced_after_source_build"
    return True, "exact_head_source_build_success"


def decide(candidates, source_runs, *, head_sha, pr_number, base_committed_at,
           repository=REPOSITORY):
    """Return the reuse decision from bounded, already-fetched evidence."""
    if not isinstance(candidates, list) or not isinstance(source_runs, dict):
        return {"reuse": False, "reason": "evidence_unavailable"}
    reasons = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        run_id = candidate.get("run_id")
        ok, reason = evaluate_source_run(
            source_runs.get(run_id), head_sha=head_sha, pr_number=pr_number,
            completed_at=candidate.get("completed_at"),
            base_committed_at=base_committed_at, repository=repository)
        if ok:
            return {"reuse": True, "source_run_id": run_id, "reason": reason}
        reasons.append(reason)
    return {"reuse": False,
            "reason": reasons[0] if reasons else "no_exact_head_success"}


def _http_get_json(token, path):
    request = urllib.request.Request(
        "https://api.github.com" + path,
        headers={"Accept": "application/vnd.github+json",
                 "Authorization": "Bearer " + token,
                 "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "harness-pr-baseline-reuse"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def _check_runs(request, repository, head_sha):
    collected = []
    for page in range(1, 11):
        payload = request(f"/repos/{repository}/commits/{head_sha}/check-runs"
                          f"?filter=all&per_page=100&page={page}")
        if (not isinstance(payload, dict)
                or not isinstance(payload.get("check_runs"), list)):
            raise RuntimeError("check_runs_unavailable")
        collected.extend(payload["check_runs"])
        if len(payload["check_runs"]) < 100:
            return collected
    raise RuntimeError("check_runs_pagination_unbounded")


def _base_committed_at(request, repository, base_sha):
    commit = request(f"/repos/{repository}/commits/{base_sha}")
    detail = commit.get("commit") if isinstance(commit, dict) else None
    committer = detail.get("committer") if isinstance(detail, dict) else None
    return committer.get("date") if isinstance(committer, dict) else None


def load_decision(*, repository, event, run_id, token, request=None):
    """Read native evidence and return the decision; never raises for API gaps."""
    request = request or (lambda path: _http_get_json(token, path))
    try:
        pull = event.get("pull_request") if isinstance(event, dict) else None
        if not isinstance(pull, dict):
            return {"reuse": False, "reason": "pull_request_unavailable"}
        head = pull.get("head")
        base = pull.get("base")
        number = pull.get("number")
        if (not isinstance(head, dict) or not isinstance(head.get("sha"), str)
                or not _SHA.fullmatch(head["sha"])
                or not isinstance(base, dict) or not isinstance(base.get("sha"), str)
                or not _SHA.fullmatch(base["sha"])
                or isinstance(number, bool) or not isinstance(number, int) or number < 1):
            return {"reuse": False, "reason": "pull_request_unavailable"}
        check_runs = _check_runs(request, repository, head["sha"])
        candidates = candidate_runs(check_runs, head_sha=head["sha"],
                                    current_run_id=run_id, repository=repository)
        if not candidates:
            return {"reuse": False, "reason": "no_exact_head_success"}
        base_committed_at = _base_committed_at(request, repository, base["sha"])
        source_runs = {}
        for candidate in candidates[:5]:
            source_runs[candidate["run_id"]] = request(
                f"/repos/{repository}/actions/runs/{candidate['run_id']}")
        return decide(candidates[:5], source_runs, head_sha=head["sha"],
                      pr_number=number, base_committed_at=base_committed_at,
                      repository=repository)
    except (RuntimeError, urllib.error.URLError, OSError, ValueError, KeyError) as error:
        return {"reuse": False, "reason": "evidence_error:" + type(error).__name__}


def main(argv=None):
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    output = {"reuse": "false", "reason": "event_not_review"}
    if event_name == "pull_request_review":
        try:
            event = json.loads(
                Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        except (OSError, KeyError, json.JSONDecodeError):
            event = None
        token = os.environ.get("GITHUB_TOKEN", "")
        run_id = os.environ.get("GITHUB_RUN_ID", "")
        if not token or not run_id.isdigit() or event is None:
            output = {"reuse": "false", "reason": "evidence_unavailable"}
        else:
            decision = load_decision(
                repository=os.environ.get("GITHUB_REPOSITORY", REPOSITORY),
                event=event, run_id=int(run_id), token=token)
            output = {"reuse": "true" if decision["reuse"] else "false",
                      "reason": decision["reason"]}
            if decision.get("source_run_id") is not None:
                output["source_run_id"] = str(decision["source_run_id"])
    print(json.dumps(output, sort_keys=True))
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
        for key, value in output.items():
            handle.write(f"{key}={value}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
