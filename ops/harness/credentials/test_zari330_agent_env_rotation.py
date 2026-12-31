#!/usr/bin/env python3
"""Regression checks for root-owned GitHub grant rotation without agent projection."""
import importlib.util
import os
from pathlib import Path
import runpy
import unittest
from unittest.mock import Mock, patch

SOURCE = Path(__file__).with_name("multica-zar-github-app-refresh.py")
spec = importlib.util.spec_from_file_location("native_refresh_cleanup", SOURCE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class NativeRotationTests(unittest.TestCase):
    def test_no_agent_environment_projection(self):
        for name in ("AGENT_BINDINGS", "REVIEWER_AGENT_BINDINGS",
                     "COO_RELEASE_APPROVAL_BINDINGS", "project_scoped_agent_grants",
                     "_load_scoped_agent_grants", "_write_agent_environment"):
            self.assertFalse(hasattr(m, name))
        self.assertNotIn("MULTICA_AGENT_GH_ROTATION_ENABLED", SOURCE.read_text())

    def test_retired_reader_refresh_units_are_absent(self):
        for suffix in (".service", ".timer"):
            unit = SOURCE.parents[2] / "systemd" / ("github-ops-reader-refresh" + suffix)
            self.assertFalse(unit.exists())
        workflow = SOURCE.parents[3] / ".github" / "workflows" / "github-ops-mcp-ci.yml"
        workflow_text = workflow.read_text()
        self.assertNotIn("ops/systemd/github-ops-reader-refresh.service", workflow_text)
        self.assertNotIn("ops/systemd/github-ops-reader-refresh.timer", workflow_text)

    def test_reader_rotation_keeps_both_root_consumers(self):
        reader = {"PERMISSIONS": m.ROLE_PERMISSIONS["github-ops-reader"],
                  "REPOS": set(m.REPOS), "NODE_GID": 1000,
                  "SOURCE": Path("/unused/source"), "TARGET": Path("/unused/target"),
                  "check_dir": Mock(), "project": Mock()}
        image = {"PERMISSIONS": m.ROLE_PERMISSIONS["github-ops-reader-image"],
                 "REPOS": list(m.REPOS), "validated_volume": Mock(return_value=Path("/unused/image")),
                 "project": Mock()}

        def grant(role):
            return {"role": role, "permissions": dict(m.ROLE_PERMISSIONS[role]),
                    "repositories": list(m.REPOS), "expires_at": "fixture"}

        def load(path):
            return image if "image-reader-project" in str(path) else reader

        with patch.dict(os.environ, {"GITHUB_OPS_IMAGE_APP_UUID": m.IMAGE_READER_APP_UUID,
                                     "GITHUB_OPS_IMAGE_READER_VOLUME": m.IMAGE_READER_VOLUME}), \
             patch.object(runpy, "run_path", side_effect=load), \
             patch.object(m, "mint", side_effect=grant) as mint, \
             patch.object(m, "write_token") as write:
            self.assertEqual(m.refresh_bgh_reader(), 0)
        self.assertEqual([call.args[0] for call in mint.call_args_list],
                         ["github-ops-reader", "github-ops-reader-image"])
        self.assertEqual(write.call_count, 2)
        reader["project"].assert_called_once()
        self.assertEqual([call.args[0]["role"] for call in image["project"].call_args_list],
                         ["github-ops-reader", "github-ops-reader-image"])

    def test_root_reviewer_scopes_and_retired_status_roles_remain_distinct(self):
        for role, pair in m.INDEPENDENT_REVIEWER_ROLES.items():
            self.assertEqual(m.ROLE_REPOS[role], (pair[0],))
            self.assertNotEqual(m._issuer_for_role(role), (m.APP_ID, m.INSTALLATION_ID))
            self.assertEqual(m.ROLE_PERMISSIONS[role]["contents"], "read")
        for role in m.RETIRED_COO_RELEASE_APPROVAL_ROLES:
            self.assertNotIn(role, m.ROLE_PERMISSIONS)
            self.assertNotIn(role, m.ROLE_REPOS)


if __name__ == "__main__":
    unittest.main()
