"""Use the trusted image publishers' selectors for the required PR build matrix.

This selects validation builds only. It cannot authorize publication or deploy.

Every changed ``mcp/<service>`` root is classified explicitly. A root that is
registered in the versioned source inventory is built with its recorded
Dockerfile even when no OCI publisher owns it (for example a native Git-backed
Coolify application). A brand-new canonical ``mcp/<service>/Dockerfile`` is
still built on the hosted PR runner as validation, while the trusted-main
publisher allowlist keeps it unpublishable until it is registered. A root with
no registration and no canonical Dockerfile fails closed instead of being
silently skipped.
"""
from pathlib import PurePosixPath
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from select_mcp_builds import MCP_BUILD_CONTEXTS, select as select_mcp
from select_owned_runtime_builds import (NATIVE_GIT_APPS, SERVICE_ROOTS,
                                        select as select_owned)

SOURCE_INVENTORY = ROOT / "ops" / "service-build-roots.json"


def _registered_mcp_sources():
    """Return mcp/<service> -> Dockerfile inside the root from the inventory."""
    registered = {}
    for row in json.loads(SOURCE_INVENTORY.read_text(encoding="utf-8"))["resources"]:
        root, dockerfile = row.get("source_root"), row.get("build_dockerfile")
        if (isinstance(root, str) and root.startswith("mcp/")
                and root.count("/") == 1
                and isinstance(dockerfile, str)
                and dockerfile.startswith(root + "/")):
            registered[root] = dockerfile[len(root) + 1:]
    return registered


# Versioned source registration, not a second fleet list: a root added to
# ops/service-build-roots.json is classified without editing this module.
REGISTERED_MCP_SOURCES = _registered_mcp_sources()

# Files directly under mcp/ are catalog metadata, not a service root. This is
# an explicit allowlist: an unknown mcp/<name>/ path still fails closed, and a
# new metadata file must be classified deliberately.
MCP_ROOT_METADATA = frozenset({"mcp/README.md"})


def classify_mcp_root(root):
    """Return exactly one explicit disposition for an mcp/<service> root.

    - ``shared-oci-publisher``: built by mcp-images-ghcr.yml.
    - ``native-git-application``: Coolify builds it from Git; no OCI publisher.
    - ``coolify-oci-publisher``: coolify-mcp-ci.yml owns its OCI namespace.
    - ``retired``: no source or runtime build may be selected.
    - ``registered-source``: in ops/service-build-roots.json, no publisher yet.
    - ``unregistered``: not registered anywhere; only a canonical Dockerfile
      can still be validated by the hosted PR build.
    """
    if (not isinstance(root, str) or not root.startswith("mcp/")
            or root.count("/") != 1):
        raise ValueError("invalid_mcp_source_root")
    if root in MCP_BUILD_CONTEXTS.values():
        return "shared-oci-publisher"
    if root in NATIVE_GIT_APPS.values():
        return "native-git-application"
    if root == "mcp/coolify-mcp":
        return "coolify-oci-publisher"
    if root == "mcp/qdrant-mcp":
        return "retired"
    if root in REGISTERED_MCP_SOURCES:
        return "registered-source"
    return "unregistered"


def _changed_paths(paths):
    normalized = set()
    for path in paths:
        if not isinstance(path, str) or not path or "\\" in path:
            raise ValueError("invalid_changed_path")
        pure = PurePosixPath(path)
        if pure.is_absolute() or ".." in pure.parts or path.startswith("./"):
            raise ValueError("invalid_changed_path")
        normalized.add(pure.as_posix())
    return normalized


def _pr_validation_build(root, dockerfile):
    return {"service": root.split("/", 1)[1], "directory": root,
            "dockerfile": dockerfile}


def select_pr_build_roots(changed_paths, *, shared_mcp_recipe_changed=False,
                          shared_owned_recipe_changed=None,
                          owned_inventory_services_changed=None):
    """Return the exact union of canonical MCP and owned-runtime selections.

    ``shared_mcp_recipe_changed`` must come from an actual before/after
    comparison of the MCP image workflow's build recipe; metadata-only edits
    select no images. ``shared_owned_recipe_changed`` and
    ``owned_inventory_services_changed`` are the equivalent evidence for the
    owned runtime workflow and its inventory; ``None`` keeps the full rebuild.
    """
    paths = _changed_paths(changed_paths)
    pr_only = {}
    for path in paths:
        if path in MCP_ROOT_METADATA:
            continue
        parts = path.split("/")
        if len(parts) < 2 or parts[0] != "mcp":
            continue
        root = "/".join(parts[:2])
        disposition = classify_mcp_root(root)
        if disposition == "registered-source":
            pr_only[root] = _pr_validation_build(root,
                                                 REGISTERED_MCP_SOURCES[root])
        elif disposition == "unregistered":
            # Safe hosted validation is allowed for a brand-new canonical root,
            # but it stays unpublishable: the trusted-main selector is an
            # explicit allowlist and does not know it. No Dockerfile means the
            # root is neither classified nor buildable: fail closed, no skip.
            if not (ROOT / root / "Dockerfile").is_file():
                raise ValueError("unregistered_mcp_source_root:" + root)
            pr_only[root] = _pr_validation_build(root, "Dockerfile")

    selected = (
        # PR validation still builds every changed source root, including the
        # services whose Coolify target migrated to native Git: the merge gate
        # proves the Dockerfile before merge even though main no longer
        # publishes them automatically.
        select_mcp(paths, event_name="push", include_migrated=True,
                   shared_recipe_changed=shared_mcp_recipe_changed)
        + select_owned(paths, event_name="push",
                       shared_recipe_changed=shared_owned_recipe_changed,
                       inventory_services_changed=owned_inventory_services_changed)
    )
    covered = {row["service"] for row in selected}
    selected += [pr_only[root] for root in sorted(pr_only)
                 if pr_only[root]["service"] not in covered]
    services = [row["service"] for row in selected]
    if len(services) != len(set(services)):
        raise ValueError("duplicate_build_service")

    for row in selected:
        root = PurePosixPath(row["directory"])
        dockerfile = PurePosixPath(row["dockerfile"])
        if (root.is_absolute() or ".." in root.parts or dockerfile.is_absolute()
                or ".." in dockerfile.parts):
            raise ValueError("invalid_selected_build_context:" + row["service"])
        resolved_dockerfile = dockerfile if dockerfile.is_relative_to(root) else root / dockerfile
        if not resolved_dockerfile.is_relative_to(root):
            raise ValueError("invalid_selected_build_context:" + row["service"])

    return sorted(selected, key=lambda row: row["service"])
