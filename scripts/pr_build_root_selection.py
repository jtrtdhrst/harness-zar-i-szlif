"""Use the trusted image publishers' selectors for the required PR build matrix.

This selects validation builds only. It cannot authorize publication or deploy.

Every changed ``mcp/<service>`` root is classified explicitly against the
versioned registrations: the source inventory (ops/service-build-roots.json),
the shared OCI publisher (select_mcp_builds), and the recorded native Coolify
Git migrations (ops/release-lanes.json). A root with no registration fails
closed, and a registered root with no single production route fails closed
too: a PR-only build must never look like a delivered main build.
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
RELEASE_MANIFEST = ROOT / "ops" / "release-lanes.json"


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


def _native_git_mcp_services():
    """MCP services recorded as native Coolify Git-backed applications."""
    manifest = json.loads(RELEASE_MANIFEST.read_text(encoding="utf-8"))
    return {row["service"] for row in manifest["native_git_migrations"]}


# Versioned source registrations, not second fleet lists: entries added to the
# inventory or the release manifest are classified without editing this module.
REGISTERED_MCP_SOURCES = _registered_mcp_sources()
NATIVE_GIT_MCP_SERVICES = _native_git_mcp_services()

# Host-installed, root-operated MCPs have no Docker image and no Coolify
# resource: the host operator installs them and their own PR workflow tests
# them. Registered explicitly so a changed root is never silently
# unclassified, and they select no image build.
HOST_INSTALLED_MCP_ROOTS = frozenset({"mcp/harness-scoped-mcp"})

# Files directly under mcp/ are catalog metadata, not a service root. This is
# an explicit allowlist: an unknown mcp/<name>/ path still fails closed, and a
# new metadata file must be classified deliberately.
MCP_ROOT_METADATA = frozenset({"mcp/README.md"})


def classify_mcp_root(root):
    """Return exactly one explicit disposition for an mcp/<service> root.

    - ``retired``: no source or runtime build may be selected.
    - ``host-installed-operator``: no image and no Coolify resource; the host
      operator installs it and its own workflow tests it.
    - ``native-git-application``: Coolify builds it from Git. This wins over a
      shared OCI entry: a migrated service must never look OCI-owned on main.
    - ``shared-oci-publisher``: built by mcp-images-ghcr.yml on main.
    - ``registered-source``: in ops/service-build-roots.json but no publisher.
    - ``unregistered``: not registered anywhere; no build is authorized.
    """
    if (not isinstance(root, str) or not root.startswith("mcp/")
            or root.count("/") != 1):
        raise ValueError("invalid_mcp_source_root")
    service = root.split("/", 1)[1]
    if root in {"mcp/qdrant-mcp", "mcp/github-mcp"}:
        return "retired"
    if root in HOST_INSTALLED_MCP_ROOTS:
        return "host-installed-operator"
    if root in NATIVE_GIT_APPS.values() or service in NATIVE_GIT_MCP_SERVICES:
        return "native-git-application"
    if root in MCP_BUILD_CONTEXTS.values():
        return "shared-oci-publisher"
    if root in REGISTERED_MCP_SOURCES:
        return "registered-source"
    return "unregistered"


def production_routes(root):
    """Automatic production delivery routes for one mcp/<service> root.

    Exactly one route must remain: the Coolify native Git application or the
    trusted-main OCI publisher. Explicit rollback dispatch is not a route.
    """
    service = root.split("/", 1)[1]
    routes = set()
    if root in NATIVE_GIT_APPS.values() or service in NATIVE_GIT_MCP_SERVICES:
        routes.add("coolify-native")
    if service in MCP_BUILD_CONTEXTS and service not in NATIVE_GIT_MCP_SERVICES:
        routes.add("shared-oci-main")
    return routes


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
        if disposition == "unregistered":
            # No source registration and no production route: a hosted PR
            # build alone would silently never reach main. Fail closed.
            raise ValueError("unregistered_mcp_source_root:" + root)
        if disposition == "retired":
            if (ROOT / root).exists():
                raise ValueError("retired_mcp_source_present:" + root)
            continue
        if disposition == "host-installed-operator":
            # Nothing is built or deployed from this root; its own workflow
            # runs the operator tests on every PR update.
            continue
        if disposition == "registered-source":
            # Registered source but neither an OCI main publisher nor a native
            # Coolify target: exactly one production route is still missing.
            raise ValueError("mcp_root_without_production_route:" + root)
        if disposition == "native-git-application":
            # A registered native MCP whose source no other selector covers
            # still gets its Dockerfile validated on the hosted PR runner,
            # using the versioned inventory mapping. Its only production
            # route remains the Coolify Git target. Roots with dedicated
            # publisher/CI stay with their own workflows.
            if (root in REGISTERED_MCP_SOURCES
                    and root not in NATIVE_GIT_APPS.values()
                    and root != "mcp/coolify-mcp"):
                pr_only[root] = _pr_validation_build(
                    root, REGISTERED_MCP_SOURCES[root])

    selected = (
        # PR validation still builds every changed source root, including the
        # services whose Coolify target migrated to native Git: the merge gate
        # proves the Dockerfile before merge even though main no longer
        # publishes them automatically.
        select_mcp(paths, event_name="push", include_migrated=True,
                   shared_recipe_changed=shared_mcp_recipe_changed)
        # PR validation builds every affected owned root, including services
        # whose automatic main publication was retired (native Coolify Git
        # route). The merge gate proves the Dockerfile before merge.
        + select_owned(paths, event_name="push", include_push_excluded=True,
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
