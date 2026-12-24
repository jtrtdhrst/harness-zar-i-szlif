"""Tests for the root-operated harness-scoped-mcp operator (ZARI-716).

Run from this directory:

    python3 -m unittest discover -s tests -v

The tests never touch /etc, never need root and never call Docker or Coolify:
the command runner and HTTP backends are fakes, except the transport test that
uses a loopback HTTP server for the Product readiness read.
"""

from __future__ import annotations

import http.server
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import harness_scoped_mcp as scoped  # noqa: E402

APP_UUID = scoped.SUPABASE_MCP_APPLICATION_UUID
CONTAINER_ID = "abc123def456"
LABEL_FILTER = f"label={scoped.SUPABASE_MCP_IDENTITY_LABEL}={APP_UUID}"


class FakeRequest:
    def __init__(self, *responses: tuple[int, dict, bytes]):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def __call__(self, url, headers, body, timeout):
        self.calls.append({"url": url, "headers": dict(headers), "body": body, "timeout": timeout})
        if not self.responses:
            raise AssertionError("unexpected request")
        return self.responses.pop(0)


class FakeRunner:
    def __init__(self, *results: tuple[int, str, str]):
        self.results = list(results)
        self.calls: list[list[str]] = []

    def __call__(self, argv, timeout):
        self.calls.append(list(argv))
        if not self.results:
            raise AssertionError("unexpected command")
        return self.results.pop(0)


class SecretReader:
    def __init__(self, value: str = "test-secret"):
        self.value = value
        self.calls: list[str] = []

    def __call__(self, path: str) -> str:
        self.calls.append(path)
        return self.value


def ps(*ids: str) -> tuple[int, str, str]:
    return 0, "\n".join(ids) + ("\n" if ids else ""), ""


def inspect(labels: dict) -> tuple[int, str, str]:
    return 0, json.dumps(labels) + "\n", ""


def exec_output(payload: object, *, prefix: str = "") -> tuple[int, str, str]:
    return 0, prefix + json.dumps(payload) + "\n", ""


def probe_payload() -> dict:
    return {
        "probe": "qa_authorization_probe",
        "caller_role": "local-operator",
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


class StubOperator:
    def __init__(self, product=None, probe=None, status=None, action=None, denial=None):
        self.product = product or (lambda uuid: {"uuid": uuid, "status": "ok"})
        self.probe = probe or (lambda: {"probe": "qa_authorization_probe"})
        self.status = status or (lambda: {"service": "r2gnunvpkqwmuew1tupbf7lx"})
        self.action = action or (lambda action: {"action": action})
        self.denial = denial

    def product_readiness(self, uuid):
        if self.denial is not None:
            raise self.denial
        return self.product(uuid)

    def supabase_qa_probe(self):
        if self.denial is not None:
            raise self.denial
        return self.probe()

    def product_supabase_auth_status(self):
        if self.denial is not None:
            raise self.denial
        return self.status()

    def product_supabase_auth_action(self, action):
        if self.denial is not None:
            raise self.denial
        return self.action(action)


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
                ({"coolify_mcp_url": "https://mcp.example.test/mcp", "extra": 1}, "config_unknown_key"),
                ({"coolify_mcp_url": "http://mcp.example.test/mcp"}, "config_invalid_coolify_mcp_url"),
                ({"coolify_mcp_url": "https://user:pass@mcp.example.test/mcp"}, "config_invalid_coolify_mcp_url"),
                ({"coolify_mcp_url": "https://mcp.example.test/mcp", "timeout_seconds": 0}, "config_invalid_timeout"),
                ({"coolify_mcp_url": "https://mcp.example.test/mcp", "timeout_seconds": True}, "config_invalid_timeout"),
            ]
            for document, expected in cases:
                with self.subTest(document=document):
                    with self.assertRaisesRegex(scoped.ConfigError, expected):
                        scoped.load_config(self.write(directory, document))

    def test_valid_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write(directory, {"coolify_mcp_url": "https://mcp.example.test/mcp"})
            url, timeout = scoped.load_config(path)
            self.assertEqual(url, "https://mcp.example.test/mcp")
            self.assertEqual(timeout, 10.0)


INIT_OK = b'{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-06-18"}}'
COOLIFY_MCP_URL = "https://mcp.example.test/mcp"


def tool_result(payload: object, *, is_error: bool = False) -> bytes:
    result: dict[str, object] = {"content": [{"type": "text", "text": json.dumps(payload)}]}
    if is_error:
        result["isError"] = True
    return json.dumps({"jsonrpc": "2.0", "id": 2, "result": result}).encode()


def observation(uuid: str, **extra: object) -> dict[str, object]:
    document: dict[str, object] = {
        "requested_uuid": uuid,
        "provenance_status": "NOT_VERIFIED",
        "provenance_verified": False,
        "application": {
            "name": "Product Web",
            "status": "running:healthy",
            "git_branch": "main",
            "git_commit_sha": "a" * 40,
            "base_directory": "/",
            "watch_paths": "**",
        },
        "observation_gaps": ["actual_runtime_image_unavailable"],
        "coolify_reported_rollback_image_reference": "private-image-reference",
        "runtime_image_digest": "leak",
    }
    document.update(extra)
    return document


class ProductReadinessTests(unittest.TestCase):
    def operator(self, request, reader=None):
        return scoped.ScopedOperator(
            coolify_mcp_url=COOLIFY_MCP_URL,
            secret_reader=reader or SecretReader("machine-bearer"),
            request=request,
        )

    def test_each_approved_identifier_goes_through_the_coolify_mcp(self):
        for uuid in scoped.APPROVED_PRODUCT_UUIDS:
            with self.subTest(uuid=uuid):
                request = FakeRequest((200, {}, INIT_OK), (200, {}, tool_result(observation(uuid))))
                reader = SecretReader("machine-bearer")
                result = self.operator(request, reader).product_readiness(uuid)

                self.assertEqual(result["requested_uuid"], uuid)
                self.assertEqual(result["application"]["status"], "running:healthy")
                self.assertEqual(reader.calls, [scoped.COOLIFY_MCP_TOKEN_PATH])
                self.assertEqual(request.calls[0]["url"], COOLIFY_MCP_URL)
                self.assertEqual(request.calls[0]["headers"]["Authorization"], "Bearer machine-bearer")
                initialize = json.loads(request.calls[0]["body"])
                call = json.loads(request.calls[1]["body"])
                self.assertEqual(initialize["method"], "initialize")
                self.assertEqual(call["method"], "tools/call")
                self.assertEqual(
                    call["params"],
                    {"name": "observe_application_runtime", "arguments": {"uuid": uuid}},
                )

    def test_unapproved_identifier_is_denied_before_any_backend_call(self):
        for uuid in ("foreign-owned-0001", "gmhjl0et6iq9jqcwyatpmbbb", "", None, 7):
            with self.subTest(uuid=uuid):
                request = FakeRequest()
                with self.assertRaises(scoped.ScopeDenied):
                    self.operator(request).product_readiness(uuid)
                self.assertEqual(request.calls, [])

    def test_response_is_projected_to_readiness_scalars(self):
        uuid = scoped.APPROVED_PRODUCT_UUIDS[0]
        request = FakeRequest((200, {}, INIT_OK), (200, {}, tool_result(observation(uuid))))
        result = self.operator(request).product_readiness(uuid)
        self.assertEqual(
            set(result),
            {"requested_uuid", "provenance_status", "provenance_verified", "application", "observation_gaps"},
        )
        self.assertEqual(set(result["application"]), {"name", "status", "git_branch", "git_commit_sha"})
        self.assertNotIn("leak", json.dumps(result))
        self.assertNotIn("private-image-reference", json.dumps(result))

    def test_sse_initialize_response_is_parsed(self):
        uuid = scoped.APPROVED_PRODUCT_UUIDS[0]
        sse = b'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-06-18"}}\n\n'
        request = FakeRequest((200, {}, sse), (200, {}, tool_result(observation(uuid))))
        self.assertEqual(self.operator(request).product_readiness(uuid)["requested_uuid"], uuid)

    def test_missing_url_or_secret_fails_closed(self):
        operator = scoped.ScopedOperator(coolify_mcp_url=None, secret_reader=SecretReader(), request=FakeRequest())
        with self.assertRaisesRegex(scoped.OperatorError, "config_unavailable"):
            operator.product_readiness(scoped.APPROVED_PRODUCT_UUIDS[0])

        def missing(path):
            raise scoped.OperatorError("secret_unavailable")

        operator = scoped.ScopedOperator(
            coolify_mcp_url=COOLIFY_MCP_URL, secret_reader=missing, request=FakeRequest()
        )
        with self.assertRaisesRegex(scoped.OperatorError, "secret_unavailable"):
            operator.product_readiness(scoped.APPROVED_PRODUCT_UUIDS[0])

    def test_mcp_failures_are_sanitized(self):
        uuid = scoped.APPROVED_PRODUCT_UUIDS[0]
        error = b'{"jsonrpc":"2.0","id":2,"error":{"code":-32603,"message":"detail"}}'
        cases = [
            ([(401, {}, b"Unauthenticated")], "coolify_mcp_http_401"),
            ([(200, {}, b'{"jsonrpc":"2.0","id":1,"error":{"code":-32603}}')], "coolify_mcp_initialize_error"),
            ([(200, {}, INIT_OK), (200, {}, error)], "coolify_mcp_tool_error"),
            ([(200, {}, INIT_OK), (200, {}, tool_result({"error": "x"}, is_error=True))], "coolify_mcp_tool_failed"),
            ([(200, {}, INIT_OK), (200, {}, tool_result({"requested_uuid": "different-uuid"}))], "coolify_mcp_identity_mismatch"),
            ([(200, {}, INIT_OK), (200, {}, b"not json")], "invalid_response"),
        ]
        for responses, expected in cases:
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(scoped.OperatorError, expected):
                    self.operator(FakeRequest(*responses)).product_readiness(uuid)


class SupabaseContainerProbeTests(unittest.TestCase):
    def operator(self, runner: FakeRunner) -> scoped.ScopedOperator:
        return scoped.ScopedOperator(secret_reader=SecretReader(), runner=runner)

    def test_exact_container_identity_and_fixed_exec(self):
        runner = FakeRunner(
            ps(CONTAINER_ID),
            inspect({"coolify.applicationUuid": APP_UUID, "coolify.managed": "true"}),
            exec_output(probe_payload()),
        )
        result = self.operator(runner).supabase_qa_probe()

        self.assertEqual(
            runner.calls[0],
            [scoped.DOCKER_EXECUTABLE, "ps", "--filter", LABEL_FILTER, "--format", "{{.ID}}"],
        )
        self.assertEqual(
            runner.calls[1],
            [scoped.DOCKER_EXECUTABLE, "inspect", CONTAINER_ID, "--format", "{{json .Config.Labels}}"],
        )
        self.assertEqual(
            runner.calls[2],
            [
                scoped.DOCKER_EXECUTABLE,
                "exec",
                "-w",
                "/app",
                CONTAINER_ID,
                "bun",
                "run",
                "dist/index.js",
                "--qa-probe",
            ],
        )
        self.assertEqual(set(result), set(scoped.PROBE_FIELDS))
        self.assertNotIn("leak", json.dumps(result))
        self.assertNotIn("role_matrix", result)

    def test_missing_or_ambiguous_container_is_denied_before_exec(self):
        for output in (ps(), ps("abc123def456", "fed654cba321"), ps("not-a-container-id")):
            with self.subTest(output=output):
                runner = FakeRunner(output)
                with self.assertRaisesRegex(scoped.OperatorError, "container_missing_or_ambiguous"):
                    self.operator(runner).supabase_qa_probe()
                self.assertEqual(len(runner.calls), 1)

    def test_real_application_label_is_the_identity(self):
        # Regression for the owner's live finding: the container is labelled
        # coolify.applicationUuid, not coolify.serviceUuid.
        self.assertEqual(scoped.SUPABASE_MCP_IDENTITY_LABEL, "coolify.applicationUuid")
        self.assertEqual(LABEL_FILTER, "label=coolify.applicationUuid=j2cgtpvno54pjdchn9jvmte0")

    def test_service_uuid_label_alone_is_not_accepted(self):
        runner = FakeRunner(ps(CONTAINER_ID), inspect({"coolify.serviceUuid": APP_UUID}))
        with self.assertRaisesRegex(scoped.OperatorError, "container_identity_mismatch"):
            self.operator(runner).supabase_qa_probe()
        self.assertEqual(len(runner.calls), 2)

    def test_label_mismatch_is_denied_before_exec(self):
        runner = FakeRunner(ps(CONTAINER_ID), inspect({"coolify.applicationUuid": "other-app-uuid-01"}))
        with self.assertRaisesRegex(scoped.OperatorError, "container_identity_mismatch"):
            self.operator(runner).supabase_qa_probe()
        self.assertEqual(len(runner.calls), 2)

    def test_docker_unavailable_is_sanitized(self):
        runner = FakeRunner((1, "", "Cannot connect to the Docker daemon"))
        with self.assertRaisesRegex(scoped.OperatorError, "docker_unavailable"):
            self.operator(runner).supabase_qa_probe()

    def test_exec_failure_is_sanitized(self):
        runner = FakeRunner(ps(CONTAINER_ID), inspect({"coolify.applicationUuid": APP_UUID}), (1, "", "secret detail"))
        with self.assertRaisesRegex(scoped.OperatorError, "qa_probe_exec_failed"):
            self.operator(runner).supabase_qa_probe()

    def test_invalid_probe_output_is_rejected(self):
        for output in ((0, "no json here\n", ""), exec_output({"probe": "execute_sql"})):
            with self.subTest(output=output):
                runner = FakeRunner(ps(CONTAINER_ID), inspect({"coolify.applicationUuid": APP_UUID}), output)
                with self.assertRaisesRegex(scoped.OperatorError, "qa_probe_invalid_result"):
                    self.operator(runner).supabase_qa_probe()

    def test_log_noise_before_the_json_line_is_ignored(self):
        runner = FakeRunner(
            ps(CONTAINER_ID),
            inspect({"coolify.applicationUuid": APP_UUID}),
            exec_output(probe_payload(), prefix="starting fixed probe\n"),
        )
        self.assertTrue(self.operator(runner).supabase_qa_probe()["authorized"])

    def test_missing_operator_configuration_denies_both_tools(self):
        def missing(path):
            raise scoped.OperatorError("secret_unavailable")

        operator = scoped.ScopedOperator(
            coolify_mcp_url=None, secret_reader=missing, runner=FakeRunner((1, "", "no docker"))
        )
        with self.assertRaisesRegex(scoped.OperatorError, "config_unavailable"):
            operator.product_readiness(scoped.APPROVED_PRODUCT_UUIDS[0])
        with self.assertRaisesRegex(scoped.OperatorError, "docker_unavailable"):
            operator.supabase_qa_probe()


class ToolSurfaceTests(unittest.TestCase):
    def test_only_the_two_read_only_tools_exist(self):
        names = {tool["name"] for tool in scoped.TOOL_DEFINITIONS}
        self.assertEqual(
            names,
            {
                "product_readiness",
                "supabase_qa_probe",
                "product_supabase_auth_status",
                "product_supabase_auth_action",
            },
        )
        self.assertNotIn("execute_sql", names)
        self.assertNotIn("deploy_application", names)

    def test_arbitrary_sql_and_extra_arguments_are_rejected(self):
        operator = StubOperator()
        for name, arguments in (
            ("supabase_qa_probe", {"sql": "select 1"}),
            ("supabase_qa_probe", {"tool": "execute_sql"}),
            ("supabase_qa_probe", {"container": "other"}),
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
            (scoped.OperatorError("container_identity_mismatch"), "container_identity_mismatch"),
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
            {
                "product_readiness",
                "supabase_qa_probe",
                "product_supabase_auth_status",
                "product_supabase_auth_action",
            },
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


class FakeOpener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        status, body = self.responses.pop(0)

        class Response:
            def __init__(self, status, body):
                self.status = status
                self._body = body

            def read(self, n):
                return self._body[:n]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        return Response(status, body)


class ProductSupabaseAuthTests(unittest.TestCase):
    def setUp(self):
        self._original_opener = scoped._OPENER
        self._original_sleep = scoped.time.sleep
        scoped.time.sleep = lambda *_: None

    def tearDown(self):
        scoped._OPENER = self._original_opener
        scoped.time.sleep = self._original_sleep

    def runner_with(self, *results):
        runner = FakeRunner(*results)
        return runner

    def dstate(self, status="running", health="healthy", pid="123"):
        return 0, f"{status}|{health}|{pid}\n", ""

    def envout(self, enabled="true"):
        return 0, (
            f"GOTRUE_EXTERNAL_GOOGLE_ENABLED={enabled}\n"
            "GOTRUE_EXTERNAL_GOOGLE_CLIENT_ID=abc\n"
            "GOTRUE_EXTERNAL_GOOGLE_SECRET=def\n"
            "GOTRUE_EXTERNAL_GOOGLE_REDIRECT_URI=https://panel.zariszlif.pl/auth/v1/callback\n"
            "ADDITIONAL_REDIRECT_URLS=https://panel.zariszlif.pl/auth/\n"
        ), ""

    def wgetout(self, google=True, email=True):
        return 0, json.dumps({"external": {"google": google, "email": email}}) + "\n", ""

    def test_auth_status_returns_fixed_target_and_sanitized_values(self):
        runner = FakeRunner(
            self.envout(),
            self.dstate(),
            self.dstate(),
            self.wgetout(),
        )
        operator = scoped.ScopedOperator(secret_reader=SecretReader("secret"), runner=runner)
        result = operator.product_supabase_auth_status()

        self.assertEqual(result["service"], scoped.PRODUCT_SUPABASE_SERVICE_UUID)
        self.assertTrue(result["env"]["google_client_id_present"])
        self.assertTrue(result["env"]["google_secret_present"])
        self.assertNotIn("abc", json.dumps(result))
        self.assertNotIn("def", json.dumps(result))

    def test_invalid_action_is_denied(self):
        operator = StubOperator()
        response = scoped._call_tool(
            1,
            {"name": "product_supabase_auth_action", "arguments": {"action": "delete_everything"}},
            operator,
        )
        self.assertEqual(response["error"]["code"], -32602)

        operator2 = scoped.ScopedOperator(secret_reader=SecretReader("secret"), runner=FakeRunner())
        with self.assertRaises(scoped.ScopeDenied):
            operator2.product_supabase_auth_action("delete_everything")

    def test_enable_requires_existing_credentials(self):
        runner = FakeRunner()
        scoped._OPENER = FakeOpener(
            [(200, json.dumps([{"key": "GOTRUE_EXTERNAL_GOOGLE_REDIRECT_URI"}]).encode())]
        )
        operator = scoped.ScopedOperator(secret_reader=SecretReader("secret"), runner=runner)
        with self.assertRaisesRegex(scoped.OperatorError, "google_credentials_missing"):
            operator.product_supabase_auth_action("enable_google")

    def test_action_dispatch_requires_action_argument(self):
        operator = StubOperator()
        response = scoped._call_tool(
            1,
            {"name": "product_supabase_auth_action", "arguments": {}},
            operator,
        )
        self.assertEqual(response["error"]["code"], -32602)
