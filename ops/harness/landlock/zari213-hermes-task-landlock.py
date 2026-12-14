#!/usr/bin/python3
"""Root-owned native Multica Hermes launcher with Linux Landlock per-task filesystem scope.

The daemon remains the sole writer of the shared Git bare cache. The child
receives no access to .repos or another task's workspace. Landlock restrictions
are inherited by exec and all descendants, including CLI subprocesses.
"""
import ctypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

TARGET = "/srv/multica-zar/hermes-stage-v1.0.3/data/hermes-agent/.hermes/bin/hermes"
LAUNCHER_PATH = "/usr/local/libexec/zari213-hermes-task-landlock"
MANIFEST_PATH = "/usr/local/libexec/zari213-hermes-task-landlock.manifest.json"
INSTALL_UID = 0
INSTALL_GID = 0
ROOT = Path("/srv/multica-zar/workspaces")
UID_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")
# Root-owned, independently reviewed identity/provider authority. Never derive
# this mapping from task-writable profile YAML or MULTICA_AGENT_NAME alone.
ROLE_AGENT_IDS = {
    "engineer": "3ae3fe95-5120-4053-8ab5-345f94b3a6e1",
    "cho": "19eb944f-ff52-4fbd-ba67-56924764591b",
    "cmo": "9317c1ca-827a-432c-9aa3-f9af08ae1e06",
    "coo": "774ab8a9-4e60-42a1-af03-c1c09860c15f",
    "cto": "3a54e0b4-6526-4de5-a1fd-e66e205cb3b4",
    "designer": "90ffbaaa-1a73-47ef-9955-ecc62f139205",
    "email-creative": "3baae56b-3a39-4dc1-8f2b-9cd36209f0a0",
    "harness-engineer": "c1c8b457-e602-4eda-8ac7-67b994348878",
    "lifecycle-ops": "7b96cbd5-f7a9-4d53-8ad2-dd77410801f7",
    "mascot-designer": "64e83444-0f11-4b7a-adb5-4d682fbdc75e",
    "mcp-engineer": "25699638-4a0f-4a0d-acdb-01aad0a27ba6",
    "ui-qa": "fd8b1d38-13bc-469e-93b2-37140994f5ce",
}
CODEX_ROLES = frozenset(ROLE_AGENT_IDS)
# Preserve only the existing CTO-specific OpenCode fallback.
OPENCODE_ROLES = frozenset({"cto"})

UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
HARNESS_PROJECT_ID = "d48d10af-68ec-4d93-9c1e-11a087df16a1"
HARNESS_AGENT_ID = "c1c8b457-e602-4eda-8ac7-67b994348878"
HARNESS_REPO_URL = "https://github.com/jtrtdhrst/harness-zar-i-szlif.git"
HARNESS_REPO_NAME = "harness-zar-i-szlif"
GIT = "/usr/bin/git"
GIT_ENV = {
    "HOME": "/nonexistent",
    "PATH": "/usr/bin:/bin",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_NO_REPLACE_OBJECTS": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "LC_ALL": "C",
    "LANG": "C",
}


def _read_fd(fd, *, limit):
    chunks = []
    total = 0
    os.lseek(fd, 0, os.SEEK_SET)
    while True:
        block = os.read(fd, min(65536, limit + 1 - total))
        if not block:
            return b"".join(chunks)
        total += len(block)
        if total > limit:
            raise ValueError("installed_asset_too_large")
        chunks.append(block)


def _sha256_fd(fd, *, limit):
    digest = hashlib.sha256()
    total = 0
    os.lseek(fd, 0, os.SEEK_SET)
    while True:
        block = os.read(fd, min(1024 * 1024, limit + 1 - total))
        if not block:
            return digest.hexdigest()
        total += len(block)
        if total > limit:
            raise ValueError("installed_asset_too_large")
        digest.update(block)


def verified_target_fd():
    """Open only the immutable, manifest-pinned Hermes executable for exec."""
    manifest_fd = launcher_fd = target_fd = -1
    try:
        manifest_fd = os.open(MANIFEST_PATH, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        info = os.fstat(manifest_fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != INSTALL_UID
                or info.st_gid != INSTALL_GID or stat.S_IMODE(info.st_mode) != 0o644
                or info.st_nlink != 1):
            raise ValueError("installed_manifest_permissions_invalid")
        try:
            data = json.loads(_read_fd(manifest_fd, limit=16384).decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            raise ValueError("installed_manifest_invalid") from None
        required = {
            "schema_version", "source_sha", "source_blob_sha", "launcher_sha256",
            "target_path", "target_resolved_path", "target_sha256", "target_uid",
            "target_gid", "target_mode",
        }
        if (not isinstance(data, dict) or set(data) != required
                or data.get("schema_version") != 1
                or not re.fullmatch(r"[0-9a-f]{40}", str(data.get("source_sha", "")))
                or not re.fullmatch(r"[0-9a-f]{40}", str(data.get("source_blob_sha", "")))
                or not re.fullmatch(r"[0-9a-f]{64}", str(data.get("launcher_sha256", "")))
                or not re.fullmatch(r"[0-9a-f]{64}", str(data.get("target_sha256", "")))
                or data.get("target_path") != TARGET):
            raise ValueError("installed_manifest_invalid")
        launcher_fd = os.open(LAUNCHER_PATH, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        launcher = os.fstat(launcher_fd)
        if (not stat.S_ISREG(launcher.st_mode) or launcher.st_uid != INSTALL_UID
                or launcher.st_gid != INSTALL_GID or stat.S_IMODE(launcher.st_mode) != 0o755
                or launcher.st_nlink != 1
                or _sha256_fd(launcher_fd, limit=256 * 1024) != data["launcher_sha256"]):
            raise ValueError("installed_launcher_hash_mismatch")
        target_fd = os.open(TARGET, os.O_RDONLY | os.O_CLOEXEC)
        target = os.fstat(target_fd)
        resolved = os.readlink(f"/proc/self/fd/{target_fd}")
        if (not stat.S_ISREG(target.st_mode) or not target.st_mode & 0o111
                or target.st_mode & 0o022 or target.st_nlink != 1
                or resolved.endswith(" (deleted)")
                or resolved != data["target_resolved_path"]
                or target.st_uid != data["target_uid"]
                or target.st_gid != data["target_gid"]
                or stat.S_IMODE(target.st_mode) != data["target_mode"]
                or _sha256_fd(target_fd, limit=512 * 1024 * 1024) != data["target_sha256"]):
            raise ValueError("installed_hermes_hash_mismatch")
        os.close(manifest_fd)
        manifest_fd = -1
        os.close(launcher_fd)
        launcher_fd = -1
        return target_fd
    except OSError:
        if target_fd >= 0:
            os.close(target_fd)
        raise ValueError("installed_manifest_unavailable") from None
    except Exception:
        if target_fd >= 0:
            os.close(target_fd)
        raise
    finally:
        if manifest_fd >= 0:
            os.close(manifest_fd)
        if launcher_fd >= 0:
            os.close(launcher_fd)


def exec_verified_target(argv, *, fd=None):
    """Exec the checked open file descriptor; never re-resolve a mutable path."""
    if fd is None:
        fd = verified_target_fd()
    try:
        # A shebang-based Hermes entrypoint needs the descriptor to survive exec.
        os.set_inheritable(fd, True)
        # Use libc fexecve rather than re-resolving TARGET. The descriptor
        # must remain inheritable for Linux to execute a shebang entrypoint.
        target_argv = [TARGET, *argv]
        argv_bytes = [os.fsencode(arg) for arg in target_argv]
        env_bytes = [os.fsencode(key + "=" + value)
                     for key, value in os.environ.items()]
        argv_array = (ctypes.c_char_p * (len(argv_bytes) + 1))(
            *argv_bytes, None)
        env_array = (ctypes.c_char_p * (len(env_bytes) + 1))(
            *env_bytes, None)
        libc = ctypes.CDLL(None, use_errno=True)
        fexecve = libc.fexecve
        fexecve.argtypes = (ctypes.c_int, ctypes.POINTER(ctypes.c_char_p),
                            ctypes.POINTER(ctypes.c_char_p))
        fexecve.restype = ctypes.c_int
        fexecve(fd, argv_array, env_array)
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    finally:
        os.close(fd)


class TaskCheckoutDenied(ValueError):
    """Task context or checkout materialization is not safely verifiable."""


@dataclass(frozen=True)
class TaskCheckoutAuthorization:
    issue_id: str
    identifier: str
    project_id: str
    repo_url: str
    ref: str


def _native_cli_json(cli_path, args, *, cwd, runner=None):
    if not cli_path or not Path(cli_path).is_absolute():
        raise TaskCheckoutDenied("native_cli_path_invalid")
    argv = [cli_path, *args, "--output", "json"]
    try:
        if runner is None:
            result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True,
                                    timeout=20, check=False)
            if result.returncode:
                raise TaskCheckoutDenied("native_task_read_failed")
            raw = result.stdout
        else:
            raw = runner(argv, cwd=cwd)
        if len(raw) > 1_000_000:
            raise TaskCheckoutDenied("native_task_response_too_large")
        import json
        return json.loads(raw)
    except TaskCheckoutDenied:
        raise
    except Exception:
        raise TaskCheckoutDenied("native_task_response_invalid") from None


def verify_harness_task_checkout(*, task_root, workdir, task_id, agent_id,
                                 workspace_id, cli_path, runner=None):
    """Bind checkout to this active task, assignee, project, and repo resource."""
    root = Path(task_root).resolve(strict=True)
    cwd = Path(workdir).resolve(strict=True)
    if (not UUID.fullmatch(task_id or "") or not UUID.fullmatch(agent_id or "")
            or not UUID.fullmatch(workspace_id or "") or cwd.parent != root
            or agent_id != HARNESS_AGENT_ID):
        raise TaskCheckoutDenied("task_scope_or_role_mismatch")
    match = re.fullmatch(r"zari-(\d+)-([a-f0-9]{12})", root.name.lower())
    if (not match or match.group(2) != task_id.replace("-", "").lower()[-12:]):
        raise TaskCheckoutDenied("task_issue_binding_missing")
    identifier = f"ZARI-{match.group(1)}"
    issue = _native_cli_json(cli_path, ["issue", "get", identifier], cwd=cwd,
                             runner=runner)
    if (issue.get("identifier") != identifier or issue.get("assignee_id") != agent_id
            or issue.get("assignee_type") != "agent"
            or issue.get("project_id") != HARNESS_PROJECT_ID
            or issue.get("workspace_id") != workspace_id
            or issue.get("status") not in {"todo", "in_progress"}):
        raise TaskCheckoutDenied("issue_scope_mismatch")
    runs = _native_cli_json(cli_path, ["issue", "runs", issue["id"], "--active"],
                            cwd=cwd, runner=runner)
    current = [run for run in runs if run.get("id") == task_id
               and run.get("issue_id") == issue["id"]
               and run.get("agent_id") == agent_id
               and run.get("status") == "running"]
    if len(current) != 1 or len(runs) != 1:
        raise TaskCheckoutDenied("active_task_run_mismatch")
    resources = _native_cli_json(
        cli_path, ["project", "resource", "list", HARNESS_PROJECT_ID], cwd=cwd,
        runner=runner)
    repos = [resource for resource in resources
             if resource.get("resource_type") == "github_repo"
             and resource.get("workspace_id") == workspace_id]
    if len(repos) != 1:
        raise TaskCheckoutDenied("project_repo_resource_ambiguous")
    resource = repos[0]
    ref = (resource.get("resource_ref") or {}).get("ref")
    url = (resource.get("resource_ref") or {}).get("url")
    if (resource.get("project_id") != HARNESS_PROJECT_ID
            or url != HARNESS_REPO_URL or ref != "main"):
        raise TaskCheckoutDenied("project_repo_resource_mismatch")
    return TaskCheckoutAuthorization(issue["id"], identifier,
                                     HARNESS_PROJECT_ID, url, ref)


def _git_output(args, *, cwd):
    try:
        result = subprocess.run(
            [GIT, "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
             *args], cwd=cwd, env=GIT_ENV, capture_output=True, text=True,
            timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise TaskCheckoutDenied("git_materialization_unavailable") from None
    if result.returncode:
        raise TaskCheckoutDenied("git_materialization_failed")
    return result.stdout.strip()


def _copy_checkout_entry(source_fd, name, destination_fd):
    """Copy one worktree entry without following symlinks or copying metadata."""
    if name == ".git":
        raise TaskCheckoutDenied("nested_git_metadata_unsupported")
    try:
        info = os.stat(name, dir_fd=source_fd, follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode):
            os.symlink(os.readlink(name, dir_fd=source_fd), name,
                       dir_fd=destination_fd)
            return
        if stat.S_ISDIR(info.st_mode):
            os.mkdir(name, 0o700, dir_fd=destination_fd)
            source_child = os.open(
                name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=source_fd)
            destination_child = os.open(
                name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=destination_fd)
            try:
                opened = os.fstat(source_child)
                if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                    raise TaskCheckoutDenied("native_checkout_changed_during_copy")
                for child in os.listdir(source_child):
                    _copy_checkout_entry(source_child, child, destination_child)
                os.fchmod(destination_child, stat.S_IMODE(info.st_mode) & 0o777)
            finally:
                os.close(source_child)
                os.close(destination_child)
            return
        if not stat.S_ISREG(info.st_mode):
            raise TaskCheckoutDenied("native_checkout_special_file")
        if info.st_nlink != 1:
            raise TaskCheckoutDenied("native_checkout_hardlinked_file")
        source_file = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=source_fd)
        destination_file = -1
        try:
            opened = os.fstat(source_file)
            if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                    or (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino)):
                raise TaskCheckoutDenied("native_checkout_changed_during_copy")
            destination_file = os.open(
                name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600, dir_fd=destination_fd)
            while True:
                block = os.read(source_file, 1024 * 1024)
                if not block:
                    break
                view = memoryview(block)
                while view:
                    written = os.write(destination_file, view)
                    if written <= 0:
                        raise OSError("short worktree copy")
                    view = view[written:]
            os.fchmod(destination_file, stat.S_IMODE(info.st_mode) & 0o777)
        finally:
            os.close(source_file)
            if destination_file >= 0:
                os.close(destination_file)
    except TaskCheckoutDenied:
        raise
    except (OSError, ValueError):
        raise TaskCheckoutDenied("native_checkout_copy_failed") from None


def _copy_native_worktree(linked, staging):
    """Copy current task files into a private clone; never invoke checkout filters."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        source_fd = os.open(linked, flags)
        destination_fd = os.open(staging, flags)
    except OSError:
        raise TaskCheckoutDenied("native_checkout_copy_failed") from None
    try:
        for name in os.listdir(source_fd):
            if name != ".git":
                _copy_checkout_entry(source_fd, name, destination_fd)
    finally:
        os.close(source_fd)
        os.close(destination_fd)


def _validate_standalone_checkout(repo, *, expected_url):
    metadata = repo / ".git"
    if metadata.is_symlink() or not metadata.is_dir():
        raise TaskCheckoutDenied("standalone_git_metadata_invalid")
    try:
        metadata.resolve(strict=True).relative_to(repo.resolve(strict=True))
    except ValueError:
        raise TaskCheckoutDenied("standalone_git_metadata_escaped") from None
    if ((metadata / "commondir").exists()
            or (metadata / "objects" / "info" / "alternates").exists()):
        raise TaskCheckoutDenied("standalone_git_metadata_shared")
    if (Path(_git_output(["rev-parse", "--show-toplevel"], cwd=repo)).resolve(strict=True)
            != repo.resolve(strict=True)
            or _git_output(["remote", "get-url", "origin"], cwd=repo) != expected_url):
        raise TaskCheckoutDenied("standalone_checkout_identity_mismatch")


def _validate_private_task_root(path):
    if path.is_symlink():
        raise TaskCheckoutDenied("standalone_workspace_symlinked")
    if not path.exists():
        path.mkdir(mode=0o700)
    st = path.stat()
    if not path.is_dir() or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
        raise TaskCheckoutDenied("standalone_workspace_not_private")


def _validated_native_git_common(linked, authorization):
    common = Path(_git_output(
        ["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=linked
    )).resolve(strict=True)
    raw_shared_root = os.environ.get("MULTICA_TASK_WORKSPACES_ROOT", "")
    if not raw_shared_root:
        raise TaskCheckoutDenied("native_git_cache_scope_missing")
    shared_root = Path(raw_shared_root).resolve(strict=True) / ".repos"
    try:
        common.relative_to(shared_root)
    except ValueError:
        raise TaskCheckoutDenied("native_git_cache_scope_invalid") from None
    if not common.is_dir():
        raise TaskCheckoutDenied("native_git_cache_scope_invalid")
    cache_origin = _git_output(
        ["--git-dir", str(common), "remote", "get-url", "origin"], cwd=linked
    )
    if cache_origin.rstrip("/") not in {
        authorization.repo_url, authorization.repo_url[:-4]
    }:
        raise TaskCheckoutDenied("native_git_cache_repo_mismatch")
def _standalone_clone(linked, workdir, authorization, task_id):
    """Materialize a native linked checkout under private task-local Git metadata."""
    gitfile = linked / ".git"
    if not gitfile.is_file() or gitfile.is_symlink():
        raise TaskCheckoutDenied("native_checkout_metadata_unexpected")
    _validated_native_git_common(linked, authorization)
    origin = _git_output(["remote", "get-url", "origin"], cwd=linked)
    if origin.rstrip("/") not in {
        authorization.repo_url, authorization.repo_url[:-4]
    }:
        raise TaskCheckoutDenied("native_checkout_origin_mismatch")
    branch = _git_output(["branch", "--show-current"], cwd=linked)
    head = _git_output(["rev-parse", "HEAD"], cwd=linked)
    if not branch or not re.fullmatch(r"[A-Za-z0-9._/-]{1,160}", branch):
        raise TaskCheckoutDenied("native_checkout_branch_invalid")
    if _git_output(["check-ref-format", "--branch", branch], cwd=linked) != branch:
        raise TaskCheckoutDenied("native_checkout_branch_invalid")
    private_root = workdir / ".task-local"
    _validate_private_task_root(private_root)
    standalone = private_root / HARNESS_REPO_NAME
    staging = private_root / ("." + HARNESS_REPO_NAME + "." + task_id + "."
                              + os.urandom(8).hex() + ".standalone")
    if standalone.exists() or standalone.is_symlink() or staging.exists() or staging.is_symlink():
        raise TaskCheckoutDenied("standalone_staging_exists")
    try:
        result = subprocess.run(
            [GIT, "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
             "clone", "--no-local", "--no-hardlinks", "--no-checkout", "--branch", branch,
             str(linked), str(staging)], cwd=workdir, capture_output=True,
            env=GIT_ENV, text=True, timeout=180, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise TaskCheckoutDenied("standalone_clone_unavailable") from None
    if result.returncode:
        raise TaskCheckoutDenied("standalone_clone_failed")
    try:
        if (_git_output(["rev-parse", "HEAD"], cwd=staging) != head):
            raise TaskCheckoutDenied("standalone_clone_validation_failed")
        _copy_native_worktree(linked, staging)
        _git_output(["reset", "--mixed", "HEAD"], cwd=staging)
        _git_output(["remote", "set-url", "origin", authorization.repo_url], cwd=staging)
        _validate_standalone_checkout(staging, expected_url=authorization.repo_url)
        staging.rename(standalone)
    except Exception:
        if staging.exists():
            # Retain a validated partial for forensic recovery; never erase it here.
            pass
        raise
    return standalone


def prepare_harness_task_checkout(*, task_root, workdir, task_id, agent_id,
                                  workspace_id, cli_path):
    """Use native task auth, then replace external linked metadata with a private clone."""
    authorization = verify_harness_task_checkout(
        task_root=task_root, workdir=workdir, task_id=task_id, agent_id=agent_id,
        workspace_id=workspace_id, cli_path=cli_path)
    cwd = Path(workdir).resolve(strict=True)
    standalone = cwd / ".task-local" / HARNESS_REPO_NAME
    linked = cwd / HARNESS_REPO_NAME
    if (cwd / ".git").exists() or (cwd / ".git").is_symlink():
        repo = cwd
    elif standalone.exists() or standalone.is_symlink():
        repo = standalone
    else:
        repo = linked
    if repo.is_symlink():
        raise TaskCheckoutDenied("native_checkout_path_invalid")
    if not repo.exists():
        try:
            result = subprocess.run(
                [cli_path, "repo", "checkout", authorization.repo_url,
                 "--ref", authorization.ref], cwd=cwd, capture_output=True,
                text=True, timeout=180, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise TaskCheckoutDenied("native_checkout_unavailable") from None
        if result.returncode:
            raise TaskCheckoutDenied("native_checkout_failed")
    if repo.is_symlink() or not repo.is_dir():
        raise TaskCheckoutDenied("native_checkout_path_invalid")
    if (repo / ".git").is_file():
        repo = _standalone_clone(repo, cwd, authorization, task_id)
    else:
        if repo.parent.name == ".task-local":
            _validate_private_task_root(repo.parent)
        _validate_standalone_checkout(repo, expected_url=authorization.repo_url)
    try:
        repo.resolve(strict=True).relative_to(cwd)
    except ValueError:
        raise TaskCheckoutDenied("checkout_escaped_task_workdir") from None
    return repo

EXECUTE = 1
WRITE_FILE = 1 << 1
READ_FILE = 1 << 2
READ_DIR = 1 << 3
REMOVE_DIR = 1 << 4
REMOVE_FILE = 1 << 5
MAKE_CHAR = 1 << 6
MAKE_DIR = 1 << 7
MAKE_REG = 1 << 8
MAKE_SOCK = 1 << 9
MAKE_FIFO = 1 << 10
MAKE_BLOCK = 1 << 11
MAKE_SYM = 1 << 12
REFER = 1 << 13
TRUNCATE = 1 << 14
IOCTL_DEV = 1 << 15
ALL = ((1 << 16) - 1)
READ = READ_FILE | READ_DIR | EXECUTE
WRITE = ALL
LIBC = ctypes.CDLL(None, use_errno=True)

class Ruleset(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64)]

class PathBeneath(ctypes.Structure):
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]

def checked_syscall(num, *args):
    value = LIBC.syscall(num, *args)
    if value < 0:
        raise OSError(ctypes.get_errno(), "landlock syscall denied")
    return value

def grant(ruleset, path, rights, *, require_regular_nofollow=False):
    path = Path(path)
    if not path.exists():
        if require_regular_nofollow:
            raise FileNotFoundError(path)
        return
    flags = os.O_PATH | os.O_CLOEXEC
    if require_regular_nofollow:
        # O_PATH|O_NOFOLLOW pins the symlink itself, never its secret target.
        flags |= os.O_NOFOLLOW
    fd = os.open(str(path), flags)
    try:
        if require_regular_nofollow and not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("refusing non-regular/symlinked Git configuration")
        attr = PathBeneath(rights, fd)
        checked_syscall(445, ruleset, 1, ctypes.byref(attr), 0)
    finally:
        os.close(fd)


def grant_verified_target(ruleset, target_fd):
    """Grant EXECUTE on only the already-verified target inode."""
    target = os.fstat(target_fd)
    if not stat.S_ISREG(target.st_mode) or not target.st_mode & 0o111:
        raise ValueError("verified_hermes_target_not_executable")
    path_fd = os.open(f"/proc/self/fd/{target_fd}", os.O_PATH | os.O_CLOEXEC)
    try:
        pinned = os.fstat(path_fd)
        if (not stat.S_ISREG(pinned.st_mode)
                or (pinned.st_dev, pinned.st_ino) != (target.st_dev, target.st_ino)):
            raise ValueError("verified_hermes_target_changed")
        # Script entrypoints are read by their interpreter through the
        # inherited descriptor; do not grant access to the containing tree.
        attr = PathBeneath(EXECUTE | READ_FILE, path_fd)
        checked_syscall(445, ruleset, 1, ctypes.byref(attr), 0)
    finally:
        os.close(path_fd)


def private_role_auth_file(shared_home: Path, role: str, uid: int) -> Path:
    """Require a private role credential file; never follow common OAuth links.

    This validates filesystem isolation, not whether upstream credentials have
    distinct token identities. An independently provisioned role credential is
    mandatory before enabling this stricter policy on the production daemon.
    """
    if role not in CODEX_ROLES:
        raise ValueError("role is not authorized for Codex credentials")
    directory = shared_home / "profiles" / role
    entry = directory / "auth.json"
    d = directory.lstat()  # reject role path symlinks
    if (not stat.S_ISDIR(d.st_mode) or d.st_uid != uid or
            stat.S_IMODE(d.st_mode) != 0o700):
        raise ValueError("Codex role credential directory is not private")
    f = entry.lstat()  # NEVER resolve a symlink into shared OAuth state
    if (not stat.S_ISREG(f.st_mode) or f.st_uid != uid or
            stat.S_IMODE(f.st_mode) != 0o600 or f.st_nlink != 1):
        raise ValueError("Codex role credential must be a private regular file")
    root_auth = shared_home / "auth.json"
    try:
        global_stat = root_auth.stat()
    except FileNotFoundError:
        global_stat = None
    if global_stat and (f.st_dev, f.st_ino) == (global_stat.st_dev, global_stat.st_ino):
        raise ValueError("Codex role credential aliases shared OAuth state")
    return entry


def role_model_provider(shared_home: Path, role: str, uid: int) -> str:
    """Read only the trusted role-local provider selector; reject provider drift.

    CTO may temporarily use the pre-approved OpenCode runtime for independent
    review while its Codex OAuth login is unavailable. No other Codex role
    silently inherits this exception.
    """
    if role not in CODEX_ROLES and role not in OPENCODE_ROLES:
        raise ValueError("role has no model credential policy")
    config = shared_home / "profiles" / role / "config.yaml"
    fd = os.open(config, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != uid
                or stat.S_IMODE(st.st_mode) != 0o600 or st.st_nlink != 1):
            raise ValueError("untrusted role model config")
        with os.fdopen(fd, "r", encoding="utf-8", closefd=False) as file:
            lines = file.read(65536).splitlines()
    finally:
        os.close(fd)
    found = []
    inside = False
    blocks = 0
    for line in lines:
        if line.startswith("model:"):
            blocks += 1
            inside = True
        elif inside and line and not line[0].isspace() and not line.startswith("#"):
            inside = False
        elif inside:
            match = re.fullmatch(r"  provider:\s*([a-z0-9-]+)\s*", line)
            if match:
                found.append(match.group(1))
    if blocks != 1 or len(found) != 1:
        raise ValueError("ambiguous role model provider")
    provider = found[0]
    approved = ((role in CODEX_ROLES and provider == "openai-codex")
                or (role in OPENCODE_ROLES and provider == "opencode-go"))
    if not approved:
        raise ValueError("role model provider not approved")
    return provider


def private_role_env_file(shared_home: Path, role: str, uid: int) -> Path:
    """Validate private role .env metadata, never expose the provider key."""
    path = shared_home / "profiles" / role / ".env"
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != uid
                or stat.S_IMODE(st.st_mode) != 0o600 or st.st_nlink != 1):
            raise ValueError("role provider environment is not private")
    finally:
        os.close(fd)
    return path


def verified_hermes_home_profile(task: Path, home: Path, session_root: Path,
                                 agent: str, role: str, uid: int) -> str:
    """Accept only an owned task-private home or the exact persisted role session.

    A task-local Hermes home is produced by Multica for fresh sessions. It
    must not be mistaken for a foreign shared/persistent Hermes profile.
    Never follow a symlink and never broaden the shared-profile READ grant.
    """
    if ROLE_AGENT_IDS.get(role) != agent:
        raise ValueError("agent identity and role mismatch")
    if not UUID.fullmatch(agent) or not UID_NAME.fullmatch(role):
        raise ValueError("invalid task agent/role identity for Hermes home")
    resolved = home.resolve(strict=True)
    if home != resolved:
        raise ValueError("Hermes home is symlinked")
    expected_task_home = task / "hermes-home"
    if home == expected_task_home:
        st = home.lstat()
        if (not stat.S_ISDIR(st.st_mode) or st.st_uid != uid
                or stat.S_IMODE(st.st_mode) != 0o700):
            raise ValueError("task-local Hermes home is not private")
        return role
    try:
        rel = home.relative_to(session_root / agent)
    except ValueError:
        raise ValueError("Hermes home outside own task/session") from None
    if (len(rel.parts) != 2 or not UID_NAME.fullmatch(rel.parts[0])
            or not UUID.fullmatch(rel.parts[1])):
        raise ValueError("unverified persisted Hermes session for profile ACL")
    if rel.parts[0] != role:
        raise ValueError("foreign Hermes profile session")
    st = home.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or stat.S_IMODE(st.st_mode) != 0o700:
        raise ValueError("persisted Hermes home is not private")
    return role


def task_scope():
    if not UUID.fullmatch(os.environ.get("MULTICA_TASK_ID", "")):
        raise ValueError("missing verified task context")
    if not UUID.fullmatch(os.environ.get("MULTICA_WORKSPACE_ID", "")):
        raise ValueError("missing verified workspace context")
    cwd = Path.cwd().resolve(strict=True)
    rel = cwd.relative_to(ROOT)
    if len(rel.parts) < 2 or rel.parts[0].startswith(".") or rel.parts[0].startswith("repowise-"):
        raise ValueError("task cwd outside registered workspace task root")
    task = ROOT / rel.parts[0] / rel.parts[1]
    if not task.is_dir() or task.resolve(strict=True) != task:
        raise ValueError("task root invalid or symlinked")
    # Existing daemon already provides private TMPDIR; only admit inside its
    # own per-task .task_roots index or inside this task's checkout.
    tmpdir = Path(os.environ.get("TMPDIR", "")).resolve(strict=True)
    private = ROOT / ".task_roots"
    is_daemon_tmp = (tmpdir.parent == Path("/tmp") and
                     re.fullmatch(r"multica-task-[a-zA-Z0-9]{6,32}", tmpdir.name) is not None and
                     tmpdir.stat().st_uid == os.getuid() and
                     (tmpdir.stat().st_mode & 0o077) == 0)
    if not (tmpdir.is_relative_to(task) or is_daemon_tmp or (
        tmpdir.is_relative_to(private) and len(tmpdir.relative_to(private).parts) >= 1)):
        raise ValueError("temporary directory outside task scope")
    return task, tmpdir

def restrict(task, tmpdir, target_fd):
    ruleset = checked_syscall(444, ctypes.byref(Ruleset(ALL)),
                              ctypes.sizeof(Ruleset), 0)
    try:
        grant_verified_target(ruleset, target_fd)
        # Runtime and system libraries/configuration only; no global workspace,
        # no shared bare mirrors, no other task roots.
        for path in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc",
                     "/opt/hermes", "/opt/experiments/multica-poc/bin",
                     "/srv/multica-zar/skills",
                     "/srv/multica-zar/.local"):
            grant(ruleset, path, READ)
        # /etc/resolv.conf is a symlink to this systemd-resolved read-only file.
        # Without it, Landlock isolates the resolver's target and every model
        # provider request fails with EAI_AGAIN. No access to other /run paths.
        grant(ruleset, "/run/systemd/resolve/stub-resolv.conf", READ_FILE)
        # Git needs the non-secret credential-helper configuration in the daemon home.
        # Expose just this file as read-only; never the home tree or broker tokens.
        grant(ruleset, "/srv/multica-zar/.gitconfig", READ_FILE, require_regular_nofollow=True)
        # Specific role credential only, not the union of all role keys.
        role = re.sub(r"[^a-z0-9]+", "-", os.environ.get("MULTICA_AGENT_NAME", "").lower()).strip("-")
        if UID_NAME.fullmatch(role):
            grant(ruleset, Path("/srv/multica-zar/.config/hermes") / role, READ)
        # Runtime may read its shared settings; never writable from task.
        # Hermes/psutil enumerates process IDs for gateway liveness. Allow
        # directory listing ONLY, not /proc/<pid>/environ or fd contents.
        grant(ruleset, "/proc", READ_DIR)
        # Persistent conversation & memory stores are derived by the native
        # daemon from (agent, profile, issue). Admit only their exact paths.
        profile_root = Path("/srv/multica-zar/.multica/profiles/zar-prod")
        agent = os.environ.get("MULTICA_AGENT_ID", "")
        if not UUID.fullmatch(agent):
            raise ValueError("invalid agent identity for persisted stores")
        for variable, folder, segments in (
            ("MULTICA_TASK_HERMES_SESSION_STORE", "hermes-sessions", 2),
            ("MULTICA_TASK_HERMES_MEMORY_STORE", "hermes-state", 1),
        ):
            raw = os.environ.get(variable, "")
            if raw:
                allowed_root = profile_root / folder / agent
                target = Path(raw).resolve(strict=True)
                relative = target.relative_to(allowed_root)
                if len(relative.parts) != segments or any(
                    not (UID_NAME.fullmatch(x) or UUID.fullmatch(x)) for x in relative.parts
                ):
                    raise ValueError("persistent Hermes store outside task scope")
                grant(ruleset, target, WRITE)
        # Limit shared Hermes read authority to the invoking role. Granting
        # the whole .hermes tree makes every agent able to read other agents'
        # profiles under the common Unix uid, bypassing repo/task isolation.
        shared_home = Path("/srv/multica-zar/.hermes")
        session_root = Path("/srv/multica-zar/.multica/profiles/zar-prod/hermes-sessions")
        home_for_acl = Path(os.environ.get("HERMES_HOME", ""))
        own_profile = verified_hermes_home_profile(
            task, home_for_acl, session_root, agent, role, os.getuid())
        if not UID_NAME.fullmatch(role) or own_profile != role:
            raise ValueError("agent role and trusted persisted session profile disagree")
        if role not in CODEX_ROLES and role not in OPENCODE_ROLES:
            raise ValueError("no approved model credential policy for this role")
        if own_profile != "default":
            own_shared = shared_home / "profiles" / own_profile
            if not own_shared.is_dir() or own_shared.is_symlink():
                raise ValueError("role-scoped Hermes profile missing or linked")
            grant(ruleset, own_shared, READ)
        # Only exact shared bootstrap files needed for profile symlinks;
        # never grant other profiles, global session DBs, logs or backups.
        grant(ruleset, shared_home / "installs", READ)
        # Provider-scoped secrets: never grant global .env or auth.json.
        # Every Codex role requires an independently provisioned local auth file;
        # missing, linked, hardlinked or group-readable credentials fail closed.
        bootstrap_names = ("auth.lock", "install_id", "SOUL.md",
                           ".codex_gpt55_autoraise_notice",
                           "models_dev_cache.json", "provider_models_cache.json",
                           "context_length_cache.yaml")
        for name in bootstrap_names:
            grant(ruleset, shared_home / name, READ_FILE)
        provider = role_model_provider(shared_home, role, os.getuid())
        if provider == "openai-codex":
            grant(ruleset, private_role_auth_file(shared_home, role, os.getuid()),
                  READ_FILE, require_regular_nofollow=True)
        elif provider == "opencode-go":
            grant(ruleset, private_role_env_file(shared_home, role, os.getuid()),
                  READ_FILE, require_regular_nofollow=True)
        # Hermes startup uses an existing per-install flock. Permit only
        # this single lock file to be opened for writing, never shared config
        # or a parent directory, so no other task's data becomes writable.
        locks = list(Path("/srv/multica-zar/.hermes/installs").glob("*/.install.lock"))
        if len(locks) != 1:
            raise ValueError("Hermes installation lock is not unique")
        grant(ruleset, locks[0], READ_FILE | WRITE_FILE | TRUNCATE)
        # Hermes' runtime lease files are ephemeral and version-specific.
        # Permit only the active install environment's lease subdirectory.
        # Hermes retains managed environments after updates. Admit only the
        # most recently installed managed environment, never every .leases path.
        # Ties or missing ownership evidence must fail closed.
        leases = Path("/srv/multica-zar/.hermes/installs").glob("*/environments/*/.leases")
        candidates = []
        for lease in leases:
            marker = lease.parent / ".lease-managed"
            if not lease.is_dir() or lease.is_symlink() or not marker.is_file():
                continue
            if lease.resolve(strict=True) != lease:
                continue
            if lease.stat().st_uid != os.getuid() or marker.stat().st_uid != os.getuid():
                continue
            candidates.append((marker.stat().st_mtime_ns, lease))
        candidates.sort(key=lambda entry: entry[0], reverse=True)
        if not candidates:
            raise ValueError("Hermes managed lease environment unavailable")
        if len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
            raise ValueError("Hermes active lease environment ambiguous")
        grant(ruleset, candidates[0][1], WRITE)
        for path in ("/dev/null", "/dev/zero", "/dev/urandom", "/dev/random", "/dev/tty"):
            grant(ruleset, path, READ_FILE | WRITE_FILE)
        # The daemon constructs a resumable Hermes session home for THIS
        # agent, outside the checkout tree. Admit exactly that session root,
        # never global .multica, other agents or another conversation.
        session_home_raw = os.environ.get("HERMES_HOME", "")
        agent_id = os.environ.get("MULTICA_AGENT_ID", "")
        if session_home_raw and UUID.fullmatch(agent_id or ""):
            session_home = Path(session_home_raw).resolve(strict=True)
            sessions = Path("/srv/multica-zar/.multica/profiles/zar-prod/hermes-sessions")
            if not session_home.is_relative_to(task):
                relative = session_home.relative_to(sessions / agent_id)
                if len(relative.parts) != 2 or not all(UID_NAME.fullmatch(x) or UUID.fullmatch(x) for x in relative.parts):
                    raise ValueError("Hermes session home is not a scoped agent session")
                grant(ruleset, session_home, WRITE)
        grant(ruleset, task, WRITE)
        if not tmpdir.is_relative_to(task):
            grant(ruleset, tmpdir, WRITE)
        if LIBC.prctl(38, 1, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "no_new_privs failed")
        checked_syscall(446, ruleset, 0)
    finally:
        os.close(ruleset)

def localize_private_vision_cache(home: Path, shared_profile: Path):
    """Keep Hermes vision temp images inside the authenticated task session.

    The daemon projects cache as a link to a shared role profile. Under Landlock
    that shared profile is READ-only. Remove ONLY that exact expected link and
    create a private cache/vision; never grant shared write or follow unknown links.
    """
    import errno
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    home_fd = os.open(home, flags)
    try:
        try:
            link = os.readlink("cache", dir_fd=home_fd)
        except OSError as exc:
            if exc.errno not in (errno.EINVAL, errno.ENOENT):
                raise
            link = None
        if link is not None:
            if link != str(shared_profile / "cache"):
                raise ValueError("unexpected Hermes cache symlink target")
            os.unlink("cache", dir_fd=home_fd)
        try:
            os.mkdir("cache", 0o700, dir_fd=home_fd)
        except FileExistsError:
            pass
        cache_fd = os.open("cache", flags, dir_fd=home_fd)
        try:
            st = os.fstat(cache_fd)
            if st.st_uid != os.getuid() or (st.st_mode & 0o077):
                raise ValueError("unsafe task-local Hermes cache")
            try:
                os.mkdir("vision", 0o700, dir_fd=cache_fd)
            except FileExistsError:
                pass
            vision_fd = os.open("vision", flags, dir_fd=cache_fd)
            try:
                st = os.fstat(vision_fd)
                if st.st_uid != os.getuid() or (st.st_mode & 0o077):
                    raise ValueError("unsafe task-local vision cache")
            finally:
                os.close(vision_fd)
        finally:
            os.close(cache_fd)
    finally:
        os.close(home_fd)


def localize_sqlite_locks(task):
    """Do not let Hermes SQLite lockfiles follow shared-profile symlinks.

    Multica's current overlay excludes state.db and state.db-* from mirroring,
    but inadvertently mirrors state.db.*. Remove only the two proven lock
    symlinks within the current authenticated task's conversation home.
    Never write the shared profile, never follow an unexpected symlink.
    """
    raw = os.environ.get("HERMES_HOME", "")
    if not raw:
        return
    home = Path(raw).resolve(strict=True)
    if home.is_relative_to(task):
        return
    base = Path("/srv/multica-zar/.multica/profiles/zar-prod/hermes-sessions")
    rel = home.relative_to(base)
    agent = os.environ.get("MULTICA_AGENT_ID", "")
    if (len(rel.parts) != 3 or not UUID.fullmatch(agent)
            or rel.parts[0] != agent or not UID_NAME.fullmatch(rel.parts[1])
            or not UUID.fullmatch(rel.parts[2])
            or home.is_symlink() or home.stat().st_uid != os.getuid()):
        raise ValueError("unverified Hermes conversation home for lock localization")
    profile = rel.parts[1]
    shared = Path("/srv/multica-zar/.hermes/profiles") / profile
    for filename in ("state.db.quarantine.lock", "state.db.fts_rebuild.lock"):
        lock = home / filename
        if not lock.is_symlink():
            continue
        target = Path(os.readlink(lock))
        if target != shared / filename:
            raise ValueError("unexpected external Hermes SQLite lock symlink")
        lock.unlink()  # unlink task-owned symlink, NEVER its shared target
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW
        fd = os.open(str(lock), flags, 0o600)
        os.close(fd)
    localize_private_vision_cache(home, shared)


def main():
    argv = sys.argv[1:]
    if not argv:
        raise ValueError("missing Hermes command")
    # Pin the reviewed target before any task-specific Landlock restrictions.
    target_fd = verified_target_fd()
    # Discovery/version probe is trusted daemon-owned work without a task cwd.
    # Never permit an ACP process outside an authenticated task scope.
    if argv in (["--version"], ["-V"], ["version"]):
        exec_verified_target(argv, fd=target_fd)
    # This daemon-owned cleanup runs BEFORE a task's ACP subprocess is
    # launched; it is not an agent tool call. An agent already inside Landlock
    # cannot escape its restrictions by executing this trusted command.
    # Strictly allow only the fixed gateway-stop argv that Multica generates.
    is_gateway_stop = (os.environ.get("HERMES_DISABLE_LAZY_INSTALLS") == "1" and
                       argv in (["--profile", "default", "gateway", "stop", "--yes"],
                                ["--profile", "default", "gateway", "stop"]))
    if is_gateway_stop:
        for key in ("MULTICA_TASK_ID", "MULTICA_TOKEN", "MULTICA_AGENT_ID",
                    "MULTICA_WORKSPACE_ID", "MULTICA_TASK_CONFIG_ROOT",
                    "MULTICA_TASK_WORKSPACES_ROOT", "MULTICA_LANDLOCK_REQUIRED"):
            os.environ.pop(key, None)
        exec_verified_target(argv, fd=target_fd)
    task, tmpdir = task_scope()
    localize_sqlite_locks(task)
    role = re.sub(r"[^a-z0-9]+", "-", os.environ.get("MULTICA_AGENT_NAME", "").lower()).strip("-")
    if role == "harness-engineer":
        workdir = task / "workdir"
        if not workdir.is_dir() or workdir.is_symlink():
            raise ValueError("task workdir missing or symlinked")
        repo = prepare_harness_task_checkout(
            task_root=task, workdir=workdir,
            task_id=os.environ.get("MULTICA_TASK_ID", ""),
            agent_id=os.environ.get("MULTICA_AGENT_ID", ""),
            workspace_id=os.environ.get("MULTICA_WORKSPACE_ID", ""),
            cli_path=os.environ.get("MULTICA_CLI_PATH", ""),
        )
        os.chdir(repo)
        os.environ["PWD"] = str(repo)
    # Never direct ephemeral Python/runtime cache into a shared home.
    cache = tmpdir / "hermes-cache"
    cache.mkdir(mode=0o700, exist_ok=True)
    os.environ["PYTHONPYCACHEPREFIX"] = str(cache / "pycache")
    os.environ["XDG_CACHE_HOME"] = str(cache)
    restrict(task, tmpdir, target_fd)
    exec_verified_target(argv, fd=target_fd)

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"multica task Landlock deny: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(126)
