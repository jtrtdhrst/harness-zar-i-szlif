"""Regression contract for the native OpenCode v2 task-scoped Multica MCP binding.

``multica-task-mcp.jsonc`` is the source-managed copy of the read-only
``/etc/opencode/multica-task-mcp.jsonc`` that role agents load through their
native ``OPENCODE_CONFIG`` custom env. The file carries no credential: the
bearer value is the native task-token placeholder ``{env:MULTICA_TOKEN}``.
Per-agent permissions live in the agent/OpenCode config layers, not here,
so this contract fails closed if the shared file ever grows a permission,
tool or agent grant.
"""
import json
import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "multica-task-mcp.jsonc"
INSTALLED = Path(os.environ.get(
    "OPENCODE_TASK_MCP_CONFIG", "/etc/opencode/multica-task-mcp.jsonc"))
SERVER = "multica-mcp"
ENDPOINT = "https://mcp-multifca.zariszlif.pl/mcp"
TOKEN_PLACEHOLDER = "Bearer {env:MULTICA_TOKEN}"


def load(path=SOURCE):
    return json.loads(path.read_text(encoding="utf-8"))


class MulticaTaskMcpConfigTest(unittest.TestCase):
    def config(self):
        return load()

    def server(self):
        return self.config()["mcp"]["servers"][SERVER]

    def test_top_level_is_only_the_mcp_document(self):
        self.assertEqual({"mcp"}, set(self.config()))

    def test_v2_mcp_servers_shape(self):
        mcp = self.config()["mcp"]
        self.assertEqual({"servers"}, set(mcp))
        self.assertEqual({SERVER}, set(mcp["servers"]))
        # OpenCode v2 nests servers under mcp.servers; the v1 flat shape
        # (mcp.<name>) is not valid.
        self.assertNotIn(SERVER, mcp)

    def test_single_remote_server_uses_exact_https_endpoint(self):
        server = self.server()
        self.assertEqual("remote", server["type"])
        self.assertEqual(ENDPOINT, server["url"])
        self.assertTrue(server["url"].startswith("https://"))
        self.assertFalse(server["url"].endswith("/"))

    def test_oauth_is_disabled_for_native_task_token(self):
        self.assertIs(False, self.server()["oauth"])

    def test_authorization_header_is_only_the_env_placeholder(self):
        headers = self.server()["headers"]
        self.assertEqual({"Authorization"}, set(headers))
        self.assertEqual(TOKEN_PLACEHOLDER, headers["Authorization"])

    def test_server_declares_no_permission_tool_or_agent_grants(self):
        # Per-agent permissions are owned by the agent/OpenCode config
        # layers. This shared file must stay a pure server binding.
        self.assertEqual({"type", "url", "headers", "oauth"},
                         set(self.server()))
        text = SOURCE.read_text(encoding="utf-8")
        for key in ("permission", "permissions", "tools", "tool", "agent",
                    "agents", "instructions", "model", "provider", "plugin",
                    "command", "share", "autoupdate", "keybinds"):
            with self.subTest(forbidden_key=key):
                self.assertNotIn(f'"{key}"', text)

    def test_no_secret_literal_is_versioned(self):
        text = SOURCE.read_text(encoding="utf-8")
        self.assertNotRegex(
            text,
            r"(?i)gh[pousr]_[a-z0-9]{15,}|github_pat_[a-z0-9_]{15,}"
            r"|mat_[a-z0-9]{10,}|sk-[a-z0-9]{10,}",
        )
        self.assertNotRegex(text, r"Bearer\s+(?!\{env:MULTICA_TOKEN\})")
        self.assertEqual(["{env:MULTICA_TOKEN}"],
                         re.findall(r"\{env:[A-Z0-9_]+\}", text))

    @unittest.skipUnless(INSTALLED.is_file(),
                         "installed task config not present on this host")
    def test_installed_config_is_byte_identical_to_source(self):
        self.assertEqual(SOURCE.read_bytes(), INSTALLED.read_bytes())


if __name__ == "__main__":
    unittest.main()
