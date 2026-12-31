#!/usr/bin/env python3
"""Validate and apply scoped Hermes Gateway API toolsets after RepoWise retirement."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import yaml
ROOT_DEFAULT = Path("/var/lib/docker/volumes/2sganhxhhnioiqh4an9g2f4k-hermes-gateway-poc-v2-data/_data/profiles")
DENIED = frozenset(("hermes-cli", "terminal", "file", "code_execution", "computer_use", "cronjob", "delegation", "browser", "session_search", "connections"))
SAFE = frozenset(("clarify", "image_gen", "memory", "skills", "todo", "tts", "vision", "web", "wiki_fs"))
def verify_gateway_scope(profile, record):
    servers = record.get("mcp_servers", {})
    if not isinstance(servers, dict):
        raise RuntimeError("Missing MCP servers for " + profile)
    wiki = servers.get("wiki_fs")
    if (not isinstance(wiki, dict) or wiki.get("enabled") is not True or wiki.get("command") != "/opt/hermes/.venv/bin/python" or wiki.get("args") != ["/opt/data/mcp/wiki_scoped.py", "--profile", profile] or "url" in wiki):
        raise RuntimeError("Invalid scoped Wiki MCP identity for " + profile)
    for name, cfg in servers.items():
        if name != "wiki_fs" and (not isinstance(cfg, dict) or cfg.get("enabled") is not False):
            raise RuntimeError("Foreign MCP enabled for " + profile)
def check_manifest(path):
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc.get("schema_version") != 1 or not isinstance(doc.get("profiles"), dict):
        raise RuntimeError("Unsupported manifest schema")
    roles = doc["profiles"]
    expected_roles = {"ceo", "cho", "cmo", "coo", "cpo", "cto", "designer", "email-creative", "engineer", "harness-engineer", "lifecycle-ops", "mascot-designer", "mcp-engineer", "ui-qa"}
    if set(roles) != expected_roles:
        raise RuntimeError("Unexpected Hermes role inventory")
    for profile, items in roles.items():
        if (not isinstance(items, list) or len(set(items)) != len(items) or not {"memory", "skills", "wiki_fs"}.issubset(set(items)) or not set(items).issubset(SAFE) or set(items).intersection(DENIED)):
            raise RuntimeError("Invalid API toolset for " + profile)
        if any(str(item).startswith("repowise") for item in items):
            raise RuntimeError("Retired RepoWise toolset in manifest for " + profile)
    return roles
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=Path(__file__).with_name("gateway-api-toolsets.json"))
    parser.add_argument("--profiles-root", type=Path, default=ROOT_DEFAULT)
    parser.add_argument("--backup-dir", type=Path, default=Path("/opt/hermes-profile-cutover-backup-20261102/api-allowlist"))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    roles = check_manifest(args.manifest)
    changes = []
    for role, allow in sorted(roles.items()):
        path = args.profiles_root / role / "config.yaml"
        if not path.is_file() or path.is_symlink():
            raise RuntimeError("Profile config missing: " + role)
        record = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(record, dict):
            raise RuntimeError("Invalid config for " + role)
        bank = json.loads((args.profiles_root / role / "hindsight/config.json").read_text())["bank_id"]
        if bank != "hermes-" + role:
            raise RuntimeError("Incorrect Hindsight bank: " + role)
        wiki = record.get("mcp_servers", {}).get("wiki_fs", {})
        if wiki.get("args", [])[-2:] != ["--profile", role]:
            raise RuntimeError("Scoped Wiki not configured: " + role)
        verify_gateway_scope(role, record)
        if set(record.get("platform_toolsets", {}).get("api_server", [])).intersection(DENIED):
            raise RuntimeError("Current API toolset still unsafe: " + role)
        nextrecord = dict(record)
        nexttools = dict(record.get("platform_toolsets", {}))
        before = nexttools.get("api_server", [])
        nexttools["api_server"] = allow
        nextrecord["platform_toolsets"] = nexttools
        changes.append((role, path, record, nextrecord, before, allow))
    if args.apply:
        args.backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        updated = []
        try:
            for role, path, old, new, before, allow in changes:
                snapshot = args.backup_dir / (role + "-config.yaml")
                if not snapshot.exists():
                    shutil.copy2(path, snapshot)
                    os.chmod(snapshot, 0o600)
                st = path.stat()
                fd, tmp = tempfile.mkstemp(prefix=".hermes-api-scope-", dir=path.parent)
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    yaml.safe_dump(new, stream, sort_keys=False, allow_unicode=True)
                os.chown(tmp, st.st_uid, st.st_gid)
                os.chmod(tmp, stat.S_IMODE(st.st_mode))
                parsed = yaml.safe_load(Path(tmp).read_text())
                if parsed["model"] != old["model"]:
                    raise RuntimeError("Model unexpectedly changed: " + role)
                if parsed["platform_toolsets"]["api_server"] != allow:
                    raise RuntimeError("API scope unexpectedly changed: " + role)
                os.replace(tmp, path)
                updated.append((path, snapshot))
        except BaseException:
            for path, snapshot in reversed(updated):
                shutil.copy2(snapshot, path)
            raise
    print(json.dumps({"mode": "APPLY" if args.apply else "DRY_RUN", "verified_banks": 14, "verified_scoped_wiki": 14, "repowise_enabled": False, "profiles": [{"profile": role, "before": before, "after": after, "changed": before != after} for role, _, _, _, before, after in changes]}, ensure_ascii=False))
if __name__ == "__main__":
    main()
