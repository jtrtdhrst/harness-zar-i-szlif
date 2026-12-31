"""Positive and negative migration tests for retired RepoWise Gateway MCP definitions."""
from __future__ import annotations
import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
ROLES = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("gateway_toolsets", ROLES / "apply_gateway_api_toolsets.py")
assert SPEC and SPEC.loader
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)
def record_for(role):
    record = {
        "model": "pinned-model",
        "platform_toolsets": {"api_server": ["clarify", "memory", "skills", "wiki_fs"] + ([module.REPOWISE_SCOPES[role]] if module.REPOWISE_SCOPES[role] else [])},
        "mcp_servers": {
            "wiki_fs": {"enabled": True, "command": "/opt/hermes/.venv/bin/python", "args": ["/opt/data/mcp/wiki_scoped.py", "--profile", role]},
            "optional_custom": {"enabled": False, "url": "https://example.invalid/mcp"},
        },
    }
    expected = module.REPOWISE_SCOPES[role]
    if expected:
        record["mcp_servers"][expected] = {"enabled": True, "url": module.REPOWISE_ENDPOINTS[expected], "headers": {"Authorization": "Bearer ${MCP_REPOWISE_API_KEY}"}}
    return record
class RepoWiseMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = module.check_manifest(ROLES / "gateway-api-toolsets.json")
    def test_positive_migration_removes_only_expected_repowise_definition(self):
        self.assertEqual(set(self.manifest), set(module.REPOWISE_SCOPES))
        for role, allow in self.manifest.items():
            with self.subTest(role=role):
                current = record_for(role)
                module.verify_repo_scope(role, current)
                migrated = module.migrate_record(role, current, allow)
                self.assertEqual(migrated["platform_toolsets"]["api_server"], allow)
                self.assertEqual(migrated["model"], current["model"])
                self.assertEqual(migrated["mcp_servers"]["wiki_fs"], current["mcp_servers"]["wiki_fs"])
                self.assertEqual(migrated["mcp_servers"]["optional_custom"], current["mcp_servers"]["optional_custom"])
                for name in module.REPOWISE_SERVERS:
                    self.assertNotIn(name, migrated["mcp_servers"])
                module.verify_retired_scope(role, migrated)
                self.assertFalse(any(str(item).startswith("repowise") for item in migrated["platform_toolsets"]["api_server"]))
    def test_manifest_has_no_repowise_and_preserves_prior_web_grants(self):
        expected_no_web = {"cpo", "designer", "mascot-designer", "ui-qa"}
        for role, allow in self.manifest.items():
            with self.subTest(role=role):
                self.assertFalse(any(str(item).startswith("repowise") for item in allow))
                if role in expected_no_web:
                    self.assertNotIn("web", allow)
                else:
                    self.assertIn("web", allow)
    def test_negative_identity_mismatch_rejects_expected_repowise(self):
        current = record_for("ui-qa")
        alias = module.REPOWISE_SCOPES["ui-qa"]
        for label, mutate in {
            "wrong-url": lambda r: r["mcp_servers"][alias].update(url=module.REPOWISE_ENDPOINTS["repowise"]),
            "wrong-auth": lambda r: r["mcp_servers"][alias].update(headers={"Authorization": "Bearer plaintext"}),
            "disabled": lambda r: r["mcp_servers"][alias].update(enabled=False),
            "missing": lambda r: r["mcp_servers"].pop(alias),
            "foreign-other-repowise-enabled": lambda r: r["mcp_servers"].update(repowise={"enabled": True, "url": module.REPOWISE_ENDPOINTS["repowise"]}),
            "foreign-mcp-enabled": lambda r: r["mcp_servers"].update(research={"enabled": True, "url": "https://example.invalid/mcp"}),
            "wiki-repointed": lambda r: r["mcp_servers"]["wiki_fs"].update(url=module.REPOWISE_ENDPOINTS["repowise"]),
        }.items():
            with self.subTest(case=label):
                record = copy.deepcopy(current)
                mutate(record)
                with self.assertRaises(RuntimeError):
                    module.migrate_record("ui-qa", record, self.manifest["ui-qa"])
    def test_negative_role_without_old_grant_rejects_enabled_repowise(self):
        for role in ("cmo", "email-creative", "lifecycle-ops", "mascot-designer"):
            with self.subTest(role=role):
                record = record_for(role)
                record["mcp_servers"]["repowise_product"] = {"enabled": True, "url": module.REPOWISE_ENDPOINTS["repowise_product"]}
                with self.assertRaisesRegex(RuntimeError, "Foreign RepoWise"):
                    module.migrate_record(role, record, self.manifest[role])
    def test_negative_manifest_rejects_repowise_item(self):
        source = json.loads((ROLES / "gateway-api-toolsets.json").read_text())
        source["profiles"]["ui-qa"].append("repowise_product")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.json"
            path.write_text(json.dumps(source))
            with self.assertRaisesRegex(RuntimeError, "RepoWise"):
                module.check_manifest(path)
if __name__ == "__main__":
    unittest.main()
