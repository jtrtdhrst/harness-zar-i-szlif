"""Tests for the root-operated harness-scoped-mcp operator (ZARI-716/819).

Run from this directory:

    python3 -m unittest discover -s tests -v

The tests never touch /etc, never need root and never call Docker or Coolify:
the command runner and HTTP backends are fakes, except the transport test that
uses a loopback HTTP server for the Product readiness read.
"""

from __future__ import annotations

import hashlib
import http.server
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def exporter_status(self):
        return {"release_ref": "releases/" + "a" * 40}

    def opik_trace_readback(self, issue_id, run_id):
        return {"issue_id": issue_id, "run_id": run_id}

    def playwright_process_snapshot(self):
        return {"container_running": True}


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


class PlaywrightProcessSnapshotTests(unittest.TestCase):
    CONTAINER_ID = "a" * 64
    PID1 = 100

    def inspect_output(self, *, name=None, status="running", pid=PID1, init="true"):
        name = name or "/" + scoped.PLAYWRIGHT_CONTAINER_NAME
        return (
            0,
            f"{name}|{self.CONTAINER_ID}|{status}|{pid}|{init}\n",
            "",
        )

    def process_output(self, *rows):
        return (0, "\n".join(rows) + "\n", "")

    def proc_stat(self, pid, comm, state, ppid):
        return (
            f"{pid} ({comm}) {state[0]} {ppid} 1 1 0 -1 0 0 0 0 0 0 0 0 "
            f"20 0 1 0 {pid} 0\n"
        )

    def proc_files(self, *processes, exe="/usr/bin/node"):
        cgroup = f"/system.slice/docker-{self.CONTAINER_ID}.scope"
        files = {}
        for item in processes:
            pid, ppid, state, comm = item.split(maxsplit=3)
            files[f"/proc/{pid}/stat"] = self.proc_stat(pid, comm, state, ppid)
            files[f"/proc/{pid}/cgroup"] = f"0::{cgroup}\n"
            files[f"/proc/{pid}/exe"] = exe
        return files

    def host_files(self, *, current="33", maximum="256", processes=()):
        cgroup = f"/system.slice/docker-{self.CONTAINER_ID}.scope"
        files = {
            f"/proc/{self.PID1}/cgroup": f"0::{cgroup}\n",
            f"/sys/fs/cgroup{cgroup}/pids.current": current,
            f"/sys/fs/cgroup{cgroup}/pids.max": maximum,
        }
        for process in processes:
            files.update(self.proc_files(process))
        return files

    def run_snapshot(self, runner, files):
        def read(path):
            if path not in files or files[path] is None:
                raise scoped.OperatorError("playwright_telemetry_unavailable")
            return files[path]

        def readlink(path):
            if path not in files or files[path] is None:
                raise scoped.OperatorError("playwright_process_state_invalid")
            return files[path]

        with patch.object(scoped, "_read_host_file", side_effect=read), patch.object(
            scoped, "_read_host_link", side_effect=readlink
        ):
            return scoped.ScopedOperator(runner=runner).playwright_process_snapshot()

    def test_exact_target_snapshot_projects_only_sanitized_process_evidence(self):
        runner = FakeRunner(
            self.inspect_output(),
            self.process_output(
                "100 1 S docker-init",
                "987654321 100 S node",
                "987654322 987654321 S node",
                "987654323 987654322 Z chrome_raw_process_detail_marker",
                "987654324 987654322 S chrome_crashpad_raw_command_marker",
            ),
        )
        files = self.host_files(
            processes=(
                "987654321 100 S node",
                "987654322 987654321 S node",
            )
        )
        result = self.run_snapshot(runner, files)

        self.assertEqual(
            runner.calls,
            [
                [
                    scoped.DOCKER_EXECUTABLE,
                    "inspect",
                    "--type",
                    "container",
                    "--format",
                    "{{.Name}}|{{.Id}}|{{.State.Status}}|{{.State.Pid}}|{{.HostConfig.Init}}",
                    scoped.PLAYWRIGHT_CONTAINER_NAME,
                ],
                [
                    scoped.DOCKER_EXECUTABLE,
                    "top",
                    scoped.PLAYWRIGHT_CONTAINER_NAME,
                    "-eo",
                    "pid,ppid,stat,comm",
                ],
            ],
        )
        self.assertEqual(
            set(result),
            {
                "observed_at",
                "target",
                "container_running",
                "init_enabled",
                "pid1",
                "pids_current",
                "pids_max",
                "zombie_count",
                "browser_backend_running",
                "browser_process_count",
                "backend_and_browser_processes_exited",
            },
        )
        self.assertEqual(result["target"], {
            "service_uuid": scoped.PLAYWRIGHT_SERVICE_UUID,
            "sub_app_uuid": scoped.PLAYWRIGHT_SUB_APP_UUID,
            "container_name": scoped.PLAYWRIGHT_CONTAINER_NAME,
        })
        self.assertTrue(result["container_running"])
        self.assertTrue(result["init_enabled"])
        self.assertEqual(result["pid1"], {"name": "docker-init", "state": "S"})
        self.assertEqual((result["pids_current"], result["pids_max"]), (33, 256))
        self.assertEqual(result["zombie_count"], 1)
        self.assertTrue(result["browser_backend_running"])
        self.assertEqual(result["browser_process_count"], 2)
        self.assertFalse(result["backend_and_browser_processes_exited"])
        self.assertRegex(result["observed_at"], r"^\d{4}-\d\d-\d\dT.*Z$")
        rendered = json.dumps(result)
        for forbidden in (
            "987654321",
            "987654322",
            "987654323",
            "987654324",
            "chrome_raw_process_detail_marker",
            "chrome_crashpad_raw_command_marker",
        ):
            self.assertNotIn(forbidden, rendered)
        self.assertFalse(any(call[1] in {"start", "stop", "restart"} for call in runner.calls))

    def test_idle_snapshot_reports_no_backend_browser_or_zombies(self):
        runner = FakeRunner(
            self.inspect_output(),
            self.process_output("100 1 S docker-init", "101 100 S node"),
        )
        result = self.run_snapshot(
            runner,
            self.host_files(current="10", processes=("101 100 S node",)),
        )
        self.assertEqual(result["zombie_count"], 0)
        self.assertFalse(result["browser_backend_running"])
        self.assertEqual(result["browser_process_count"], 0)
        self.assertTrue(result["backend_and_browser_processes_exited"])

    def test_docker_top_header_output_is_accepted(self):
        # Real Docker `ps` output includes a header row for `-eo` without `=`.
        runner = FakeRunner(
            self.inspect_output(),
            (0, "PID PPID STAT COMMAND\n100 1 S docker-init\n101 100 S node\n", ""),
        )
        result = self.run_snapshot(
            runner,
            self.host_files(current="10", processes=("101 100 S node",)),
        )
        self.assertEqual(result["zombie_count"], 0)
        self.assertFalse(result["browser_backend_running"])
        self.assertEqual(result["browser_process_count"], 0)
        self.assertTrue(result["backend_and_browser_processes_exited"])

    def test_docker_top_header_only_or_empty_fails_closed(self):
        runner = FakeRunner(self.inspect_output(), (0, "PID PPID STAT COMMAND\n", ""))
        with self.assertRaisesRegex(scoped.OperatorError, "playwright_process_state_invalid"):
            self.run_snapshot(runner, self.host_files())

    def test_wrong_container_and_nonrunning_state_fail_closed(self):
        runner = FakeRunner(self.inspect_output(name="/other-container"))
        with self.assertRaisesRegex(scoped.OperatorError, "playwright_container_identity_invalid"):
            self.run_snapshot(runner, {})
        self.assertEqual(len(runner.calls), 1)

        runner = FakeRunner(self.inspect_output(status="exited"))
        with self.assertRaisesRegex(scoped.OperatorError, "playwright_container_not_running"):
            self.run_snapshot(runner, {})
        self.assertEqual(len(runner.calls), 1)

    def test_multiple_node_children_of_init_fail_closed(self):
        runner = FakeRunner(
            self.inspect_output(),
            self.process_output(
                "100 1 S docker-init",
                "101 100 S node",
                "102 100 S node",
                "103 101 S node",
            ),
        )
        with self.assertRaisesRegex(scoped.OperatorError, "playwright_process_state_invalid"):
            self.run_snapshot(
                runner,
                self.host_files(
                    current="10",
                    processes=(
                        "101 100 S node",
                        "102 100 S node",
                        "103 101 S node",
                    ),
                ),
            )

    def test_process_name_with_special_chars_is_accepted(self):
        runner = FakeRunner(
            self.inspect_output(),
            self.process_output(
                "100 1 S docker-init",
                "101 100 S node",
                "102 101 Z chrome (deleted)",
            ),
        )
        result = self.run_snapshot(
            runner,
            self.host_files(processes=("101 100 S node",)),
        )
        self.assertEqual(result["zombie_count"], 1)

    def test_duplicate_process_ids_fail_closed(self):
        runner = FakeRunner(
            self.inspect_output(),
            self.process_output(
                "100 1 S docker-init",
                "101 100 S node",
                "102 101 Z chrome",
                "102 101 Z chrome",
            ),
        )
        with self.assertRaisesRegex(scoped.OperatorError, "playwright_process_state_invalid"):
            self.run_snapshot(
                runner,
                self.host_files(processes=("101 100 S node",)),
            )
        self.assertEqual(len(runner.calls), 2)

    def test_mainthread_comm_with_node_executable_projects_sanitized_evidence(self):
        # Live regression fixture after #515: docker-init -> MainThread node
        # proxy -> MainThread node backend, plus an unrelated same-cgroup node
        # process under a runtime shim that must not be selected as proxy/backend.
        runner = FakeRunner(
            self.inspect_output(),
            self.process_output(
                "100 1 S docker-init",
                "987654201 100 S MainThread",
                "987654202 987654201 S MainThread",
                "987654203 987654202 Z chrome_raw_process_marker",
                "987654204 999 S MainThread",
            ),
        )
        files = self.host_files(
            current="14",
            processes=(
                "987654201 100 S MainThread",
                "987654202 987654201 S MainThread",
                "987654204 999 S MainThread",
            ),
        )
        result = self.run_snapshot(runner, files)

        self.assertEqual(result["pid1"], {"name": "docker-init", "state": "S"})
        self.assertEqual((result["pids_current"], result["pids_max"]), (14, 256))
        self.assertTrue(result["browser_backend_running"])
        self.assertEqual(result["browser_process_count"], 1)
        self.assertEqual(result["zombie_count"], 1)
        self.assertFalse(result["backend_and_browser_processes_exited"])
        rendered = json.dumps(result)
        for forbidden in (
            "987654201",
            "987654202",
            "987654203",
            "987654204",
            "MainThread",
            "node",
            "chrome_raw_process_marker",
        ):
            self.assertNotIn(forbidden, rendered)
        self.assertFalse(any(call[1] in {"start", "stop", "restart"} for call in runner.calls))

    def test_mainthread_comm_is_not_equated_with_node(self):
        runner = FakeRunner(
            self.inspect_output(),
            self.process_output(
                "100 1 S docker-init",
                "101 100 S MainThread",
                "102 101 S MainThread",
            ),
        )
        files = self.host_files(
            processes=("101 100 S MainThread", "102 101 S MainThread")
        )
        files["/proc/102/exe"] = "/usr/bin/python3"
        result = self.run_snapshot(runner, files)
        self.assertFalse(result["browser_backend_running"])
        self.assertTrue(result["backend_and_browser_processes_exited"])

        runner = FakeRunner(
            self.inspect_output(),
            self.process_output(
                "100 1 S docker-init",
                "101 100 S MainThread",
            ),
        )
        files = self.host_files(processes=("101 100 S MainThread",))
        files["/proc/101/exe"] = "/usr/bin/python3"
        with self.assertRaisesRegex(scoped.OperatorError, "playwright_process_state_invalid"):
            self.run_snapshot(runner, files)

    def test_zombie_mainthread_is_counted_without_claiming_running_backend(self):
        runner = FakeRunner(
            self.inspect_output(),
            self.process_output(
                "100 1 S docker-init",
                "101 100 S MainThread",
                "102 101 Z MainThread",
            ),
        )
        files = self.host_files(
            processes=("101 100 S MainThread", "102 101 Z MainThread")
        )
        files.pop("/proc/102/exe")
        result = self.run_snapshot(runner, files)
        self.assertFalse(result["browser_backend_running"])
        self.assertEqual(result["zombie_count"], 1)
        self.assertTrue(result["backend_and_browser_processes_exited"])

    def test_mainthread_missing_racing_or_ambiguous_identity_fails_closed(self):
        cgroup = f"/system.slice/docker-{self.CONTAINER_ID}.scope"

        def files_with(**updates):
            files = self.host_files(processes=("101 100 S MainThread",))
            for path, value in updates.items():
                files[path] = value
            return files

        cases = {
            "missing_exe": self.host_files(processes=("101 100 S MainThread",)),
            "deleted_exe": files_with(**{"/proc/101/exe": "/usr/bin/node (deleted)"}),
            "node_comm_wrong_exe": files_with(
                **{
                    "/proc/101/stat": self.proc_stat(101, "node", "S", 100),
                    "/proc/101/exe": "/usr/bin/python3",
                }
            ),
            "missing_stat": files_with(**{"/proc/101/stat": None}),
            "missing_cgroup": files_with(**{"/proc/101/cgroup": None}),
            "ppid_mismatch": files_with(
                **{"/proc/101/stat": self.proc_stat(101, "MainThread", "S", 999)}
            ),
            "comm_mismatch": files_with(
                **{"/proc/101/stat": self.proc_stat(101, "node", "S", 100)}
            ),
            "state_race": files_with(
                **{"/proc/101/stat": self.proc_stat(101, "MainThread", "R", 100)}
            ),
            "pid_mismatch": files_with(
                **{"/proc/101/stat": self.proc_stat(102, "MainThread", "S", 100)}
            ),
            "other_cgroup": files_with(
                **{"/proc/101/cgroup": f"0::/system.slice/other.slice/docker-{self.CONTAINER_ID}.scope\n"}
            ),
            "child_cgroup": files_with(**{"/proc/101/cgroup": f"0::{cgroup}/nested\n"}),
        }
        cases["missing_exe"].pop("/proc/101/exe")
        for name, files in cases.items():
            with self.subTest(name=name):
                runner = FakeRunner(
                    self.inspect_output(),
                    self.process_output(
                        "100 1 S docker-init",
                        "101 100 S MainThread",
                    ),
                )
                with self.assertRaisesRegex(
                    scoped.OperatorError, "playwright_process_state_invalid"
                ):
                    self.run_snapshot(runner, files)

    def test_malformed_process_cgroup_and_absent_telemetry_fail_closed(self):
        runner = FakeRunner(self.inspect_output(), self.process_output("malformed"))
        with self.assertRaisesRegex(scoped.OperatorError, "playwright_process_state_invalid"):
            self.run_snapshot(runner, self.host_files())

        runner = FakeRunner(
            self.inspect_output(),
            self.process_output("100 1 S docker-init", "101 1 S node"),
        )
        with self.assertRaisesRegex(scoped.OperatorError, "playwright_process_state_invalid"):
            self.run_snapshot(runner, self.host_files())

        files = self.host_files()
        files[f"/proc/{self.PID1}/cgroup"] = "0::/system.slice/docker-" + "b" * 64 + ".scope\n"
        runner = FakeRunner(
            self.inspect_output(),
            self.process_output("100 1 S docker-init", "101 100 S node"),
        )
        with self.assertRaisesRegex(scoped.OperatorError, "playwright_cgroup_state_invalid"):
            self.run_snapshot(runner, files)

        files = self.host_files(current="257")
        runner = FakeRunner(
            self.inspect_output(),
            self.process_output("100 1 S docker-init", "101 100 S node"),
        )
        with self.assertRaisesRegex(scoped.OperatorError, "playwright_cgroup_state_invalid"):
            self.run_snapshot(runner, files)

        files = self.host_files()
        files.pop(f"/sys/fs/cgroup/system.slice/docker-{self.CONTAINER_ID}.scope/pids.max")
        runner = FakeRunner(
            self.inspect_output(),
            self.process_output("100 1 S docker-init", "101 100 S node"),
        )
        with self.assertRaisesRegex(scoped.OperatorError, "playwright_telemetry_unavailable"):
            self.run_snapshot(runner, files)

    def test_process_tool_has_no_caller_selectable_arguments_or_legacy_binding(self):
        operator = StubOperator()
        for args in ({"service_uuid": scoped.PLAYWRIGHT_SERVICE_UUID}, {"command": "docker ps"}):
            response = scoped._call_tool(
                1,
                {"name": "playwright_process_snapshot", "arguments": args},
                operator,
                scoped.PLAYWRIGHT_SURFACE,
            )
            self.assertEqual(response["error"]["code"], -32602)
        denied = scoped._call_tool(
            1,
            {"name": "playwright_process_snapshot", "arguments": {}},
            operator,
            scoped.LEGACY_SURFACE,
        )
        self.assertEqual(denied["error"]["message"], "Unknown tool")


class HostExporterReadbackTests(unittest.TestCase):
    def test_info_level_timer_markers_survive_pam_noise_without_debug_events(self):
        with tempfile.TemporaryDirectory() as directory:
            releases = Path(directory) / "releases"
            current = releases / "current"
            release_id = "a" * 40
            rollback_id = "b" * 40
            (releases / release_id).mkdir(parents=True)
            (releases / release_id / "export.py").write_text("current exporter")
            (releases / rollback_id).mkdir()
            (releases / rollback_id / "export.py").write_text("rollback exporter")
            current.symlink_to(releases / release_id)
            service = (
                "ActiveState=inactive\nSubState=dead\nUnitFileState=static\n"
                "Result=success\nExecMainStatus=0\nRefuseManualStart=yes\n"
                "NeedDaemonReload=no\n"
            )
            timer = (
                "ActiveState=active\nSubState=waiting\nUnitFileState=enabled\n"
                "LastTriggerUSec=2026-12-25 00:00:00 UTC\n"
                f"Triggers={scoped.OPIK_EXPORTER_SERVICE}\n"
            )
            journal_records = []
            for inv, stamp in (("1" * 32, "1766600000000000"), ("2" * 32, "1766600300000000")):
                trigger = int(stamp)
                journal_records.extend((
                    {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
                     "INVOCATION_ID": inv, "__REALTIME_TIMESTAMP": str(trigger + 100_000)},
                    {"_SYSTEMD_UNIT": scoped.OPIK_EXPORTER_SERVICE,
                     "_SYSTEMD_INVOCATION_ID": inv,
                     "SYSLOG_IDENTIFIER": scoped.OPIK_EXPORTER_TIMER_MARKER,
                     "MESSAGE": scoped.OPIK_EXPORTER_TIMER_MARKER_MESSAGE, "PRIORITY": "6",
                     "__REALTIME_TIMESTAMP": str(trigger + 200_000)},
                ))
                journal_records.extend(
                    {
                        "_SYSTEMD_UNIT": scoped.OPIK_EXPORTER_SERVICE,
                        "_SYSTEMD_INVOCATION_ID": inv,
                        "SYSLOG_IDENTIFIER": "runuser",
                        "MESSAGE": "pam_unix(runuser:session): session opened for user root(uid=0) by (uid=0)",
                        "PRIORITY": "6",
                        "__REALTIME_TIMESTAMP": str(trigger + 300_000 + noise * 1_000),
                    }
                    for noise in range(250)
                )
                journal_records.append(
                    {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
                     "JOB_RESULT": "done", "INVOCATION_ID": inv,
                     "__REALTIME_TIMESTAMP": str(trigger + 2_000_000)}
                )
            journal_records.append({
                "_SYSTEMD_UNIT": scoped.OPIK_EXPORTER_SERVICE,
                "_SYSTEMD_INVOCATION_ID": "1" * 32,
                "__REALTIME_TIMESTAMP": "1766600002000001",
                "MESSAGE": "irrelevant detail",
            })
            journal = "\n".join(json.dumps(record) for record in journal_records)
            runner = FakeRunner((0, service, ""), (0, timer, ""), (0, journal, ""))
            operator = scoped.ScopedOperator(runner=runner)
            with (
                patch.object(scoped, "OPIK_RELEASES_DIR", str(releases)),
                patch.object(scoped, "OPIK_CURRENT_RELEASE", str(current)),
            ):
                result = operator.exporter_status()

            self.assertEqual(result["release_ref"], "releases/" + release_id)
            self.assertEqual(
                result["exporter_sha256"],
                hashlib.sha256(b"current exporter").hexdigest(),
            )
            self.assertEqual(result["service"]["Result"], "success")
            self.assertEqual(result["timer"]["ActiveState"], "active")
            self.assertGreater(len(journal_records), 500)
            self.assertLess(len(journal.encode()), scoped.MAX_COMMAND_OUTPUT_BYTES)
            self.assertNotIn("Timer elapsed.", journal)
            self.assertTrue(result["two_distinct_cycles_verified"])
            self.assertEqual(
                [cycle["invocation_id"] for cycle in result["completed_timer_cycles"]],
                ["2" * 32, "1" * 32],
            )
            self.assertEqual(result["rollback_artifacts"][0]["release_ref"], "releases/" + rollback_id)
            self.assertNotIn("irrelevant detail", json.dumps(result))
            self.assertEqual(len(runner.calls), 3)
            self.assertEqual(runner.calls[0][0:3], [scoped.SYSTEMCTL_EXECUTABLE, "show", scoped.OPIK_EXPORTER_SERVICE])
            self.assertEqual(runner.calls[1][0:3], [scoped.SYSTEMCTL_EXECUTABLE, "show", scoped.OPIK_EXPORTER_TIMER])
            self.assertEqual(
                runner.calls[2],
                [scoped.JOURNALCTL_EXECUTABLE, "--unit", scoped.OPIK_EXPORTER_SERVICE,
                 "--unit", scoped.OPIK_EXPORTER_TIMER, "--output=json", "--no-pager",
                 "--output-fields=" + ",".join(scoped.JOURNAL_OUTPUT_FIELDS),
                 "-n", str(scoped.MAX_JOURNAL_ENTRIES)],
            )

    def test_timer_only_systemd_policy_is_versioned(self):
        root = Path(__file__).resolve().parents[3]
        service = (root / "ops/observability/opik/multica-opik-export.service").read_text()
        timer = (root / "ops/observability/opik/multica-opik-export.timer").read_text()
        self.assertIn("RefuseManualStart=yes", service)
        self.assertIn(
            "ExecStartPre=/usr/bin/logger --priority=info --tag=multica-opik-export -- "
            '"timer-authorized service invocation"',
            service,
        )
        self.assertIn(f"Unit={scoped.OPIK_EXPORTER_SERVICE}", timer)

    def test_exporter_status_fails_closed_without_active_timer_only_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            releases = Path(directory) / "releases"
            current = releases / "current"
            release_id = "a" * 40
            (releases / release_id).mkdir(parents=True)
            (releases / release_id / "export.py").write_text("current exporter")
            current.symlink_to(releases / release_id)
            service = (
                "ActiveState=inactive\nSubState=dead\nUnitFileState=static\n"
                "Result=success\nExecMainStatus=0\nRefuseManualStart=no\n"
                "NeedDaemonReload=no\n"
            )
            timer = (
                "ActiveState=active\nSubState=waiting\nUnitFileState=enabled\n"
                "LastTriggerUSec=2026-12-25 00:00:00 UTC\n"
                f"Triggers={scoped.OPIK_EXPORTER_SERVICE}\n"
            )
            runner = FakeRunner((0, service, ""), (0, timer, ""))
            operator = scoped.ScopedOperator(runner=runner)
            with (
                patch.object(scoped, "OPIK_RELEASES_DIR", str(releases)),
                patch.object(scoped, "OPIK_CURRENT_RELEASE", str(current)),
            ):
                with self.assertRaisesRegex(
                    scoped.OperatorError, "exporter_timer_evidence_unavailable"
                ):
                    operator.exporter_status()
            self.assertEqual(len(runner.calls), 2)

    def test_exporter_status_fails_closed_without_exact_timer_trigger(self):
        with tempfile.TemporaryDirectory() as directory:
            releases = Path(directory) / "releases"
            current = releases / "current"
            release_id = "a" * 40
            (releases / release_id).mkdir(parents=True)
            (releases / release_id / "export.py").write_text("current exporter")
            current.symlink_to(releases / release_id)
            service = (
                "ActiveState=inactive\nSubState=dead\nUnitFileState=static\n"
                "Result=success\nExecMainStatus=0\nRefuseManualStart=yes\n"
                "NeedDaemonReload=no\n"
            )
            timer = (
                "ActiveState=active\nSubState=waiting\nUnitFileState=enabled\n"
                "LastTriggerUSec=2026-12-25 00:00:00 UTC\n"
                "Triggers=other.service\n"
            )
            runner = FakeRunner((0, service, ""), (0, timer, ""))
            operator = scoped.ScopedOperator(runner=runner)
            with (
                patch.object(scoped, "OPIK_RELEASES_DIR", str(releases)),
                patch.object(scoped, "OPIK_CURRENT_RELEASE", str(current)),
            ):
                with self.assertRaisesRegex(
                    scoped.OperatorError, "exporter_timer_evidence_unavailable"
                ):
                    operator.exporter_status()
            self.assertEqual(len(runner.calls), 2)

    def test_historical_timer_elapsed_message_remains_accepted(self):
        records = (
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_TIMER, "MESSAGE": "Timer elapsed.",
             "__REALTIME_TIMESTAMP": "1766600000000000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "INVOCATION_ID": "1" * 32, "__REALTIME_TIMESTAMP": "1766600000100000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "JOB_RESULT": "done", "INVOCATION_ID": "1" * 32,
             "__REALTIME_TIMESTAMP": "1766600002000000"},
        )
        text = "\n".join(json.dumps(record) for record in records)
        self.assertEqual(len(scoped._journal_cycles(text)), 1)

    def test_info_marker_requires_the_validated_timer_only_policy(self):
        invocation = "e" * 32
        records = (
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "INVOCATION_ID": invocation, "__REALTIME_TIMESTAMP": "1766600000100000"},
            {"_SYSTEMD_UNIT": scoped.OPIK_EXPORTER_SERVICE,
             "_SYSTEMD_INVOCATION_ID": invocation,
             "SYSLOG_IDENTIFIER": scoped.OPIK_EXPORTER_TIMER_MARKER,
             "MESSAGE": scoped.OPIK_EXPORTER_TIMER_MARKER_MESSAGE, "PRIORITY": "6",
             "__REALTIME_TIMESTAMP": "1766600000200000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "JOB_RESULT": "done", "INVOCATION_ID": invocation,
             "__REALTIME_TIMESTAMP": "1766600002000000"},
        )
        text = "\n".join(json.dumps(record) for record in records)
        self.assertEqual(scoped._journal_cycles(text), [])
        cycles = scoped._journal_cycles(text, timer_only_policy_enabled=True)
        self.assertEqual([cycle["invocation_id"] for cycle in cycles], [invocation])

    def test_info_marker_rejects_wrong_invocation_and_late_timestamp(self):
        start = {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
                 "INVOCATION_ID": "f" * 32, "__REALTIME_TIMESTAMP": "1766600000000000"}
        completion = {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
                      "JOB_RESULT": "done", "INVOCATION_ID": "f" * 32,
                      "__REALTIME_TIMESTAMP": "1766600010000000"}
        for invocation, stamp in (("0" * 32, "1766600000100000"),
                                  ("f" * 32, "1766600005000001")):
            marker = {
                "_SYSTEMD_UNIT": scoped.OPIK_EXPORTER_SERVICE,
                "_SYSTEMD_INVOCATION_ID": invocation,
                "SYSLOG_IDENTIFIER": scoped.OPIK_EXPORTER_TIMER_MARKER,
                "MESSAGE": scoped.OPIK_EXPORTER_TIMER_MARKER_MESSAGE,
                "PRIORITY": "6",
                "__REALTIME_TIMESTAMP": stamp,
            }
            text = "\n".join(json.dumps(record) for record in (start, marker, completion))
            self.assertEqual(
                scoped._journal_cycles(text, timer_only_policy_enabled=True), []
            )

    def test_release_symlink_escape_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "releases"
            root.mkdir()
            foreign = Path(directory) / ("x" * 40)
            foreign.mkdir()
            (foreign / "export.py").write_text("foreign")
            current = root / "current"
            current.symlink_to(foreign)
            with (
                patch.object(scoped, "OPIK_RELEASES_DIR", str(root)),
                patch.object(scoped, "OPIK_CURRENT_RELEASE", str(current)),
            ):
                with self.assertRaisesRegex(scoped.OperatorError, "exporter_release_identity_invalid"):
                    scoped.ScopedOperator(runner=FakeRunner()).exporter_status()

    def test_duplicate_or_failed_invocations_do_not_count_as_two_cycles(self):
        invocation = "3" * 32
        text = "\n".join(
            json.dumps(record)
            for record in (
                {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_TIMER, "MESSAGE": "Timer elapsed.",
                 "__REALTIME_TIMESTAMP": "1766600000000000"},
                {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
                 "INVOCATION_ID": invocation, "__REALTIME_TIMESTAMP": "1766600000100000"},
                {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
                 "JOB_RESULT": "done", "INVOCATION_ID": invocation,
                 "__REALTIME_TIMESTAMP": "1766600010000000"},
                {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
                 "INVOCATION_ID": "4" * 32, "__REALTIME_TIMESTAMP": "1766600300000000"},
                {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
                 "JOB_RESULT": "failed", "INVOCATION_ID": "4" * 32,
                 "__REALTIME_TIMESTAMP": "1766600310000000"},
                {"_SYSTEMD_UNIT": "other.service", "_SYSTEMD_INVOCATION_ID": "5" * 32,
                 "__REALTIME_TIMESTAMP": "1766600400000000", "RESULT": "success"},
            )
        )
        self.assertEqual(len(scoped._journal_cycles(text)), 1)

    def test_manual_successful_invocations_without_matching_timer_events_do_not_count(self):
        text = "\n".join(
            json.dumps(record)
            for record in (
                {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_TIMER, "MESSAGE": "Timer elapsed.",
                 "__REALTIME_TIMESTAMP": "1766600300000000"},
                {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
                 "INVOCATION_ID": "6" * 32, "__REALTIME_TIMESTAMP": "1766600000100000"},
                {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
                 "JOB_RESULT": "done", "INVOCATION_ID": "6" * 32,
                 "__REALTIME_TIMESTAMP": "1766600010000000"},
                {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
                 "INVOCATION_ID": "7" * 32, "__REALTIME_TIMESTAMP": "1766600306000000"},
                {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
                 "JOB_RESULT": "done", "INVOCATION_ID": "7" * 32,
                 "__REALTIME_TIMESTAMP": "1766600310000000"},
            )
        )
        self.assertEqual(scoped._journal_cycles(text), [])

    def test_wrong_timer_unit_and_non_pid1_triggers_do_not_count(self):
        records = (
            {"_PID": "1", "UNIT": "other.timer", "MESSAGE": "other.timer: Timer elapsed.",
             "__REALTIME_TIMESTAMP": "1766600000000000"},
            {"_PID": "2", "UNIT": scoped.OPIK_EXPORTER_TIMER,
             "MESSAGE": f"{scoped.OPIK_EXPORTER_TIMER}: Timer elapsed.",
             "__REALTIME_TIMESTAMP": "1766600300000000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "INVOCATION_ID": "8" * 32, "__REALTIME_TIMESTAMP": "1766600000100000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "JOB_RESULT": "done", "INVOCATION_ID": "8" * 32,
             "__REALTIME_TIMESTAMP": "1766600002000000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "INVOCATION_ID": "9" * 32, "__REALTIME_TIMESTAMP": "1766600300100000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "JOB_RESULT": "done", "INVOCATION_ID": "9" * 32,
             "__REALTIME_TIMESTAMP": "1766600302000000"},
        )
        text = "\n".join(json.dumps(record) for record in records)
        self.assertEqual(scoped._journal_cycles(text), [])

    def test_duplicate_starts_and_ambiguous_invocations_do_not_count(self):
        trigger = {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_TIMER,
                   "MESSAGE": "Timer elapsed.", "__REALTIME_TIMESTAMP": "1766600000000000"}
        duplicate_start = "\n".join(json.dumps(record) for record in (
            trigger,
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "INVOCATION_ID": "a" * 32, "__REALTIME_TIMESTAMP": "1766600000100000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "INVOCATION_ID": "a" * 32, "__REALTIME_TIMESTAMP": "1766600000200000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "JOB_RESULT": "done", "INVOCATION_ID": "a" * 32,
             "__REALTIME_TIMESTAMP": "1766600002000000"},
        ))
        self.assertEqual(scoped._journal_cycles(duplicate_start), [])

        ambiguous_invocations = "\n".join(json.dumps(record) for record in (
            trigger,
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "INVOCATION_ID": "b" * 32, "__REALTIME_TIMESTAMP": "1766600000100000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "JOB_RESULT": "done", "INVOCATION_ID": "b" * 32,
             "__REALTIME_TIMESTAMP": "1766600002000000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "INVOCATION_ID": "c" * 32, "__REALTIME_TIMESTAMP": "1766600000300000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "JOB_RESULT": "done", "INVOCATION_ID": "c" * 32,
             "__REALTIME_TIMESTAMP": "1766600003000000"},
        ))
        self.assertEqual(scoped._journal_cycles(ambiguous_invocations), [])

    def test_failed_service_completion_does_not_count(self):
        records = (
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_TIMER, "MESSAGE": "Timer elapsed.",
             "__REALTIME_TIMESTAMP": "1766600000000000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "INVOCATION_ID": "d" * 32, "__REALTIME_TIMESTAMP": "1766600000100000"},
            {"_PID": "1", "UNIT": scoped.OPIK_EXPORTER_SERVICE, "JOB_TYPE": "start",
             "JOB_RESULT": "failed", "INVOCATION_ID": "d" * 32,
             "__REALTIME_TIMESTAMP": "1766600002000000"},
        )
        text = "\n".join(json.dumps(record) for record in records)
        self.assertEqual(scoped._journal_cycles(text), [])


class OpikTraceReadbackTests(unittest.TestCase):
    ISSUE_ID = "11111111-1111-4111-8111-111111111111"
    RUN_ID = "22222222-2222-4222-8222-222222222222"

    def trace(self, **overrides):
        trace = {
            "id": self.RUN_ID,
            "project_id": scoped.OPIK_PROJECT_ID,
            "thread_id": self.ISSUE_ID,
            "start_time": "2026-12-25T10:00:00Z",
            "end_time": "2026-12-25T10:01:00Z",
            "input": {"secret_prompt": "prompt must not escape"},
            "output": {"secret_result": "result must not escape"},
            "metadata": {
                "source_issue_id": self.ISSUE_ID,
                "source_run_id": self.RUN_ID,
                "agent_id": "33333333-3333-4333-8333-333333333333",
                "runtime_id": "44444444-4444-4444-8444-444444444444",
                "run_status": "completed",
                "payload_exported": False,
                "opencode_reader_state": "matched",
                "opencode_reader_reasons": ["ok", "raw prompt must not escape"],
                "opencode_aggregates": {
                    "message_count": 2,
                    "tool_count": 1,
                    "tokens": {"input_tokens": 4, "output_tokens": 5, "private": "secret"},
                    "by_model": [{"model": {"id": "model-x"}, "message_count": 2, "tool_name": "leak"}],
                    "by_tool_category": {"tool": {"count": 1, "status_counts": {"ok": 1}, "payload": "secret"}},
                    "private_payload": "secret",
                },
                "opencode_native_usage": {
                    "state": "match",
                    "native_sum": {"input_tokens": 4, "output_tokens": 5, "private": "secret"},
                },
                "private_key": "never returned",
            },
            "tags": ["private-tag"],
        }
        trace.update(overrides)
        return trace

    def test_exact_trace_is_projected_to_identity_and_aggregate_fields(self):
        request = FakeRequest((200, {}, json.dumps(self.trace()).encode()))
        result = scoped.ScopedOperator(request=request).opik_trace_readback(self.ISSUE_ID, self.RUN_ID)
        self.assertEqual(result["issue_id"], self.ISSUE_ID)
        self.assertEqual(result["run_id"], self.RUN_ID)
        self.assertEqual(result["metadata"]["opencode_aggregates"]["message_count"], 2)
        self.assertEqual(result["metadata"]["opencode_aggregates"]["tokens"]["input_tokens"], 4)
        self.assertEqual(result["metadata"]["opencode_native_usage"]["state"], "match")
        rendered = json.dumps(result)
        for forbidden in ("prompt must not escape", "result must not escape", "private-tag", "secret", "private_key"):
            self.assertNotIn(forbidden, rendered)
        self.assertEqual(
            request.calls[0]["url"],
            scoped.OPIK_PRIVATE_API + "/traces/" + self.RUN_ID + "?truncate=true&strip_attachments=true",
        )
        self.assertEqual(request.calls[0]["body"], None)
        self.assertNotIn("Authorization", request.calls[0]["headers"])

    def test_malformed_identity_is_denied_before_request(self):
        request = FakeRequest()
        with self.assertRaises(scoped.ScopeDenied):
            scoped.ScopedOperator(request=request).opik_trace_readback("../foreign", self.RUN_ID)
        self.assertEqual(request.calls, [])

    def test_wrong_project_issue_or_run_identity_fails_closed(self):
        for override in (
            {"project_id": "55555555-5555-4555-8555-555555555555"},
            {"thread_id": "55555555-5555-4555-8555-555555555555"},
            {"metadata": {"source_issue_id": self.ISSUE_ID, "source_run_id": "55555555-5555-4555-8555-555555555555"}},
        ):
            with self.subTest(override=override):
                request = FakeRequest((200, {}, json.dumps(self.trace(**override)).encode()))
                with self.assertRaisesRegex(scoped.OperatorError, "trace_identity_mismatch"):
                    scoped.ScopedOperator(request=request).opik_trace_readback(self.ISSUE_ID, self.RUN_ID)

    def test_missing_trace_is_not_reported_as_empty_success(self):
        request = FakeRequest((404, {}, b""))
        with self.assertRaisesRegex(scoped.OperatorError, "trace_not_found"):
            scoped.ScopedOperator(request=request).opik_trace_readback(self.ISSUE_ID, self.RUN_ID)

    def test_trace_marked_with_exported_payload_is_rejected(self):
        trace = self.trace()
        trace["metadata"]["payload_exported"] = True
        request = FakeRequest((200, {}, json.dumps(trace).encode()))
        with self.assertRaisesRegex(scoped.OperatorError, "trace_identity_mismatch"):
            scoped.ScopedOperator(request=request).opik_trace_readback(self.ISSUE_ID, self.RUN_ID)


class ToolSurfaceTests(unittest.TestCase):
    def test_legacy_entrypoint_keeps_only_its_existing_tools(self):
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

    def test_new_surfaces_are_separate_from_legacy_and_each_other(self):
        listed = {}
        for surface in (
            scoped.LEGACY_SURFACE,
            scoped.EXPORTER_SURFACE,
            scoped.OPIK_SURFACE,
            scoped.PLAYWRIGHT_SURFACE,
        ):
            response = scoped.handle_message(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                StubOperator(),
                surface,
            )
            if response is None:
                raise AssertionError("tools/list must return a response")
            listed[surface] = {item["name"] for item in response["result"]["tools"]}
        self.assertEqual(listed[scoped.EXPORTER_SURFACE], {"host_opik_exporter_status"})
        self.assertEqual(listed[scoped.OPIK_SURFACE], {"opik_run_trace_readback"})
        self.assertEqual(listed[scoped.PLAYWRIGHT_SURFACE], {"playwright_process_snapshot"})
        self.assertNotIn("host_opik_exporter_status", listed[scoped.LEGACY_SURFACE])
        self.assertNotIn("opik_run_trace_readback", listed[scoped.LEGACY_SURFACE])
        self.assertNotIn("playwright_process_snapshot", listed[scoped.LEGACY_SURFACE])
        response = scoped._call_tool(
            1,
            {"name": "host_opik_exporter_status", "arguments": {}},
            StubOperator(),
            scoped.OPIK_SURFACE,
        )
        self.assertEqual(response["error"]["message"], "Unknown tool")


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
