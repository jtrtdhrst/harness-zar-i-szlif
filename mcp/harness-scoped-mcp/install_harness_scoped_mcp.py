#!/usr/bin/env python3
"""Idempotent installation, check and rollback for the harness-scoped-mcp operator.

This installs the root-owned fixed stdio MCP surfaces and their narrow sudoers
rules, or removes exactly what it installed. It never creates the Coolify read
token and never overwrites an existing one.

Run as root on the real host:

    sudo python3 install_harness_scoped_mcp.py --check
    sudo python3 install_harness_scoped_mcp.py --install
    sudo python3 install_harness_scoped_mcp.py --rollback

The fixed paths are absolute; ``--root`` exists so the tests can exercise the
same code against a temporary directory. It never changes the fixed relative
layout.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SERVER_SOURCE = HERE / "harness_scoped_mcp.py"
SUDOERS_SOURCE = HERE / "harness-scoped-mcp.sudoers"

INSTALLED_SERVER = "/usr/local/libexec/harness_scoped_mcp.py"
INSTALLED_EXPORTER_SERVER = "/usr/local/libexec/harness_exporter_readback.py"
INSTALLED_OPIK_TRACE_SERVER = "/usr/local/libexec/harness_opik_trace_readback.py"
INSTALLED_PLAYWRIGHT_SERVER = "/usr/local/libexec/harness_playwright_readback.py"
SUDOERS_PATH = "/etc/sudoers.d/harness-scoped-mcp"
CONFIG_DIR = "/etc/harness-scoped-mcp"
CONFIG_PATH = CONFIG_DIR + "/config.json"
COOLIFY_MCP_TOKEN_PATH = CONFIG_DIR + "/coolify-mcp-token"

SERVER_MODE = 0o755
SUDOERS_MODE = 0o440
CONFIG_DIR_MODE = 0o750
SECRET_MODE = 0o600


class InstallError(Exception):
    pass


def _target(root: str, fixed: str) -> Path:
    return Path(root) / fixed.lstrip("/")


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_regular(path: Path) -> bytes:
    """Read a regular file, refusing symlinks and non-regular targets."""
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise InstallError(f"{path} is not a regular file")
    return path.read_bytes()


def _write_atomic(path: Path, data: bytes, mode: int, root: str) -> bool:
    """Write only when the content differs. Returns whether anything changed."""
    if path.exists() or path.is_symlink():
        if _read_regular(path) == data and stat.S_IMODE(path.lstat().st_mode) == mode:
            return False
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f".{path.name}.staging-{os.getpid()}")
    if staging.exists() or staging.is_symlink():
        raise InstallError(f"staging path already exists: {staging}")
    try:
        with open(staging, "xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(staging, mode)
        if os.geteuid() == 0 and root == "/":
            os.chown(staging, 0, 0)
        os.replace(staging, path)
    finally:
        if staging.exists():
            staging.unlink()
    return True


def _ensure_dir(path: Path, mode: int, root: str) -> bool:
    if path.exists() or path.is_symlink():
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise InstallError(f"{path} is not a directory")
        changed = False
        if stat.S_IMODE(info.st_mode) != mode:
            os.chmod(path, mode)
            changed = True
        if os.geteuid() == 0 and root == "/" and (info.st_uid, info.st_gid) != (0, 0):
            os.chown(path, 0, 0)
            changed = True
        return changed
    path.mkdir(parents=True, mode=mode)
    os.chmod(path, mode)
    if os.geteuid() == 0 and root == "/":
        os.chown(path, 0, 0)
    return True


def _secret_state(path: Path) -> str:
    if not path.exists() and not path.is_symlink():
        return "absent"
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        return "insecure"
    if stat.S_IMODE(info.st_mode) & 0o077:
        return "insecure"
    return "present"


def check(root: str = "/") -> dict[str, Any]:
    sudoers_target = _target(root, SUDOERS_PATH)
    config_dir = _target(root, CONFIG_DIR)
    source = SERVER_SOURCE.read_bytes()
    sudoers = SUDOERS_SOURCE.read_bytes()

    result: dict[str, Any] = {"action": "check", "root": root, "ok": True, "pending": [], "errors": []}
    for name, fixed in (
        ("server", INSTALLED_SERVER),
        ("exporter_readback_server", INSTALLED_EXPORTER_SERVER),
        ("opik_trace_readback_server", INSTALLED_OPIK_TRACE_SERVER),
        ("playwright_readback_server", INSTALLED_PLAYWRIGHT_SERVER),
    ):
        target = _target(root, fixed)
        try:
            installed = _read_regular(target)
            if _digest(installed) != _digest(source):
                result["errors"].append(f"{name} differs from reviewed source")
            elif stat.S_IMODE(target.lstat().st_mode) != SERVER_MODE:
                result["errors"].append(f"{name} mode is not 0755")
        except (OSError, InstallError):
            result["pending"].append(name)

    try:
        if _read_regular(sudoers_target) != sudoers:
            result["errors"].append("sudoers rule differs from reviewed source")
        elif stat.S_IMODE(sudoers_target.lstat().st_mode) != SUDOERS_MODE:
            result["errors"].append("sudoers rule mode is not 0440")
    except (OSError, InstallError):
        result["pending"].append("sudoers")

    if not config_dir.is_dir():
        result["pending"].append("config_dir")
    for name, fixed in (("config", CONFIG_PATH), ("coolify_mcp_token", COOLIFY_MCP_TOKEN_PATH)):
        if _secret_state(_target(root, fixed)) != "present":
            result["pending"].append(name)

    result["ok"] = not result["errors"]
    return result


def install(root: str = "/") -> dict[str, Any]:
    if root == "/" and os.geteuid() != 0:
        raise InstallError("installation on the real host requires root")
    source = SERVER_SOURCE.read_bytes()
    sudoers = SUDOERS_SOURCE.read_bytes()
    changed: list[str] = []

    if _ensure_dir(_target(root, CONFIG_DIR), CONFIG_DIR_MODE, root):
        changed.append("config_dir")
    for name, fixed in (
        ("server", INSTALLED_SERVER),
        ("exporter_readback_server", INSTALLED_EXPORTER_SERVER),
        ("opik_trace_readback_server", INSTALLED_OPIK_TRACE_SERVER),
        ("playwright_readback_server", INSTALLED_PLAYWRIGHT_SERVER),
        ("sudoers", SUDOERS_PATH),
    ):
        target = _target(root, fixed)
        payload = sudoers if name == "sudoers" else source
        mode = SUDOERS_MODE if name == "sudoers" else SERVER_MODE
        if _write_atomic(target, payload, mode, root):
            changed.append(name)

    pending = [
        name
        for name, fixed in (("config", CONFIG_PATH), ("coolify_mcp_token", COOLIFY_MCP_TOKEN_PATH))
        if _secret_state(_target(root, fixed)) != "present"
    ]
    return {
        "action": "install",
        "root": root,
        "ok": True,
        "changed": changed,
        "pending": pending,
    }


def rollback(root: str = "/", purge_credentials: bool = False) -> dict[str, Any]:
    if root == "/" and os.geteuid() != 0:
        raise InstallError("rollback on the real host requires root")
    sudoers = SUDOERS_SOURCE.read_bytes()
    source = SERVER_SOURCE.read_bytes()
    changed: list[str] = []
    errors: list[str] = []

    sudoers_target = _target(root, SUDOERS_PATH)
    if sudoers_target.exists() or sudoers_target.is_symlink():
        if _read_regular(sudoers_target) != sudoers:
            errors.append("sudoers rule was modified; refusing to remove it")
        else:
            sudoers_target.unlink()
            changed.append("sudoers")

    for name, fixed in (
        ("server", INSTALLED_SERVER),
        ("exporter_readback_server", INSTALLED_EXPORTER_SERVER),
        ("opik_trace_readback_server", INSTALLED_OPIK_TRACE_SERVER),
        ("playwright_readback_server", INSTALLED_PLAYWRIGHT_SERVER),
    ):
        target = _target(root, fixed)
        if target.exists() or target.is_symlink():
            if _digest(_read_regular(target)) != _digest(source):
                errors.append(f"{name} differs from reviewed source; refusing to remove it")
            else:
                target.unlink()
                changed.append(name)

    if purge_credentials:
        for name, fixed in (("config", CONFIG_PATH), ("coolify_mcp_token", COOLIFY_MCP_TOKEN_PATH)):
            target = _target(root, fixed)
            if target.exists() or target.is_symlink():
                _read_regular(target)
                target.unlink()
                changed.append(name)
        config_dir = _target(root, CONFIG_DIR)
        if config_dir.is_dir() and not any(config_dir.iterdir()):
            config_dir.rmdir()
            changed.append("config_dir")

    return {
        "action": "rollback",
        "root": root,
        "ok": not errors,
        "changed": changed,
        "errors": errors,
        "purged_credentials": purge_credentials,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "harness-scoped-mcp installer").splitlines()[0])
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--install", action="store_true")
    action.add_argument("--rollback", action="store_true")
    parser.add_argument("--purge-credentials", action="store_true", help="with --rollback: remove the operator-supplied config and Coolify MCP bearer")
    parser.add_argument("--root", default="/", help="filesystem root (tests only; default /)")
    parser.add_argument("--output", choices=("json", "table"), default="json")
    args = parser.parse_args(argv)

    if args.purge_credentials and not args.rollback:
        parser.error("--purge-credentials requires --rollback")
    try:
        if args.check:
            result = check(args.root)
        elif args.install:
            result = install(args.root)
        else:
            result = rollback(args.root, purge_credentials=args.purge_credentials)
    except (InstallError, OSError, ValueError) as error:
        print(json.dumps({"ok": False, "error": str(error)}))
        return 1

    if args.output == "json":
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"{result['action']}: ok={result['ok']}")
        for key in ("changed", "pending", "errors"):
            if result.get(key):
                print(f"  {key}: {', '.join(result[key])}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
