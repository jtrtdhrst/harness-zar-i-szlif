#!/usr/bin/python3
"""Install, verify, or roll back the pre-ACP Hermes task launcher.

The CLI is deliberately main-only and host-root gated. It does not reload or
restart systemd; service drain and activation belong to the separately approved
release stage. All filesystem operations are testable against an isolated root.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import tempfile

LAUNCHER_NAME = "zari213-hermes-task-landlock"
MANIFEST_NAME = LAUNCHER_NAME + ".manifest.json"
DROPIN_NAME = "70-zari213-hermes-task-landlock.conf"
TARGET = "/srv/multica-zar/hermes-stage-v1.0.3/data/hermes-agent/.hermes/bin/hermes"
SERVICE_USER = "multica-zar"
LAUNCHER_SOURCE = "ops/harness/landlock/zari213-hermes-task-landlock.py"
DROPIN_SOURCE = "ops/systemd/multica-daemon-zar-prod.service.d/70-zari213-hermes-task-landlock.conf"
BACKUP_NAME = ".zari213-hermes-task-landlock.rollback"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _regular_bytes(path, *, expected_uid=None, expected_gid=None, expected_mode=None):
    path = Path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or (expected_uid is not None and info.st_uid != expected_uid)
                or (expected_gid is not None and info.st_gid != expected_gid)
                or (expected_mode is not None and stat.S_IMODE(info.st_mode) != expected_mode)):
            raise ValueError("installed_asset_permissions_invalid")
        chunks = []
        while True:
            block = os.read(fd, 1024 * 1024)
            if not block:
                return b"".join(chunks), info
            chunks.append(block)
    finally:
        os.close(fd)


def _validate_receipt(target_path, receipt):
    if target_path != TARGET:
        raise ValueError("target_path_not_approved")
    if (not isinstance(receipt, dict) or set(receipt) != {"sha256", "uid", "gid", "mode"}
            or not isinstance(receipt["sha256"], str)
            or not HEX64.fullmatch(receipt["sha256"])
            or any(type(receipt[key]) is not int for key in ("uid", "gid", "mode"))
            or receipt["mode"] & 0o022 or not receipt["mode"] & 0o111):
        raise ValueError("target_receipt_invalid")
    return receipt


def _manifest(launcher, target_path, target_receipt, source_sha, source_blob_sha):
    _validate_receipt(target_path, target_receipt)
    if not HEX40.fullmatch(source_sha) or not HEX40.fullmatch(source_blob_sha):
        raise ValueError("source_revision_invalid")
    return json.dumps({
        "schema_version": 1,
        "source_sha": source_sha,
        "source_blob_sha": source_blob_sha,
        "launcher_sha256": digest(launcher),
        "target_path": target_path,
        "target_resolved_path": str(Path(target_path).resolve(strict=True)),
        "target_sha256": target_receipt["sha256"],
        "target_uid": target_receipt["uid"],
        "target_gid": target_receipt["gid"],
        "target_mode": target_receipt["mode"],
    }, sort_keys=True, separators=(",", ":")).encode() + b"\n"


def _artifact_paths(libexec_dir, dropin_dir):
    libexec_dir, dropin_dir = Path(libexec_dir), Path(dropin_dir)
    return {
        "launcher": libexec_dir / LAUNCHER_NAME,
        "manifest": libexec_dir / MANIFEST_NAME,
        "dropin": dropin_dir / DROPIN_NAME,
    }


def _read_existing(path):
    try:
        return _regular_bytes(path)[0]
    except FileNotFoundError:
        return None


def _atomic_write(path, data, mode, uid, gid):
    path = Path(path)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("install_destination_not_regular")
    fd, temp_name = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp_name, mode, follow_symlinks=False)
        info = os.stat(temp_name, follow_symlinks=False)
        if (info.st_uid, info.st_gid) != (uid, gid):
            os.chown(temp_name, uid, gid, follow_symlinks=False)
        os.replace(temp_name, path)
        dir_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def _save_rollback(paths, libexec_dir, expected):
    backup = Path(libexec_dir) / BACKUP_NAME
    if backup.exists() or backup.is_symlink():
        raise ValueError("rollback_snapshot_already_exists")
    backup.mkdir(mode=0o700)
    state = {}
    try:
        for key, path in paths.items():
            old = _read_existing(path)
            state[key] = {"existed": old is not None,
                          "installed_sha256": digest(expected[key])}
            if old is not None:
                _, info = _regular_bytes(path)
                state[key].update({"uid": info.st_uid, "gid": info.st_gid,
                                   "mode": stat.S_IMODE(info.st_mode),
                                   "previous_sha256": digest(old)})
                (backup / key).write_bytes(old)
                os.chmod(backup / key, 0o600)
        (backup / "state.json").write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
        os.chmod(backup / "state.json", 0o600)
    except Exception:
        for child in backup.iterdir():
            child.unlink()
        backup.rmdir()
        raise
    return backup


def _safe_parent(path, expected_uid):
    parent = Path(path).parent
    info = parent.lstat()
    if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
            or info.st_uid != expected_uid):
        raise ValueError("install_parent_owner_or_type_invalid")


def install_bundle(*, source_sha, source_blob_sha, target_path, target_receipt,
                   launcher, dropin, libexec_dir, dropin_dir, install_uid=0,
                   install_gid=0, service_uid=0, service_gid=0):
    paths = _artifact_paths(libexec_dir, dropin_dir)
    _validate_receipt(target_path, target_receipt)
    launcher = bytes(launcher)
    dropin = bytes(dropin)
    target_bytes, target_info = _regular_bytes(target_path)
    receipt = {"sha256": digest(target_bytes), "uid": target_info.st_uid,
               "gid": target_info.st_gid, "mode": stat.S_IMODE(target_info.st_mode)}
    if receipt != target_receipt:
        raise ValueError("target_receipt_mismatch")
    manifest = _manifest(launcher, target_path, target_receipt, source_sha, source_blob_sha)
    expected = {"launcher": launcher, "manifest": manifest, "dropin": dropin}
    expected_owners = {"launcher": (install_uid, install_gid, 0o755),
                       "manifest": (install_uid, install_gid, 0o644),
                       "dropin": (service_uid, service_gid, 0o644)}
    try:
        identical = True
        for key, value in expected.items():
            actual, _ = _regular_bytes(paths[key], expected_uid=expected_owners[key][0],
                                       expected_gid=expected_owners[key][1])
            mode_ok = stat.S_IMODE(paths[key].stat().st_mode) == expected_owners[key][2]
            identical = identical and actual == value and mode_ok
        if identical:
            return "already-installed"
    except (OSError, ValueError):
        # The owner/type pass below distinguishes missing or updatable regular
        # files from unsafe symlinks, special files, and foreign-owned entries.
        pass
    for key, path in paths.items():
        try:
            _regular_bytes(path, expected_uid=expected_owners[key][0],
                           expected_gid=expected_owners[key][1])
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            raise ValueError("existing_install_unmanaged") from None
    _safe_parent(paths["launcher"], install_uid)
    _safe_parent(paths["manifest"], install_uid)
    _safe_parent(paths["dropin"], service_uid)
    backup = _save_rollback(paths, libexec_dir, expected)
    try:
        _atomic_write(paths["launcher"], launcher, 0o755, install_uid, install_gid)
        _atomic_write(paths["manifest"], manifest, 0o644, install_uid, install_gid)
        _atomic_write(paths["dropin"], dropin, 0o644, service_uid, service_gid)
    except Exception:
        rollback_bundle(libexec_dir, dropin_dir)
        raise
    return "installed"


def verify_bundle(*, source_sha, source_blob_sha, target_path, target_receipt,
                  launcher, dropin, libexec_dir, dropin_dir, install_uid=0,
                  install_gid=0, service_uid=0, service_gid=None):
    paths = _artifact_paths(libexec_dir, dropin_dir)
    target_bytes, target_info = _regular_bytes(target_path)
    actual_receipt = {"sha256": digest(target_bytes), "uid": target_info.st_uid,
                      "gid": target_info.st_gid, "mode": stat.S_IMODE(target_info.st_mode)}
    if actual_receipt != target_receipt:
        raise ValueError("target_receipt_mismatch")
    manifest = _manifest(bytes(launcher), target_path, target_receipt, source_sha, source_blob_sha)
    for key, expected, uid, gid, mode, reason in (
        ("launcher", bytes(launcher), install_uid, install_gid, 0o755,
         "installed_launcher_mismatch"),
        ("manifest", manifest, install_uid, install_gid, 0o644,
         "installed_manifest_mismatch"),
        ("dropin", bytes(dropin), service_uid, service_gid, 0o644,
         "installed_dropin_mismatch"),
    ):
        actual, _ = _regular_bytes(paths[key], expected_uid=uid,
                                   expected_gid=gid, expected_mode=mode)
        if actual != expected:
            raise ValueError(reason)
    return True


def rollback_bundle(libexec_dir, dropin_dir):
    paths = _artifact_paths(libexec_dir, dropin_dir)
    backup = Path(libexec_dir) / BACKUP_NAME
    if not backup.is_dir() or backup.is_symlink():
        raise ValueError("rollback_snapshot_missing")
    backup_info = backup.stat(follow_symlinks=False)
    if backup_info.st_uid != os.getuid() or stat.S_IMODE(backup_info.st_mode) != 0o700:
        raise ValueError("rollback_snapshot_invalid")
    try:
        state_bytes, _ = _regular_bytes(backup / "state.json", expected_uid=os.getuid(),
                                        expected_mode=0o600)
        state = json.loads(state_bytes.decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError("rollback_snapshot_invalid") from None
    if not isinstance(state, dict) or set(state) != set(paths):
        raise ValueError("rollback_snapshot_invalid")
    previous = {}
    for key, path in paths.items():
        item = state[key]
        expected_keys = ({"existed", "installed_sha256", "uid", "gid", "mode",
                          "previous_sha256"} if isinstance(item, dict)
                         and item.get("existed") is True
                         else {"existed", "installed_sha256"})
        if (not isinstance(item, dict) or set(item) != expected_keys
                or type(item.get("existed")) is not bool
                or not isinstance(item.get("installed_sha256"), str)
                or not HEX64.fullmatch(item["installed_sha256"])
                or (item["existed"] and (
                    any(type(item.get(field)) is not int
                        for field in ("uid", "gid", "mode"))
                    or not 0 <= item["mode"] <= 0o777
                    or not isinstance(item.get("previous_sha256"), str)
                    or not HEX64.fullmatch(item["previous_sha256"])) )):
            raise ValueError("rollback_snapshot_invalid")
        try:
            current, _ = _regular_bytes(path)
        except FileNotFoundError:
            current = None
        except OSError:
            raise ValueError("rollback_target_unmanaged") from None
        if current is not None and digest(current) != item["installed_sha256"]:
            raise ValueError("rollback_target_unmanaged")
        if item["existed"]:
            try:
                old, _ = _regular_bytes(backup / key, expected_uid=os.getuid(),
                                        expected_mode=0o600)
            except OSError:
                raise ValueError("rollback_snapshot_invalid") from None
            if digest(old) != item["previous_sha256"]:
                raise ValueError("rollback_snapshot_invalid")
            previous[key] = old
    for key, path in paths.items():
        if state[key].get("existed") is True:
            _atomic_write(path, previous[key], state[key]["mode"],
                          state[key]["uid"], state[key]["gid"])
        elif state[key].get("existed") is False:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        else:
            raise ValueError("rollback_snapshot_invalid")
    for child in backup.iterdir():
        child.unlink()
    backup.rmdir()


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def reviewed_source(repo, expected_sha):
    if not HEX40.fullmatch(expected_sha):
        raise ValueError("expected_source_sha_invalid")
    if _git(repo, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("source_checkout_dirty")
    if _git(repo, "branch", "--show-current") != "main":
        raise ValueError("source_checkout_not_main")
    if _git(repo, "remote", "get-url", "origin") != "https://github.com/jtrtdhrst/harness-zar-i-szlif.git":
        raise ValueError("source_origin_not_approved")
    head = _git(repo, "rev-parse", "HEAD")
    if head != expected_sha:
        raise ValueError("source_head_mismatch")
    blob = _git(repo, "rev-parse", "HEAD:" + LAUNCHER_SOURCE)
    launcher = subprocess.run(["git", "-C", str(repo), "show", "HEAD:" + LAUNCHER_SOURCE],
                              check=True, capture_output=True).stdout
    dropin = subprocess.run(["git", "-C", str(repo), "show", "HEAD:" + DROPIN_SOURCE],
                            check=True, capture_output=True).stdout
    return head, blob, launcher, dropin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "verify", "rollback"))
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parents[3]))
    parser.add_argument("--source-sha")
    parser.add_argument("--target-sha256")
    parser.add_argument("--target-uid", type=int)
    parser.add_argument("--target-gid", type=int)
    parser.add_argument("--target-mode", type=lambda value: int(value, 8))
    parser.add_argument("--service-uid", type=int)
    parser.add_argument("--service-gid", type=int)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("must run as root during separately authorized host installation")
    libexec = Path("/usr/local/libexec")
    try:
        service = pwd.getpwnam(SERVICE_USER)
    except KeyError:
        parser.error("expected daemon service account is missing")
    dropin_dir = (Path(service.pw_dir) / ".config/systemd/user/"
                  "multica-daemon-zar-prod.service.d")
    if args.action == "rollback":
        rollback_bundle(libexec, dropin_dir)
        return
    if not all((args.source_sha, args.target_sha256, args.target_uid is not None,
                args.target_gid is not None, args.target_mode is not None,
                args.service_uid is not None, args.service_gid is not None)):
        parser.error("install/verify require exact reviewed source and independent target receipt")
    if (args.service_uid, args.service_gid) != (service.pw_uid, service.pw_gid):
        parser.error("service account uid/gid does not match the native daemon account")
    source_sha, blob, launcher, dropin = reviewed_source(args.repo, args.source_sha)
    target_receipt = {"sha256": args.target_sha256, "uid": args.target_uid,
                      "gid": args.target_gid, "mode": args.target_mode}
    kwargs = dict(source_sha=source_sha, source_blob_sha=blob, target_path=TARGET,
                  target_receipt=target_receipt, launcher=launcher, dropin=dropin,
                  libexec_dir=libexec, dropin_dir=dropin_dir,
                  service_uid=args.service_uid, service_gid=args.service_gid)
    if args.action == "install":
        print(install_bundle(**kwargs))
    else:
        verify_bundle(**kwargs)
        print("verified")


if __name__ == "__main__":
    main()
