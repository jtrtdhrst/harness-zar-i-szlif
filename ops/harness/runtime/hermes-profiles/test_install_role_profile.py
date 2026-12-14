"""Focused safety tests for the one-shot Hermes profile installer."""
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import call, patch

MODULE = Path(__file__).with_name("install_role_profile.py")
SPEC = importlib.util.spec_from_file_location("install_role_profile", MODULE)
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class ProfileInstallTests(unittest.TestCase):
    NATIVE_CLI = "/opt/multica/v0.15.0/multica"
    NATIVE_ENV = {"HOME": "/srv/multica-zar", "MULTICA_CLI_PATH": NATIVE_CLI}

    def setUp(self):
        owners = patch.multiple(installer, PROFILE_UID=os.getuid(), ROOT_UID=os.getuid())
        owners.start()
        self.addCleanup(owners.stop)

    @staticmethod
    def native_agent(agent_id="agent-1", name="Harness Engineer", workspace_id="workspace-1"):
        return {"id": agent_id, "name": name, "workspace_id": workspace_id, "owner_id": "operator-1"}

    @staticmethod
    def native_run(run_id="run-1", agent_id="agent-1", workspace_id="workspace-1", status="completed",
                   created_at="2026-12-12T00:00:00Z"):
        return {"id": run_id, "agent_id": agent_id, "workspace_id": workspace_id,
                "status": status, "created_at": created_at}

    def test_allowlist_contains_seven_model_preserving_overlays(self):
        # Every applicable role installs via the narrow overlay route so a
        # whole-file replace can never revert the live model. CTO (proven
        # live role) is mapped like CHO/COO.
        self.assertEqual(set(installer.ROLE_MAP), {
            "harness-engineer", "engineer", "mcp-engineer", "ui-qa",
            "cho", "coo", "cto",
        })
        self.assertEqual(set(installer.ROLE_MAP), set(installer.OVERLAY_ROLES))
        self.assertEqual(installer.ROLE_MAP["harness-engineer"][1],
                         "harness-engineer/profiles/harness-engineer/config.yaml")
        expected_names = {
            "harness-engineer": "Harness Engineer",
            "engineer": "Engineer",
            "mcp-engineer": "MCP Engineer",
            "ui-qa": "UI QA",
            "cho": "CHO",
            "coo": "COO",
            "cto": "CTO",
        }
        for role, agent_name in expected_names.items():
            with self.subTest(role=role):
                self.assertEqual(installer.ROLE_MAP[role], (
                    f"{role}-compression-overlay.yaml",
                    f"{role}/profiles/{role}/config.yaml",
                    agent_name,
                ))

    def test_compression_overlay_preserves_unowned_profile_values(self):
        self.assertTrue(hasattr(installer, "merge_compression_overlay"),
                        "missing safe source-owned overlay merge")
        original = (
            "model:\n  provider: openai-codex\n  default: gpt-6-luna\n"
            "auth:\n  credential_ref: PRIVATE_MARKER\n"
            "mcp_servers:\n  local:\n    command: role-tool\n"
            "plugins:\n  enabled:\n    - llmslim\n"
            "context:\n  engine: llmslim\n  preserve_rules: true\n"
            "terminal:\n  docker_volumes: []\n"
        ).encode()
        overlay = (
            "context:\n  engine: compressor\n"
            "compression:\n  enabled: true\n  threshold_tokens: 180000\n"
            "  protect_last_n: 12\n"
        ).encode()

        merged = installer.merge_compression_overlay(original, overlay).decode()

        self.assertIn("  provider: openai-codex\n", merged)
        self.assertIn("  credential_ref: PRIVATE_MARKER\n", merged)
        self.assertIn("    command: role-tool\n", merged)
        self.assertIn("    - llmslim\n", merged)
        self.assertIn("  preserve_rules: true\n", merged)
        self.assertIn("  docker_volumes: []\n", merged)
        self.assertIn("  engine: compressor\n", merged)
        self.assertIn("  threshold_tokens: 180000\n", merged)
        self.assertEqual(merged.count("context:\n"), 1)
        self.assertEqual(merged.count("compression:\n"), 1)

    def test_compression_overlay_rejects_provider_credential_and_duplicate_keys(self):
        self.assertTrue(hasattr(installer, "merge_compression_overlay"),
                        "missing safe source-owned overlay merge")
        original = b"model:\n  provider: openai-codex\ncontext:\n  engine: llmslim\n"
        unsafe_overlays = (
            b"model:\n  provider: other\ncontext:\n  engine: compressor\n",
            b"credentials:\n  codex: borrowed\ncontext:\n  engine: compressor\n",
            b"context:\n  engine: compressor\n  engine: compressor\n",
            b"context:\n  engine: compressor\ncompression:\n  provider_fallback: true\n",
            b"context:\n  engine: compressor\ncompression:\n  provider_retry: true\n",
            b"context:\n  engine: compressor\ncompression:\n  retry_after_seconds: 10\n",
        )
        for overlay in unsafe_overlays:
            with self.subTest(overlay=overlay):
                with self.assertRaises(installer.InstallDenied):
                    installer.merge_compression_overlay(original, overlay)

    def test_compression_overlay_updates_existing_values_without_duplicate_keys(self):
        self.assertTrue(hasattr(installer, "merge_compression_overlay"),
                        "missing safe source-owned overlay merge")
        original = (
            "context:\n  engine: llmslim\n"
            "compression:\n  threshold_tokens: 220000\n  custom_flag: keep\n"
        ).encode()
        overlay = (
            "context:\n  engine: compressor\n"
            "compression:\n  enabled: true\n  threshold_tokens: 180000\n"
        ).encode()

        merged = installer.merge_compression_overlay(original, overlay).decode()

        self.assertEqual(merged.count("  engine:"), 1)
        self.assertEqual(merged.count("  threshold_tokens:"), 1)
        self.assertIn("  threshold_tokens: 180000\n", merged)
        self.assertIn("  custom_flag: keep\n", merged)

    def test_compression_overlay_appends_missing_key_after_unterminated_final_line(self):
        original = b"model:\n  default: keep\ncontext:\n  preserve_rules: true"
        overlay = (
            b"context:\n  engine: compressor\n"
            b"compression:\n  enabled: true\n  threshold_tokens: 180000\n"
        )

        merged = installer.merge_compression_overlay(original, overlay).decode()

        self.assertIn("  preserve_rules: true\n  engine: compressor\n", merged)
        self.assertIn("compression:\n  enabled: true\n", merged)

    def test_compression_overlay_refuses_ambiguous_existing_sections(self):
        self.assertTrue(hasattr(installer, "merge_compression_overlay"),
                        "missing safe source-owned overlay merge")
        overlay = b"context:\n  engine: compressor\ncompression:\n  threshold_tokens: 180000\n"
        ambiguous_profiles = (
            b"context:\n  engine: llmslim\ncontext:\n  engine: llmslim\n",
            b"compression:\n  threshold_tokens: 220000\n  threshold_tokens: 210000\n",
        )
        for original in ambiguous_profiles:
            with self.subTest(original=original):
                with self.assertRaises(installer.InstallDenied):
                    installer.merge_compression_overlay(original, overlay)

    def test_apply_is_noop_when_reviewed_profile_matches_installed_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            profile_home = Path(directory)
            target = profile_home / "harness-engineer/profiles/harness-engineer/config.yaml"
            target.parent.mkdir(parents=True)
            target.parent.chmod(0o700)
            baseline = (
                b"model:\n  provider: opencode-go\n  default: muse-ember-1.1-free\n"
                b"context:\n  engine: compressor\n"
                b"compression:\n  enabled: true\n  threshold: 0.48\n"
                b"  proactive_prune_tokens: 24000\n"
            )
            target.write_bytes(baseline)
            target.chmod(0o600)
            stdout = io.StringIO()
            arguments = [
                "--role", "harness-engineer",
                "--multica-profile", "zar-prod",
                "--source-sha", "a" * 40,
                "--source-blob-sha", "b" * 40,
                "--expected-before-sha256", installer.sha256(baseline),
                "--apply",
            ]
            source = (
                b"context:\n  engine: compressor\n"
                b"compression:\n  enabled: true\n  threshold: 0.48\n"
                b"  proactive_prune_tokens: 24000\n"
            )
            with patch.object(installer, "PROFILE_HOME", profile_home), \
                 patch.object(installer, "load_reviewed_source", return_value=source), \
                 patch.object(installer, "ensure_drained") as drained, \
                 patch.object(installer, "is_host_root", return_value=True), \
                 patch.object(installer, "install") as install, \
                 redirect_stdout(stdout):
                result = installer.main(arguments)
            file_after = target.read_bytes()

        payload = json.loads(stdout.getvalue())
        self.assertEqual(result, 0)
        self.assertTrue(payload["no_change"])
        self.assertNotIn("installed", payload)
        install.assert_not_called()
        drained.assert_called_once_with("harness-engineer", "zar-prod")
        self.assertEqual(file_after, baseline)

    def test_overlay_merge_preserves_live_model_and_unowned_bytes(self):
        # Regression: a whole-file install of the former full profiles would
        # revert the live opencode-go/muse-ember-1.1-free model to
        # openai-codex/gpt-6-luna on Engineer/Harness Engineer/MCP Engineer/
        # UI QA. The overlay route must preserve every unowned byte.
        original = (
            "model:\n  provider: opencode-go\n  default: muse-ember-1.1-free\n"
            "auth:\n  credential_ref: PRIVATE_MARKER\n"
            "mcp_servers:\n  local:\n    command: role-tool\n"
            "plugins:\n  enabled:\n    - llmslim\n"
            "context:\n  engine: llmslim\n"
            "terminal:\n  docker_volumes: []\n"
        ).encode()
        overlay = (
            "context:\n  engine: compressor\n"
            "compression:\n  enabled: true\n  threshold: 0.48\n"
            "  proactive_prune_tokens: 24000\n"
        ).encode()
        merged = installer.merge_compression_overlay(original, overlay).decode()
        self.assertIn("  provider: opencode-go\n", merged)
        self.assertIn("  default: muse-ember-1.1-free\n", merged)
        self.assertNotIn("gpt-6-luna", merged)
        self.assertNotIn("openai-codex", merged)
        self.assertIn("  credential_ref: PRIVATE_MARKER\n", merged)
        self.assertIn("    command: role-tool\n", merged)
        self.assertIn("  engine: compressor\n", merged)
        self.assertIn("  proactive_prune_tokens: 24000\n", merged)
        self.assertNotIn("threshold_tokens", merged)

    def test_cto_overlay_merges_like_cho_and_coo(self):
        self.assertIn("cto", installer.OVERLAY_ROLES)
        original = b"model:\n  provider: opencode-go\ncontext:\n  engine: llmslim\n"
        overlay = (
            b"context:\n  engine: compressor\n"
            b"compression:\n  enabled: true\n  threshold: 0.48\n"
        )
        merged = installer.merge_compression_overlay(original, overlay).decode()
        self.assertIn("  provider: opencode-go\n", merged)
        self.assertIn("  engine: compressor\n", merged)

    def test_overlay_preserves_document_terminator_position(self):
        # Regression (2026-12-13): the live COO profile ends with a '...'
        # document terminator. Appending a missing section AFTER it
        # produced invalid YAML (PyYAML ParserError). The merge must insert
        # before the terminator and keep it trailing.
        original = (
            "model:\n  provider: opencode-go\n  default: muse-ember-1.1-free\n"
            "context:\n  engine: llmslim\n"
            "# trailing profile comment\n"
            "...\n"
        ).encode()
        overlay = (
            "context:\n  engine: compressor\n"
            "compression:\n  enabled: true\n  threshold: 0.48\n"
            "  proactive_prune_tokens: 24000\n"
        ).encode()
        merged = installer.merge_compression_overlay(original, overlay).decode()
        self.assertEqual(merged.count("compression:\n"), 1)
        self.assertLess(merged.index("compression:\n"), merged.index("...\n"))
        self.assertTrue(merged.rstrip().endswith("..."))
        self.assertIn("  default: muse-ember-1.1-free\n", merged)
        self.assertIn("  engine: compressor\n", merged)
        # Idempotent: merging the result again changes nothing.
        self.assertEqual(
            installer.merge_compression_overlay(merged.encode(), overlay), merged.encode())

    def test_overlay_keeps_trailing_comment_after_terminator(self):
        original = (
            b"model:\n  provider: opencode-go\n"
            b"context:\n  engine: llmslim\n"
            b"...\n# trailing note\n"
        )
        overlay = (
            b"context:\n  engine: compressor\n"
            b"compression:\n  enabled: true\n"
        )
        merged = installer.merge_compression_overlay(original, overlay).decode()
        self.assertLess(merged.index("compression:\n"), merged.index("...\n"))
        self.assertLess(merged.index("...\n"), merged.index("# trailing note"))
        self.assertTrue(merged.rstrip().endswith("# trailing note"))

    def test_multi_document_and_post_terminator_content_are_denied(self):
        overlay = (
            b"context:\n  engine: compressor\n"
            b"compression:\n  enabled: true\n"
        )
        invalid_profiles = (
            # Second document separator.
            b"model:\n  provider: opencode-go\n---\ncontext:\n  engine: llmslim\n...\n",
            # Mapping content after the terminator.
            b"model:\n  provider: opencode-go\n...\ncontext:\n  engine: llmslim\n",
            # Two terminators.
            b"model:\n  provider: opencode-go\n...\n...\n",
            # Leading separator also starts a second implicit document.
            b"---\nmodel:\n  provider: opencode-go\n...\n",
        )
        for original in invalid_profiles:
            with self.subTest(original=original[:40]):
                with self.assertRaises(installer.InstallDenied):
                    installer.merge_compression_overlay(original, overlay)

    def test_overlay_missing_section_without_terminator_appends_at_end(self):
        original = b"model:\n  provider: opencode-go\ncontext:\n  engine: llmslim\n"
        overlay = (
            b"context:\n  engine: compressor\n"
            b"compression:\n  enabled: true\n  threshold: 0.48\n"
        )
        merged = installer.merge_compression_overlay(original, overlay).decode()
        self.assertTrue(merged.rstrip().endswith("threshold: 0.48"))
        self.assertEqual(merged.count("compression:\n"), 1)

    def test_active_native_role_task_blocks_preflight(self):
        for status in ("queued", "dispatched", "running", "waiting_local_directory"):
            with self.subTest(status=status), patch.dict(os.environ, self.NATIVE_ENV), patch.object(
                installer, "json_command", side_effect=[
                    [self.native_agent()],
                    [self.native_run(status=status)],
                ]
            ):
                with self.assertRaisesRegex(installer.InstallDenied, "role_tasks_not_drained"):
                    installer.ensure_drained("harness-engineer", "zar-prod")

    def test_drained_role_passes_native_run_check(self):
        cli = self.NATIVE_CLI
        with patch.dict(os.environ, self.NATIVE_ENV), patch.object(
            installer, "json_command", side_effect=[
                [self.native_agent()],
                [self.native_run()],
            ]
        ) as json_call:
            installer.ensure_drained("harness-engineer", "zar-prod")
        self.assertEqual(json_call.call_args_list, [
            call([cli, "--profile", "zar-prod", "agent", "list", "--output", "json"]),
            call([cli, "--profile", "zar-prod", "agent", "tasks", "agent-1", "--limit", "200", "--output", "json"]),
        ])

    def test_unsupported_or_ambiguous_profile_fails_before_native_read(self):
        with patch.object(installer, "json_command") as json_call:
            with self.assertRaisesRegex(installer.InstallDenied, "native_profile_invalid"):
                installer.ensure_drained("harness-engineer", "default")
        json_call.assert_not_called()

    def test_foreign_role_and_missing_or_relative_cli_path_are_denied(self):
        with patch.object(installer, "json_command") as json_call:
            with self.assertRaisesRegex(installer.InstallDenied, "role_not_allowlisted"):
                installer.ensure_drained("foreign-role", "zar-prod")
        json_call.assert_not_called()
        for cli_path in ("", "multica"):
            env = {**self.NATIVE_ENV, "MULTICA_CLI_PATH": cli_path}
            with self.subTest(cli_path=cli_path), patch.dict(os.environ, env), patch.object(
                installer, "json_command"
            ) as json_call:
                with self.assertRaisesRegex(installer.InstallDenied, "native_cli_path_invalid"):
                    installer.ensure_drained("harness-engineer", "zar-prod")
                json_call.assert_not_called()

    def test_native_drain_requires_existing_operator_home(self):
        env = {**self.NATIVE_ENV, "HOME": "/root"}
        with patch.dict(os.environ, env), patch.object(installer, "json_command") as json_call:
            with self.assertRaisesRegex(installer.InstallDenied, "native_operator_home_invalid"):
                installer.ensure_drained("harness-engineer", "zar-prod")
        json_call.assert_not_called()

    def test_mixed_workspace_agent_inventory_is_denied(self):
        agents = [self.native_agent(), self.native_agent("agent-2", "Engineer", "workspace-2")]
        with patch.dict(os.environ, self.NATIVE_ENV), patch.object(
            installer, "json_command", return_value=agents
        ) as json_call:
            with self.assertRaisesRegex(installer.InstallDenied, "agent_workspace_ambiguous"):
                installer.ensure_drained("harness-engineer", "zar-prod")
        json_call.assert_called_once()

    def test_foreign_agent_task_is_denied(self):
        for agent_id, workspace_id in (("agent-2", "workspace-1"), ("agent-1", "workspace-2")):
            with self.subTest(agent_id=agent_id, workspace_id=workspace_id), patch.dict(
                os.environ, self.NATIVE_ENV
            ), patch.object(installer, "json_command", side_effect=[
                [self.native_agent()],
                [self.native_run(agent_id=agent_id, workspace_id=workspace_id)],
            ]):
                with self.assertRaisesRegex(installer.InstallDenied, "role_task_identity_mismatch"):
                    installer.ensure_drained("harness-engineer", "zar-prod")

    def test_native_task_list_paginates_using_returned_cursor_fields(self):
        cli = self.NATIVE_CLI
        first_page = [
            self.native_run(run_id=f"run-{index}", created_at=f"2026-12-12T00:{index // 60:02d}:{index % 60:02d}Z")
            for index in range(200)
        ]
        second_page = [self.native_run(run_id="run-older", created_at="2026-12-11T23:59:00Z")]
        with patch.dict(os.environ, self.NATIVE_ENV), patch.object(
            installer, "json_command", side_effect=[[self.native_agent()], first_page, second_page]
        ) as json_call:
            installer.ensure_drained("harness-engineer", "zar-prod")
        expected_cursor = f"{first_page[-1]['created_at']}|{first_page[-1]['id']}"
        self.assertEqual(json_call.call_args_list, [
            call([cli, "--profile", "zar-prod", "agent", "list", "--output", "json"]),
            call([cli, "--profile", "zar-prod", "agent", "tasks", "agent-1", "--limit", "200", "--output", "json"]),
            call([cli, "--profile", "zar-prod", "agent", "tasks", "agent-1", "--limit", "200", "--output", "json", "--before", expected_cursor]),
        ])

    def test_installer_refuses_when_profile_directory_lock_is_held(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            destination = base / "profile" / "config.yaml"
            destination.parent.mkdir()
            os.chmod(destination.parent, 0o700)
            destination.write_bytes(b"old-profile")
            os.chmod(destination, 0o600)
            lock_fd = os.open(destination.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            installer.fcntl.flock(lock_fd, installer.fcntl.LOCK_EX | installer.fcntl.LOCK_NB)
            try:
                with patch.object(installer, "BACKUP_HOME", base / "backups"):
                    with self.assertRaisesRegex(installer.InstallDenied, "profile_install_in_progress"):
                        installer.install(destination, b"new-profile", installer.sha256(b"old-profile"))
            finally:
                installer.fcntl.flock(lock_fd, installer.fcntl.LOCK_UN)
                os.close(lock_fd)
            self.assertEqual(destination.read_bytes(), b"old-profile")
            self.assertFalse((base / "backups").exists())

    def test_exact_byte_install_backup_atomic_replace_and_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            destination = base / "profile" / "config.yaml"
            destination.parent.mkdir()
            os.chmod(destination.parent, 0o700)
            destination.write_bytes(b"old-profile")
            os.chmod(destination, 0o600)
            backups = base / "backups"
            with patch.object(installer, "BACKUP_HOME", backups):
                backup = Path(installer.install(destination, b"reviewed-profile", installer.sha256(b"old-profile")))
            self.assertEqual(destination.read_bytes(), b"reviewed-profile")
            self.assertEqual(destination.stat().st_uid, os.getuid())
            self.assertEqual(destination.stat().st_gid, os.getgid())
            self.assertEqual(destination.stat().st_mode & 0o777, 0o600)
            self.assertEqual(backup.read_bytes(), b"old-profile")
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
            self.assertEqual(backups.stat().st_mode & 0o777, 0o700)

    def test_changed_installed_baseline_is_refused_without_backup(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            destination = base / "profile" / "config.yaml"
            destination.parent.mkdir()
            os.chmod(destination.parent, 0o700)
            destination.write_bytes(b"drift")
            os.chmod(destination, 0o600)
            with patch.object(installer, "BACKUP_HOME", base / "backups"):
                with self.assertRaisesRegex(installer.InstallDenied, "installed_profile_drift"):
                    installer.install(destination, b"new", installer.sha256(b"expected"))
            self.assertEqual(destination.read_bytes(), b"drift")
            self.assertFalse((base / "backups").exists())

    def test_same_inode_concurrent_change_before_replace_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            destination = base / "profile" / "config.yaml"
            destination.parent.mkdir()
            os.chmod(destination.parent, 0o700)
            destination.write_bytes(b"old-profile")
            os.chmod(destination, 0o600)
            original_inode = destination.stat().st_ino
            backups = base / "backups"
            real_write = installer._write_atomic

            def concurrent_edit_then_write(*args, **kwargs):
                fd = os.open(destination, os.O_WRONLY)
                try:
                    os.ftruncate(fd, 0)
                    os.write(fd, b"concurrent-change")
                    os.fsync(fd)
                finally:
                    os.close(fd)
                return real_write(*args, **kwargs)

            with patch.object(installer, "BACKUP_HOME", backups), patch.object(
                installer, "_write_atomic", side_effect=concurrent_edit_then_write
            ):
                with self.assertRaisesRegex(installer.InstallDenied, "installed_profile_drift"):
                    installer.install(destination, b"new-profile", installer.sha256(b"old-profile"))
            self.assertEqual(destination.read_bytes(), b"concurrent-change")
            self.assertEqual(destination.stat().st_ino, original_inode)
            self.assertEqual(list(backups.iterdir()), [])

    def test_same_inode_change_after_pre_replace_check_is_restored_and_backed_up(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            destination = base / "profile" / "config.yaml"
            destination.parent.mkdir()
            os.chmod(destination.parent, 0o700)
            destination.write_bytes(b"old-profile")
            os.chmod(destination, 0o600)
            backups = base / "backups"
            real_replace = os.replace
            calls = []

            def edit_at_replace(src, dst, *args, **kwargs):
                if not calls:
                    calls.append(1)
                    fd = os.open(destination, os.O_WRONLY)
                    try:
                        os.ftruncate(fd, 0)
                        os.write(fd, b"concurrent-change")
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                return real_replace(src, dst, *args, **kwargs)

            with patch.object(installer, "BACKUP_HOME", backups), patch.object(
                installer.os, "replace", side_effect=edit_at_replace
            ):
                with self.assertRaisesRegex(installer.InstallDenied, "installed_profile_drift"):
                    installer.install(destination, b"new-profile", installer.sha256(b"old-profile"))
            self.assertEqual(destination.read_bytes(), b"concurrent-change")
            rollback_files = list(backups.glob("*.rollback"))
            self.assertEqual(len(rollback_files), 1)
            self.assertEqual(rollback_files[0].read_bytes(), b"concurrent-change")

    def test_symlink_destination_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            target = base / "real.yaml"
            target.write_bytes(b"old")
            (base / "config.yaml").symlink_to(target)
            with self.assertRaisesRegex(installer.InstallDenied, "symlink_refused"):
                installer._check_no_symlink(base / "config.yaml")
            self.assertEqual(target.read_bytes(), b"old")

    def test_post_replace_failure_restores_exact_original_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            destination = base / "profile" / "config.yaml"
            destination.parent.mkdir()
            os.chmod(destination.parent, 0o700)
            original = b"old-profile"
            destination.write_bytes(original)
            os.chmod(destination, 0o600)
            backups = base / "backups"
            real_write = installer._write_atomic
            calls = []

            def corrupt_after_first_write(*args, **kwargs):
                calls.append(1)
                real_write(*args, **kwargs)
                if len(calls) == 1:
                    fd = os.open(args[1], os.O_WRONLY, dir_fd=args[0])
                    os.write(fd, b"bad")
                    os.close(fd)

            with patch.object(installer, "BACKUP_HOME", backups), patch.object(
                installer, "_write_atomic", side_effect=corrupt_after_first_write
            ):
                with self.assertRaisesRegex(installer.InstallDenied, "installed_profile_readback_mismatch"):
                    installer.install(destination, b"new-profile", installer.sha256(original))
            self.assertEqual(destination.read_bytes(), original)
            self.assertEqual(destination.stat().st_uid, os.getuid())
            self.assertEqual(destination.stat().st_mode & 0o777, 0o600)

    def test_wrong_blob_provenance_is_denied(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            with patch.object(installer, "git", side_effect=[
                str(repo), installer.REPO_URL, "", "a" * 40 + " refs/heads/main",
                "a" * 40, "c" * 40,
            ]):
                with self.assertRaisesRegex(installer.InstallDenied, "source_blob_sha_mismatch"):
                    installer.load_reviewed_source(repo, "harness-engineer", "a" * 40, "b" * 40)

    def test_source_provenance_passes_only_for_current_main_blob_and_readme_mapping(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            source_sha = "a" * 40
            blob_sha = "b" * 40
            source_path = "ops/harness/runtime/hermes-profiles/harness-engineer-compression-overlay.yaml"
            target = str(installer.PROFILE_HOME / installer.ROLE_MAP["harness-engineer"][1])
            mapping = f"`{source_path}` -> `{target}`".encode()
            with patch.object(installer, "git", side_effect=[
                str(repo), installer.REPO_URL, "", source_sha + " refs/heads/main",
                source_sha, blob_sha, b"reviewed-yaml", mapping,
            ]):
                self.assertEqual(installer.load_reviewed_source(repo, "harness-engineer", source_sha, blob_sha),
                                 b"reviewed-yaml")

    def test_agent_container_is_not_host_root_even_when_uid_zero(self):
        with patch.object(installer.os, "geteuid", return_value=0), patch.object(
            Path, "exists", return_value=True
        ):
            self.assertFalse(installer.is_host_root())

    def test_unmapped_rootless_user_namespace_is_not_host_root(self):
        with patch.object(installer.os, "geteuid", return_value=0), patch.object(
            Path, "exists", return_value=False
        ), patch.object(Path, "read_text", return_value="0 997 1\n"):
            self.assertFalse(installer.is_host_root())

    def test_private_backup_can_be_read_for_operator_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            backup_root = Path(td) / "backups"
            backup_root.mkdir(mode=0o700)
            backup = backup_root / "before.rollback"
            backup.write_bytes(b"previous-profile")
            os.chmod(backup, 0o600)
            with patch.object(installer, "BACKUP_HOME", backup_root):
                self.assertEqual(installer.read_rollback_backup(backup), b"previous-profile")


if __name__ == "__main__":
    unittest.main()
