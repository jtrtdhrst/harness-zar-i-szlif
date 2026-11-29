#!/usr/bin/env python3
"""Task-local COO MCP secret scope bootstrap for Multica's native Hermes ACP launch.

No controller or daemon. Only a process with the exact COO identity and a
native task home may materialize its own, already-injected secrets in the
Hermes profile .env that is read by the MCP credential resolver.
"""

from __future__ import annotations

import fcntl
import os
from pathlib import Path
import re
import sys
import tempfile

REAL_HERMES = "/srv/multica-zar/hermes-clean-20261127/data/hermes-agent/.hermes/bin/hermes"
COO_AGENT_ID = "774ab8a9-4e60-42a1-af03-c1c09860c15f"
COO_SESSIONS_ROOT = Path("/srv/multica-zar/.multica/profiles/zar-prod/hermes-sessions") / COO_AGENT_ID
COO_SECRET_KEYS = (
    "COOLIFY_MCP_AGENT_TOKEN",
    "COOLIFY_MCP_CLIENT_ID",
    "COOLIFY_MCP_CLIENT_SECRET",
)
_SECRET_PATTERN = re.compile(r"^[A-Za-z0-9._~+/=-]{16,1024}$")
_LABEL_PATTERN = re.compile(r"^[A-Za-z0-9_-]{4,96}$")


class ScopePreparationError(RuntimeError):
    pass


def scoped_hermes_home(env: dict[str, str], *, root: Path = COO_SESSIONS_ROOT) -> Path | None:
    """Return only this COO agent's native per-issue home, never another role."""
    if env.get("MULTICA_AGENT_ID") != COO_AGENT_ID or not env.get("MULTICA_TASK_ID"):
        return None
    raw = env.get("HERMES_HOME", "")
    if not raw or not os.path.isabs(raw):
        raise ScopePreparationError("task Hermes home is missing or not absolute")
    home = Path(raw)
    expected_root = root.absolute()
    try:
        suffix = home.relative_to(expected_root).parts
    except ValueError as exc:
        raise ScopePreparationError("task Hermes home is outside the COO agent scope") from exc
    if len(suffix) != 2 or not all(_LABEL_PATTERN.fullmatch(x) for x in suffix):
        raise ScopePreparationError("task Hermes home does not match native issue layout")
    for path in (expected_root, expected_root / suffix[0], home):
        if path.is_symlink() or not path.is_dir():
            raise ScopePreparationError("task Hermes home contains an invalid directory")
        if path.stat().st_uid != os.geteuid():
            raise ScopePreparationError("task Hermes home ownership mismatch")
    return home


def _format_secret(value: str) -> str:
    if not _SECRET_PATTERN.fullmatch(value):
        raise ScopePreparationError("COO MCP service credential has invalid characters or length")
    return value


def hydrate_scope(env: dict[str, str], *, root: Path = COO_SESSIONS_ROOT) -> str:
    """Sync role-owned secrets to 0600 task .env; missing values revoke stale entries.

    Credentials are never returned or logged, and other agents are untouched.
    """
    home = scoped_hermes_home(env, root=root)
    if home is None:
        return "non_coo_passthrough"
    values = {name: env.get(name, "") for name in COO_SECRET_KEYS}
    for value in values.values():
        if value:
            _format_secret(value)
    dotenv = home / ".env"
    if dotenv.is_symlink() or not dotenv.is_file() or dotenv.stat().st_uid != os.geteuid():
        raise ScopePreparationError("task Hermes dotenv missing, symlinked or unowned")
    if dotenv.stat().st_mode & 0o077:
        raise ScopePreparationError("task Hermes dotenv permissions are broader than 0600")
    lock = home / ".mcp-profile-env.lock"
    if lock.is_symlink():
        raise ScopePreparationError("task Hermes scope lock is a symlink")
    fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        original = dotenv.read_text(encoding="utf-8")
        lines = []
        for line in original.splitlines():
            name = line.split("=", 1)[0].strip().removeprefix("export ").strip()
            if name not in COO_SECRET_KEYS:
                lines.append(line)
        for name, value in values.items():
            if value:
                lines.append(name + "=" + _format_secret(value))
        next_content = "\n".join(lines) + "\n"
        if next_content != original:
            tmp_fd, tmp_name = tempfile.mkstemp(dir=home, prefix=".mcp-scope-")
            try:
                os.fchmod(tmp_fd, 0o600)
                with os.fdopen(tmp_fd, "w", encoding="utf-8") as stream:
                    stream.write(next_content)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(tmp_name, dotenv)
                dirfd = os.open(home, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(dirfd)
                finally:
                    os.close(dirfd)
            finally:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
    finally:
        os.close(fd)
    return "coo_profile_credentials_scoped" if all(values.values()) else "coo_profile_credentials_incomplete"


def main() -> None:
    try:
        result = hydrate_scope(dict(os.environ))
    except (OSError, ScopePreparationError, UnicodeError) as exc:
        # Fail closed for credentials but preserve non-MCP diagnostics.
        print("hermes_role_scope_preflight=FAIL category=" + type(exc).__name__, file=sys.stderr)
    else:
        if result == "coo_profile_credentials_incomplete":
            print("hermes_role_scope_preflight=INCOMPLETE", file=sys.stderr)
    os.execv(REAL_HERMES, [REAL_HERMES, *sys.argv[1:]])


if __name__ == "__main__":
    main()
