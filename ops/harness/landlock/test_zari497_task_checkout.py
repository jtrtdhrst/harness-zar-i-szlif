"""ZARI-497 task-bound checkout admission and standalone metadata tests."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).with_name("zari213-hermes-task-landlock.py")
SPEC = importlib.util.spec_from_file_location("task_landlock", SOURCE)
POLICY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(POLICY)

PROJECT_ID = "d48d10af-68ec-4d93-9c1e-11a087df16a1"
WORKSPACE_ID = "28378cc8-2c3a-4f8e-af1c-63e308407b17"
AGENT_ID = "c1c8b457-e602-4eda-8ac7-67b994348878"
ISSUE_ID = "01a27033-9f31-7282-94a0-02d32d62e88e"
RUN_ID = "01a27033-9f67-78cb-9768-853aab2532cd"
REPO_URL = "https://github.com/jtrtdhrst/harness-zar-i-szlif.git"


class NativeTaskCheckoutAdmissionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.task_root = Path(self.temp.name) / "zari-497-853aab2532cd"
        self.workdir = self.task_root / "workdir"
        self.workdir.mkdir(parents=True)
        self.issue = {
            "id": ISSUE_ID,
            "identifier": "ZARI-497",
            "status": "todo",
            "assignee_id": AGENT_ID,
            "assignee_type": "agent",
            "project_id": PROJECT_ID,
            "workspace_id": WORKSPACE_ID,
        }
        self.run = {
            "id": RUN_ID,
            "issue_id": ISSUE_ID,
            "agent_id": AGENT_ID,
            "status": "running",
        }
        self.runs = [self.run]
        self.resources = [{
            "project_id": PROJECT_ID,
            "workspace_id": WORKSPACE_ID,
            "resource_type": "github_repo",
            "resource_ref": {"url": REPO_URL, "ref": "main"},
        }]
        self.calls = []

    def tearDown(self):
        self.temp.cleanup()

    def runner(self, argv, *, cwd):
        self.calls.append((argv, cwd))
        if argv[1:3] == ["issue", "get"]:
            payload = self.issue
        elif argv[1:3] == ["issue", "runs"]:
            payload = self.runs
        elif argv[1:4] == ["project", "resource", "list"]:
            payload = self.resources
        else:
            raise AssertionError(f"unexpected native CLI command: {argv[1:4]}")
        return json.dumps(payload)

    def verify(self, *, task_id=RUN_ID, workspace_id=WORKSPACE_ID):
        return POLICY.verify_harness_task_checkout(
            task_root=self.task_root,
            workdir=self.workdir,
            task_id=task_id,
            agent_id=AGENT_ID,
            workspace_id=workspace_id,
            cli_path="/usr/local/bin/multica",
            runner=self.runner,
        )

    def test_authorizes_only_the_active_assigned_harness_issue_repo(self):
        authorization = self.verify()
        self.assertEqual(authorization.issue_id, ISSUE_ID)
        self.assertEqual(authorization.project_id, PROJECT_ID)
        self.assertEqual(authorization.repo_url, REPO_URL)
        self.assertEqual(authorization.ref, "main")
        self.assertEqual(len(self.calls), 3)

    def test_denies_a_run_not_owned_by_the_current_harness_agent(self):
        self.run["agent_id"] = "00000000-0000-0000-0000-000000000001"
        with self.assertRaises(POLICY.TaskCheckoutDenied):
            self.verify()

    def test_denies_a_second_active_run_for_the_same_issue(self):
        self.runs.append({**self.run, "id": "00000000-0000-0000-0000-000000000002"})
        with self.assertRaisesRegex(POLICY.TaskCheckoutDenied,
                                    "active_task_run_mismatch"):
            self.verify()

    def test_denies_a_project_without_the_exact_repository_resource(self):
        self.resources[0]["resource_ref"]["url"] = "https://github.com/other/repo.git"
        with self.assertRaises(POLICY.TaskCheckoutDenied):
            self.verify()

    def test_denies_a_repository_resource_from_another_workspace(self):
        self.resources[0]["workspace_id"] = "00000000-0000-0000-0000-000000000001"
        with self.assertRaises(POLICY.TaskCheckoutDenied):
            self.verify()

    def test_denies_a_task_path_not_bound_to_the_native_run_id(self):
        with self.assertRaises(POLICY.TaskCheckoutDenied):
            self.verify(task_id="00000000-0000-0000-0000-853aab2532ce")

    def test_denies_a_task_from_another_project_before_checkout(self):
        self.issue["project_id"] = "00000000-0000-0000-0000-000000000001"
        with self.assertRaises(POLICY.TaskCheckoutDenied):
            self.verify()
        self.assertEqual(len(self.calls), 1)

    def test_linked_checkout_becomes_private_standalone_metadata(self):
        workspaces = Path(self.temp.name) / "workspaces"
        cache = workspaces / ".repos" / "harness.git"
        task_root = workspaces / "workspace" / "zari-497-853aab2532cd"
        workdir = task_root / "workdir"
        source = Path(self.temp.name) / "source"
        cache.parent.mkdir(parents=True)
        workdir.mkdir(parents=True)
        source.mkdir()
        self.git(source, "init", "-b", "main")
        self.git(source, "config", "user.name", "fixture")
        self.git(source, "config", "user.email", "fixture@example.invalid")
        (source / "tracked.txt").write_text("seed\n")
        self.git(source, "add", "tracked.txt")
        self.git(source, "commit", "-m", "seed")
        self.git(source.parent, "clone", "--bare", str(source), str(cache))
        self.git(cache, "remote", "set-url", "origin", REPO_URL)
        linked = workdir / "harness-zar-i-szlif"
        self.git(cache.parent, "--git-dir", str(cache), "worktree", "add", "-b",
                 "task/zari-497", str(linked), "main")
        self.git(linked, "remote", "set-url", "origin", REPO_URL)
        self.git(linked, "config", "user.name", "fixture")
        self.git(linked, "config", "user.email", "fixture@example.invalid")
        (linked / "unpushed.txt").write_text("preserve\n")
        self.git(linked, "add", "unpushed.txt")
        self.git(linked, "commit", "-m", "unpublished task commit")
        head = self.git(linked, "rev-parse", "HEAD")
        old = os.environ.get("MULTICA_TASK_WORKSPACES_ROOT")
        os.environ["MULTICA_TASK_WORKSPACES_ROOT"] = str(workspaces)
        self.addCleanup(self.restore_workspaces_root, old)

        result = POLICY._standalone_clone(
            linked, workdir,
            POLICY.TaskCheckoutAuthorization(ISSUE_ID, "ZARI-497", PROJECT_ID,
                                             REPO_URL, "main"),
            RUN_ID,
        )

        self.assertEqual(result, workdir / ".task-local" / "harness-zar-i-szlif")
        self.assertTrue((result / ".git").is_dir())
        self.assertFalse((result / ".git" / "objects" / "info" / "alternates").exists())
        self.assertEqual(self.git(result, "rev-parse", "HEAD"), head)
        self.assertEqual(self.git(result, "remote", "get-url", "origin"), REPO_URL)
        self.assertEqual(self.git(result, "status", "--porcelain"), "")
        self.assertTrue((linked / ".git").is_file())
        worktrees = self.git(cache.parent, "--git-dir", str(cache), "worktree", "list", "--porcelain")
        self.assertIn(str(linked), worktrees)

    def test_denies_a_linked_checkout_backed_by_another_repo_cache(self):
        workspaces, cache, linked = self.make_linked_checkout()
        self.git(cache, "remote", "set-url", "origin", "https://github.com/other/repo.git")
        old = os.environ.get("MULTICA_TASK_WORKSPACES_ROOT")
        os.environ["MULTICA_TASK_WORKSPACES_ROOT"] = str(workspaces)
        self.addCleanup(self.restore_workspaces_root, old)

        with self.assertRaises(POLICY.TaskCheckoutDenied):
            POLICY._standalone_clone(
                linked, linked.parent,
                POLICY.TaskCheckoutAuthorization(ISSUE_ID, "ZARI-497", PROJECT_ID,
                                                 REPO_URL, "main"),
                RUN_ID,
            )

        self.assertTrue((linked / ".git").is_file())
        self.assertFalse((linked.parent / ".task-local" / "harness-zar-i-szlif").exists())

    def test_private_clone_skips_checkout_phase(self):
        workspaces, _, linked = self.make_linked_checkout()
        old_root = os.environ.get("MULTICA_TASK_WORKSPACES_ROOT")
        os.environ["MULTICA_TASK_WORKSPACES_ROOT"] = str(workspaces)
        self.addCleanup(self.restore_workspaces_root, old_root)
        real_run = subprocess.run
        commands = []

        def record_command(argv, **kwargs):
            commands.append((argv, kwargs))
            return real_run(argv, **kwargs)

        with patch.object(POLICY.subprocess, "run", side_effect=record_command):
            POLICY._standalone_clone(
                linked, linked.parent,
                POLICY.TaskCheckoutAuthorization(ISSUE_ID, "ZARI-497", PROJECT_ID,
                                                 REPO_URL, "main"),
                RUN_ID,
            )

        clone_calls = [argv for argv, _ in commands
                       if argv[0] == POLICY.GIT and "clone" in argv]
        self.assertEqual(len(clone_calls), 1)
        clone_args = clone_calls[0][clone_calls[0].index("clone") + 1:]
        self.assertIn("--no-checkout", clone_args)
        self.assertFalse(any("checkout" in argv for argv, _ in commands))
        for _, kwargs in commands:
            self.assertEqual(kwargs["env"]["GIT_CONFIG_GLOBAL"], os.devnull)
            self.assertEqual(kwargs["env"]["GIT_CONFIG_NOSYSTEM"], "1")
            self.assertNotIn("GH_TOKEN", kwargs["env"])

    def test_dirty_native_checkout_changes_are_preserved(self):
        workspaces, _, linked = self.make_linked_checkout()
        (linked / "tracked.txt").write_text("edited\n")
        (linked / "untracked.txt").write_text("preserve\n")
        (linked / "untracked.txt").chmod(0o755)
        old = os.environ.get("MULTICA_TASK_WORKSPACES_ROOT")
        os.environ["MULTICA_TASK_WORKSPACES_ROOT"] = str(workspaces)
        self.addCleanup(self.restore_workspaces_root, old)

        result = POLICY._standalone_clone(
            linked, linked.parent,
            POLICY.TaskCheckoutAuthorization(ISSUE_ID, "ZARI-497", PROJECT_ID,
                                             REPO_URL, "main"),
            RUN_ID,
        )

        self.assertEqual((result / "tracked.txt").read_text(), "edited\n")
        self.assertEqual((result / "untracked.txt").read_text(), "preserve\n")
        self.assertEqual((result / "untracked.txt").stat().st_mode & 0o777, 0o755)
        status = self.git(result, "status", "--porcelain", "--untracked-files=all")
        self.assertIn("M tracked.txt", status)
        self.assertIn("?? untracked.txt", status)
        self.assertTrue((linked / ".git").is_file())
        self.assertEqual((linked / "tracked.txt").read_text(), "edited\n")

    def test_materialization_does_not_execute_repository_smudge_filters(self):
        workspaces, _, linked = self.make_linked_checkout()
        marker = Path(self.temp.name) / "filter-executed"
        filter_script = Path(self.temp.name) / "smudge-filter"
        filter_script.write_text(f"#!/bin/sh\nprintf executed > {marker}\ncat\n")
        filter_script.chmod(0o700)
        filter_command = f"/bin/sh {filter_script}"
        (linked / ".gitattributes").write_text("tracked.txt filter=fixture\n")
        self.git(linked, "add", ".gitattributes")
        self.git(linked, "commit", "-m", "add filter attribute")
        self.git(linked, "config", "filter.fixture.smudge", filter_command)
        self.assertEqual(self.git(linked, "show", "HEAD:.gitattributes"),
                         "tracked.txt filter=fixture")
        self.assertIn("filter: fixture", self.git(linked, "check-attr", "filter", "--",
                                                    "tracked.txt"))

        probe = Path(self.temp.name) / "filter-control"
        self.git(linked.parent, "clone", "--no-checkout", "--branch", "task/zari-497",
                 str(linked), str(probe))
        self.git(probe, "config", "filter.fixture.smudge", filter_command)
        (probe / ".gitattributes").write_text("tracked.txt filter=fixture\n")
        self.assertIn("filter: fixture", self.git(probe, "check-attr", "filter", "--",
                                                    "tracked.txt"))
        self.assertEqual(self.git(probe, "config", "--local", "--get",
                                  "filter.fixture.smudge"), filter_command)
        control_env = os.environ.copy()
        control_env["GIT_TRACE"] = "1"
        control = subprocess.run(
            [POLICY.GIT, "-C", str(probe), "checkout", "--force", "task/zari-497"],
            capture_output=True, text=True, env=control_env, check=False)
        self.assertEqual(control.returncode, 0, control.stderr)
        self.assertTrue(marker.exists(),
                        f"positive-control filter did not execute; trace={control.stderr}")
        marker.unlink()

        old = os.environ.get("MULTICA_TASK_WORKSPACES_ROOT")
        os.environ["MULTICA_TASK_WORKSPACES_ROOT"] = str(workspaces)
        self.addCleanup(self.restore_workspaces_root, old)
        result = POLICY._standalone_clone(
            linked, linked.parent,
            POLICY.TaskCheckoutAuthorization(ISSUE_ID, "ZARI-497", PROJECT_ID,
                                             REPO_URL, "main"),
            RUN_ID,
        )

        self.assertFalse(marker.exists())
        self.assertTrue((result / "tracked.txt").is_file())

    def test_worktree_symlink_is_preserved_without_reading_its_target(self):
        workspaces, _, linked = self.make_linked_checkout()
        external = Path(self.temp.name) / "outside-task-fixture"
        link_name = "external-fixture-link"
        (linked / link_name).symlink_to(external)
        old = os.environ.get("MULTICA_TASK_WORKSPACES_ROOT")
        os.environ["MULTICA_TASK_WORKSPACES_ROOT"] = str(workspaces)
        self.addCleanup(self.restore_workspaces_root, old)

        result = POLICY._standalone_clone(
            linked, linked.parent,
            POLICY.TaskCheckoutAuthorization(ISSUE_ID, "ZARI-497", PROJECT_ID,
                                             REPO_URL, "main"),
            RUN_ID,
        )

        copied_link = result / link_name
        self.assertTrue(copied_link.is_symlink())
        self.assertEqual(os.readlink(copied_link), str(external))
        self.assertFalse(external.exists())

    def test_worktree_special_file_fails_closed_without_touching_linked_checkout(self):
        workspaces, _, linked = self.make_linked_checkout()
        os.mkfifo(linked / "task-pipe")
        old = os.environ.get("MULTICA_TASK_WORKSPACES_ROOT")
        os.environ["MULTICA_TASK_WORKSPACES_ROOT"] = str(workspaces)
        self.addCleanup(self.restore_workspaces_root, old)

        with self.assertRaisesRegex(POLICY.TaskCheckoutDenied,
                                    "native_checkout_special_file"):
            POLICY._standalone_clone(
                linked, linked.parent,
                POLICY.TaskCheckoutAuthorization(ISSUE_ID, "ZARI-497", PROJECT_ID,
                                                 REPO_URL, "main"),
                RUN_ID,
            )

        self.assertTrue((linked / ".git").is_file())
        self.assertTrue((linked / "task-pipe").exists())
        self.assertFalse((linked.parent / ".task-local" / "harness-zar-i-szlif").exists())

    def test_worktree_hardlink_is_rejected_before_opening_file_contents(self):
        workspaces, _, linked = self.make_linked_checkout()
        external = Path(self.temp.name) / "outside-task-secret-fixture"
        external.write_text("fixture secret\n")
        hardlink = linked / "task-hardlink"
        os.link(external, hardlink)
        old = os.environ.get("MULTICA_TASK_WORKSPACES_ROOT")
        os.environ["MULTICA_TASK_WORKSPACES_ROOT"] = str(workspaces)
        self.addCleanup(self.restore_workspaces_root, old)
        real_open = os.open
        attempted_hardlink_open = []

        def record_open(path, *args, **kwargs):
            if path == hardlink.name:
                attempted_hardlink_open.append(path)
            return real_open(path, *args, **kwargs)

        with patch.object(POLICY.os, "open", side_effect=record_open):
            with self.assertRaisesRegex(POLICY.TaskCheckoutDenied,
                                        "native_checkout_hardlinked_file"):
                POLICY._standalone_clone(
                    linked, linked.parent,
                    POLICY.TaskCheckoutAuthorization(ISSUE_ID, "ZARI-497", PROJECT_ID,
                                                     REPO_URL, "main"),
                    RUN_ID,
                )

        self.assertEqual(attempted_hardlink_open, [])
        self.assertEqual(external.read_text(), "fixture secret\n")
        self.assertTrue(hardlink.samefile(external))
        self.assertFalse((linked.parent / ".task-local" / "harness-zar-i-szlif").exists())

    def test_admission_materializes_and_resumes_task_local_checkout(self):
        workspaces = Path(self.temp.name) / "workspaces"
        cache = workspaces / ".repos" / "harness.git"
        source = Path(self.temp.name) / "source"
        cache.parent.mkdir(parents=True)
        source.mkdir()
        self.git(source, "init", "-b", "main")
        self.git(source, "config", "user.name", "fixture")
        self.git(source, "config", "user.email", "fixture@example.invalid")
        (source / "tracked.txt").write_text("seed\n")
        self.git(source, "add", "tracked.txt")
        self.git(source, "commit", "-m", "seed")
        self.git(source.parent, "clone", "--bare", str(source), str(cache))
        self.git(cache, "remote", "set-url", "origin", REPO_URL)
        old_root = os.environ.get("MULTICA_TASK_WORKSPACES_ROOT")
        os.environ["MULTICA_TASK_WORKSPACES_ROOT"] = str(workspaces)
        self.addCleanup(self.restore_workspaces_root, old_root)
        real_run = subprocess.run
        checkout_calls = []

        def native_run(argv, **kwargs):
            if argv[0] != "/fixture/multica":
                return real_run(argv, **kwargs)
            args = argv[1:]
            if args[-2:] == ["--output", "json"]:
                args = args[:-2]
            if args[:2] == ["issue", "get"]:
                output = json.dumps(self.issue)
            elif args[:2] == ["issue", "runs"]:
                output = json.dumps(self.runs)
            elif args[:3] == ["project", "resource", "list"]:
                output = json.dumps(self.resources)
            elif args[:2] == ["repo", "checkout"]:
                checkout_calls.append(args)
                cwd = Path(kwargs["cwd"])
                if not (cwd / ".git").exists():
                    target = cwd / "harness-zar-i-szlif"
                    real_run(["git", "--git-dir", str(cache), "worktree", "add", "-b",
                              "task/zari-497", str(target), "main"], cwd=cwd,
                             capture_output=True, text=True, check=True)
                    real_run(["git", "-C", str(target), "remote", "set-url",
                              "origin", REPO_URL], cwd=cwd, capture_output=True,
                             text=True, check=True)
                return subprocess.CompletedProcess(argv, 0, "", "")
            else:
                raise AssertionError(f"unexpected native call: {args}")
            return subprocess.CompletedProcess(argv, 0, output, "")

        with patch.object(POLICY.subprocess, "run", side_effect=native_run):
            repo = POLICY.prepare_harness_task_checkout(
                task_root=self.task_root, workdir=self.workdir, task_id=RUN_ID,
                agent_id=AGENT_ID, workspace_id=WORKSPACE_ID,
                cli_path="/fixture/multica",
            )
        self.assertEqual(len(checkout_calls), 1)
        first_head = self.git(repo, "rev-parse", "HEAD")
        self.assertEqual(repo, self.workdir / ".task-local" / "harness-zar-i-szlif")
        self.assertTrue((self.workdir / "harness-zar-i-szlif" / ".git").is_file())
        self.git(repo, "config", "user.name", "fixture")
        self.git(repo, "config", "user.email", "fixture@example.invalid")
        (repo / "unpublished.txt").write_text("keep across resume\n")
        self.git(repo, "add", "unpublished.txt")
        self.git(repo, "commit", "-m", "unpublished")
        unpushed_head = self.git(repo, "rev-parse", "HEAD")

        with patch.object(POLICY.subprocess, "run", side_effect=native_run):
            resumed = POLICY.prepare_harness_task_checkout(
                task_root=self.task_root, workdir=self.workdir, task_id=RUN_ID,
                agent_id=AGENT_ID, workspace_id=WORKSPACE_ID,
                cli_path="/fixture/multica",
            )

        self.assertEqual(len(checkout_calls), 1)
        self.assertEqual(resumed, repo)
        self.assertNotEqual(first_head, unpushed_head)
        self.assertEqual(self.git(resumed, "rev-parse", "HEAD"), unpushed_head)
        self.assertEqual((resumed / "unpublished.txt").read_text(), "keep across resume\n")

    def test_missing_native_checkout_credentials_fail_closed_without_secret_output(self):
        real_run = subprocess.run

        def native_run(argv, **kwargs):
            if argv[0] != "/fixture/multica":
                return real_run(argv, **kwargs)
            args = argv[1:]
            if args[-2:] == ["--output", "json"]:
                args = args[:-2]
            if args[:2] == ["issue", "get"]:
                output = json.dumps(self.issue)
            elif args[:2] == ["issue", "runs"]:
                output = json.dumps(self.runs)
            elif args[:3] == ["project", "resource", "list"]:
                output = json.dumps(self.resources)
            elif args[:2] == ["repo", "checkout"]:
                return subprocess.CompletedProcess(argv, 1, "", "fixture-secret: expired")
            else:
                raise AssertionError(f"unexpected native call: {args}")
            return subprocess.CompletedProcess(argv, 0, output, "")

        with patch.object(POLICY.subprocess, "run", side_effect=native_run):
            with self.assertRaises(POLICY.TaskCheckoutDenied) as caught:
                POLICY.prepare_harness_task_checkout(
                    task_root=self.task_root, workdir=self.workdir, task_id=RUN_ID,
                    agent_id=AGENT_ID, workspace_id=WORKSPACE_ID,
                    cli_path="/fixture/multica",
                )

        self.assertEqual(str(caught.exception), "native_checkout_failed")
        self.assertNotIn("fixture-secret", str(caught.exception))
        self.assertFalse((self.workdir / "harness-zar-i-szlif").exists())

    def make_linked_checkout(self):
        workspaces = Path(self.temp.name) / "workspaces"
        cache = workspaces / ".repos" / "harness.git"
        task_root = workspaces / "workspace" / "zari-497-853aab2532cd"
        workdir = task_root / "workdir"
        source = Path(self.temp.name) / "source"
        cache.parent.mkdir(parents=True, exist_ok=True)
        workdir.mkdir(parents=True, exist_ok=True)
        source.mkdir(exist_ok=True)
        self.git(source, "init", "-b", "main")
        self.git(source, "config", "user.name", "fixture")
        self.git(source, "config", "user.email", "fixture@example.invalid")
        (source / "tracked.txt").write_text("seed\n")
        self.git(source, "add", "tracked.txt")
        self.git(source, "commit", "-m", "seed")
        self.git(source.parent, "clone", "--bare", str(source), str(cache))
        self.git(cache, "remote", "set-url", "origin", REPO_URL)
        linked = workdir / "harness-zar-i-szlif"
        self.git(cache.parent, "--git-dir", str(cache), "worktree", "add", "-b",
                 "task/zari-497", str(linked), "main")
        self.git(linked, "remote", "set-url", "origin", REPO_URL)
        self.git(linked, "config", "user.name", "fixture")
        self.git(linked, "config", "user.email", "fixture@example.invalid")
        return workspaces, cache, linked

    @staticmethod
    def git(cwd, *args):
        result = subprocess.run(["git", *args], cwd=cwd, text=True,
                                capture_output=True, check=False)
        if result.returncode:
            raise AssertionError(f"git fixture failed: {args}: {result.stderr}")
        return result.stdout.strip()

    @staticmethod
    def restore_workspaces_root(old):
        if old is None:
            os.environ.pop("MULTICA_TASK_WORKSPACES_ROOT", None)
        else:
            os.environ["MULTICA_TASK_WORKSPACES_ROOT"] = old

if __name__ == "__main__":
    unittest.main()
