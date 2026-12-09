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
    return {
        "mcp_servers": {
            name: {
                "enabled": True,
                "url": module.REPOWISE_ENDPOINTS[name],
                "headers": {"Authorization": "Bearer ${MCP_REPOWISE_API_KEY}"},
            },
        },
    }


class RepoWiseGatewayScopeTests(unittest.TestCase):
    def test_exact_role_inventory_and_mcp_aliases(self):
        manifest = module.check_manifest(ROLES / "gateway-api-toolsets.json")
        self.assertEqual(len(manifest), 14)
        self.assertEqual(set(manifest), set(module.REPOWISE_SCOPES))
        for role, tools in manifest.items():
            aliases = {tool for tool in tools if tool.startswith("repowise")}
            self.assertEqual(aliases, {module.REPOWISE_SCOPES[role]})
            module.verify_repo_scope(role, good_record(role))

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
