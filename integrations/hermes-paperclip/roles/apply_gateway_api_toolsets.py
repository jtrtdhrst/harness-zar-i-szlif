#!/usr/bin/env python3
"""Validate and migrate scoped Hermes Gateway API toolsets after RepoWise retirement."""
from __future__ import annotations
import argparse
import copy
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
REPOWISE_SCOPES = {
    "ceo": "repowise",
    "cho": "repowise_harness",
    "cmo": None,
    "coo": "repowise_product",
    "cpo": "repowise_product",
    "cto": "repowise_product",
    "designer": "repowise_product",
    "email-creative": None,
    "engineer": "repowise_product",
    "harness-engineer": "repowise_harness",
    "lifecycle-ops": None,
    "mascot-designer": None,
    "mcp-engineer": "repowise_product",
    "ui-qa": "repowise_product",
}
REPOWISE_ENDPOINTS = {
    "repowise": "http://repowise-mcp:7338/mcp",
    "repowise_product": "http://repowise-product-mcp:7338/mcp",
    "repowise_harness": "http://repowise-harness-mcp:7338/mcp",
}
REPOWISE_SERVERS = frozenset(REPOWISE_ENDPOINTS)
def verify_wiki(profile, servers):
    wiki = servers.get("wiki_fs")
    if (not isinstance(wiki, dict) or wiki.get("enabled") is not True or wiki.get("command") != "/opt/hermes/.venv/bin/python" or wiki.get("args") != ["/opt/data/mcp/wiki_scoped.py", "--profile", profile] or "url" in wiki):
        raise RuntimeError("Invalid scoped Wiki MCP identity for " + profile)
def verify_repo_scope(profile, record):
    expected = REPOWISE_SCOPES[profile]
    servers = record.get("mcp_servers", {})
    if not isinstance(servers, dict):
        raise RuntimeError("Missing MCP servers for " + profile)
    verify_wiki(profile, servers)
    allowed_names = {"wiki_fs"}.union({expected} if expected else set())
    for name, cfg in servers.items():
        if name not in allowed_names:
            if not isinstance(cfg, dict) or cfg.get("enabled") is not False:
                if name in REPOWISE_SERVERS:
                    raise RuntimeError("Foreign RepoWise enabled for " + profile)
                raise RuntimeError("Foreign RepoWise/MCP enabled for " + profile)
    if expected is None:
        return
    selected = servers.get(expected)
    if (not isinstance(selected, dict) or selected.get("enabled") is not True or selected.get("url") != REPOWISE_ENDPOINTS[expected] or (selected.get("headers") or {}).get("Authorization") != "Bearer ${MCP_REPOWISE_API_KEY}"):
        raise RuntimeError("RepoWise server identity/credential mismatch for " + profile)
def verify_retired_scope(profile, record):
    servers = record.get("mcp_servers", {})
    if not isinstance(servers, dict):
        raise RuntimeError("Missing MCP servers for " + profile)
    verify_wiki(profile, servers)
    for name, cfg in servers.items():
        if name in REPOWISE_SERVERS:
            raise RuntimeError("RepoWise definition retained for " + profile)
        if name != "wiki_fs" and (not isinstance(cfg, dict) or cfg.get("enabled") is not False):
            raise RuntimeError("Foreign MCP enabled for " + profile)
    tools = record.get("platform_toolsets", {}).get("api_server", [])
    if any(str(item).startswith("repowise") for item in tools):
        raise RuntimeError("RepoWise allowlist item retained for " + profile)
def check_manifest(path):
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc.get("schema_version") != 1 or not isinstance(doc.get("profiles"), dict):
        raise RuntimeError("Unsupported manifest schema")
    roles = doc["profiles"]
    if set(roles) != set(REPOWISE_SCOPES):
        raise RuntimeError("Unexpected Hermes role inventory")
    for profile, items in roles.items():
        if isinstance(items, list) and any(str(item).startswith("repowise") for item in items):
            raise RuntimeError("Retired RepoWise toolset in manifest for " + profile)
        if (not isinstance(items, list) or len(set(items)) != len(items) or not {"memory", "skills", "wiki_fs"}.issubset(set(items)) or not set(items).issubset(SAFE) or set(items).intersection(DENIED)):
            raise RuntimeError("Invalid API toolset for " + profile)
    return roles
def migrate_record(profile, record, allow):
    if any(str(item).startswith("repowise") for item in allow):
        raise RuntimeError("Retired RepoWise toolset in allowlist for " + profile)
    servers = record.get("mcp_servers", {})
    if not isinstance(servers, dict):
        raise RuntimeError("Missing MCP servers for " + profile)
    tools = record.get("platform_toolsets", {}).get("api_server", [])
    has_repowise_server = any(name in REPOWISE_SERVERS for name in servers)
    has_repowise_tool = any(str(item).startswith("repowise") for item in tools)
    if not has_repowise_server and not has_repowise_tool:
        verify_retired_scope(profile, record)
        if list(tools) != list(allow):
            raise RuntimeError("Retired profile API toolset drift for " + profile)
        return copy.deepcopy(record)
    verify_repo_scope(profile, record)
    nextrecord = copy.deepcopy(record)
    nextservers = {name: copy.deepcopy(cfg) for name, cfg in servers.items() if name not in REPOWISE_SERVERS}
    nextrecord["mcp_servers"] = nextservers
    nexttools = dict(record.get("platform_toolsets", {}))
    nexttools["api_server"] = list(allow)
    nextrecord["platform_toolsets"] = nexttools
    verify_retired_scope(profile, nextrecord)
    return nextrecord
def make_run_backup_dir(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="run-", dir=str(root)))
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
        nextrecord = migrate_record(role, record, allow)
        before = record.get("platform_toolsets", {}).get("api_server", [])
        changes.append((role, path, record, nextrecord, before, allow))
    backup_dir = None
    if args.apply:
        backup_dir = make_run_backup_dir(args.backup_dir)
        updated = []
        try:
            for role, path, old, new, before, allow in changes:
                snapshot = backup_dir / (role + "-config.yaml")
                if snapshot.exists():
                    raise RuntimeError("Fresh backup snapshot unexpectedly exists: " + str(snapshot))
                shutil.copy2(path, snapshot)
                os.chmod(snapshot, 0o600)
                if old == new:
                    continue
                st = path.stat()
                fd, tmp = tempfile.mkstemp(prefix=".hermes-api-scope-", dir=path.parent)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as stream:
                        yaml.safe_dump(new, stream, sort_keys=False, allow_unicode=True)
                    os.chown(tmp, st.st_uid, st.st_gid)
                    os.chmod(tmp, stat.S_IMODE(st.st_mode))
                    parsed = yaml.safe_load(Path(tmp).read_text())
                    if parsed["model"] != old["model"]:
                        raise RuntimeError("Model unexpectedly changed: " + role)
                    if parsed["platform_toolsets"]["api_server"] != allow:
                        raise RuntimeError("API scope unexpectedly changed: " + role)
                    if parsed["mcp_servers"] != new["mcp_servers"]:
                        raise RuntimeError("MCP server definitions unexpectedly changed: " + role)
                    verify_retired_scope(role, parsed)
                    os.replace(tmp, path)
                    updated.append((path, snapshot))
                finally:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
        except BaseException:
            for path, snapshot in reversed(updated):
                shutil.copy2(snapshot, path)
            raise
    print(json.dumps({"mode": "APPLY" if args.apply else "DRY_RUN", "backup_dir": str(backup_dir) if backup_dir else None, "verified_banks": 14, "verified_scoped_wiki": 14, "verified_repowise_scope": 14, "profiles": [{"profile": role, "before": before, "after": after, "changed": before != after} for role, _, _, _, before, after in changes]}, ensure_ascii=False))
if __name__ == "__main__":
    main()
