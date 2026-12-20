#!/usr/bin/env python3
"""Reject an apparent PR approval that is not fresh for the exact current head.

GitHub's native required-review rule counts approvals, but it does not compare
the review submission time with the head commit timestamp. GitHub also
reassociates an earlier review's ``commit_id`` with a newer head when the branch
is updated, so ``review.commit_id == head`` alone can accept an approval that
predates the head (demonstrated on Harness PR #389: review submitted 16:53:15Z
for ``c1786ecd`` while final head ``959d4e88`` was committed 16:58:13Z).

This module reads the provider records (PR, exact head commit, reviews) with a
read-only GitHub token and fails closed when an apparent approval:

* has a ``commit_id`` other than the current head,
* was submitted before the current head commit,
* names a different commit SHA in its body, or
* has no trustworthy submission timestamp.

Dismissed reviews and later ``CHANGES_REQUESTED`` reviews supersede an earlier
approval for the same author, matching GitHub's review-decision semantics.

When no apparent approval exists this check passes: the native required-review
rule still blocks the merge, and failing here would deadlock a reviewer who
waits for a green baseline before reviewing. It never writes to GitHub.

A ``pull_request`` push has already invalidated the previous approval: the
repository ruleset dismisses stale approvals and requires approval of the most
recent reviewable push. The authoritative freshness decision for a head is
therefore the ``pull_request_review`` event that follows a new review.
``defer_stale=True`` is used only for push events: an apparent approval that
does not cover the head is reported as deferred instead of failing, so the
required baseline does not leave an obsolete failed check that can block the
protected merge after the review run succeeds. Deferral never accepts the
approval - malformed input, an unavailable head timestamp and every
review-event decision stay fail-closed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

DECISIVE_STATES = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})
_SHA_TOKEN = re.compile(r"(?<![0-9A-Za-z])([0-9a-f]{7,40})(?![0-9A-Za-z])")
_FULL_SHA = re.compile(r"[0-9a-f]{40}")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


def parse_timestamp(value):
    """Return an aware UTC datetime for a GitHub ISO-8601 timestamp, else None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def sha_tokens(body):
    """Extract commit-shaped tokens from review prose.

    Short all-digit tokens are excluded because run, job and comment ids look
    like short SHAs in GitHub prose.
    """
    tokens = []
    for match in _SHA_TOKEN.finditer(body if isinstance(body, str) else ""):
        token = match.group(1).lower()
        if len(token) < 40 and not re.search(r"[a-f]", token):
            continue
        tokens.append(token)
    return tokens


def names_head(body, head_sha):
    """True when the body makes no SHA claim or names the current head."""
    tokens = sha_tokens(body)
    return not tokens or any(head_sha.startswith(token) for token in tokens)


def effective_reviews(reviews):
    """Return the latest decisive review per author.

    ``COMMENTED`` and ``PENDING`` reviews do not change an author's effective
    state; a later ``CHANGES_REQUESTED`` or ``DISMISSED`` supersedes an earlier
    approval, as it does for GitHub's review decision.
    """
    latest = {}
    for review in reviews:
        if not isinstance(review, dict):
            continue
        user = review.get("user")
        login = user.get("login") if isinstance(user, dict) else None
        state = review.get("state")
        if not isinstance(login, str) or not login or state not in DECISIVE_STATES:
            continue
        submitted = parse_timestamp(review.get("submitted_at"))
        review_id = review.get("id")
        order = (submitted or datetime.min.replace(tzinfo=timezone.utc),
                 review_id if isinstance(review_id, int) else 0)
        if login not in latest or order >= latest[login][0]:
            latest[login] = (order, review)
    return [item[1] for item in latest.values()]


def evaluate(*, head_sha, head_committed_at, reviews, defer_stale=False):
    """Return a fail-closed decision for the apparent approvals on ``head_sha``.

    ``defer_stale`` is only for a ``pull_request`` push: an apparent approval
    that does not cover this head is reported but not failed, because the
    native rules own the pre-review state and the next review event decides.
    It must be the literal ``True``; any other value keeps strict behavior.
    """
    if (not isinstance(head_sha, str) or not _FULL_SHA.fullmatch(head_sha.lower())
            or not isinstance(reviews, list)):
        return {"ok": False, "reason": "malformed_input", "head_sha": head_sha}
    head_sha = head_sha.lower()
    head_time = parse_timestamp(head_committed_at)
    if head_time is None:
        return {"ok": False, "reason": "head_commit_timestamp_unavailable",
                "head_sha": head_sha}

    approvals = [review for review in effective_reviews(reviews)
                 if review.get("state") == "APPROVED"]
    if not approvals:
        return {"ok": True,
                "reason": "no_apparent_approval_native_required_review_pending",
                "head_sha": head_sha}

    findings = []
    for review in approvals:
        commit_id = review.get("commit_id")
        submitted = parse_timestamp(review.get("submitted_at"))
        if not isinstance(commit_id, str) or commit_id.lower() != head_sha:
            reason = "approval_commit_mismatch"
        elif submitted is None:
            reason = "approval_submitted_at_unavailable"
        elif submitted < head_time:
            reason = "approval_predates_head"
        elif not names_head(review.get("body"), head_sha):
            reason = "approval_names_other_sha"
        else:
            reason = None
        findings.append({"id": review.get("id"), "reason": reason})
        if reason is None:
            return {"ok": True, "reason": "fresh_exact_head_approval",
                    "head_sha": head_sha, "approvals": findings}
    if defer_stale is True:
        return {"ok": True,
                "reason": "deferred_apparent_approval_until_review_event",
                "head_sha": head_sha, "approvals": findings}
    return {"ok": False, "reason": findings[0]["reason"], "head_sha": head_sha,
            "approvals": findings}


def _http_get_json(token, path):
    request = urllib.request.Request(
        "https://api.github.com" + path,
        headers={"Accept": "application/vnd.github+json",
                 "Authorization": "Bearer " + token,
                 "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "harness-pr-review-freshness"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def load_evidence(repository, pull_request, token, *, request=None):
    """Read the live PR head, its commit timestamp and every review page."""
    request = request or (lambda path: _http_get_json(token, path))
    pull = request(f"/repos/{repository}/pulls/{pull_request}")
    if (not isinstance(pull, dict) or not isinstance(pull.get("head"), dict)
            or not isinstance(pull["head"].get("sha"), str)):
        raise RuntimeError("pull_request_head_unavailable")
    head_sha = pull["head"]["sha"]
    commit = request(f"/repos/{repository}/commits/{head_sha}")
    committed_at = None
    if isinstance(commit, dict):
        detail = commit.get("commit")
        committer = detail.get("committer") if isinstance(detail, dict) else None
        if isinstance(committer, dict):
            committed_at = committer.get("date")
    if parse_timestamp(committed_at) is None:
        raise RuntimeError("head_commit_timestamp_unavailable")

    reviews = []
    for page in range(1, 21):
        batch = request(
            f"/repos/{repository}/pulls/{pull_request}/reviews"
            f"?per_page=100&page={page}")
        if not isinstance(batch, list):
            raise RuntimeError("reviews_unavailable")
        reviews.extend(batch)
        if len(batch) < 100:
            return head_sha, committed_at, reviews
    raise RuntimeError("reviews_pagination_unbounded")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--pull-request", required=True, type=int)
    parser.add_argument("--token-env", default="GITHUB_TOKEN")
    parser.add_argument(
        "--defer-stale", action="store_true",
        help="pull_request push only: report an apparent stale/mismatched "
             "approval without failing; review events stay strict")
    args = parser.parse_args(argv)
    if not _REPOSITORY.fullmatch(args.repository) or args.pull_request < 1:
        print("FAIL: invalid repository or pull request", file=sys.stderr)
        return 2
    token = os.environ.get(args.token_env, "")
    if not token:
        print(f"FAIL: {args.token_env} is unavailable", file=sys.stderr)
        return 2
    try:
        head_sha, committed_at, reviews = load_evidence(
            args.repository, args.pull_request, token)
    except (RuntimeError, urllib.error.URLError, OSError, ValueError) as error:
        print(f"FAIL: evidence_unavailable: {error}", file=sys.stderr)
        return 1
    result = evaluate(head_sha=head_sha, head_committed_at=committed_at,
                      reviews=reviews, defer_stale=args.defer_stale is True)
    print(json.dumps(result, sort_keys=True))
    if result["ok"]:
        print(f"PASS: {result['reason']}")
        return 0
    print(f"FAIL: {result['reason']}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
