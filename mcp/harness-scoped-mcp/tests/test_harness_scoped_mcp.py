"""Tests for the root-operated harness-scoped-mcp operator (ZARI-716).

Run from this directory:

    python3 -m unittest discover -s tests -v

The tests never touch /etc, never need root and never make a real network call:
backends are fakes, except the transport test which uses a loopback HTTP server.
"""

from __future__ import annotations

import base64
import http.server
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import harness_scoped_mcp as scoped  # noqa: E402


class FakeRequest:
    def __init__(self, *responses: tuple[int, dict, bytes]):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def __call__(self, url, headers, body, timeout):
        self.calls.append({"url": url, "headers": dict(headers), "body": body, "timeout": timeout})
        if not self.responses:
            raise AssertionError("unexpected request")
        return self.responses.pop(0)


def config(**overrides) -> scoped.OperatorConfig:
    supabase_mcp_url = str(overrides.pop("supabase_mcp_url", "https://mcp.example.test/mcp"))
    return scoped.OperatorConfig(
        coolify_api_base="http://127.0.0.1:18001",
        supabase_mcp_url=supabase_mcp_url,
        **overrides,
    )


class SecretReader:
    def __init__(self, value: str = "test-secret"):
        self.value = value
        self.calls: list[str] = []

    def __call__(self, path: str) -> str:
        self.calls.append(path)
        return self.value


def application(uuid: str, **extra: object) -> dict[str, object]:
    document: dict[str, object] = {
        "uuid": uuid,
        "name": "product-app",
        "status": "running:healthy",
        "fqdn": "https://product.example.test",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z",
        "environment_variables": [{"key": "SECRET", "value": "leak"}],
        "nested": {"token": "leak"},
    }
    document.update(extra)
    return document


def rpc_result(payload: object, *, is_error: bool = False) -> bytes:
    result: dict[str, object] = {"content": [{"type": "text", "text": json.dumps(payload)}]}
    if is_error:
        result["isError"] = True
    return json.dumps({"jsonrpc": "2.0", "id": 2, "result": result}).encode()


class StubOperator:
    def __init__(self, product=None, probe=None, denial=None):
        self.product = product or (lambda uuid: {"uuid": uuid, "status": "ok"})
        self.probe = probe or (lambda: {"probe": "qa_authorization_probe"})
        self.denial = denial

    def product_readiness(self, uuid):
        if self.denial is not None:
            raise self.denial
        return self.product(uuid)

    def supabase_qa_probe(self):
        if self.denial is not None:
            raise self.denial
        return self.probe()


class ConfigTests(unittest.TestCase):
    def write(self, directory: str, document: object) -> str:
        path = Path(directory) / "config.json"
        path.write_text(document if isinstance(document, str) else json.dumps(document))
        return str(path)

    def test_missing_configuration_fails_closed(self):
        with self.assertRaisesRegex(scoped.ConfigError, "config_unavailable"):
            scoped.load_config("/nonexistent/harness-scoped-mcp/config.json")

    def test_invalid_configuration_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            cases = [
                ("{broken", "config_invalid_json"),
                ([], "config_invalid"),
                ({"supabase_mcp_url": "https://mcp.example.test/mcp", "extra": 1}, "config_unknown_key"),
                ({"supabase_mcp_url": "http://mcp.example.test/mcp"}, "config_invalid_supabase_url"),
                ({"supabase_mcp_url": "https://user:pass@mcp.example.test/mcp"}, "config_invalid_supabase_url"),
                ({"supabase_mcp_url": "https://mcp.example.test/mcp", "timeout_seconds": 0}, "config_invalid_timeout"),
                ({"supabase_mcp_url": "https://mcp.example.test/mcp", "timeout_seconds": True}, "config_invalid_timeout"),
            ]
            for document, expected in cases:
                with self.subTest(document=document):
                    with self.assertRaisesRegex(scoped.ConfigError, expected):
                        scoped.load_config(self.write(directory, document))

    def test_valid_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write(directory, {"supabase_mcp_url": "https://mcp.example.test/mcp"})
            loaded = scoped.load_config(path)
            self.assertEqual(loaded.coolify_api_base, scoped.COOLIFY_API_BASE)
            self.assertEqual(loaded.supabase_mcp_url, "https://mcp.example.test/mcp")
            self.assertEqual(loaded.timeout_seconds, 10.0)


class ProductReadinessTests(unittest.TestCase):
    def test_each_approved_identifier_is_read_from_the_fixed_coolify_path(self):
        for uuid in scoped.APPROVED_PRODUCT_UUIDS:
            with self.subTest(uuid=uuid):
                request = FakeRequest((200, {}, json.dumps(application(uuid)).encode()))
                reader = SecretReader()
                operator = scoped.ScopedOperator(config(), secret_reader=reader, request=request)
                result = operator.product_readiness(uuid)
                self.assertEqual(result["uuid"], uuid)
                self.assertEqual(result["status"], "running:healthy")
                self.assertEqual(reader.calls, [scoped.COOLIFY_TOKEN_PATH])
                self.assertEqual(request.calls[0]["url"], f"http://127.0.0.1:18001/api/v1/applications/{uuid}")
                self.assertIsNone(request.calls[0]["body"])

    def test_unapproved_identifier_is_denied_before_any_backend_call(self):
        for uuid in ("foreign-owned-0001", "gmhjl0et6iq9jqcwyatpmbbb", "", None, 7):
            with self.subTest(uuid=uuid):
                request = FakeRequest()
                operator = scoped.ScopedOperator(config(), secret_reader=SecretReader(), request=request)
                with self.assertRaises(scoped.ScopeDenied):
                    operator.product_readiness(uuid)
                self.assertEqual(request.calls, [])

    def test_response_is_projected_to_scalar_application_fields(self):
        uuid = scoped.APPROVED_PRODUCT_UUIDS[0]
        request = FakeRequest((200, {}, json.dumps(application(uuid)).encode()))
        operator = scoped.ScopedOperator(config(), secret_reader=SecretReader(), request=request)
        result = operator.product_readiness(uuid)
        self.assertEqual(set(result), set(scoped.APPLICATION_FIELDS))
        self.assertNotIn("leak", json.dumps(result))

    def test_backend_failures_are_sanitized(self):
        uuid = scoped.APPROVED_PRODUCT_UUIDS[0]
        cases = [
            ((401, {}, b'{"message":"Unauthenticated."}'), "coolify_http_401"),
            ((200, {}, b"not json"), "coolify_invalid_response"),
            ((200, {}, json.dumps(application("different-uuid")).encode()), "coolify_identity_mismatch"),
        ]
        for response, expected in cases:
            with self.subTest(expected=expected):
                operator = scoped.ScopedOperator(
                    config(), secret_reader=SecretReader(), request=FakeRequest(response)
                )
                with self.assertRaisesRegex(scoped.OperatorError, expected):
                    operator.product_readiness(uuid)

    def test_missing_secret_denies(self):
        uuid = scoped.APPROVED_PRODUCT_UUIDS[0]

        def missing(path):
            raise scoped.OperatorError("secret_unavailable")

        operator = scoped.ScopedOperator(config(), secret_reader=missing, request=FakeRequest())
        with self.assertRaisesRegex(scoped.OperatorError, "secret_unavailable"):
            operator.product_readiness(uuid)


class SupabaseProbeTests(unittest.TestCase):
    def probe_payload(self) -> dict[str, object]:
        return {
            "probe": "qa_authorization_probe",
            "caller_role": "authenticated",
            "authorized": True,
            "role_matrix": {"service_role": {"regular": True, "privileged": True}},
            "privileged_read": {
                "attempted": True,
                "ok": True,
                "backend": "service_role_rpc",
                "row_count": 1,
                "error_category": None,
            },
            "proves": ["fixed"],
            "does_not_prove": ["not everything"],
            "internal_note": "leak",
        }

    def test_probe_is_forwarded_with_the_fixed_tool_and_no_caller_input(self):
        request = FakeRequest(
            (200, {}, b'{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-06-18"}}'),
            (200, {}, rpc_result(self.probe_payload())),
        )
        reader = SecretReader()
        operator = scoped.ScopedOperator(config(), secret_reader=reader, request=request)
        result = operator.supabase_qa_probe()

        self.assertEqual(reader.calls, [scoped.SUPABASE_QA_TOKEN_PATH])
        initialize = json.loads(request.calls[0]["body"])
        call = json.loads(request.calls[1]["body"])
        self.assertEqual(initialize["method"], "initialize")
        self.assertEqual(call["method"], "tools/call")
        self.assertEqual(call["params"], {"name": "qa_authorization_probe", "arguments": {}})
        self.assertEqual(set(result), set(scoped.PROBE_FIELDS))
        self.assertNotIn("leak", json.dumps(result))
        for recorded in request.calls:
            self.assertEqual(recorded["url"], "https://mcp.example.test/mcp")
            self.assertEqual(recorded["headers"]["Authorization"], "Bearer test-secret")

    def jwt(self, exp: object) -> str:
        def encode(value: object) -> str:
            return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()

        return f"{encode({'alg': 'HS256', 'typ': 'JWT'})}.{encode({'sub': 'qa-user', 'exp': exp})}.signature"

    def test_expired_qa_token_is_denied_before_any_request(self):
        request = FakeRequest()
        operator = scoped.ScopedOperator(
            config(), secret_reader=SecretReader(self.jwt(time.time() - 60)), request=request
        )
        with self.assertRaisesRegex(scoped.OperatorError, "qa_token_expired"):
            operator.supabase_qa_probe()
        self.assertEqual(request.calls, [])

    def test_future_qa_token_is_forwarded(self):
        request = FakeRequest(
            (200, {}, b'{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-06-18"}}'),
            (200, {}, rpc_result(self.probe_payload())),
        )
        operator = scoped.ScopedOperator(
            config(), secret_reader=SecretReader(self.jwt(time.time() + 3600)), request=request
        )
        self.assertTrue(operator.supabase_qa_probe()["authorized"])
        self.assertEqual(len(request.calls), 2)

    def test_unparseable_expiry_claim_is_left_to_the_backend(self):
        for token in ("opaque-token", self.jwt("not-a-number"), "a.!!!.c"):
            self.assertIsNone(scoped.jwt_expiry(token))

    def test_sse_initialization_response_is_parsed(self):
        sse = b'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-06-18"}}\n\n'
        request = FakeRequest((200, {}, sse), (200, {}, rpc_result(self.probe_payload())))
        operator = scoped.ScopedOperator(config(), secret_reader=SecretReader(), request=request)
        self.assertTrue(operator.supabase_qa_probe()["authorized"])

    def test_failures_are_sanitized(self):
        init_ok = b'{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-06-18"}}'
        error = b'{"jsonrpc":"2.0","id":2,"error":{"code":-32600,"message":"denied"}}'
        cases = [
            ([(500, {}, b"upstream detail")], "supabase_mcp_http_500"),
            ([(200, {}, b'{"jsonrpc":"2.0","id":1,"error":{"code":-32603}}')], "supabase_mcp_initialize_error"),
            ([(200, {}, init_ok), (200, {}, error)], "supabase_mcp_tool_error"),
            ([(200, {}, init_ok), (200, {}, rpc_result({"error": "x"}, is_error=True))], "supabase_mcp_tool_failed"),
            ([(200, {}, init_ok), (200, {}, rpc_result({"probe": "execute_sql"}))], "supabase_mcp_invalid_result"),
            ([(200, {}, init_ok), (200, {}, b"not json")], "invalid_response"),
        ]
        for responses, expected in cases:
            with self.subTest(expected=expected):
                operator = scoped.ScopedOperator(
                    config(), secret_reader=SecretReader(), request=FakeRequest(*responses)
                )
                with self.assertRaisesRegex(scoped.OperatorError, expected):
                    operator.supabase_qa_probe()


class ToolSurfaceTests(unittest.TestCase):
    def test_only_the_two_read_only_tools_exist(self):
        names = {tool["name"] for tool in scoped.TOOL_DEFINITIONS}
        self.assertEqual(names, {"product_readiness", "supabase_qa_probe"})
        self.assertNotIn("execute_sql", names)
        self.assertNotIn("deploy_application", names)

    def test_arbitrary_sql_and_extra_arguments_are_rejected(self):
        operator = StubOperator()
        for name, arguments in (
            ("supabase_qa_probe", {"sql": "select 1"}),
            ("supabase_qa_probe", {"tool": "execute_sql"}),
            ("product_readiness", {"uuid": scoped.APPROVED_PRODUCT_UUIDS[0], "sql": "select 1"}),
            ("product_readiness", {}),
            ("product_readiness", {"uuid": 1}),
            ("execute_sql", {"sql": "select 1"}),
        ):
            with self.subTest(name=name, arguments=arguments):
                response = scoped._call_tool(1, {"name": name, "arguments": arguments}, operator)
                self.assertEqual(response["error"]["code"], -32602)

    def test_scope_and_backend_errors_become_sanitized_tool_results(self):
        for denial, expected in (
            (scoped.ScopeDenied(), "scope_denied"),
            (scoped.OperatorError("supabase_mcp_http_401"), "supabase_mcp_http_401"),
        ):
            with self.subTest(expected=expected):
                operator = StubOperator(denial=denial)
                response = scoped._call_tool(
                    1,
                    {"name": "product_readiness", "arguments": {"uuid": scoped.APPROVED_PRODUCT_UUIDS[0]}},
                    operator,
                )
                self.assertTrue(response["result"]["isError"])
                self.assertEqual(json.loads(response["result"]["content"][0]["text"]), {"error": expected})


class StdioTransportTests(unittest.TestCase):
    def serve(self, messages, operator=None):
        operator = operator or StubOperator()
        payload = b"".join(
            (message if isinstance(message, bytes) else json.dumps(message).encode()) + b"\n"
            for message in messages
        )
        output = io.BytesIO()
        scoped.serve(io.BytesIO(payload), output, operator)
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def test_initialize_tools_list_and_ping(self):
        responses = self.serve(
            [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "ping"},
                {"jsonrpc": "2.0", "id": 4, "method": "unknown/method"},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
            ]
        )
        self.assertEqual(len(responses), 4)
        self.assertEqual(responses[0]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(
            {tool["name"] for tool in responses[1]["result"]["tools"]},
            {"product_readiness", "supabase_qa_probe"},
        )
        self.assertEqual(responses[2]["result"], {})
        self.assertEqual(responses[3]["error"]["code"], -32601)

    def test_malformed_and_oversized_messages(self):
        self.assertEqual(self.serve([b"{broken"])[0]["error"]["code"], -32700)
        self.assertEqual(self.serve([[]])[0]["error"]["code"], -32600)
        oversized = b"{" + b" " * scoped.MAX_MESSAGE_BYTES + b"}"
        responses = self.serve([oversized, {"jsonrpc": "2.0", "id": 1, "method": "ping"}])
        self.assertEqual(
            responses,
            [{"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Message too large"}}],
        )

    def test_missing_configuration_denies_every_tool(self):
        operator = scoped._MissingConfigOperator(config(supabase_mcp_url=""))
        responses = self.serve(
            [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "product_readiness", "arguments": {"uuid": scoped.APPROVED_PRODUCT_UUIDS[0]}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "supabase_qa_probe", "arguments": {}}},
            ],
            operator,
        )
        for response in responses:
            self.assertTrue(response["result"]["isError"])
            self.assertEqual(json.loads(response["result"]["content"][0]["text"]), {"error": "config_unavailable"})

    def test_backend_detail_never_reaches_stdout(self):
        def broken(uuid):
            raise scoped.OperatorError("transport_failure")

        responses = self.serve(
            [{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "product_readiness", "arguments": {"uuid": scoped.APPROVED_PRODUCT_UUIDS[0]}}}],
            StubOperator(product=broken),
        )
        self.assertNotIn("test-secret", json.dumps(responses))
        self.assertEqual(json.loads(responses[0]["result"]["content"][0]["text"]), {"error": "transport_failure"})


class HttpTransportTests(unittest.TestCase):
    hits: list[str] = []

    @classmethod
    def setUpClass(cls):
        outer = cls

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                outer.hits.append(self.path)
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/secret-target")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

            def log_message(self, format: str, *args: object) -> None:
                pass

        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_status_is_returned_instead_of_raised(self):
        status, _headers, body = scoped.http_request(f"{self.base}/ok", {}, None, 5)
        self.assertEqual((status, body), (200, b'{"ok":true}'))

    def test_redirects_are_not_followed(self):
        self.hits.clear()
        status, _headers, _body = scoped.http_request(f"{self.base}/redirect", {}, None, 5)
        self.assertEqual(status, 302)
        self.assertEqual(self.hits, ["/redirect"])

    def test_connection_failure_is_a_sanitized_operator_error(self):
        with self.assertRaisesRegex(scoped.OperatorError, "transport_failure"):
            scoped.http_request("http://127.0.0.1:1/nope", {}, None, 1)


class SecretReaderTests(unittest.TestCase):
    def test_rejects_missing_insecure_and_invalid_files(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(scoped.OperatorError, "secret_unavailable"):
                scoped.read_secret(os.path.join(directory, "missing"))

            insecure = Path(directory) / "insecure"
            insecure.write_text("value")
            os.chmod(insecure, 0o644)
            with self.assertRaisesRegex(scoped.OperatorError, "secret_insecure"):
                scoped.read_secret(str(insecure))

            empty = Path(directory) / "empty"
            empty.write_text("")
            os.chmod(empty, 0o600)
            with self.assertRaisesRegex(scoped.OperatorError, "secret_invalid"):
                scoped.read_secret(str(empty))

            valid = Path(directory) / "valid"
            valid.write_text("token-value\n")
            os.chmod(valid, 0o600)
            self.assertEqual(scoped.read_secret(str(valid)), "token-value")

            link = Path(directory) / "link"
            link.symlink_to(valid)
            with self.assertRaisesRegex(scoped.OperatorError, "secret_unavailable"):
                scoped.read_secret(str(link))


if __name__ == "__main__":
    unittest.main()
