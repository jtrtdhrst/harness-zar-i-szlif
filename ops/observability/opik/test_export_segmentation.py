#!/usr/bin/env python3
"""Regression checks for source-native Multica project/agent/run segmentation."""
import json
import unittest
from unittest.mock import patch
import export

WORKSPACE_ID = "28378cc8-2c3a-4f8e-af1c-63e308407b17"
PROJECT_ID = "0911683e-d00e-4802-b807-e4ccea2a439d"
OPIK_ID = "01a1c0be-8b89-7135-9f01-bfb16d3334d8"
ISSUE_ID = "01a20e40-20ac-7818-af55-dafd9af4cc83"
RUN_ID = "01a22854-afd7-7e53-8387-097357b246df"
AGENT_ID = "c1c8b457-e602-4eda-8ac7-67b994348878"
LABEL = "Żar i Szlif — Product"


def source_data():
    issue = {"id": ISSUE_ID, "identifier": "ZARI-301",
             "workspace_id": WORKSPACE_ID, "project_id": PROJECT_ID}
    run = {"id": RUN_ID, "agent_id": AGENT_ID, "runtime_id": None,
           "workspace_id": WORKSPACE_ID, "status": "completed",
           "started_at": "2026-11-29T17:22:49Z",
           "completed_at": "2026-11-29T17:24:50Z",
           "usage": [], "result": {"output": "DO NOT EXPORT PRIVATE OUTPUT"},
           "error": "DO NOT EXPORT RAW ERROR"}
    return issue, run


class SegmentationTest(unittest.TestCase):
    def test_current_native_cli(self):
        self.assertEqual(export.CLI, "/usr/local/bin/multica")

    def test_run_metadata_is_source_scoped_and_privacy_preserving(self):
        issue, run = source_data()
        item = export.run_payload(run, issue, export.WORKSPACES["zar"])
        self.assertEqual(item["metadata"]["source_workspace_id"], WORKSPACE_ID)
        self.assertEqual(item["metadata"]["source_project_id"], PROJECT_ID)
        self.assertEqual(item["metadata"]["source_issue_id"], ISSUE_ID)
        self.assertEqual(item["metadata"]["agent_id"], AGENT_ID)
        self.assertEqual(item["metadata"]["source_run_id"], RUN_ID)
        self.assertEqual(item["input"]["project_id"], PROJECT_ID)
        self.assertIn("multica-project:" + PROJECT_ID, item["tags"])
        self.assertNotIn("DO NOT EXPORT", json.dumps(item))

    def test_failed_run_exports_only_known_failure_class(self):
        issue, run = source_data()
        run["status"] = "failed"
        run["error"] = "session/prompt: unknown_execution credential PRIVATE-ERROR-BODY"
        item = export.run_payload(run, issue, export.WORKSPACES["zar"])
        self.assertEqual(item["metadata"]["run_failure_class"], "session_unknown_execution")
        self.assertNotIn("PRIVATE-ERROR-BODY", json.dumps(item))
        self.assertEqual(export.admission_scores(item["metadata"]),
                         {"multica_admission_failure_detected": 0.0,
                          "multica_session_reconcile_required": 1.0})

    def sdk_fixture(self):
        issue, run = source_data()
        session = "local-" + "a" * 64
        run["result"] = {"session_id": session}
        item = export.run_payload(run, issue, export.WORKSPACES["zar"])
        item["metadata"]["source_project_name"] = LABEL
        sdk_id = "01a228e3-4a0c-7084-8395-7fcc2c78577d"
        record = {"id": sdk_id, "project_id": OPIK_ID, "thread_id": session,
                  "source": "sdk", "name": "agent",
                  "start_time": "2026-11-29T17:23:00Z",
                  "end_time": "2026-11-29T17:23:05Z",
                  "metadata": {"integration": "hermes-otel-plugin",
                               "provider": "openai"}}
        return item, record

    def test_exact_session_joins_sdk_root_preserving_provider_metadata(self):
        item, record = self.sdk_fixture()
        state = {}
        calls = []
        def api(method, path, body=None):
            calls.append((method, path))
            if method == "GET" and path.startswith("/traces?"):
                from urllib.parse import parse_qs
                from urllib.parse import urlsplit
                query = parse_qs(urlsplit(path).query)
                self.assertEqual(query["project_id"], [OPIK_ID])
                f = json.loads(query["filters"][0])
                self.assertEqual(f, [{"field": "thread_id", "type": "string",
                                      "operator": "=", "value": record["thread_id"]}])
                return 200, {"total": 1, "content": [record]}
            if method == "PATCH" and path == "/traces/" + record["id"]:
                state.update(body["metadata"])
                self.assertEqual(body["project_id"], OPIK_ID)
                return 204, {}
            if method == "GET" and path == "/traces/" + record["id"]:
                return 200, dict(record, metadata=state or record["metadata"])
            raise AssertionError((method, path))
        with patch.object(export, "api", side_effect=api):
            result = export.correlate_sdk_traces(item, OPIK_ID)
        self.assertEqual(result, {"sdk_join_state": "matched",
                                  "sdk_joined_trace_count": 1})
        self.assertEqual(state["provider"], "openai")
        self.assertEqual(state["source_project_id"], PROJECT_ID)
        self.assertEqual(state["source_project_name"], LABEL)
        self.assertEqual(state["source_run_id"], RUN_ID)
        self.assertTrue(state["multica_correlated"])
        self.assertEqual(len([x for x in calls if x[0] == "PATCH"]), 1)

    def test_sdk_session_idempotence_and_conflict_rejection(self):
        item, record = self.sdk_fixture()
        def api(method, path, body=None):
            if method == "GET" and path.startswith("/traces?"):
                return 200, {"total": 1, "content": [record]}
            if method == "GET" and path == "/traces/" + record["id"]:
                return 200, record
            raise AssertionError("unexpected SDK trace rewrite")
        record["metadata"].update({k:item["metadata"].get(k) for k in (
            "source_workspace_id","source_project_id","source_project_name",
            "source_issue_id","source_run_id","agent_id","runtime_id")})
        record["metadata"]["multica_correlated"] = True
        with patch.object(export, "api", side_effect=api):
            self.assertEqual(export.correlate_sdk_traces(item, OPIK_ID)["sdk_joined_trace_count"], 1)
        record["metadata"]["source_project_id"] = "08fa8790-fa5e-49a0-a1d2-a8a0e4b71a69"
        with patch.object(export, "api", side_effect=api):
            self.assertEqual(export.correlate_sdk_traces(item, OPIK_ID),
                             {"sdk_join_state": "conflicting_prior_attribution", "sdk_joined_trace_count": 0})

    def test_sdk_ambiguous_and_foreign_trace_fail_closed(self):
        item, record = self.sdk_fixture()
        with patch.object(export, "api", return_value=(200, {"total": 51, "content": []})):
            self.assertEqual(export.correlate_sdk_traces(item, OPIK_ID),
                             {"sdk_join_state": "too_many_or_truncated", "sdk_joined_trace_count": 0})
        record["project_id"] = "01a1c0bd-7a0e-7522-9801-eb08a68b2c9a"
        with patch.object(export, "api", return_value=(200, {"total": 1, "content": [record]})):
            with self.assertRaisesRegex(RuntimeError, "filter_identity_mismatch"):
                export.correlate_sdk_traces(item, OPIK_ID)

    def test_reused_native_session_is_not_written(self):
        item, record = self.sdk_fixture()
        with patch.object(export, "api", side_effect=AssertionError("reused session must not be queried")):
            self.assertEqual(export.correlate_sdk_traces(item, OPIK_ID, session_unique=False),
                             {"sdk_join_state": "ambiguous_native_session", "sdk_joined_trace_count": 0})

    def test_no_session_records_explicit_missing_state(self):
        issue, run = source_data()
        item = export.run_payload(run, issue, export.WORKSPACES["zar"])
        self.assertEqual(item["metadata"]["sdk_session_kind"], "none")
        with patch.object(export, "api", side_effect=AssertionError("no session must not be queried")):
            self.assertEqual(export.correlate_sdk_traces(item, OPIK_ID),
                             {"sdk_join_state": "no_session_id", "sdk_joined_trace_count": 0})

    def test_absent_session_thread_is_explicit_not_pending(self):
        item, record = self.sdk_fixture()
        with patch.object(export, "api", return_value=(200, {"total": 0, "content": []})):
            result = export.correlate_sdk_traces(item, OPIK_ID)
        self.assertEqual(result, {"sdk_join_state": "sdk_thread_absent", "sdk_joined_trace_count": 0})

    def test_sdk_task_evidence_uses_exact_native_metadata_filter(self):
        issue, run = source_data()
        item = export.run_payload(run, issue, export.WORKSPACES["zar"])
        seen = {}
        def api(method, path, body=None):
            self.assertEqual(method, "GET")
            self.assertTrue(path.startswith("/traces?"))
            from urllib.parse import parse_qs, urlsplit
            query = parse_qs(urlsplit(path).query)
            self.assertEqual(query["project_id"], [OPIK_ID])
            filters = json.loads(query["filters"][0])
            seen["filters"] = filters
            return 200, {"total": 7, "content": []}
        with patch.object(export, "api", side_effect=api):
            result = export.sdk_task_evidence(item, OPIK_ID)
        self.assertEqual(result, {"sdk_native_task_id_state": "available",
                                  "sdk_native_task_id_trace_count": 7})
        self.assertEqual(seen["filters"][0], {"field": "metadata", "key": "multica_task_id",
                                             "type": "string", "operator": "=", "value": RUN_ID})
        self.assertEqual(seen["filters"][1]["field"], "start_time")
        self.assertEqual(seen["filters"][2]["field"], "end_time")

    def test_sdk_task_evidence_absent_is_zero_not_unknown(self):
        issue, run = source_data()
        item = export.run_payload(run, issue, export.WORKSPACES["zar"])
        with patch.object(export, "api", return_value=(200, {"total": 0, "content": []})):
            self.assertEqual(export.sdk_task_evidence(item, OPIK_ID),
                             {"sdk_native_task_id_state": "absent",
                              "sdk_native_task_id_trace_count": 0})

    def test_native_segments_are_bounded_and_usage_state_is_explicit(self):
        issue, run = source_data()
        issue.update(status="in_review", stage=2)
        run.update(kind="comment", attempt=2, max_attempts=3, priority=1,
                   attribution={"source": "trigger_owner",
                                "evidence": {"kind": "comment"},
                                "initiator": {"email": "PRIVATE@EXAMPLE"}},
                   usage=[{"input_tokens": 10, "output_tokens": 2,
                           "cache_read_tokens": 5, "cache_write_tokens": 0,
                           "model": "opencode-go/iceman-contributor-free",
                           "provider": "opencode"}],
                   result={"session_id": "ses_abcdef123456", "output": "DO NOT EXPORT",
                           "work_dir": "/private/path",
                           "pr_url": "https://github.com/jtrtdhrst/harness-zar-i-szlif/pull/480"})
        item = export.run_payload(run, issue, export.WORKSPACES["zar"])
        meta = item["metadata"]
        self.assertEqual(meta["source_issue_status_snapshot"], "in_review")
        self.assertEqual(meta["source_issue_stage_snapshot"], 2)
        self.assertIsNone(meta["source_run_stage"])
        self.assertEqual(meta["source_run_stage_state"], "unknown")
        self.assertEqual(meta["run_kind"], "comment")
        self.assertEqual(meta["run_trigger_kind"], "comment")
        self.assertEqual(meta["run_attribution_source"], "trigger_owner")
        self.assertEqual(meta["max_attempts"], 3)
        self.assertEqual(meta["priority"], 1)
        self.assertEqual(meta["usage_state"], "measured")
        self.assertEqual(meta["usage_entry_count"], 1)
        self.assertEqual(meta["usage_token_counts"][0]["provider"], "opencode")
        self.assertEqual(meta["sdk_session_kind"], "multica_opencode")
        self.assertEqual(meta["source_pr_url"],
                         "https://github.com/jtrtdhrst/harness-zar-i-szlif/pull/480")
        rendered = json.dumps(item)
        for private in ("PRIVATE@EXAMPLE", "DO NOT EXPORT", "/private/path"):
            self.assertNotIn(private, rendered)

    def test_invalid_native_segments_become_unknown_not_exported(self):
        issue, run = source_data()
        issue.update(status="secret status text", stage="not-an-int")
        run.update(kind="bad kind\nwith newline", priority="high",
                   attribution={"source": "owner@example.com", "evidence": {"kind": "x" * 200}})
        item = export.run_payload(run, issue, export.WORKSPACES["zar"])
        meta = item["metadata"]
        self.assertIsNone(meta["source_issue_status_snapshot"])
        self.assertIsNone(meta["source_issue_stage_snapshot"])
        self.assertIsNone(meta["run_kind"])
        self.assertIsNone(meta["run_attribution_source"])
        self.assertIsNone(meta["run_trigger_kind"])
        self.assertIsNone(meta["priority"])
        self.assertNotIn("owner@example.com", json.dumps(item))

    def test_current_issue_values_are_snapshots_not_run_history(self):
        # One issue now at stage 3 after several historical runs: every run gets
        # the same labeled snapshot, and none claims it as the run's stage.
        issue, run = source_data()
        issue.update(status="blocked", stage=3)
        runs = [
            dict(run, id="01a22854-afd7-7e53-8387-097357b24601"),
            dict(run, id="01a22854-afd7-7e53-8387-097357b24602",
                 result={"pr_url": "https://github.com/jtrtdhrst/harness-zar-i-szlif/pull/480"}),
            dict(run, id="01a22854-afd7-7e53-8387-097357b24603"),
        ]
        for run_entry in runs:
            meta = export.run_payload(run_entry, issue, export.WORKSPACES["zar"])["metadata"]
            self.assertEqual(meta["source_issue_status_snapshot"], "blocked")
            self.assertEqual(meta["source_issue_stage_snapshot"], 3)
            self.assertIsNone(meta["source_run_stage"])
            self.assertEqual(meta["source_run_stage_state"], "unknown")
            self.assertNotIn("source_issue_status", meta)
            self.assertNotIn("source_issue_stage", meta)

    def test_legacy_snapshot_keys_are_removed_on_metadata_patch(self):
        issue, run = source_data()
        store = {run["id"]: {"project_id": OPIK_ID, "thread_id": ISSUE_ID,
                             "metadata": {"source_run_id": run["id"], "keep": "yes",
                                          "source_issue_status": "in_review",
                                          "source_issue_stage": 2}}}
        patched = []
        def cli(_workspace, *args):
            if args[:2] == ("workspace", "list"):
                return [{"id": WORKSPACE_ID}]
            if args[:2] == ("issue", "list"):
                return {"issues": [issue], "has_more": False}
            if args[:2] == ("issue", "runs"):
                return [run]
            if args[:2] == ("project", "list"):
                return [{"id": PROJECT_ID, "title": LABEL, "workspace_id": WORKSPACE_ID}]
            raise AssertionError(args)
        def api(method, path, body=None):
            if method == "GET" and path.startswith("/traces?"):
                return 200, {"total": 0, "content": []}
            if method == "GET" and path.startswith("/traces/"):
                return 200, dict(store[run["id"]])
            if method == "PATCH" and path.startswith("/traces/"):
                patched.append(body)
                store[run["id"]]["metadata"] = body["metadata"]
                return 204, {}
            raise AssertionError((method, path))
        with patch.object(export, "cli", side_effect=cli), patch.object(export, "api", side_effect=api), \
             patch.object(export, "ensure_project", return_value=OPIK_ID), \
             patch.object(export, "sync_objective_scores"):
            export.export_one("zar", 1, False, quality_items=0, offset=0)
        self.assertEqual(len(patched), 1)
        meta = patched[0]["metadata"]
        self.assertEqual(meta["keep"], "yes")
        self.assertNotIn("source_issue_status", meta)
        self.assertNotIn("source_issue_stage", meta)
        self.assertIsNone(meta["source_run_stage"])
        self.assertEqual(meta["source_run_stage_state"], "unknown")

    def test_pr_url_must_be_an_exact_github_pull_url(self):
        issue, run = source_data()
        for value in ("https://evil.example/pull/1",
                      "https://github.com/jtrtdhrst/harness-zar-i-szlif/pull/1?token=secret",
                      "PRIVATE"):
            run["result"] = {"pr_url": value}
            item = export.run_payload(run, issue, export.WORKSPACES["zar"])
            self.assertIsNone(item["metadata"]["source_pr_url"])
            self.assertNotIn(value, json.dumps(item))

    def test_partial_and_unavailable_usage_stay_distinct(self):
        issue, run = source_data()
        run["usage"] = [{"input_tokens": 10}]
        self.assertEqual(export.run_payload(run, issue, export.WORKSPACES["zar"])["metadata"]["usage_state"], "partial")
        run["usage"] = []
        self.assertEqual(export.run_payload(run, issue, export.WORKSPACES["zar"])["metadata"]["usage_state"], "unavailable")
        del run["usage"]
        self.assertEqual(export.run_payload(run, issue, export.WORKSPACES["zar"])["metadata"]["usage_state"], "unavailable")

    def test_bounded_quality_sampling_skips_terminal_failures(self):
        self.assertFalse(export.needs_quality_audit({"tool_flow_state": "unavailable"}))
        self.assertFalse(export.needs_quality_audit({"tool_flow_state": "identity_mismatch"}))
        self.assertTrue(export.needs_quality_audit({}))
        self.assertTrue(export.needs_quality_audit({"tool_flow_state": "not_sampled"}))
        self.assertTrue(export.needs_quality_audit({"tool_flow_state": "measured"}))
        complete = {"tool_flow_state": "measured", "repeated_tool_name_calls": 0,
                    "retrieval_telemetry_version": 1, "tool_category_taxonomy_version": 1}
        self.assertFalse(export.needs_quality_audit(complete))
        self.assertTrue(export.needs_quality_audit(dict(complete, tool_category_taxonomy_version=None)))

    def test_reused_session_outside_scan_window_cannot_get_sdk_cost(self):
        # The historical run is deliberately NOT in collected native issue pages.
        # Its SDK trace shares the session but lies outside this run's real bounds.
        item, record = self.sdk_fixture()
        record["start_time"] = "2026-11-26T15:00:00Z"
        record["end_time"] = "2026-11-26T15:01:00Z"
        def api(method,path,body=None):
            if method == "GET" and path.startswith("/traces?"):
                return 200, {"total": 1, "content": [record]}
            if method == "GET" and path == "/traces/" + record["id"]:
                return 200, record
            raise AssertionError("must not patch old run SDK trace")
        with patch.object(export, "api", side_effect=api):
            result = export.correlate_sdk_traces(item, OPIK_ID, session_unique=True)
        self.assertEqual(result, {"sdk_join_state": "outside_native_run_bounds",
                                  "sdk_joined_trace_count": 0})

    def test_incomplete_native_bounds_refuse_sdk_attribution(self):
        item, record = self.sdk_fixture()
        del item["metadata"]["run_elapsed_seconds"]
        with patch.object(export, "api", side_effect=AssertionError("no trusted bounds")):
            result = export.correlate_sdk_traces(item, OPIK_ID, session_unique=True)
        self.assertEqual(result, {"sdk_join_state": "native_bounds_unavailable",
                                  "sdk_joined_trace_count": 0})

    def test_non_hermes_same_session_is_not_attributed(self):
        item, record = self.sdk_fixture()
        record["metadata"]["integration"] = "different-integration"
        def api(method,path,body=None):
            if path.startswith("/traces?"):
                return 200, {"total": 1, "content": [record]}
            if method == "GET" and path == "/traces/" + record["id"]:
                return 200, record
            raise AssertionError((method,path))
        with patch.object(export, "api", side_effect=api):
            result = export.correlate_sdk_traces(item, OPIK_ID)
        self.assertEqual(result, {"sdk_join_state": "no_verified_sdk_integration",
                                  "sdk_joined_trace_count": 0})

    def test_unassigned_issue_has_explicit_segment(self):
        issue, run = source_data()
        issue["project_id"] = None
        item = export.run_payload(run, issue, export.WORKSPACES["zar"])
        self.assertIsNone(item["metadata"]["source_project_id"])
        self.assertIn("multica-project:unassigned", item["tags"])

    def test_foreign_workspace_and_invalid_project_fail_closed(self):
        issue, run = source_data()
        issue["workspace_id"] = "f45460f5-76a8-4c2f-b3eb-5d025a8f8726"
        with self.assertRaisesRegex(RuntimeError, "cross_workspace_run_rejected"):
            export.run_payload(run, issue, export.WORKSPACES["zar"])
        issue, run = source_data()
        issue["project_id"] = "not-a-uuid"
        with self.assertRaises(ValueError):
            export.run_payload(run, issue, export.WORKSPACES["zar"])

    def test_authenticated_catalog_name_is_written_and_read_back(self):
        issue, run = source_data()
        saved = []
        def cli(_workspace, *args):
            if args[:2] == ("workspace", "list"):
                return [{"id": WORKSPACE_ID}]
            if args[:2] == ("issue", "list"):
                self.assertIn("project_id", args[-1])
                return {"issues": [issue], "has_more": False}
            if args[:2] == ("issue", "runs"):
                return [run]
            if args[:2] == ("project", "list"):
                return [{"id": PROJECT_ID, "title": LABEL, "workspace_id": WORKSPACE_ID}]
            raise AssertionError("unexpected CLI invocation " + str(args))
        def api(method, path, body=None):
            if method == "GET" and path.startswith("/traces?"):
                return 200, {"total": 0, "content": []}
            if method == "GET" and path.startswith("/traces/"):
                return (200, {"project_id": OPIK_ID, "thread_id": ISSUE_ID}) if saved else (404, {})
            if method == "POST" and path == "/traces":
                saved.append(body)
                return 201, {}
            raise AssertionError("unexpected API invocation " + method + path)
        with patch.object(export, "cli", side_effect=cli), patch.object(export, "api", side_effect=api), \
             patch.object(export, "ensure_project", return_value=OPIK_ID), \
             patch.object(export, "sync_objective_scores"):
            self.assertEqual(export.export_one("zar", 1, False, quality_items=0, offset=0), 1)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["metadata"]["source_project_name"], LABEL)
        self.assertEqual(saved[0]["metadata"]["source_project_id"], PROJECT_ID)

    def test_inaccessible_catalog_project_rejected(self):
        issue, run = source_data()
        def cli(_workspace, *args):
            if args[:2] == ("workspace", "list"):
                return [{"id": WORKSPACE_ID}]
            if args[:2] == ("issue", "list"):
                return {"issues": [issue], "has_more": False}
            if args[:2] == ("issue", "runs"):
                return [run]
            if args[:2] == ("project", "list"):
                return []
            raise AssertionError(args)
        with patch.object(export, "cli", side_effect=cli):
            with self.assertRaisesRegex(RuntimeError, "source_project_not_visible"):
                export.export_one("zar", 1, True, quality_items=0, offset=0)


if __name__ == "__main__":
    unittest.main()
