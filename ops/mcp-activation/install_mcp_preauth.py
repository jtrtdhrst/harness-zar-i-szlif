#!/usr/bin/env python3
"""Install or restore only the reviewed MCP pre-auth script; never restart it."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path

SOURCE_PATH = Path(__file__).with_name("mcp_preauth.py")
DESTINATION = Path("/opt/mcp-activation/mcp-preauth.py")
SERVICE_UNIT = Path("/etc/systemd/system/mcp-preauth.service")
DOCKER_CONFIG_DROPIN = Path(
    "/etc/systemd/system/mcp-preauth.service.d/20-docker-config.conf"
)
BACKUP_DIR = Path("/var/lib/mcp-activation/backups/zari-446")
BACKUP_NAME = "mcp-preauth.py.before-zari-446"
METADATA_NAME = "mcp-preauth.py.before-zari-446.json"
BASELINE_SOURCE_SHA256 = "e9377417feec1abbbe5b7a20e6d0465fb1e29225877c2bfcff389ca232557851"
PINNED_SOURCE_SHA256 = "3adab108370c143fa94ecc5ee37d6ec199c821516675d350a6e2d67dca58b177"

REQUIRED_UNIT_LINES = frozenset(
    {
        "[Unit]",
        "Description=Internal MCP scale-to-zero bearer pre-auth (fail closed)",
        "Wants=docker.service",
        "After=docker.service",
        "[Service]",
        "Type=simple",
        "ExecStart=/usr/bin/python3 /opt/mcp-activation/mcp-preauth.py",
        "User=root",
        "Group=root",
        "Restart=always",
        "RestartSec=3",
        "NoNewPrivileges=true",
        "PrivateTmp=true",
        "ProtectSystem=strict",
        "ProtectHome=true",
        "ProtectControlGroups=true",
        "ProtectKernelTunables=true",
        "ProtectKernelModules=true",
        "RestrictSUIDSGID=true",
        "CapabilityBoundingSet=",
        "MemoryMax=67108864",
        "UMask=0077",
        "[Install]",
        "WantedBy=multi-user.target",
    }
)
REQUIRED_DOCKER_DROPIN_LINES = frozenset(
    {
        "[Service]",
        "RuntimeDirectory=mcp-preauth",
        "RuntimeDirectoryMode=0700",
        "Environment=DOCKER_CONFIG=/run/mcp-preauth",
    }
)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _reject_symlink_components(path: Path) -> None:
    absolute = path.absolute()
    for component in reversed((absolute, *absolute.parents)):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode):
            raise ValueError(f"symlink path component is not allowed: {component}")


def _regular_file(path: Path, description: str) -> os.stat_result:
    _reject_symlink_components(path)
    try:
        info = path.lstat()
    except FileNotFoundError as exc:
        raise ValueError(f"required {description} is missing: {path}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"{description} must be a regular non-symlink file: {path}")
    return info


def _validate_service_contract(unit_file: Path, docker_dropin: Path) -> None:
    unit_info = _regular_file(unit_file, "mcp-preauth.service unit")
    if os.geteuid() == 0 and (unit_info.st_uid != 0 or unit_info.st_gid != 0):
        raise ValueError("mcp-preauth.service must remain root-owned")
    unit_lines = [
        line for line in unit_file.read_text(encoding="utf-8").splitlines() if line
    ]
    exec_starts = [line for line in unit_lines if line.startswith("ExecStart=")]
    if set(unit_lines) != REQUIRED_UNIT_LINES or len(unit_lines) != len(
        REQUIRED_UNIT_LINES
    ) or exec_starts != [
        "ExecStart=/usr/bin/python3 /opt/mcp-activation/mcp-preauth.py"
    ]:
        raise ValueError("mcp-preauth.service contract or ExecStart changed")

    dropin_info = _regular_file(docker_dropin, "Docker config drop-in")
    if os.geteuid() == 0 and (dropin_info.st_uid != 0 or dropin_info.st_gid != 0):
        raise ValueError("Docker config drop-in must remain root-owned")
    dropin_lines = [
        line for line in docker_dropin.read_text(encoding="utf-8").splitlines() if line
    ]
    if set(dropin_lines) != REQUIRED_DOCKER_DROPIN_LINES or len(dropin_lines) != len(
        REQUIRED_DOCKER_DROPIN_LINES
    ):
        raise ValueError("Docker config drop-in contract changed")


def _assert_private_directory(path: Path, create: bool = False) -> None:
    _reject_symlink_components(path)
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        info = path.lstat()
    except FileNotFoundError as exc:
        raise ValueError(f"backup directory is missing: {path}") from exc
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
        raise ValueError(f"backup path must be a real directory: {path}")
    if info.st_uid != os.geteuid():
        raise ValueError("backup directory must be owned by the installing user")
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("backup directory permissions must be private (0700)")


def _write_exclusive(path: Path, data: bytes, mode: int) -> None:
    _reject_symlink_components(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, mode)
    try:
        os.fchmod(fd, mode)
        if os.geteuid() == 0:
            os.fchown(fd, 0, 0)
        with os.fdopen(fd, "wb", closefd=True) as output:
            fd = -1
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
    finally:
        if fd >= 0:
            os.close(fd)


def _atomic_replace(path: Path, data: bytes, mode: int, uid: int, gid: int) -> None:
    _reject_symlink_components(path)
    if not path.parent.is_dir() or path.parent.is_symlink():
        raise ValueError(f"destination directory is not a real directory: {path.parent}")
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.zari446.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        os.fchmod(fd, mode)
        if os.geteuid() == 0:
            os.fchown(fd, uid, gid)
        with os.fdopen(fd, "wb", closefd=True) as output:
            fd = -1
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _backup_paths(backup_dir: Path) -> tuple[Path, Path]:
    return backup_dir / BACKUP_NAME, backup_dir / METADATA_NAME


def _load_backup(backup_dir: Path, baseline_sha256: str) -> tuple[bytes, dict[str, int]]:
    _assert_private_directory(backup_dir)
    backup_path, metadata_path = _backup_paths(backup_dir)
    backup_info = _regular_file(backup_path, "pre-change backup")
    metadata_info = _regular_file(metadata_path, "pre-change metadata")
    if any(
        info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600
        for info in (backup_info, metadata_info)
    ):
        raise ValueError("pre-change backup and metadata must be private to the installer")
    backup = backup_path.read_bytes()
    if digest(backup) != baseline_sha256:
        raise ValueError("pre-change backup digest mismatch")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("pre-change metadata is invalid") from exc
    if (
        metadata.get("sha256") != baseline_sha256
        or not all(type(metadata.get(key)) is int for key in ("mode", "uid", "gid"))
        or metadata["mode"] < 0
        or metadata["mode"] > 0o777
        or metadata["uid"] < 0
        or metadata["gid"] < 0
    ):
        raise ValueError("pre-change metadata does not match the original source")
    return backup, metadata


def _ensure_backup(
    destination: Path,
    backup_dir: Path,
    original_info: os.stat_result,
    baseline_sha256: str,
) -> None:
    _assert_private_directory(backup_dir, create=True)
    backup_path, metadata_path = _backup_paths(backup_dir)
    if backup_path.exists() or backup_path.is_symlink() or metadata_path.exists() or metadata_path.is_symlink():
        _load_backup(backup_dir, baseline_sha256)
        return
    original = destination.read_bytes()
    if digest(original) != baseline_sha256:
        raise ValueError("current source digest is not the verified pre-change baseline")
    _write_exclusive(backup_path, original, 0o600)
    metadata = {
        "sha256": baseline_sha256,
        "mode": stat.S_IMODE(original_info.st_mode),
        "uid": original_info.st_uid,
        "gid": original_info.st_gid,
    }
    _write_exclusive(
        metadata_path,
        (json.dumps(metadata, sort_keys=True) + "\n").encode("utf-8"),
        0o600,
    )
    _load_backup(backup_dir, baseline_sha256)


def install_source(
    candidate: bytes,
    destination: Path,
    backup_dir: Path,
    unit_file: Path,
    docker_dropin: Path,
    approved_sha256: str,
    baseline_sha256: str = BASELINE_SOURCE_SHA256,
) -> str:
    if approved_sha256 != PINNED_SOURCE_SHA256:
        raise ValueError("approved source digest does not match the reviewed pin")
    if digest(candidate) != PINNED_SOURCE_SHA256:
        raise ValueError("candidate does not match the pinned source digest")
    _validate_service_contract(unit_file, docker_dropin)
    original_info = _regular_file(destination, "existing preauth source")
    if os.geteuid() == 0 and (
        original_info.st_uid != 0
        or original_info.st_gid != 0
        or stat.S_IMODE(original_info.st_mode) != 0o700
    ):
        raise ValueError("existing preauth source must remain root:root mode 0700")
    current_sha256 = digest(destination.read_bytes())
    if current_sha256 not in {baseline_sha256, PINNED_SOURCE_SHA256}:
        raise ValueError("current source digest differs from baseline and reviewed source")
    _ensure_backup(destination, backup_dir, original_info, baseline_sha256)
    if current_sha256 == PINNED_SOURCE_SHA256:
        return "already installed"
    _atomic_replace(
        destination,
        candidate,
        stat.S_IMODE(original_info.st_mode),
        original_info.st_uid,
        original_info.st_gid,
    )
    if digest(destination.read_bytes()) != PINNED_SOURCE_SHA256:
        raise ValueError("installed source digest verification failed")
    return "installed"


def rollback_source(
    destination: Path,
    backup_dir: Path,
    unit_file: Path,
    docker_dropin: Path,
    approved_sha256: str,
    baseline_sha256: str = BASELINE_SOURCE_SHA256,
) -> str:
    if approved_sha256 != PINNED_SOURCE_SHA256:
        raise ValueError("approved source digest does not match the reviewed pin")
    _validate_service_contract(unit_file, docker_dropin)
    current_info = _regular_file(destination, "installed preauth source")
    current_sha256 = digest(destination.read_bytes())
    backup, metadata = _load_backup(backup_dir, baseline_sha256)
    if current_sha256 == baseline_sha256:
        return "already rolled back"
    if current_sha256 != PINNED_SOURCE_SHA256:
        raise ValueError("current source is not the managed source digest")
    if (
        current_info.st_uid != metadata["uid"]
        or current_info.st_gid != metadata["gid"]
        or stat.S_IMODE(current_info.st_mode) != metadata["mode"]
    ):
        raise ValueError("installed source ownership or mode differs from saved metadata")
    _atomic_replace(
        destination,
        backup,
        metadata["mode"],
        metadata["uid"],
        metadata["gid"],
    )
    if digest(destination.read_bytes()) != baseline_sha256:
        raise ValueError("restored source digest verification failed")
    return "rolled back"


def main(argv: list[str] | None = None) -> int:
    if os.geteuid() != 0:
        raise SystemExit("root privileges required")
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    for action in ("install", "rollback"):
        command = subparsers.add_parser(action)
        command.add_argument("--approved-sha256", required=True)
    arguments = parser.parse_args(argv)
    _reject_symlink_components(SOURCE_PATH)
    _regular_file(SOURCE_PATH, "reviewed source")
    candidate = SOURCE_PATH.read_bytes()
    _validate_service_contract(SERVICE_UNIT, DOCKER_CONFIG_DROPIN)
    if arguments.action == "install":
        result = install_source(
            candidate,
            DESTINATION,
            BACKUP_DIR,
            SERVICE_UNIT,
            DOCKER_CONFIG_DROPIN,
            arguments.approved_sha256,
        )
    else:
        result = rollback_source(
            DESTINATION,
            BACKUP_DIR,
            SERVICE_UNIT,
            DOCKER_CONFIG_DROPIN,
            arguments.approved_sha256,
        )
    print(f"{result}: reviewed preauth source; unit and Docker drop-in unchanged; no service command run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
