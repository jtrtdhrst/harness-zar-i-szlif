#!/usr/bin/env python3
"""Select reviewed MCP image build contexts for trusted-main GitHub Actions.

This only selects/builds OCI artifacts. It cannot authorize promotion or clear
Coolify service HOLDs. No repository path is executed as a shell command.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

from mcp_build_recipe import WORKFLOW as MCP_IMAGES_WORKFLOW, recipe_changed

# Only source-owned Dockerfiles; externally managed or unpinned images are not
# built from this repository. Keep this table deliberately explicit.
MCP_BUILD_CONTEXTS = {
    "comfy-mcp": "mcp/comfy-mcp",
    "emailens-mcp": "mcp/emailens-mcp",
    "mantic-mcp": "mcp/mantic-mcp",
    "plasmic-mcp": "mcp/plasmic-mcp",
    "playwright-mcp": "mcp/playwright-mcp",
    "hindsight-mcp": "mcp/hindsight-mcp",
    "opik-mcp": "mcp/opik-mcp",
    "supabase-mcp": "mcp/supabase-mcp",
    "ubuntu-mcp": "mcp/ubuntu-mcp",
}
# A real change to the shared build recipe (the build-and-push job of the MCP
# image workflow) must rebuild every consumer to recover or validate the
# shared path. Metadata-only workflow edits and selector edits must not: the
# ZARI-554 regression published nine unrelated images from exactly that and
# exhausted the runner disk. `mcp_build_recipe.recipe_changed` performs the
# classification from the before/after workflow text; this selector receives
# only its boolean result.
# Services whose Coolify target migrated to its native Git-backed application.
# Coolify now builds these from the same main source, so the shared OCI
# publisher has no active main-push consumer for them. They stay buildable by
# explicit workflow_dispatch (rollback recovery) and by PR validation
# (include_migrated=True), but never automatically from a main push.
# test_select_mcp_builds.py pins this set to the native_git_migrations in
# ops/release-lanes.json, so a recorded cutover cannot be omitted here again
# (Opik was, and main published a duplicate OCI image next to Coolify's build).
NATIVE_GIT_MIGRATED = frozenset({
    "comfy-mcp", "emailens-mcp", "mantic-mcp", "opik-mcp", "plasmic-mcp",
    "playwright-mcp", "supabase-mcp", "ubuntu-mcp",
})
FIRST_PUSH_PATHS = {
    "scripts/select_mcp_builds.py",
    MCP_IMAGES_WORKFLOW,
}
EXPECTED_REPOSITORY = "jtrtdhrst/harness-zar-i-szlif"


def select(changed_paths, *, event_name, manual_service="all",
           shared_recipe_changed=False, include_migrated=False):
    if event_name == "workflow_dispatch":
        if manual_service == "all":
            selected = set(MCP_BUILD_CONTEXTS)
        elif manual_service in MCP_BUILD_CONTEXTS:
            selected = {manual_service}
        else:
            raise ValueError("invalid_manually_selected_service")
    elif event_name == "push":
        changed_paths = set(changed_paths)
        if shared_recipe_changed:
            selected = set(MCP_BUILD_CONTEXTS)
        else:
            selected = {
                service for service, root in MCP_BUILD_CONTEXTS.items()
                if any(path.startswith(root + "/") for path in changed_paths)
            }
        if not include_migrated:
            selected -= NATIVE_GIT_MIGRATED
    else:
        raise ValueError("untrusted_event")
    return [{"service": service, "directory": MCP_BUILD_CONTEXTS[service],
             "dockerfile": ("Dockerfile.http" if service == "mantic-mcp" else
                            "backend/Dockerfile" if service == "opik-mcp" else "Dockerfile")}
            for service in sorted(selected)]


def _shared_recipe_changed(before, after):
    """Compare the recipe job across the exact pushed commits."""
    try:
        old = subprocess.check_output(
            ["git", "show", f"{before}:{MCP_IMAGES_WORKFLOW}"], text=True)
        new = subprocess.check_output(
            ["git", "show", f"{after}:{MCP_IMAGES_WORKFLOW}"], text=True)
    except subprocess.CalledProcessError:
        return True  # absent/unreadable history keeps the safe rebuild
    return recipe_changed(old, new)


def main():
    if (os.environ.get("GITHUB_REF") != "refs/heads/main"
            or os.environ.get("GITHUB_REPOSITORY") != EXPECTED_REPOSITORY):
        raise SystemExit("untrusted_repository_or_branch")
    event_name = os.environ["GITHUB_EVENT_NAME"]
    sha = os.environ["GITHUB_SHA"]
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if actual != sha:
        raise SystemExit("checkout_source_sha_mismatch")
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    shared_recipe_changed = False
    if event_name == "push":
        before = event.get("before", "")
        if before and before != "0" * 40:
            # Checkout uses fetch-depth: 0, so the exact event range is present.
            changed = subprocess.check_output(
                ["git", "diff", "--name-only", "--no-renames", before, sha],
                text=True).splitlines()
            if MCP_IMAGES_WORKFLOW in changed:
                shared_recipe_changed = _shared_recipe_changed(before, sha)
        else:
            changed = list(FIRST_PUSH_PATHS)  # first push: safe full build
            shared_recipe_changed = True
    else:
        changed = []
    selected = select(changed, event_name=event_name,
                      manual_service=os.environ.get("INPUT_SERVICE", "all"),
                      shared_recipe_changed=shared_recipe_changed)
    for item in selected:
        folder = Path(item["directory"])
        if not (folder / item["dockerfile"]).is_file():
            raise SystemExit("missing_dockerfile:" + item["service"])
    value = json.dumps(selected, separators=(",", ":"))
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
        f.write("matrix=" + value + "\n")
    print(json.dumps({"source_sha": sha, "selected": selected}, sort_keys=True))


if __name__ == "__main__":
    main()
