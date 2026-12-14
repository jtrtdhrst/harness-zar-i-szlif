#!/usr/bin/env python3
"""One-shot root-operator install of a reviewed Hermes role profile.

Review, CI, release authorization and hold checks belong to the native
Multica/GitHub workflow; this helper does not duplicate those control planes.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

REPO = "jtrtdhrst/harness-zar-i-szlif"
REPO_URL = f"https://github.com/{REPO}.git"
SOURCE_DIR = "ops/harness/runtime/hermes-profiles"
PROFILE_HOME = Path("/srv/multica-zar/hermes-native-agent-homes")
BACKUP_HOME = Path("/var/backups/multica/hermes-profiles")
OPERATOR_HOME = Path("/srv/multica-zar")
PROFILE_UID = 997
ROOT_UID = 0
NATIVE_CLI_PROFILE = "zar-prod"
ROLE_MAP = {
    "harness-engineer": ("harness-engineer-compression-overlay.yaml", "harness-engineer/profiles/harness-engineer/config.yaml", "Harness Engineer"),
    "engineer": ("engineer-compression-overlay.yaml", "engineer/profiles/engineer/config.yaml", "Engineer"),
    "mcp-engineer": ("mcp-engineer-compression-overlay.yaml", "mcp-engineer/profiles/mcp-engineer/config.yaml", "MCP Engineer"),
    "ui-qa": ("ui-qa-compression-overlay.yaml", "ui-qa/profiles/ui-qa/config.yaml", "UI QA"),
    "cho": ("cho-compression-overlay.yaml", "cho/profiles/cho/config.yaml", "CHO"),
    "coo": ("coo-compression-overlay.yaml", "coo/profiles/coo/config.yaml", "COO"),
    "cto": ("cto-compression-overlay.yaml", "cto/profiles/cto/config.yaml", "CTO"),
}
OVERLAY_ROLES = frozenset(ROLE_MAP)
OVERLAY_KEYS = {
    "context": frozenset({"engine"}),
    "compression": frozenset({
        "enabled", "threshold", "threshold_tokens", "target_ratio", "tail_mode",
        "protect_first_n", "protect_last_n", "min_tail_user_messages", "max_attempts",
        "idle_compact_after_seconds", "proactive_prune_tokens",
        "proactive_prune_min_result_chars", "proactive_prune_min_reclaim_tokens",
    }),
}
ACTIVE_TASKS = {"queued", "dispatched", "running", "waiting_local_directory"}
SHA_RE = re.compile(r"[0-9a-f]{40}\Z")


class InstallDenied(RuntimeError):
    """A fail-closed precondition or transaction error."""


def command(args: list[str], timeout: int = 30) -> str:
    try:
        result = subprocess.run(args, check=False, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        raise InstallDenied("native_command_unavailable") from None
    if result.returncode:
        raise InstallDenied("native_command_failed:" + Path(args[0]).name)
    if len(result.stdout) > 2_000_000:
        raise InstallDenied("native_response_too_large")
    return result.stdout


def json_command(args: list[str]) -> object:
    try:
        return json.loads(command(args))
    except (ValueError, UnicodeError):
        raise InstallDenied("native_response_invalid") from None


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_host_root() -> bool:
    if os.geteuid() != 0 or Path("/.dockerenv").exists():
        return False
    try:
        mappings = Path("/proc/self/uid_map").read_text(encoding="ascii").splitlines()
        return any(tuple(map(int, line.split()))[0:2] == (0, 0)
                   and int(line.split()[2]) > 1 for line in mappings if len(line.split()) == 3)
    except (OSError, ValueError):
        return False


def git(repo: Path, *args: str, binary: bool = False):
    try:
        result = subprocess.run(["git", "-C", str(repo), *args], check=False,
                                capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        raise InstallDenied("git_preflight_unavailable") from None
    if result.returncode:
        raise InstallDenied("git_preflight_failed")
    return result.stdout if binary else result.stdout.decode("utf-8", "strict").strip()


def load_reviewed_source(repo: Path, role: str, source_sha: str, source_blob: str) -> bytes:
    if not SHA_RE.fullmatch(source_sha) or not SHA_RE.fullmatch(source_blob):
        raise InstallDenied("source_sha_invalid")
    root = Path(git(repo, "rev-parse", "--show-toplevel")).resolve(strict=True)
    if root != repo.resolve(strict=True):
        raise InstallDenied("repo_root_mismatch")
    if git(root, "remote", "get-url", "origin").rstrip("/") not in (REPO_URL, REPO_URL[:-4]):
        raise InstallDenied("repo_origin_mismatch")
    if git(root, "status", "--porcelain", "--untracked-files=all"):
        raise InstallDenied("repo_worktree_not_clean")
    remote = git(root, "ls-remote", "origin", "refs/heads/main").split()
    if git(root, "rev-parse", "HEAD") != source_sha or not remote or remote[0] != source_sha:
        raise InstallDenied("source_not_current_main")
    source_name, relative_target, _ = ROLE_MAP[role]
    source_path = f"{SOURCE_DIR}/{source_name}"
    if git(root, "rev-parse", f"{source_sha}:{source_path}") != source_blob:
        raise InstallDenied("source_blob_sha_mismatch")
    source = git(root, "show", f"{source_sha}:{source_path}", binary=True)
    if len(source) > 128 * 1024:
        raise InstallDenied("source_blob_too_large")
    readme = git(root, "show", f"{source_sha}:{SOURCE_DIR}/README.md", binary=True)
    mapping = f"`{source_path}` -> `{PROFILE_HOME / relative_target}`".encode()
    if readme.count(mapping) != 1:
        raise InstallDenied("profile_mapping_changed")
    return source


def _parse_compression_overlay(overlay: bytes) -> dict[str, dict[str, str]]:
    if not overlay or len(overlay) > 128 * 1024:
        raise InstallDenied("profile_overlay_size_invalid")
    try:
        text = overlay.decode("utf-8")
    except UnicodeDecodeError:
        raise InstallDenied("profile_overlay_encoding_invalid") from None
    sections: dict[str, dict[str, str]] = {}
    current = None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "\t" in line:
            raise InstallDenied("profile_overlay_indentation_invalid")
        if not line.startswith(" "):
            match = re.fullmatch(r"([A-Za-z0-9_-]+):", line)
            if not match:
                raise InstallDenied("profile_overlay_syntax_invalid")
            current = match.group(1)
            if current not in OVERLAY_KEYS:
                raise InstallDenied("profile_overlay_key_not_allowlisted")
            if current in sections:
                raise InstallDenied("profile_overlay_duplicate_section")
            sections[current] = {}
            continue
        if current is None or not line.startswith("  ") or line.startswith("   "):
            raise InstallDenied("profile_overlay_indentation_invalid")
        match = re.fullmatch(r"  ([A-Za-z0-9_-]+):\s*([A-Za-z0-9_.-]+)(?:\s+#.*)?", line)
        if not match:
            raise InstallDenied("profile_overlay_scalar_invalid")
        key, value = match.groups()
        if key not in OVERLAY_KEYS[current]:
            raise InstallDenied("profile_overlay_key_not_allowlisted")
        if key in sections[current]:
            raise InstallDenied("profile_overlay_duplicate_key")
        sections[current][key] = value
    if set(sections) != set(OVERLAY_KEYS) or sections["context"].get("engine") != "compressor":
        raise InstallDenied("profile_overlay_contract_invalid")
    return sections


def _document_structure_ok(lines: list[str]) -> bool:
    """True iff exactly one YAML document: no '---' separator anywhere and
    at most one '...' terminator, which must be trailing (only blank lines
    or comments may follow it)."""
    terminators = 0
    for index, line in enumerate(lines):
        body = line.strip()
        if body == "---" or body.startswith("--- "):
            return False
        if body == "..." or body.startswith("... "):
            terminators += 1
            if terminators > 1:
                return False
            for following in lines[index + 1:]:
                stripped = following.strip()
                if stripped and not stripped.startswith("#"):
                    return False
    return True


def _top_level_sections(lines: list[str]) -> list[tuple[str, int]]:
    sections = []
    for index, line in enumerate(lines):
        body = line.rstrip("\r\n")
        if not body or body.lstrip().startswith("#") or body[0].isspace():
            continue
        match = re.match(r"^([A-Za-z0-9_-]+)\s*:(.*)$", body)
        if match:
            sections.append((match.group(1), index))
    return sections


def _merge_overlay_section(lines: list[str], section: str, values: dict[str, str], newline: str) -> None:
    positions = [index for name, index in _top_level_sections(lines) if name == section]
    if len(positions) > 1:
        raise InstallDenied("profile_overlay_target_duplicate_section")
    if not positions:
        # A trailing '...' document terminator (present in the live COO
        # profile) must stay last: insert the new section BEFORE it, never
        # after. Content after '...' would start a second document and
        # fail YAML parsing of the merged profile.
        terminator = next(
            (i for i, line in enumerate(lines) if line.strip().startswith("...")), None)
        insert_at = terminator if terminator is not None else len(lines)
        if insert_at:
            if not lines[insert_at - 1].endswith(("\n", "\r")):
                lines[insert_at - 1] += newline
            if lines[insert_at - 1].strip():
                lines.insert(insert_at, newline)
                insert_at += 1
        lines.insert(insert_at, f"{section}:{newline}")
        insert_at += 1
        for offset, item in enumerate(
                f"  {key}: {value}{newline}" for key, value in values.items()):
            lines.insert(insert_at + offset, item)
        return

    start = positions[0]
    following = [index for _, index in _top_level_sections(lines) if index > start]
    end = min(following) if following else len(lines)
    matches: dict[str, list[int]] = {key: [] for key in values}
    for index in range(start + 1, end):
        body = lines[index].rstrip("\r\n")
        if not body.strip() or body.lstrip().startswith("#"):
            continue
        if "\t" in body:
            raise InstallDenied("profile_overlay_target_indentation_invalid")
        indent = len(body) - len(body.lstrip(" "))
        key_match = re.match(r"^\s+([A-Za-z0-9_-]+)\s*:", body)
        if key_match and key_match.group(1) in values and indent != 2:
            raise InstallDenied("profile_overlay_target_ambiguous")
        if indent == 2:
            direct = re.match(r"^  ([A-Za-z0-9_-]+)\s*:", body)
            if direct and direct.group(1) in values:
                matches[direct.group(1)].append(index)
    if any(len(indices) > 1 for indices in matches.values()):
        raise InstallDenied("profile_overlay_target_duplicate_key")

    missing = []
    for key, value in values.items():
        indices = matches[key]
        if not indices:
            missing.append(f"  {key}: {value}{newline}")
            continue
        index = indices[0]
        body = lines[index].rstrip("\r\n")
        key_match = re.fullmatch(r"(  " + re.escape(key) + r"\s*:\s*)(.*)", body)
        if not key_match:
            raise InstallDenied("profile_overlay_target_scalar_invalid")
        prefix, old_value = key_match.groups()
        value_part, separator, comment = old_value.partition(" #")
        if not value_part.strip() or value_part.strip().startswith(("&", "*", "[", "{", "|", ">")):
            raise InstallDenied("profile_overlay_target_scalar_invalid")
        ending = "\r\n" if lines[index].endswith("\r\n") else "\n" if lines[index].endswith("\n") else ""
        suffix = separator + comment if separator else ""
        lines[index] = f"{prefix}{value}{suffix}{ending}"
    if missing:
        if end == len(lines) and not lines[end - 1].endswith(("\n", "\r")):
            lines[end - 1] += newline
        lines[end:end] = missing


def merge_compression_overlay(original: bytes, overlay: bytes) -> bytes:
    """Merge only reviewed compressor keys; preserve every other profile byte."""
    sections = _parse_compression_overlay(overlay)
    if not original or len(original) > 128 * 1024:
        raise InstallDenied("profile_file_owner_or_mode_invalid")
    try:
        text = original.decode("utf-8")
    except UnicodeDecodeError:
        raise InstallDenied("installed_profile_encoding_invalid") from None
    lines = text.splitlines(keepends=True)
    endings = {"\r\n" if line.endswith("\r\n") else "\n" for line in lines if line.endswith("\n")}
    if len(endings) > 1 or any("\t" in line for line in lines):
        raise InstallDenied("installed_profile_indentation_invalid")
    newline = next(iter(endings), "\n")
    if not _document_structure_ok(lines):
        raise InstallDenied("installed_profile_multi_document")
    for section in ("context", "compression"):
        for name, index in _top_level_sections(lines):
            if name == section:
                body = lines[index].rstrip("\r\n")
                rest = body.split(":", 1)[1].strip()
                if rest and not rest.startswith("#"):
                    raise InstallDenied("profile_overlay_target_section_invalid")
        _merge_overlay_section(lines, section, sections[section], newline)
    merged = "".join(lines).encode("utf-8")
    if len(merged) > 128 * 1024:
        raise InstallDenied("profile_overlay_result_too_large")
    # Fail closed on any structurally invalid merge (multi-document,
    # duplicate top-level section, or a section left after '...').
    if not _document_structure_ok(lines):
        raise InstallDenied("profile_overlay_result_invalid")
    seen = [name for name, _ in _top_level_sections(lines)]
    if len(seen) != len(set(seen)):
        raise InstallDenied("profile_overlay_result_invalid")
    return merged


def ensure_drained(role: str, profile: str) -> None:
    if role not in ROLE_MAP:
        raise InstallDenied("role_not_allowlisted")
    if profile != NATIVE_CLI_PROFILE:
        raise InstallDenied("native_profile_invalid")
    if Path(os.environ.get("HOME", "")) != OPERATOR_HOME:
        raise InstallDenied("native_operator_home_invalid")
    cli = os.environ.get("MULTICA_CLI_PATH")
    if not cli or not Path(cli).is_absolute():
        raise InstallDenied("native_cli_path_invalid")
    # Keep the caller's operator environment; pass profile selection as separate argv items.
    cli_prefix = [cli, "--profile", profile]
    agents = json_command([*cli_prefix, "agent", "list", "--output", "json"])
    if not isinstance(agents, list) or any(not isinstance(agent, dict) for agent in agents):
        raise InstallDenied("agent_inventory_invalid")
    workspace_values = [agent.get("workspace_id") for agent in agents]
    if (not workspace_values or not all(isinstance(workspace_id, str) and workspace_id
                                        for workspace_id in workspace_values)
            or len(set(workspace_values)) != 1):
        raise InstallDenied("agent_workspace_ambiguous")
    if any(not isinstance(agent.get("id"), str) or not agent.get("id") for agent in agents):
        raise InstallDenied("agent_inventory_invalid")
    if len({agent["id"] for agent in agents}) != len(agents):
        raise InstallDenied("agent_inventory_invalid")
    workspace_id = workspace_values[0]
    selected = [agent for agent in agents if agent.get("name") == ROLE_MAP[role][2]]
    if len(selected) != 1:
        raise InstallDenied("role_agent_ambiguous")
    cursor = None
    for _ in range(100):
        args = [*cli_prefix, "agent", "tasks", selected[0]["id"], "--limit", "200", "--output", "json"]
        if cursor:
            args.extend(["--before", cursor])
        runs = json_command(args)
        if not isinstance(runs, list):
            raise InstallDenied("role_task_inventory_invalid")
        for run in runs:
            if (not isinstance(run, dict) or run.get("agent_id") != selected[0]["id"]
                    or run.get("workspace_id") != workspace_id or not isinstance(run.get("status"), str)):
                raise InstallDenied("role_task_identity_mismatch")
            if run["status"] in ACTIVE_TASKS:
                raise InstallDenied("role_tasks_not_drained")
        if len(runs) < 200:
            return
        last = runs[-1]
        if not isinstance(last, dict) or not last.get("created_at") or not last.get("id"):
            raise InstallDenied("role_task_inventory_incomplete")
        cursor = f"{last['created_at']}|{last['id']}"
    raise InstallDenied("role_task_inventory_limit_exceeded")


def _check_no_symlink(path: Path, *, allow_missing: bool = False) -> None:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            if allow_missing:
                break
            raise InstallDenied("path_component_unavailable") from None
        except OSError:
            raise InstallDenied("path_component_unavailable") from None
        if stat.S_ISLNK(info.st_mode):
            raise InstallDenied("symlink_refused")


def _read_open_file(fd: int) -> bytes:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_size <= 0 or info.st_size > 128 * 1024:
        raise InstallDenied("profile_file_owner_or_mode_invalid")
    os.lseek(fd, 0, os.SEEK_SET)
    chunks = []
    while True:
        block = os.read(fd, 65536)
        if not block:
            return b"".join(chunks)
        chunks.append(block)


def read_installed_profile(destination: Path, expected_old_sha: str) -> bytes:
    """Read and validate the exact baseline without exposing its contents."""
    if not re.fullmatch(r"[0-9a-f]{64}", expected_old_sha):
        raise InstallDenied("baseline_sha256_invalid")
    _check_no_symlink(destination)
    parent_info = destination.parent.stat()
    if parent_info.st_uid != PROFILE_UID or parent_info.st_mode & 0o022:
        raise InstallDenied("profile_directory_owner_or_mode_invalid")
    parent_fd = os.open(destination.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                        | getattr(os, "O_NOFOLLOW", 0))
    try:
        try:
            fd = os.open(destination.name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                         dir_fd=parent_fd)
        except OSError:
            raise InstallDenied("installed_profile_unavailable") from None
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid != PROFILE_UID or info.st_mode & 0o077
                    or info.st_size <= 0 or info.st_size > 128 * 1024):
                raise InstallDenied("profile_file_owner_or_mode_invalid")
            content = _read_open_file(fd)
        finally:
            os.close(fd)
    finally:
        os.close(parent_fd)
    if sha256(content) != expected_old_sha:
        raise InstallDenied("installed_profile_drift")
    return content


def _replace_open_file(fd: int, content: bytes) -> None:
    os.ftruncate(fd, 0)
    os.lseek(fd, 0, os.SEEK_SET)
    remaining = memoryview(content)
    while remaining:
        written = os.write(fd, remaining)
        if written <= 0:
            raise OSError("short rollback snapshot write")
        remaining = remaining[written:]
    os.fsync(fd)


def _write_atomic(directory_fd: int, name: str, content: bytes, uid: int, gid: int, mode: int,
                  *, before_replace=None, replaced=None) -> None:
    temp_name = f".profile-{os.getpid()}-{time.time_ns()}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(temp_name, flags, mode, dir_fd=directory_fd)
    try:
        os.fchown(fd, uid, gid)
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            fd = -1
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if before_replace is not None:
            before_replace()
        os.replace(temp_name, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
        if replaced is not None:
            replaced[0] = True
        os.fsync(directory_fd)
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(temp_name, dir_fd=directory_fd)
        except FileNotFoundError:
            pass


def install(destination: Path, content: bytes, expected_old_sha: str) -> str:
    _check_no_symlink(destination)
    parent_info = destination.parent.stat()
    if parent_info.st_uid != PROFILE_UID or parent_info.st_mode & 0o022:
        raise InstallDenied("profile_directory_owner_or_mode_invalid")
    parent_fd = os.open(destination.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))
    backup_fd = -1
    old_fd = -1
    backup_path = None
    replaced = [False]
    try:
        try:
            fcntl.flock(parent_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise InstallDenied("profile_install_in_progress") from None
        except OSError:
            raise InstallDenied("profile_directory_lock_unavailable") from None
        old_fd = os.open(destination.name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=parent_fd)
        old_info = os.fstat(old_fd)
        if (not stat.S_ISREG(old_info.st_mode) or old_info.st_nlink != 1
                or old_info.st_uid != PROFILE_UID or old_info.st_mode & 0o077
                or old_info.st_size <= 0 or old_info.st_size > 128 * 1024):
            raise InstallDenied("profile_file_owner_or_mode_invalid")
        old_bytes = _read_open_file(old_fd)
        if sha256(old_bytes) != expected_old_sha:
            raise InstallDenied("installed_profile_drift")
        _check_no_symlink(BACKUP_HOME, allow_missing=True)
        BACKUP_HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
        _check_no_symlink(BACKUP_HOME)
        backup_info = BACKUP_HOME.lstat()
        if not stat.S_ISDIR(backup_info.st_mode) or backup_info.st_uid != ROOT_UID:
            raise InstallDenied("backup_directory_owner_or_type_invalid")
        os.chmod(BACKUP_HOME, 0o700)
        backup_dir = os.open(BACKUP_HOME, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))
        try:
            backup_name = f"{destination.parent.parent.parent.name}-{time.time_ns()}-{os.getpid()}.rollback"
            backup_fd = os.open(backup_name, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600, dir_fd=backup_dir)
            backup_path = BACKUP_HOME / backup_name
            with os.fdopen(backup_fd, "wb", closefd=False) as stream:
                stream.write(old_bytes)
                stream.flush()
                os.fsync(stream.fileno())
            os.fsync(backup_dir)
        finally:
            os.close(backup_dir)
        try:
            def verify_baseline() -> None:
                current = os.stat(destination.name, dir_fd=parent_fd, follow_symlinks=False)
                if (current.st_dev, current.st_ino) != (old_info.st_dev, old_info.st_ino):
                    raise InstallDenied("profile_changed_during_preflight")
                current_bytes = _read_open_file(old_fd)
                if current_bytes != old_bytes or sha256(current_bytes) != expected_old_sha:
                    raise InstallDenied("installed_profile_drift")

            _write_atomic(parent_fd, destination.name, content, old_info.st_uid,
                          old_info.st_gid, stat.S_IMODE(old_info.st_mode),
                          before_replace=verify_baseline, replaced=replaced)
            # Re-read the detached inode after rename to catch edits after the pre-replace check.
            overwritten_bytes = _read_open_file(old_fd)
            if overwritten_bytes != old_bytes or sha256(overwritten_bytes) != expected_old_sha:
                raise InstallDenied("installed_profile_drift")
            verify_fd = os.open(destination.name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=parent_fd)
            try:
                installed = os.read(verify_fd, len(content) + 1)
                installed_info = os.fstat(verify_fd)
            finally:
                os.close(verify_fd)
            if (installed != content or installed_info.st_uid != old_info.st_uid
                    or installed_info.st_gid != old_info.st_gid
                    or stat.S_IMODE(installed_info.st_mode) != stat.S_IMODE(old_info.st_mode)):
                raise InstallDenied("installed_profile_readback_mismatch")
        except Exception:
            if replaced[0]:
                rollback_bytes = _read_open_file(old_fd)
                if rollback_bytes != old_bytes:
                    # Preserve the exact bytes observed at the replacement boundary for rollback.
                    _replace_open_file(backup_fd, rollback_bytes)
                    old_bytes = rollback_bytes
                _write_atomic(parent_fd, destination.name, old_bytes, old_info.st_uid,
                              old_info.st_gid, stat.S_IMODE(old_info.st_mode))
                check_fd = os.open(destination.name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=parent_fd)
                try:
                    if _read_open_file(check_fd) != old_bytes:
                        raise InstallDenied("profile_rollback_readback_failed")
                finally:
                    os.close(check_fd)
            elif backup_path is not None:
                backup_path.unlink(missing_ok=True)
            raise
        return str(BACKUP_HOME / backup_name)
    finally:
        if backup_fd >= 0:
            os.close(backup_fd)
        if old_fd >= 0:
            os.close(old_fd)
        os.close(parent_fd)


def read_rollback_backup(backup: Path) -> bytes:
    _check_no_symlink(backup)
    if backup.parent != BACKUP_HOME:
        raise InstallDenied("rollback_backup_path_invalid")
    try:
        fd = os.open(backup, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise InstallDenied("rollback_backup_unavailable") from None
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != ROOT_UID or info.st_mode & 0o077
                or info.st_nlink != 1 or info.st_size <= 0 or info.st_size > 128 * 1024):
            raise InstallDenied("rollback_backup_owner_or_mode_invalid")
        chunks = []
        while True:
            block = os.read(fd, 65536)
            if not block:
                break
            chunks.append(block)
        return b"".join(chunks)
    finally:
        os.close(fd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=sorted(ROLE_MAP), required=True)
    parser.add_argument("--multica-profile", choices=[NATIVE_CLI_PROFILE], required=True,
                        help="explicit native operator CLI profile used for the drain check")
    parser.add_argument("--source-sha", required=True, help="approved protected-main commit SHA")
    parser.add_argument("--source-blob-sha", required=True, help="git blob SHA for this role's config file")
    parser.add_argument("--expected-before-sha256", required=True)
    parser.add_argument("--rollback-backup", type=Path,
                        help="restore a previously retained private backup instead of installing source bytes")
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[4])
    parser.add_argument("--apply", action="store_true", help="root-operator install; default is preflight only")
    args = parser.parse_args(argv)
    try:
        if not re.fullmatch(r"[0-9a-f]{64}", args.expected_before_sha256):
            raise InstallDenied("baseline_sha256_invalid")
        if args.apply and not is_host_root():
            raise InstallDenied("host_root_operator_required")
        source = load_reviewed_source(args.repo, args.role, args.source_sha, args.source_blob_sha)
        _, relative_target, _ = ROLE_MAP[args.role]
        destination = PROFILE_HOME / relative_target
        ensure_drained(args.role, args.multica_profile)
        baseline = read_installed_profile(destination, args.expected_before_sha256)
        content = source
        if args.rollback_backup is not None:
            content = read_rollback_backup(args.rollback_backup)
        elif args.role in OVERLAY_ROLES:
            content = merge_compression_overlay(baseline, source)
        if content == baseline:
            result = {"role": args.role, "source_sha": args.source_sha,
                      "source_blob_sha": args.source_blob_sha, "destination": str(destination),
                      "current_sha256": sha256(baseline), "no_change": True}
            if not args.apply:
                result["preflight"] = "no_change"
            print(json.dumps(result, sort_keys=True))
            return 0
        if args.apply:
            # Native task inventory is checked again at the mutation boundary.
            ensure_drained(args.role, args.multica_profile)
            backup = install(destination, content, args.expected_before_sha256)
            print(json.dumps({"installed": True, "role": args.role, "source_sha": args.source_sha,
                              "source_blob_sha": args.source_blob_sha, "installed_sha256": sha256(content),
                              "rollback": args.rollback_backup is not None,
                              "rollback_backup": backup}, sort_keys=True))
        else:
            print(json.dumps({"preflight": "pass", "role": args.role, "source_sha": args.source_sha,
                              "source_blob_sha": args.source_blob_sha, "destination": str(destination),
                              "expected_before_sha256": args.expected_before_sha256,
                              "changed": True}, sort_keys=True))
        return 0
    except (InstallDenied, OSError) as exc:
        reason = str(exc) if isinstance(exc, InstallDenied) else "profile_install_failed"
        print(json.dumps({"installed": False, "reason": reason}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
