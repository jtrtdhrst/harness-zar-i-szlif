#!/usr/bin/env python3
"""Apply one reviewed Harness Hermes role profile on demand.

This is an operator-invoked, root-only transaction, not a daemon or scheduler.
It refuses by default and has no path override: source and destination mappings
are fixed to the reviewed README contract. All admission checks run immediately
before the atomic replacement.
"""
from __future__ import annotations

import argparse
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
SOURCE_ROOT = "ops/harness/runtime/hermes-profiles"
ROOT_HOME = Path("/srv/multica-zar/hermes-native-agent-homes")
ROLE_MAP = {
    "harness-engineer": ("harness-engineer.config.yaml", "harness-engineer/profiles/harness-engineer/config.yaml"),
    "engineer": ("engineer.config.yaml", "engineer/profiles/engineer/config.yaml"),
    "mcp-engineer": ("mcp-engineer.config.yaml", "mcp-engineer/profiles/mcp-engineer/config.yaml"),
    "ui-qa": ("ui-qa.config.yaml", "ui-qa/profiles/ui-qa/config.yaml"),
}
COO_ID = "774ab8a9-4e60-42a1-af03-c1c09860c15f"
CHO_LOGIN = "multica-zar-i-szlif[bot]"
HOLD_ISSUE = "01a1e0ac-5d9e-7c46-8add-67be5ff69dcc"
ROLE_AGENT_NAMES = {
    "harness-engineer": "Harness Engineer",
    "engineer": "Engineer",
    "mcp-engineer": "MCP Engineer",
    "ui-qa": "UI QA",
}
ACTIVE = {"queued", "dispatched", "running", "waiting_local_directory"}
SHA_RE = re.compile(r"[0-9a-f]{40}\Z")


class Denied(RuntimeError):
    """Stable fail-closed admission or transaction failure."""


def run(args: list[str], *, timeout: int = 30) -> str:
    try:
        result = subprocess.run(args, check=False, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        raise Denied("required_native_command_unavailable") from None
    if result.returncode:
        raise Denied("required_native_check_failed:" + Path(args[0]).name)
    if len(result.stdout) > 2_000_000:
        raise Denied("native_response_too_large")
    return result.stdout


def json_command(args: list[str]) -> object:
    try:
        return json.loads(run(args))
    except (ValueError, UnicodeError):
        raise Denied("native_response_invalid_json") from None


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def repo_root(repo: Path) -> Path:
    root = Path(run(["git", "-C", str(repo), "rev-parse", "--show-toplevel"]).strip()).resolve(strict=True)
    if root != repo.resolve(strict=True):
        raise Denied("repo_root_mismatch")
    if run(["git", "-C", str(root), "remote", "get-url", "origin"]).strip().rstrip("/") not in (REPO_URL, REPO_URL[:-4]):
        raise Denied("repo_origin_mismatch")
    if run(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"]).strip():
        raise Denied("repo_worktree_not_clean")
    return root


def verify_source(root: Path, source_sha: str, source_path: str, destination_path: str) -> bytes:
    if not SHA_RE.fullmatch(source_sha):
        raise Denied("source_sha_invalid")
    local = run(["git", "-C", str(root), "rev-parse", "HEAD"]).strip()
    remote = run(["git", "-C", str(root), "ls-remote", "origin", "refs/heads/main"]).split()
    if local != source_sha or not remote or remote[0] != source_sha:
        raise Denied("source_not_current_protected_main")
    blob = run(["git", "-C", str(root), "rev-parse", f"{source_sha}:{source_path}"]).strip()
    raw = subprocess.run(["git", "-C", str(root), "show", f"{source_sha}:{source_path}"], check=False, capture_output=True, timeout=20)
    if raw.returncode or len(raw.stdout) > 128 * 1024:
        raise Denied("source_blob_unavailable")
    if not re.fullmatch(r"[0-9a-f]{40}", blob):
        raise Denied("source_blob_invalid")
    try:
        readme = subprocess.run(["git", "-C", str(root), "show", f"{source_sha}:{SOURCE_ROOT}/README.md"],
                                check=False, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        raise Denied("source_mapping_unavailable") from None
    if readme.returncode:
        raise Denied("source_mapping_unavailable")
    source_line = f"`{source_path}` -> `{destination_path}`".encode()
    if readme.stdout.count(source_line) != 1:
        raise Denied("source_destination_mapping_changed")
    return raw.stdout


def verify_pr_review_and_checks(source_sha: str) -> tuple[int, str]:
    prs = json_command(["gh", "api", f"repos/{REPO}/commits/{source_sha}/pulls"])
    if not isinstance(prs, list):
        raise Denied("merged_pr_lookup_invalid")
    matched = [p for p in prs if isinstance(p, dict) and p.get("base", {}).get("ref") == "main"
               and p.get("merged_at") and p.get("merge_commit_sha") == source_sha]
    if len(matched) != 1:
        raise Denied("unique_merged_main_pr_missing")
    pr = matched[0]
    number = pr.get("number")
    head = pr.get("head", {}).get("sha")
    if not isinstance(number, int) or not SHA_RE.fullmatch(str(head or "")):
        raise Denied("merged_pr_identity_invalid")
    reviews = json_command(["gh", "api", f"repos/{REPO}/pulls/{number}/reviews"])
    if not isinstance(reviews, list) or not any(
        r.get("state") == "APPROVED" and r.get("commit_id") == head
        and r.get("user", {}).get("login") == CHO_LOGIN for r in reviews if isinstance(r, dict)
    ):
        raise Denied("independent_exact_head_cho_review_missing")
    rules = json_command(["gh", "api", f"repos/{REPO}/rules/branches/main"])
    required = {}
    for rule in rules if isinstance(rules, list) else []:
        if isinstance(rule, dict) and rule.get("type") == "required_status_checks":
            if rule.get("parameters", {}).get("strict_required_status_checks_policy") is not True:
                raise Denied("strict_required_checks_policy_missing")
            for check in rule.get("parameters", {}).get("required_status_checks", []):
                required[check.get("context")] = check.get("integration_id")
    if not required:
        raise Denied("required_checks_policy_unavailable")
    checks = json_command(["gh", "api", f"repos/{REPO}/commits/{head}/check-runs"])
    check_runs = checks.get("check_runs") if isinstance(checks, dict) else None
    seen = {}
    for check in check_runs or []:
        if isinstance(check, dict):
            seen[check.get("name")] = (check.get("conclusion"), (check.get("app") or {}).get("id"))
    if any(seen.get(name) != ("success", app_id) for name, app_id in required.items()):
        raise Denied("required_exact_head_checks_not_green")
    return number, head


def verify_issue_and_release(issue_id: str, source_sha: str, number: int, head: str) -> None:
    if not re.fullmatch(r"[0-9a-f-]{36}", issue_id):
        raise Denied("issue_id_invalid")
    issue = json_command(["multica", "issue", "get", issue_id, "--output", "json"])
    if not isinstance(issue, dict) or issue.get("status") != "awaiting_deployment" or issue.get("assignee_id") != COO_ID:
        raise Denied("coo_release_stage_not_admitted")
    identifier = issue.get("identifier")
    if not isinstance(identifier, str) or not re.fullmatch(r"ZARI-[0-9]+", identifier):
        raise Denied("issue_identifier_invalid")
    # Reuse the canonical native release verifier. It binds issue↔PR, exact
    # source/head, independent review, completed reviewer/COO runs, signed COO
    # approval, and both persisted and live HOLD state; self-asserted JSON is
    # deliberately not accepted here.
    verifier = Path(__file__).resolve().parents[2] / "release" / "multica_native_release_gate.py"
    run([sys.executable, str(verifier), "--repo", REPO, "--pr", str(number),
         "--head-sha", head, "--merge-sha", source_sha, "--issue-ref", identifier], timeout=45)


def verify_tasks_drained(role: str) -> None:
    agents = json_command(["multica", "agent", "list", "--output", "json"])
    if not isinstance(agents, list):
        raise Denied("agent_inventory_unavailable")
    wanted = [a for a in agents if isinstance(a, dict) and a.get("name") == ROLE_AGENT_NAMES[role]]
    if len(wanted) != 1 or not isinstance(wanted[0].get("id"), str):
        raise Denied("role_agent_identity_ambiguous")
    agent_id = wanted[0]["id"]
    cursor = None
    for _ in range(100):
        args = ["multica", "agent", "tasks", agent_id, "--limit", "200", "--output", "json"]
        if cursor:
            args += ["--before", cursor]
        rows = json_command(args)
        if not isinstance(rows, list):
            raise Denied("role_task_inventory_invalid")
        if any(isinstance(row, dict) and row.get("status") in ACTIVE for row in rows):
            raise Denied("role_tasks_not_drained")
        if len(rows) < 200:
            return
        last = rows[-1]
        if not isinstance(last, dict) or not last.get("created_at") or not last.get("id"):
            raise Denied("role_task_inventory_incomplete")
        cursor = f"{last['created_at']}|{last['id']}"
    raise Denied("role_task_inventory_limit_exceeded")


def _no_symlink_path(path: Path) -> None:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            raise Denied("profile_destination_component_missing") from None
        if stat.S_ISLNK(info.st_mode):
            raise Denied("profile_destination_symlink_refused")


def atomic_replace(destination: Path, content: bytes, expected_before_sha: str, backup_root: Path) -> str:
    _no_symlink_path(destination)
    st = destination.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise Denied("profile_destination_not_unique_regular_file")
    if st.st_uid != 997 or st.st_mode & 0o077:
        raise Denied("profile_destination_owner_or_mode_invalid")
    original = destination.read_bytes()
    if sha256(original) != expected_before_sha:
        raise Denied("installed_profile_drift")
    backup_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup_info = backup_root.lstat()
    if not stat.S_ISDIR(backup_info.st_mode) or backup_info.st_uid != 0:
        raise Denied("rollback_directory_owner_or_type_invalid")
    os.chmod(backup_root, 0o700)
    backup = backup_root / f"{destination.parent.parent.parent.name}-{int(time.time())}-{os.getpid()}.rollback"
    fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(original)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        backup.unlink(missing_ok=True)
        raise
    fd, temp_name = tempfile.mkstemp(prefix=".profile-", dir=destination.parent)
    temp = Path(temp_name)
    try:
        os.fchown(fd, st.st_uid, st.st_gid)
        os.fchmod(fd, stat.S_IMODE(st.st_mode))
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, destination)
        dir_fd = os.open(destination.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
        if sha256(destination.read_bytes()) != sha256(content):
            raise Denied("installed_profile_readback_mismatch")
        return str(backup)
    except Exception:
        temp.unlink(missing_ok=True)
        # Roll back exact bytes and preserve the original metadata.
        rollback_fd, rollback_name = tempfile.mkstemp(prefix=".profile-rollback-", dir=destination.parent)
        try:
            os.fchown(rollback_fd, st.st_uid, st.st_gid)
            os.fchmod(rollback_fd, stat.S_IMODE(st.st_mode))
            with os.fdopen(rollback_fd, "wb") as stream:
                stream.write(original)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(rollback_name, destination)
        finally:
            Path(rollback_name).unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[4])
    parser.add_argument("--role", required=True, choices=sorted(ROLE_MAP))
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--expected-before-sha", required=True)
    parser.add_argument("--issue-id", required=True)
    parser.add_argument("--apply", action="store_true", help="perform the atomic replacement; default is dry-run")
    args = parser.parse_args(argv)
    try:
        if args.apply and os.geteuid() != 0:
            raise Denied("root_required_for_apply")
        root = repo_root(args.repo)
        source_name, relative_destination = ROLE_MAP[args.role]
        source_path = f"{SOURCE_ROOT}/{source_name}"
        destination = ROOT_HOME / relative_destination
        source = verify_source(root, args.source_sha, source_path, str(destination))
        number, head = verify_pr_review_and_checks(args.source_sha)
        verify_issue_and_release(args.issue_id, args.source_sha, number, head)
        verify_tasks_drained(args.role)
        if not SHA_RE.fullmatch(args.expected_before_sha):
            raise Denied("expected_installed_sha_invalid")
        _no_symlink_path(destination)
        current_sha = sha256(destination.read_bytes())
        if current_sha == sha256(source):
            print(json.dumps({"already_installed": True, "role": args.role,
                              "source_sha": args.source_sha, "installed_sha256": current_sha}, sort_keys=True))
            return 0
        if current_sha != args.expected_before_sha:
            raise Denied("installed_profile_drift")
        if not args.apply:
            print(json.dumps({"admitted": True, "mode": "dry-run", "role": args.role,
                              "source_sha": args.source_sha, "source_sha256": sha256(source),
                              "destination": str(destination), "before_sha256": args.expected_before_sha}, sort_keys=True))
            return 0
        # Close the admission window as far as the native task API permits:
        # re-read every role run immediately before the filesystem transaction.
        verify_tasks_drained(args.role)
        backup = atomic_replace(destination, source, args.expected_before_sha,
                                Path("/var/backups/multica/hermes-profiles"))
        print(json.dumps({"applied": True, "role": args.role, "source_sha": args.source_sha,
                          "installed_sha256": sha256(destination.read_bytes()), "backup": backup}, sort_keys=True))
        return 0
    except (Denied, OSError) as exc:
        reason = str(exc) if isinstance(exc, Denied) else "profile_transaction_failed"
        print(json.dumps({"applied": False, "reason": reason}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
