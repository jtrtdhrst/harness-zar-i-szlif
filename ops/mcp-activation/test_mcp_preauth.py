"""Focused fail-closed tests for the adopted MCP pre-auth service."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import threading
import time
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).parent
MODULE_PATH = ROOT / "mcp_preauth.py"


def load_module():
    if not MODULE_PATH.is_file():
        raise AssertionError("canonical pre-auth source is missing")
    spec = importlib.util.spec_from_file_location("mcp_preauth", MODULE_PATH)
    if spec is None or spec.loader is None:
        raise AssertionError("cannot load canonical pre-auth source")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MCPPreauthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preauth = load_module()

    def setUp(self):
        self.old_tokens = dict(self.preauth.TOKENS)
        with self.preauth.LOCK:
            self.preauth.TOKENS.clear()
        self.server = self.preauth.make_server("127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = self.server.server_address

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        with self.preauth.LOCK:
            self.preauth.TOKENS.clear()
            self.preauth.TOKENS.update(self.old_tokens)

    def request(self, path, host, token=None, method="GET", include_headers=False):
        import http.client

        connection = http.client.HTTPConnection(*self.base_url, timeout=2)
        headers = {"Host": host}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        connection.request(method, path, headers=headers)
        response = connection.getresponse()
        result = response.status
        response_headers = response.getheaders()
        response.read()
        connection.close()
        return (result, response_headers) if include_headers else result

    def set_tokens(self, **tokens):
        with self.preauth.LOCK:
            self.preauth.TOKENS.clear()
            self.preauth.TOKENS.update(
                {slug: self.preauth.hashlib.sha256(value.encode()).digest()
                 for slug, value in tokens.items()}
            )

    def test_refresh_keeps_available_targets_when_one_container_is_missing(self):
        values = {
            "plasmic-mcp-a6ci2beifbinzckfnneiqnjd": (
                "MCP_AUTH_TOKEN", "synthetic-plasmic-token-123"
            ),
            "emailens-mcp-16qnapdkj0qqqmeokepdechk": (
                "EMAILENS_BRIDGE_TOKEN", "synthetic-emailens-token-456"
            ),
        }
        calls = []

        def inspect(command, timeout):
            calls.append((command[-1], timeout))
            if command[-1] not in values:
                raise subprocess.CalledProcessError(1, command)
            key, value = values[command[-1]]
            return json.dumps([{"Config": {"Env": [f"{key}={value}"]}}]).encode()

        self.assertEqual(self.preauth.refresh(check_output=inspect), 2)
        self.assertEqual({slug for slug in self.preauth.TOKENS}, {"plasmic", "emailens"})
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(timeout == 12 for _, timeout in calls))
        self.assertNotIn("synthetic-plasmic-token-123", repr(self.preauth.TOKENS))

    def test_refresh_failure_removes_all_cached_credentials_without_raising(self):
        def timeout(command, timeout):
            raise subprocess.TimeoutExpired(command, timeout)

        self.set_tokens(plasmic="synthetic-plasmic-token-123")
        self.assertEqual(self.preauth.refresh(check_output=timeout), 0)
        self.assertEqual(self.preauth.TOKENS, {})

    def test_revoked_target_token_is_removed_while_other_target_stays_live(self):
        credentials = {
            "plasmic-mcp-a6ci2beifbinzckfnneiqnjd": (
                "MCP_AUTH_TOKEN", "synthetic-plasmic-token-123"
            ),
            "emailens-mcp-16qnapdkj0qqqmeokepdechk": (
                "EMAILENS_BRIDGE_TOKEN", "synthetic-emailens-token-456"
            ),
        }

        def inspect(command, timeout):
            item = credentials.get(command[-1])
            if item is None:
                raise subprocess.CalledProcessError(1, command)
            key, value = item
            return json.dumps([{"Config": {"Env": [f"{key}={value}"]}}]).encode()

        self.assertEqual(self.preauth.refresh(check_output=inspect), 2)
        credentials["emailens-mcp-16qnapdkj0qqqmeokepdechk"] = (
            "EMAILENS_BRIDGE_TOKEN", ""
        )
        self.assertEqual(self.preauth.refresh(check_output=inspect), 1)
        self.assertEqual(
            self.request("/validate/plasmic", "plasmic-mcp.zariszlif.pl",
                         "synthetic-plasmic-token-123"), 204
        )
        self.assertEqual(
            self.request("/validate/emailens", "emailens-mcp.zariszlif.pl",
                         "synthetic-emailens-token-456"), 401
        )
        self.assertEqual(self.request("/health", "localhost"), 200)

    def test_available_plasmic_and_emailens_credentials_authenticate(self):
        self.set_tokens(
            plasmic="synthetic-plasmic-token-123",
            emailens="synthetic-emailens-token-456",
        )
        self.assertEqual(
            self.request("/validate/plasmic", "plasmic-mcp.zariszlif.pl:443",
                         "synthetic-plasmic-token-123"), 204
        )
        self.assertEqual(
            self.request("/validate/emailens", "emailens-engine.zariszlif.pl",
                         "synthetic-emailens-token-456"), 204
        )
        self.assertEqual(
            self.request("/validate/plasmic", "plasmic-engine.zariszlif.pl",
                         "synthetic-plasmic-token-123"), 204
        )
        self.assertEqual(
            self.request("/validate/emailens",
                         "rp5v32evy6y2kvlv2jfgrqxl.51.89.174.58.sslip.io",
                         "synthetic-emailens-token-456"), 204
        )

    def test_target_names_keys_and_hosts_match_the_adopted_source(self):
        self.assertEqual(self.preauth.PORT, 18181)
        self.assertEqual(
            self.preauth.TARGETS,
            {
                "plasmic": (
                    "plasmic-mcp-a6ci2beifbinzckfnneiqnjd",
                    "MCP_AUTH_TOKEN",
                    frozenset({"plasmic-mcp.zariszlif.pl", "plasmic-engine.zariszlif.pl"}),
                ),
                "emailens": (
                    "emailens-mcp-16qnapdkj0qqqmeokepdechk",
                    "EMAILENS_BRIDGE_TOKEN",
                    frozenset(
                        {
                            "emailens-mcp.zariszlif.pl",
                            "emailens-engine.zariszlif.pl",
                            "rp5v32evy6y2kvlv2jfgrqxl.51.89.174.58.sslip.io",
                        }
                    ),
                ),
                "mantic": (
                    "mantic-mcp-bioufw4uxwuhmr51ueyahf0u",
                    "BRIDGE_TOKEN",
                    frozenset({"mantic-mcp.zariszlif.pl"}),
                ),
            },
        )

    def test_missing_mantic_credential_is_denied_without_affecting_other_targets(self):
        self.set_tokens(plasmic="synthetic-plasmic-token-123")
        self.assertEqual(
            self.request("/validate/mantic", "mantic-mcp.zariszlif.pl",
                         "synthetic-mantic-token-789"), 401
        )
        self.assertEqual(
            self.request("/validate/plasmic", "plasmic-mcp.zariszlif.pl",
                         "synthetic-plasmic-token-123"), 204
        )

    def test_unknown_host_wrong_token_and_missing_bearer_are_denied(self):
        self.set_tokens(plasmic="synthetic-plasmic-token-123")
        self.assertEqual(
            self.request("/validate/plasmic", "forged.example",
                         "synthetic-plasmic-token-123"), 401
        )
        self.assertEqual(
            self.request("/validate/plasmic", "plasmic-mcp.zariszlif.pl.",
                         "synthetic-plasmic-token-123"), 401
        )
        self.assertEqual(
            self.request("/validate/plasmic", "plasmic-mcp.zariszlif.pl",
                         "synthetic-wrong-token-000"), 401
        )
        self.assertEqual(
            self.request("/validate/plasmic", "plasmic-mcp.zariszlif.pl"), 401
        )

    def test_unknown_target_is_denied_and_responses_are_not_cacheable(self):
        status, headers = self.request(
            "/validate/unknown", "unknown.example", include_headers=True
        )
        self.assertEqual(status, 404)
        self.assertEqual(dict(headers).get("Cache-Control"), "no-store")

    def test_health_reflects_any_usable_target_not_all_targets(self):
        self.assertEqual(self.request("/health", "localhost"), 503)
        self.set_tokens(emailens="synthetic-emailens-token-456")
        self.assertEqual(self.request("/health", "localhost"), 200)
        self.set_tokens(
            plasmic="synthetic-plasmic-token-123",
            emailens="synthetic-emailens-token-456",
        )
        self.assertEqual(self.request("/health", "localhost"), 200)
        self.set_tokens(
            plasmic="synthetic-plasmic-token-123",
            emailens="synthetic-emailens-token-456",
            mantic="synthetic-mantic-token-789",
        )
        self.assertEqual(self.request("/health", "localhost"), 200)

    def test_mantic_reappearance_is_loaded_on_a_later_refresh(self):
        credentials = {
            "plasmic-mcp-a6ci2beifbinzckfnneiqnjd": (
                "MCP_AUTH_TOKEN", "synthetic-plasmic-token-123"
            ),
            "emailens-mcp-16qnapdkj0qqqmeokepdechk": (
                "EMAILENS_BRIDGE_TOKEN", "synthetic-emailens-token-456"
            ),
        }

        def inspect(command, timeout):
            item = credentials.get(command[-1])
            if item is None:
                raise subprocess.CalledProcessError(1, command)
            key, value = item
            return json.dumps([{"Config": {"Env": [f"{key}={value}"]}}]).encode()

        self.assertEqual(self.preauth.refresh(check_output=inspect), 2)
        self.assertEqual(self.request("/validate/mantic", "mantic-mcp.zariszlif.pl",
                                      "synthetic-mantic-token-789"), 401)
        credentials["mantic-mcp-bioufw4uxwuhmr51ueyahf0u"] = (
            "BRIDGE_TOKEN", "synthetic-mantic-token-789"
        )
        self.assertEqual(self.preauth.refresh(check_output=inspect), 3)
        self.assertEqual(
            self.request("/validate/mantic", "mantic-mcp.zariszlif.pl",
                         "synthetic-mantic-token-789"), 204
        )
        self.assertEqual(self.request("/health", "localhost"), 200)

    def test_empty_initial_credentials_do_not_abort_server_startup(self):
        self.assertEqual(
            self.request("/validate/plasmic", "plasmic-mcp.zariszlif.pl",
                         "synthetic-plasmic-token-123"), 401
        )
        self.assertEqual(self.request("/health", "localhost"), 503)
        fake_server = mock.Mock()
        with mock.patch.object(self.preauth, "make_server", return_value=fake_server), \
             mock.patch.object(self.preauth.threading, "Thread") as thread_cls:
            self.preauth.main()
        thread_cls.return_value.start.assert_called_once_with()
        fake_server.serve_forever.assert_called_once_with()
        fake_server.server_close.assert_called_once_with()

    def test_post_is_rejected(self):
        self.assertEqual(self.request("/validate/plasmic", "plasmic-mcp.zariszlif.pl",
                                      method="POST"), 405)


if __name__ == "__main__":
    unittest.main()
