"""Classify MCP and owned-runtime workflow edits as recipe versus metadata.

Both image workflows mix trigger metadata (paths, dispatch options, comments,
workflow name) with a shared publish job and top-level settings that change how
that job builds and pushes. Only a real build-input change may republish every
image; metadata-only or selector-only edits must not. The observed ZARI-554
regression launched nine unrelated MCP publications from such an edit and
exhausted the self-hosted runner disk, and ZARI-560 republished both owned
runtime images from a metadata-only change.

This module is the single bounded comparison for both lanes. It loads the
workflow semantically with the repository-pinned PyYAML==6.0.3 and compares the
exact job plus every other top-level setting. Anchors, aliases, merge keys,
multiline flow collections and block scalars are resolved by the parser instead
of fragile line matching. It never calls Docker, GitHub or Coolify.
"""
import yaml

WORKFLOW = ".github/workflows/mcp-images-ghcr.yml"
RECIPE_JOB = "build-and-push"
# Trigger and display metadata: never a build input.
METADATA_KEYS = ("name", "on", "run-name")


def _workflow_inputs(workflow_text, job_id):
    """Return the normalized build-affecting view of one workflow."""
    if not isinstance(workflow_text, str) or not workflow_text.strip():
        raise ValueError("workflow_unavailable")
    try:
        document = yaml.safe_load(workflow_text)
    except yaml.YAMLError as error:
        raise ValueError("workflow_unavailable") from error
    if not isinstance(document, dict):
        raise ValueError("workflow_unavailable")
    jobs = document.get("jobs")
    if not isinstance(jobs, dict) or job_id not in jobs:
        raise ValueError("recipe_job_unavailable:" + job_id)
    settings = {
        key: value for key, value in document.items()
        # PyYAML follows YAML 1.1, where the bare `on` key loads as True.
        # `jobs` is excluded because only the selected job is compared.
        if key not in METADATA_KEYS and key != "jobs" and key is not True
    }
    return settings, jobs[job_id]


def recipe_changed(before, after, job_id=RECIPE_JOB):
    """True only when both readable workflows exist and their build input differs.

    The build input is the exact job plus every other top-level setting that
    can affect its execution. Trigger/display metadata, comments, key order and
    formatting do not count; resolved anchors, aliases, merge keys, multiline
    flow and block scalar content do. A missing or unreadable side is treated
    as changed so callers keep the safe full-rebuild direction.
    """
    if not isinstance(before, str) or not isinstance(after, str):
        return True
    try:
        return _workflow_inputs(before, job_id) != _workflow_inputs(after, job_id)
    except ValueError:
        return True
