import json
import os
from pathlib import Path
import subprocess
from mcp_build_recipe import recipe_changed
REPOSITORY = "jtrtdhrst/harness-zar-i-szlif"
WORKFLOW = ".github/workflows/owned-runtime-images-ghcr.yml"
INVENTORY = "ops/service-build-roots.json"
PUBLISH_JOB = "publish"
FIRST_PUSH_PATHS = {WORKFLOW, INVENTORY}
NATIVE_GIT_APPS = {"github-ops-mcp": "mcp/github-mcp", "multica-mcp": "mcp/multica-mcp"}
SERVICE_ROOTS = {"hermes-gateway": ("integrations/hermes-paperclip/gateway", "integrations/hermes-paperclip/gateway/Dockerfile")}
PUSH_PUBLISH_EXCLUDED = {"hermes-gateway": "native Coolify Git application with no configured OCI consumer"}
def _source_changed(paths, root):
    return any(path.startswith(root + "/") and not path.lower().endswith((".md", ".markdown")) for path in paths)
def publish_recipe_changed(before, after):
    return recipe_changed(before, after, job_id=PUBLISH_JOB)
def _mapping(document):
    return {row["id"]: (row["source_root"], row["build_dockerfile"]) for row in json.loads(document)["resources"]}
def inventory_mapping_changes(before, after):
    if not isinstance(before, str) or not isinstance(after, str):
        return None
    try:
        old, new = _mapping(before), _mapping(after)
    except (KeyError, TypeError, ValueError):
        return None
    return {name for name in SERVICE_ROOTS if old.get(name) != new.get(name)}
def _git_show(revision, path):
    try:
        return subprocess.check_output(["git", "show", revision + ":" + path], text=True, stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        return None
def _working_tree(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError:
        return None
def changed_paths(before, after):
    if not before or before == "0" * 40:
        return sorted(FIRST_PUSH_PATHS)
    try:
        return subprocess.check_output(["git", "diff", "--name-only", "--no-renames", before, after], text=True, stderr=subprocess.DEVNULL).splitlines()
    except subprocess.CalledProcessError:
        return sorted(FIRST_PUSH_PATHS)
def comparison_evidence(before, paths):
    paths = set(paths)
    shared_recipe_changed = inventory_services_changed = None
    if WORKFLOW in paths:
        shared_recipe_changed = publish_recipe_changed(_git_show(before, WORKFLOW), _working_tree(WORKFLOW))
    if INVENTORY in paths:
        inventory_services_changed = inventory_mapping_changes(_git_show(before, INVENTORY), _working_tree(INVENTORY))
    return shared_recipe_changed, inventory_services_changed
def select(paths, *, event_name, service="all", shared_recipe_changed=None, inventory_services_changed=None, include_push_excluded=False):
    if event_name == "workflow_dispatch":
        if service == "all":
            selected = set(SERVICE_ROOTS)
        elif service in SERVICE_ROOTS:
            selected = {service}
        else:
            raise ValueError("invalid_owned_runtime_service")
    elif event_name == "push":
        paths = set(paths)
        publishable = set(SERVICE_ROOTS)
        if not include_push_excluded:
            publishable -= set(PUSH_PUBLISH_EXCLUDED)
        selected = {name for name, (root, _) in SERVICE_ROOTS.items() if name in publishable and _source_changed(paths, root)}
        if WORKFLOW in paths and (shared_recipe_changed is None or shared_recipe_changed):
            selected.update(publishable)
        if INVENTORY in paths:
            if inventory_services_changed is None:
                selected.update(publishable)
            elif not set(inventory_services_changed) <= set(SERVICE_ROOTS):
                raise ValueError("invalid_inventory_service")
            else:
                selected.update(set(inventory_services_changed) & publishable)
    else:
        raise ValueError("untrusted_event")
    return [{"service": name, "directory": SERVICE_ROOTS[name][0], "dockerfile": SERVICE_ROOTS[name][1]} for name in sorted(selected)]
def pr_source_targets(paths, *, shared_recipe_changed=None, inventory_services_changed=None):
    paths = set(paths)
    hermes = _source_changed(paths, SERVICE_ROOTS["hermes-gateway"][0])
    multica = _source_changed(paths, NATIVE_GIT_APPS["multica-mcp"])
    if WORKFLOW in paths and (shared_recipe_changed is None or shared_recipe_changed):
        hermes = True
    if INVENTORY in paths and (inventory_services_changed is None or "hermes-gateway" in inventory_services_changed):
        hermes = True
    return {"hermes": hermes, "multica": multica}
def main():
    if os.environ.get("GITHUB_REPOSITORY") != REPOSITORY or os.environ.get("GITHUB_REF") != "refs/heads/main":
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
        shared_recipe_changed, inventory_services_changed = comparison_evidence(before, changed)
    else:
        changed = []
    selected = select(changed, event_name=event_name, service=os.environ.get("INPUT_SERVICE", "all"), shared_recipe_changed=shared_recipe_changed, inventory_services_changed=inventory_services_changed)
    root = Path.cwd().resolve()
    for item in selected:
        folder = (root / item["directory"]).resolve()
        dockerfile = (root / item["dockerfile"]).resolve()
        if not (folder.is_dir() and dockerfile.is_file() and folder != root and folder.is_relative_to(root) and dockerfile.is_relative_to(folder)):
            raise SystemExit("invalid_owned_build_context:" + item["service"])
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
        f.write("matrix=" + json.dumps(selected, separators=(",", ":")) + "\n")
    print(json.dumps({"source_sha": sha, "selected": selected}, sort_keys=True))
if __name__ == "__main__":
    main()
