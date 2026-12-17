"""Use the trusted image publishers' selectors for the required PR build matrix.

This selects validation builds only. It cannot authorize publication or deploy.
"""
from pathlib import PurePosixPath
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from select_mcp_builds import MCP_BUILD_CONTEXTS, select as select_mcp
from select_owned_runtime_builds import (NATIVE_GIT_APPS, SERVICE_ROOTS,
                                        select as select_owned)

KNOWN_MCP_ROOTS = (
    set(MCP_BUILD_CONTEXTS.values())
    | {root for root, _dockerfile in SERVICE_ROOTS.values() if root.startswith("mcp/")}
    # Git-backed Coolify applications build natively; no OCI publisher selects
    # them, but their source is classified rather than rejected.
    | set(NATIVE_GIT_APPS.values())
    | {"mcp/qdrant-mcp"}  # Retired explicitly; never select an image.
    # Published by coolify-mcp-ci.yml in the live /coolify-mcp namespace
    # (explicit dispatch only after the ZARI-577 native Git cutover), so it is
    # deliberately outside the shared mcp-images-ghcr selector. Known here so
    # a PR touching it is classified rather than rejected.
    | {"mcp/coolify-mcp"}
)

# Files directly under mcp/ are catalog metadata, not a service root. This is
# an explicit allowlist: an unknown mcp/<name>/ path still fails closed, and a
# new metadata file must be classified deliberately.
MCP_ROOT_METADATA = frozenset({"mcp/README.md"})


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
    for path in paths:
        if path in MCP_ROOT_METADATA:
            continue
        parts = path.split("/")
        if len(parts) > 1 and parts[0] == "mcp":
            root = "/".join(parts[:2])
            if root not in KNOWN_MCP_ROOTS:
                raise ValueError("unclassified_mcp_source_root:" + root)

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
