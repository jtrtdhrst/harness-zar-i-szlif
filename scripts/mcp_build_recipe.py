"""Classify MCP image workflow edits as recipe versus metadata.

`mcp-images-ghcr.yml` mixes trigger metadata (paths, dispatch options,
comments) with the shared OCI build recipe (the `build-and-push` job: runner,
Buildah auth, push targets, digest evidence and attestation). Only a real
recipe change must republish every source-owned MCP image; a metadata-only or
selector-only change must not, because the observed ZARI-554 regression
launched nine unrelated publications from such an edit and exhausted the
self-hosted runner disk.

This module extracts exactly that recipe job and hashes it. It never calls
Docker, GitHub or Coolify.
"""
import hashlib
import re

WORKFLOW = ".github/workflows/mcp-images-ghcr.yml"
RECIPE_JOB = "build-and-push"


def recipe_job(workflow_text, job_id=RECIPE_JOB):
    """Return the exact YAML stanza of one job, independent of key order."""
    if not isinstance(workflow_text, str) or not workflow_text:
        raise ValueError("workflow_unavailable")
    text = "\n" + workflow_text
    if "\njobs:\n" not in text:
        raise ValueError("jobs_unavailable")
    body = text.split("\njobs:\n", 1)[1]
    match = re.search(
        rf"(?ms)^  {re.escape(job_id)}:\n(.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)", body)
    if not match:
        raise ValueError("recipe_job_unavailable:" + job_id)
    return "  " + job_id + ":\n" + match.group(1)


def recipe_digest(workflow_text, job_id=RECIPE_JOB):
    """SHA-256 of the shared build recipe, excluding all workflow metadata."""
    return hashlib.sha256(
        recipe_job(workflow_text, job_id).encode("utf-8")).hexdigest()


def recipe_changed(before, after, job_id=RECIPE_JOB):
    """True only when both readable recipes exist and differ.

    A missing or unreadable side is treated as changed so callers keep the
    safe full-rebuild direction when evidence is absent.
    """
    if not isinstance(before, str) or not isinstance(after, str):
        return True
    try:
        return recipe_digest(before, job_id) != recipe_digest(after, job_id)
    except ValueError:
        return True
