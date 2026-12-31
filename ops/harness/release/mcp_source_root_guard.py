#!/usr/bin/env python3
"""Fail-closed guard for MCP source roots and verified root retirements."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


class GuardError(Exception):
    pass


def _run_git(args: list[str]):
    result = subprocess.run(["git", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", "replace").strip()
        message = "git command failed: " + " ".join(args) + ": " + stderr
        raise GuardError(message)
    return result.stdout


def _nul_paths(output: bytes) -> list[str]:
    return [os.fsdecode(item) for item in output.split(b"\0") if item]


def _load_registered_roots(catalog_path: str) -> set[str]:
    data = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
    roots: set[str] = set()
    for resource in data.get("resources", []):
        root = resource.get("source_root")
        if isinstance(root, str) and root:
            roots.add(root.rstrip("/"))
    return roots


def _is_allowed_path(path: str, registered_roots: set[str]) -> bool:
    if path == "mcp/README.md":
        return True
    for root in registered_roots:
        if path == root or path.startswith(root + "/"):
            return True
    return False


def _root_for_unregistered_path(path: str, allowed_path: str) -> str:
    prefix = allowed_path.rstrip("/") + "/"
    if not path.startswith(prefix):
        return path
    rest = path[len(prefix):]
    service = rest.split("/", 1)[0]
    return prefix + service


def _has_files_at_head(head_ref: str, root: str) -> bool:
    return bool(_run_git(["ls-tree", "-r", "--name-only", "-z", head_ref, "--", root]))


def validate_changes(base_ref: str, head_ref: str, catalog_path: str, allowed_path: str = "mcp") -> list[str]:
    registered = _load_registered_roots(catalog_path)
    errors: list[str] = []
    non_deleted = _nul_paths(_run_git(["diff", "--name-only", "-z", "--no-renames", "--diff-filter=d", base_ref, head_ref, "--", allowed_path]))
    for path in non_deleted:
        if not _is_allowed_path(path, registered):
            errors.append(f"unregistered MCP source path changed: {path}")
    deleted = _nul_paths(_run_git(["diff", "--name-only", "-z", "--no-renames", "--diff-filter=D", base_ref, head_ref, "--", allowed_path]))
    checked_roots: set[str] = set()
    for path in deleted:
        if _is_allowed_path(path, registered):
            continue
        root = _root_for_unregistered_path(path, allowed_path)
        if root in checked_roots:
            continue
        checked_roots.add(root)
        if _has_files_at_head(head_ref, root):
            errors.append(f"partial retirement of unregistered MCP root leaves files at head: {root}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-ref", default="HEAD^1")
    parser.add_argument("--head-ref", default="HEAD")
    parser.add_argument("--catalog", default="ops/service-build-roots.json")
    parser.add_argument("--path", default="mcp")
    args = parser.parse_args(argv)
    try:
        errors = validate_changes(args.base_ref, args.head_ref, args.catalog, args.path)
    except GuardError as error:
        print(error, file=sys.stderr)
        return 1
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
