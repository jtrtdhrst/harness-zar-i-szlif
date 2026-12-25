"""Startup sequencing and least-privilege skills ACL regression tests."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from startup import StartupError, prepare_gateway, reconcile_skills_hub


class StartupTests(unittest.TestCase):
    def test_hub_owner_reconciled_without_touching_neighboring_secret(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            skills = home / "skills"
            hub = skills / ".hub"
            hub.mkdir(parents=True)
            secret = skills / ".env"
            secret.write_text("preserve\n", encoding="utf-8")
            root_secret = home / ".env"
            root_secret.write_text("root-only\n", encoding="utf-8")
            root_secret.chmod(0o600)
            secret_mode = root_secret.stat().st_mode
            calls = []

            def fake_chown(path, uid, gid, *, follow_symlinks):
                calls.append((Path(path), uid, gid, follow_symlinks))

            result = reconcile_skills_hub(home, uid=10000, gid=10000,
                                          chown=fake_chown)
            self.assertEqual(result, hub)
            self.assertEqual(calls, [(hub, 10000, 10000, False)])
            self.assertEqual(secret.read_text(encoding="utf-8"), "preserve\n")
            self.assertEqual(root_secret.read_text(encoding="utf-8"), "root-only\n")
            self.assertEqual(root_secret.stat().st_mode, secret_mode)

    def test_missing_hub_created_with_private_path_only(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            result = reconcile_skills_hub(home, uid=10000, gid=10000,
                                          chown=lambda *args, **kwargs: None)
            self.assertTrue(result.is_dir())
            self.assertTrue((home / "skills").is_dir())

    def test_symlinked_hub_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            skills = home / "skills"
            skills.mkdir()
            target = home / "outside"
            target.mkdir()
            (skills / ".hub").symlink_to(target, target_is_directory=True)
            with self.assertRaises(StartupError):
                reconcile_skills_hub(home, uid=10000, gid=10000)

    def test_plugin_and_skill_provisioning_finish_before_gateway_exec(self):
        calls = []

        def runner(argv, **kwargs):
            calls.append((argv, kwargs["check"], kwargs["cwd"]))

        with patch("startup.sys.executable", "/opt/hermes/.venv/bin/python"):
            prepare_gateway(argv=["gateway", "run"], environ={"HERMES_HOME": "/opt/data"},
                            run=runner,
                            execvp=lambda file, argv: calls.append(("exec", file, argv)))
        self.assertEqual(calls[0][0], ["/opt/hermes/.venv/bin/python", "-c",
                                       "import pm; pm.sync_venv(explicit=True)"])
        self.assertEqual(calls[1][0], ["/opt/hermes/.venv/bin/python",
                                       "/opt/hermes/tools/skills_sync.py"])
        self.assertTrue(all(call[1:] == (True, "/opt/hermes") for call in calls[:2]))
        self.assertEqual(calls[2], ("exec", "hermes", ["hermes", "gateway", "run"]))

    def test_plugin_provisioning_failure_never_starts_gateway(self):
        calls = []

        def runner(argv, **kwargs):
            calls.append(argv)
            raise OSError("test failure")

        with self.assertRaises(OSError):
            prepare_gateway(argv=["gateway", "run"], environ={}, run=runner,
                            execvp=lambda *args: calls.append("exec"))
        self.assertEqual(len(calls), 1)
        self.assertNotIn("exec", calls)

    def test_skills_sync_failure_never_starts_gateway(self):
        calls = []

        def runner(argv, **kwargs):
            calls.append(argv)
            if len(calls) == 2:
                raise OSError("test failure")

        with self.assertRaises(OSError):
            prepare_gateway(argv=["gateway", "run"], environ={}, run=runner,
                            execvp=lambda *args: calls.append("exec"))
        self.assertEqual(len(calls), 2)
        self.assertNotIn("exec", calls)

    def test_other_commands_are_not_accepted(self):
        with self.assertRaises(StartupError):
            prepare_gateway(argv=["shell"], environ={}, run=lambda *a, **k: None)


if __name__ == "__main__":
    unittest.main()