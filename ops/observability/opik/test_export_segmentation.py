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
