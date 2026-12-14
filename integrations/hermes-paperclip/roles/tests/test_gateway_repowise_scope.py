"""Regression tests for the fail-closed role-scoped RepoWise Gateway manifest."""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROLES = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "gateway_toolsets", ROLES / "apply_gateway_api_toolsets.py"
)
assert SPEC and SPEC.loader
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def good_record(role: str) -> dict:
    name = module.REPOWISE_SCOPES[role]
    result = {
        "mcp_servers": {
            "wiki_fs": {
                "enabled": True,
                "command": "/opt/hermes/.venv/bin/python",
                "args": ["/opt/data/mcp/wiki_scoped.py", "--profile", role],
            },
        },
    }
    if name is not None:
        result["mcp_servers"][name] = {
            "enabled": True,
            "url": module.REPOWISE_ENDPOINTS[name],
            "headers": {"Authorization": "Bearer ${MCP_REPOWISE_API_KEY}"},
        }
    return result


class RepoWiseGatewayScopeTests(unittest.TestCase):
    def test_exact_role_inventory_and_mcp_aliases(self):
        manifest = module.check_manifest(ROLES / "gateway-api-toolsets.json")
        self.assertEqual(len(manifest), 14)
        self.assertEqual(set(manifest), set(module.REPOWISE_SCOPES))
        for role, tools in manifest.items():
            aliases = {tool for tool in tools if tool.startswith("repowise")}
            expected = module.REPOWISE_SCOPES[role]
            self.assertEqual(aliases, {expected} if expected else set())
            module.verify_repo_scope(role, good_record(role))

    def test_native_multica_active_role_read_grants(self):
        # Active Multica agent.mcp.list readback, 2026-12-09.
        # Disabled grants must not become Hermes API tools on replay.
        expected = {
            "cho": "repowise_harness",
            "cmo": None,
            "coo": "repowise_product",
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
        for role, alias in expected.items():
            with self.subTest(role=role):
                self.assertEqual(module.REPOWISE_SCOPES[role], alias)
        self.assertEqual(set(module.REPOWISE_SCOPES) - set(expected), {"ceo", "cpo"})

    def test_ungranted_roles_reject_enabled_or_implicit_repo_mcp(self):
        for role in ("cmo", "email-creative", "lifecycle-ops", "mascot-designer"):
            module.verify_repo_scope(role, good_record(role))
            record = good_record(role)
            record["mcp_servers"]["repowise_product"] = {
                "enabled": False, "url": module.REPOWISE_ENDPOINTS["repowise_product"]
            }
            module.verify_repo_scope(role, record)
            for value in (True, None, "true", 1):
                with self.subTest(role=role, value=str(value)):
                    record["mcp_servers"]["repowise_product"]["enabled"] = value
                    with self.assertRaisesRegex(RuntimeError, "RepoWise"):
                        module.verify_repo_scope(role, record)
            record["mcp_servers"]["repowise_product"].pop("enabled")
            with self.assertRaisesRegex(RuntimeError, "RepoWise"):
                module.verify_repo_scope(role, record)

    def test_ungranted_role_manifest_rejects_added_repo_tool(self):
        source = json.loads((ROLES / "gateway-api-toolsets.json").read_text())
        source["profiles"]["cmo"].append("repowise_product")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.json"
            path.write_text(json.dumps(source))
            with self.assertRaisesRegex(RuntimeError, "RepoWise"):
                module.check_manifest(path)

    def test_foreign_mcp_alias_cannot_bypass_role_scope(self):
        for role in ("cmo", "ui-qa", "cho"):
            record = good_record(role)
            record["mcp_servers"]["research"] = {
                "enabled": True,
                "url": module.REPOWISE_ENDPOINTS["repowise_product"],
                "headers": {"Authorization": "Bearer ${MCP_REPOWISE_API_KEY}"},
            }
            with self.subTest(role=role):
                with self.assertRaisesRegex(RuntimeError, "Foreign RepoWise"):
                    module.verify_repo_scope(role, record)
            record["mcp_servers"]["research"]["enabled"] = False
            module.verify_repo_scope(role, record)

    def test_wiki_identity_cannot_be_repointed(self):
        for role in ("cmo", "harness-engineer"):
            record = good_record(role)
            record["mcp_servers"]["wiki_fs"]["url"] = module.REPOWISE_ENDPOINTS["repowise"]
            with self.subTest(role=role):
                with self.assertRaisesRegex(RuntimeError, "Wiki"):
                    module.verify_repo_scope(role, record)
            record["mcp_servers"]["wiki_fs"].pop("url")
            record["mcp_servers"]["wiki_fs"]["args"] = [
                "/opt/data/mcp/wiki_scoped.py", "--profile", "other"]
            with self.assertRaisesRegex(RuntimeError, "Wiki"):
                module.verify_repo_scope(role, record)

    def test_manifest_rejects_broader_workspace_tool_for_restricted_role(self):
        source = json.loads((ROLES / "gateway-api-toolsets.json").read_text())
        source["profiles"]["ui-qa"].append("repowise")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.json"
            path.write_text(json.dumps(source))
            with self.assertRaisesRegex(RuntimeError, "RepoWise"):
                module.check_manifest(path)

    def test_manifest_rejects_missing_scoped_mcp_tool(self):
        source = json.loads((ROLES / "gateway-api-toolsets.json").read_text())
        source["profiles"]["harness-engineer"].remove("repowise_harness")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.json"
            path.write_text(json.dumps(source))
            with self.assertRaisesRegex(RuntimeError, "RepoWise"):
                module.check_manifest(path)

    def test_product_profile_rejects_workspace_url(self):
        record = good_record("ui-qa")
        record["mcp_servers"]["repowise_product"]["url"] = module.REPOWISE_ENDPOINTS["repowise"]
        with self.assertRaisesRegex(RuntimeError, "RepoWise"):
            module.verify_repo_scope("ui-qa", record)

    def test_harness_profile_rejects_product_url(self):
        record = good_record("harness-engineer")
        record["mcp_servers"]["repowise_harness"]["url"] = module.REPOWISE_ENDPOINTS["repowise_product"]
        with self.assertRaisesRegex(RuntimeError, "RepoWise"):
            module.verify_repo_scope("harness-engineer", record)

    def test_extra_enabled_repo_connection_is_forbidden(self):
        record = good_record("ui-qa")
        record["mcp_servers"]["repowise"] = {
            "enabled": True,
            "url": module.REPOWISE_ENDPOINTS["repowise"],
        }
        with self.assertRaisesRegex(RuntimeError, "Foreign RepoWise"):
            module.verify_repo_scope("ui-qa", record)

    def test_extra_disabled_repo_connection_is_not_exposed(self):
        record = good_record("ui-qa")
        record["mcp_servers"]["repowise"] = {
            "enabled": False,
            "url": module.REPOWISE_ENDPOINTS["repowise"],
        }
        module.verify_repo_scope("ui-qa", record)

    def test_selected_repo_connection_requires_enabled_true(self):
        for role in ("ui-qa", "harness-engineer"):
            for state in ("missing", "null", "false", "zero", "string"):
                with self.subTest(role=role, state=state):
                    record = good_record(role)
                    cfg = record["mcp_servers"][module.REPOWISE_SCOPES[role]]
                    if state == "missing":
                        cfg.pop("enabled")
                    else:
                        cfg["enabled"] = {"null": None, "false": False,
                                          "zero": 0, "string": "true"}[state]
                    with self.assertRaisesRegex(RuntimeError, "RepoWise"):
                        module.verify_repo_scope(role, record)

    def test_missing_or_plaintext_auth_header_is_rejected(self):
        for authorization in [None, "Bearer plaintext", ""]:
            with self.subTest(authorization=bool(authorization)):
                record = good_record("ui-qa")
                record["mcp_servers"]["repowise_product"]["headers"] = (
                    {"Authorization": authorization} if authorization is not None else {}
                )
                with self.assertRaisesRegex(RuntimeError, "RepoWise"):
                    module.verify_repo_scope("ui-qa", record)


if __name__ == "__main__":
    unittest.main()
