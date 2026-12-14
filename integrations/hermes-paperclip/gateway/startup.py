"""Serialize Hermes plugin provisioning before gateway readiness."""
from __future__ import annotations

import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys
from typing import Callable


class StartupError(RuntimeError):
    """Gateway initialization could not safely complete."""


def reconcile_skills_hub(home: Path, *, uid: int, gid: int,
                         chown: Callable = os.chown) -> Path:
    """Make only skills/.hub writable by Hermes; never recurse into user data."""
    home = Path(home)
    if not home.is_absolute() or home.is_symlink() or not home.is_dir():
        raise StartupError("Hermes home must be an existing real directory")
    skills = home / "skills"
    if skills.is_symlink():
        raise StartupError("skills path must not be a symlink")
    if not skills.exists():
        skills.mkdir(mode=0o755)
    if not skills.is_dir():
        raise StartupError("skills path must be a directory")

    hub = skills / ".hub"
    if hub.is_symlink():
        raise StartupError("skills/.hub must not be a symlink")
    if not hub.exists():
        hub.mkdir(mode=0o755)
    if not hub.is_dir():
        raise StartupError("skills/.hub must be a directory")
    current = hub.stat(follow_symlinks=False)
    if not stat.S_ISDIR(current.st_mode):
        raise StartupError("skills/.hub must be a real directory")
    if current.st_uid != uid or current.st_gid != gid:
        chown(hub, uid, gid, follow_symlinks=False)
    return hub


def _runtime_ids(environ: dict[str, str]) -> tuple[int, int]:
    try:
        account = pwd.getpwnam("hermes")
        uid = int(environ.get("HERMES_UID", account.pw_uid))
        gid = int(environ.get("HERMES_GID", account.pw_gid))
    except (KeyError, ValueError) as exc:
        raise StartupError("cannot resolve Hermes runtime uid/gid") from exc
    if uid <= 0 or gid <= 0:
        raise StartupError("Hermes runtime uid/gid must be non-root")
    return uid, gid


def prepare_gateway(*, argv: list[str], environ: dict[str, str],
                    run: Callable = subprocess.run,
                    execvp: Callable = os.execvp) -> None:
    """Finish native plugin and skills setup before starting the gateway."""
    if not argv or argv[0] != "gateway" or argv[1:] != ["run"]:
        raise StartupError("only the owned gateway run command is supported")
    python = sys.executable
    run([python, "-c", "import pm; pm.sync_venv(explicit=True)"],
        cwd="/opt/hermes", env=environ, check=True)
    run([python, "/opt/hermes/tools/skills_sync.py"],
        cwd="/opt/hermes", env=environ, check=True)
    # The inherited main wrapper translates the Docker CMD `gateway run` to
    # `hermes gateway run`; `gateway` is not a standalone executable.
    execvp("hermes", ["hermes", *argv])


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        if args == ["reconcile-skills"]:
            uid, gid = _runtime_ids(os.environ)
            reconcile_skills_hub(Path(os.environ.get("HERMES_HOME", "/opt/data")),
                                 uid=uid, gid=gid)
            return 0
        if len(args) >= 3 and args[0] == "prepare" and args[1] == "--":
            prepare_gateway(argv=args[2:], environ=os.environ)
            return 0
        raise StartupError("expected reconcile-skills or prepare -- gateway run")
    except (OSError, subprocess.SubprocessError, StartupError) as exc:
        print(f"Hermes gateway startup failed closed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())