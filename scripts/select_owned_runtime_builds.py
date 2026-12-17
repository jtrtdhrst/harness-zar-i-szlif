#!/usr/bin/env python3
"""Select only the source-ready Harness runtime images still published as OCI.

Publication of a digest is never authorization to deploy or clear HOLD.

Metadata is not a build input. A workflow (trigger, name, comments, selector or
other jobs), selector, test, documentation or inventory edit alone publishes
nothing: an image is selected only from an affected source root (deletions and
renames included), a changed root/Dockerfile inventory mapping, or a changed
shared publish recipe. Missing comparison evidence keeps the safe full-rebuild
direction.
"""
import json
import os
from pathlib import Path
import re
import subprocess

from mcp_build_recipe import recipe_changed

REPOSITORY = "jtrtdhrst/harness-zar-i-szlif"
WORKFLOW = ".github/workflows/owned-runtime-images-ghcr.yml"
INVENTORY = "ops/service-build-roots.json"
PUBLISH_JOB = "publish"
# Top-level workflow settings that can change how the publish job runs.
# Trigger metadata (`on:`), the workflow name, comments and the select or
# source-regression jobs are deliberately excluded as metadata.
PUBLISH_SETTINGS = ("concurrency", "defaults", "env", "permissions")
# First push or an unreadable base commit: no comparison evidence exists, so
# keep the safe full-rebuild direction.
FIRST_PUSH_PATHS = {WORKFLOW, INVENTORY}

# Git-backed Coolify applications build natively from their watched Git root.
# They are deliberately NOT OCI-published here: the former
# harness-github-ops-mcp / harness-multica-mcp publications had no live image
# consumer (harness_native_delivery only promotes service kinds, and these are
# applications). Their per-service PR tests and historic rollback pins stay.
NATIVE_GIT_APPS = {
    "github-ops-mcp": "mcp/github-mcp",
    "multica-mcp": "mcp/multica-mcp",
}
SERVICE_ROOTS = {
    "hermes-gateway": ("integrations/hermes-paperclip/gateway",
                       "integrations/hermes-paperclip/gateway/Dockerfile"),
    "repowise-deployment-publisher-staging": (
        "ops/repowise", "ops/repowise/Dockerfile.publisher"),
}


def _source_changed(paths, root):
    """True for a non-documentation path inside one exact source root."""
    return any(path.startswith(root + "/")
               and not path.lower().endswith((".md", ".markdown"))
               for path in paths)


def _without_comment_lines(text):
    """Drop comment-only lines: YAML/shell comments are never build inputs."""
    return "\n".join(line for line in text.splitlines()
                    if not line.lstrip().startswith("#"))


_TOP_LEVEL_KEY = re.compile(r"""^["']?([A-Za-z0-9_-]+)["']?\s*:\s*(.*)$""")
_EXPLICIT_KEY = re.compile(r"^\?\s*(.*)$")


def _inline_value(remainder):
    """Strip a trailing YAML comment while keeping quoted/flow content."""
    quote = None
    for index, character in enumerate(remainder):
        if quote:
            if character == quote:
                quote = None
        elif character in "\"'":
            quote = character
        elif character == "#" and (index == 0 or remainder[index - 1].isspace()):
            return remainder[:index].rstrip()
    return remainder.strip()


def _top_level_publish_settings(workflow_text):
    """Return every top-level publish setting in any YAML shape.

    Block values, inline scalars, flow mappings and a key line with an inline
    comment are all kept. A duplicate key or an unattributable explicit key
    raises so the caller fails closed instead of silently ignoring a setting.
    """
    if not isinstance(workflow_text, str) or not workflow_text:
        raise ValueError("workflow_unavailable")
    header = ("\n" + workflow_text).split("\njobs:\n", 1)[0]
    settings = {key: None for key in PUBLISH_SETTINGS}
    current = None
    for line in header.splitlines():
        if line.startswith((" ", "\t")):
            if current is not None:
                settings[current].append(line)
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _TOP_LEVEL_KEY.match(line)
        if match:
            key, remainder = match.group(1), match.group(2)
            if key in settings:
                if settings[key] is not None:
                    raise ValueError("duplicate_publish_setting:" + key)
                settings[key] = [_inline_value(remainder)]
                current = key
            else:
                current = None
            continue
        # An explicit or otherwise exotic top-level key we cannot attribute
        # must not silently hide a publish setting.
        explicit = _EXPLICIT_KEY.match(stripped)
        candidate = explicit.group(1) if explicit else stripped
        if stripped.startswith("<<"):
            # A merge key can inject settings from an anchor we do not resolve.
            raise ValueError("unrecognized_publish_setting")
        if any(re.search(rf"(?<![\w-]){re.escape(key)}(?![\w-])", candidate)
               for key in PUBLISH_SETTINGS):
            raise ValueError("unrecognized_publish_setting")
        if current is not None:
            settings[current].append(line)
    return {key: None if value is None else tuple(value)
            for key, value in settings.items()}


def publish_recipe_changed(before, after):
    """True only when both readable publish recipes exist and differ.

    The shared publish recipe is the `publish` job plus every top-level setting
    that can change how it runs. Comments are metadata on both sides. Missing
    or unreadable evidence stays on the safe full-rebuild side.
    """
    if not isinstance(before, str) or not isinstance(after, str):
        return True
    before, after = _without_comment_lines(before), _without_comment_lines(after)
    try:
        if _top_level_publish_settings(before) != _top_level_publish_settings(after):
            return True
    except ValueError:
        return True
    return recipe_changed(before, after, job_id=PUBLISH_JOB)


def _mapping(document):
    return {
        row["id"]: (row["source_root"], row["build_dockerfile"])
        for row in json.loads(document)["resources"]
    }


def inventory_mapping_changes(before, after):
    """Owned services whose source root or Dockerfile mapping changed.

    ``None`` means the comparison evidence is missing or unreadable and the
    caller must fail closed. Metadata-only inventory edits return an empty set.
    """
    if not isinstance(before, str) or not isinstance(after, str):
        return None
    try:
        old, new = _mapping(before), _mapping(after)
    except (KeyError, TypeError, ValueError):
        return None
    return {name for name in SERVICE_ROOTS if old.get(name) != new.get(name)}


def _git_show(revision, path):
    try:
        return subprocess.check_output(
            ["git", "show", f"{revision}:{path}"],
            text=True, stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        return None


def _working_tree(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return None


def changed_paths(before, after):
    """Paths changed between two commits; no evidence means full rebuild."""
    if not before or before == "0" * 40:
        return sorted(FIRST_PUSH_PATHS)
    try:
        return subprocess.check_output(
            ["git", "diff", "--name-only", "--no-renames", before, after],
            text=True, stderr=subprocess.DEVNULL).splitlines()
    except subprocess.CalledProcessError:
        return sorted(FIRST_PUSH_PATHS)


def comparison_evidence(before, paths):
    """Resolve (publish recipe changed, inventory services changed) for a push.

    Both values are ``None`` when the exact base or a compared file cannot be
    read, which keeps ``select`` on the full-rebuild side.
    """
    paths = set(paths)
    shared_recipe_changed = inventory_services_changed = None
    if WORKFLOW in paths:
        shared_recipe_changed = publish_recipe_changed(
            _git_show(before, WORKFLOW), _working_tree(WORKFLOW))
    if INVENTORY in paths:
        inventory_services_changed = inventory_mapping_changes(
            _git_show(before, INVENTORY), _working_tree(INVENTORY))
    return shared_recipe_changed, inventory_services_changed


def select(paths, *, event_name, service="all", shared_recipe_changed=None,
           inventory_services_changed=None):
    """Select owned runtime images from changed paths and comparison evidence.

    ``shared_recipe_changed=None`` or ``inventory_services_changed=None``
    means the comparison evidence is missing: keep the safe full rebuild.
    """
    if event_name == "workflow_dispatch":
        if service == "all":
            selected = set(SERVICE_ROOTS)
        elif service in SERVICE_ROOTS:
            selected = {service}
        else:
            raise ValueError("invalid_owned_runtime_service")
    elif event_name == "push":
        paths = set(paths)
        # Markdown updates are knowledge-only: the directory is also an OCI
        # build context, but documentation bytes are not runtime inputs.
        # A mixed source + docs push still selects the changed source root.
        selected = {
            name for name, (root, _) in SERVICE_ROOTS.items()
            if _source_changed(paths, root)
        }
        if WORKFLOW in paths and (shared_recipe_changed is None
                                  or shared_recipe_changed):
            selected.update(SERVICE_ROOTS)
        if INVENTORY in paths:
            if inventory_services_changed is None:
                selected.update(SERVICE_ROOTS)
            elif not set(inventory_services_changed) <= set(SERVICE_ROOTS):
                raise ValueError("invalid_inventory_service")
            else:
                selected.update(inventory_services_changed)
    else:
        raise ValueError("untrusted_event")
    return [
        {"service": name, "directory": SERVICE_ROOTS[name][0],
         "dockerfile": SERVICE_ROOTS[name][1]}
        for name in sorted(selected)
    ]


def pr_source_targets(paths, *, shared_recipe_changed=None,
                      inventory_services_changed=None):
    """Per-service PR source-test flags for this workflow.

    Metadata-only workflow or inventory edits run neither the Hermes gateway
    build nor the Multica protocol test. Hermes follows its own source root,
    the shared publish recipe and its inventory mapping; Multica is a native
    Git application outside this OCI workflow, so only its own source root
    counts. Missing comparison evidence keeps the Hermes build (fail closed).
    """
    paths = set(paths)
    hermes = _source_changed(paths, SERVICE_ROOTS["hermes-gateway"][0])
    multica = _source_changed(paths, NATIVE_GIT_APPS["multica-mcp"])
    if WORKFLOW in paths and (shared_recipe_changed is None
                              or shared_recipe_changed):
        hermes = True
    if INVENTORY in paths and (
            inventory_services_changed is None
            or "hermes-gateway" in inventory_services_changed):
        hermes = True
    return {"hermes": hermes, "multica": multica}


def main():
    if (os.environ.get("GITHUB_REPOSITORY") != REPOSITORY or
            os.environ.get("GITHUB_REF") != "refs/heads/main"):
        raise SystemExit("untrusted_repository_or_ref")
    sha = os.environ["GITHUB_SHA"]
    if len(sha) != 40 or any(x not in "0123456789abcdef" for x in sha):
        raise SystemExit("invalid_source_sha")
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if actual != sha:
        raise SystemExit("source_sha_mismatch")
    event_name = os.environ["GITHUB_EVENT_NAME"]
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    shared_recipe_changed = inventory_services_changed = None
    if event_name == "push":
        before = event.get("before", "")
        changed = changed_paths(before, sha)
        shared_recipe_changed, inventory_services_changed = comparison_evidence(
            before, changed)
    else:
        changed = []
    selected = select(changed, event_name=event_name,
                      service=os.environ.get("INPUT_SERVICE", "all"),
                      shared_recipe_changed=shared_recipe_changed,
                      inventory_services_changed=inventory_services_changed)
    root = Path.cwd().resolve()
    for item in selected:
        folder = (root / item["directory"]).resolve()
        dockerfile = (root / item["dockerfile"]).resolve()
        if not (folder.is_dir() and dockerfile.is_file() and
                folder != root and folder.is_relative_to(root) and
                dockerfile.is_relative_to(folder)):
            raise SystemExit("invalid_owned_build_context:" + item["service"])
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
        f.write("matrix=" + json.dumps(selected, separators=(",", ":")) + "\n")
    print(json.dumps({"source_sha": sha, "selected": selected}, sort_keys=True))


if __name__ == "__main__":
    main()
