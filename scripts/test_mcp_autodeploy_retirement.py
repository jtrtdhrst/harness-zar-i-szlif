"""Filesystem regressions for the source-managed timer retirement recipe."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "ops" / "systemd" / "mcp-autodeploy-retirement.json"
RUNBOOK = ROOT / "ops" / "harness" / "INSTALL-RUNBOOK.md"
EXPECTED = "0ebb4478574f92aa77969ca3488e3977ec02f4564d9ee585b42f3be3863deae7"
UNIT_TEXT = b"[Unit]\nDescription=fixture timer\n"


class McpAutodeployRetirementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = json.loads(POLICY.read_text(encoding="utf-8"))
        cls.runbook = RUNBOOK.read_text(encoding="utf-8")
        match = re.search(r"```sh\n(flock -x .*?\nPY)\n```", cls.runbook, re.S)
        if not match:
            raise AssertionError("could not find the locked transaction in the runbook")
        cls.transaction = match.group(1)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.unit_dir = self.root / "systemd"
        self.backup_dir = self.root / "backups"
        self.lock_dir = self.root / "lock"
        self.bin_dir = self.root / "bin"
        for directory in (self.unit_dir, self.backup_dir, self.lock_dir, self.bin_dir):
            directory.mkdir()
        self.unit = self.unit_dir / "mcp-autodeploy.timer"
        self.stage = self.unit_dir / ".mcp-autodeploy.timer.retirement"
        self.restore = self.unit_dir / ".mcp-autodeploy.timer.restore"
        self.backup = self.backup_dir / "timer.before"
        self.log = self.root / "systemctl.log"
        self.unit.write_bytes(UNIT_TEXT)
        self.mock_prelude = """
from types import SimpleNamespace
def systemctl_mock(args, check=False, capture_output=False, text=False):
    import os, pathlib, time
    if args and args[0] == 'systemctl':
        args = args[1:]
    unit = pathlib.Path(os.environ['MOCK_UNIT'])
    with open(os.environ['MOCK_LOG'], 'a', encoding='utf-8') as log:
        log.write(' '.join(args) + '\\n')
    output = ''
    if args[0] == 'show' and len(args) > 1 and args[1] == 'mcp-autodeploy.service':
        output = 'LoadState=loaded\\nActiveState=inactive'
    elif args[0] == 'show':
        output = ('LoadState=masked\\nUnitFileState=masked\\nActiveState=inactive'
                  if unit.is_symlink() and os.readlink(unit) == '/dev/null'
                  else 'LoadState=loaded\\nUnitFileState=disabled\\nActiveState=inactive')
    elif args[0] == 'disable' and os.environ.get('MOCK_DELAY_DISABLE'):
        time.sleep(float(os.environ['MOCK_DELAY_DISABLE']))
    elif args[0] == 'mask':
        os.symlink('/dev/null', unit)
        if os.environ.get('MOCK_FAIL_MASK_AFTER_LINK') or os.environ.get('MOCK_FAIL_MASK'):
            raise RuntimeError('injected systemctl mask failure')
    elif args[0] == 'daemon-reload' and os.environ.get('MOCK_FAIL_RELOAD'):
        raise RuntimeError('injected systemctl daemon-reload failure')
    return SimpleNamespace(stdout=output, returncode=0)
"""

    def tearDown(self):
        self.temp.cleanup()

    def _command(self, action="apply", inject_stage_race=False, **extra_env):
        script = self.transaction.replace("subprocess.run(", "systemctl_mock(")
        script = script.replace("import hashlib\n", self.mock_prelude + "\nimport hashlib\n")
        if inject_stage_race:
            script = script.replace(
                "    os.link(source, destination, follow_symlinks=False)",
                "    if destination == STAGE and os.environ.get('MOCK_RACE_STAGE'):\n"
                "        race_fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)\n"
                "        os.write(race_fd, b'concurrent foreign destination')\n"
                "        os.close(race_fd)\n"
                "    os.link(source, destination, follow_symlinks=False)",
            )
        replacements = {
            'Path("/etc/systemd/system/mcp-autodeploy.timer")': f"Path({str(self.unit)!r})",
            'Path("/var/lib/mcp-autodeploy-retirement/backups")': f"Path({str(self.backup_dir)!r})",
            "/run/lock/mcp-autodeploy-retirement.lock": str(self.lock_dir / "retirement.lock"),
            EXPECTED: hashlib.sha256(UNIT_TEXT).hexdigest(),
        }
        for old, new in replacements.items():
            script = script.replace(old, new)
        env = os.environ.copy()
        env.update({
            "MOCK_UNIT": str(self.unit),
            "MOCK_LOG": str(self.log),
            "RETIREMENT_ACTION": action,
        })
        env.update(extra_env)
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)

    def _calls(self):
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def test_policy_fixes_scope_and_records_atomic_rules(self):
        p = self.policy
        self.assertEqual(p["schema_version"], 1)
        self.assertEqual(p["target_unit"], "mcp-autodeploy.timer")
        self.assertEqual(p["expected_original_sha256"], EXPECTED)
        self.assertEqual(p["exclusive_lock"], "/run/lock/mcp-autodeploy-retirement.lock")
        self.assertIn("O_EXCL", p["file_safety"]["backup_create"])
        self.assertIn("never overwrite", p["file_safety"]["backup_existing"])
        self.assertEqual(len(p["unmodified_timers"]), 4)
        self.assertNotIn("systemctl enable --now mcp-autodeploy.timer", self.runbook)

    def test_apply_creates_backup_and_masks_then_retry_is_successful_noop(self):
        first = self._command()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(self.backup.read_bytes(), UNIT_TEXT)
        self.assertEqual(hashlib.sha256(self.backup.read_bytes()).hexdigest(), hashlib.sha256(UNIT_TEXT).hexdigest())
        self.assertTrue(self.unit.is_symlink())
        self.assertEqual(os.readlink(self.unit), "/dev/null")
        self.assertFalse(self.stage.exists())
        self.assertIn("mask --force mcp-autodeploy.timer", self._calls())

        before = list(self._calls())
        retry = self._command()
        self.assertEqual(retry.returncode, 0, retry.stderr)
        after = self._calls()[len(before):]
        self.assertEqual(after, [
            "show mcp-autodeploy.timer -p LoadState -p UnitFileState -p ActiveState",
            "show mcp-autodeploy.service -p LoadState -p ActiveState",
        ])
        self.assertEqual(self.backup.read_bytes(), UNIT_TEXT)

    def test_existing_backup_mismatch_and_symlink_fail_without_overwrite(self):
        self.backup.write_bytes(b"different protected bytes")
        original_backup = self.backup.read_bytes()
        result = self._command()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.backup.read_bytes(), original_backup)
        self.assertEqual(self.unit.read_bytes(), UNIT_TEXT)
        self.assertFalse(any(call.startswith("mask ") for call in self._calls()))

        self.log.unlink(missing_ok=True)
        self.backup.unlink()
        outside = self.root / "outside"
        outside.write_bytes(UNIT_TEXT)
        self.backup.symlink_to(outside)
        result = self._command()
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.backup.is_symlink())
        self.assertFalse(any(call.startswith("mask ") for call in self._calls()))

    def test_foreign_preexisting_stage_and_foreign_unit_symlink_are_refused(self):
        self.backup.write_bytes(UNIT_TEXT)
        self.stage.write_bytes(b"foreign stage")
        result = self._command()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.stage.read_bytes(), b"foreign stage")
        self.assertEqual(self.unit.read_bytes(), UNIT_TEXT)
        self.assertFalse(any(call.startswith("mask ") for call in self._calls()))

        self.log.unlink(missing_ok=True)
        self.stage.unlink()
        self.unit.unlink()
        outside = self.root / "other-unit"
        outside.write_bytes(UNIT_TEXT)
        self.unit.symlink_to(outside)
        result = self._command()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(os.readlink(self.unit), str(outside))
        self.assertFalse(any(call.startswith("mask ") for call in self._calls()))

    def test_concurrent_stage_destination_arrival_is_not_clobbered(self):
        result = self._command(inject_stage_race=True, MOCK_RACE_STAGE="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.unit.read_bytes(), UNIT_TEXT)
        self.assertEqual(self.stage.read_bytes(), b"concurrent foreign destination")
        self.assertEqual(self.backup.read_bytes(), UNIT_TEXT)
        self.assertFalse(any(call.startswith("mask ") for call in self._calls()))

    def test_mask_failure_after_creating_symlink_restores_original_and_backup(self):
        self.backup.write_bytes(UNIT_TEXT)
        result = self._command(MOCK_FAIL_MASK_AFTER_LINK="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.unit.is_symlink())
        self.assertEqual(self.unit.read_bytes(), UNIT_TEXT)
        self.assertEqual(self.backup.read_bytes(), UNIT_TEXT)
        self.assertFalse(self.stage.exists())
        self.assertIn("daemon-reload", self._calls())
        self.assertFalse(any(call.startswith("enable") for call in self._calls()))

    def test_interrupted_same_inode_stage_resumes_but_foreign_restore_target_is_not_clobbered(self):
        self.backup.write_bytes(UNIT_TEXT)
        os.link(self.unit, self.stage)
        resumed = self._command()
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertTrue(self.unit.is_symlink())
        self.assertFalse(self.stage.exists())

        self.log.unlink(missing_ok=True)
        self.unit.unlink()
        self.unit.write_bytes(b"foreign restore target")
        rejected = self._command(action="rollback")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertEqual(self.unit.read_bytes(), b"foreign restore target")
        self.assertEqual(self.backup.read_bytes(), UNIT_TEXT)

    def test_restore_staging_symlink_is_never_followed_or_replaced(self):
        self.backup.write_bytes(UNIT_TEXT)
        outside = self.root / "outside-restore"
        outside.write_bytes(b"do not modify")
        self.unit.unlink()
        self.restore.symlink_to(outside)
        result = self._command(action="rollback")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.restore.is_symlink())
        self.assertEqual(outside.read_bytes(), b"do not modify")
        self.assertFalse(self.unit.exists())

    def test_rollback_restores_bytes_exclusively_and_keeps_timer_inactive(self):
        self.backup.write_bytes(UNIT_TEXT)
        self.unit.unlink()
        self.unit.symlink_to("/dev/null")
        result = self._command(action="rollback")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.unit.is_symlink())
        self.assertEqual(self.unit.read_bytes(), UNIT_TEXT)
        self.assertEqual(self.unit.stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.backup.read_bytes(), UNIT_TEXT)
        self.assertFalse(self.restore.exists())
        self.assertIn("daemon-reload", self._calls())
        self.assertFalse(any(call.startswith("enable") for call in self._calls()))

    def test_concurrent_retries_are_serialized_and_mask_once(self):
        self.backup_dir.rmdir()
        env_delay = {"MOCK_DELAY_DISABLE": "0.2"}
        script = self.transaction
        for old, new in {
            'Path("/etc/systemd/system/mcp-autodeploy.timer")': f"Path({str(self.unit)!r})",
            'Path("/var/lib/mcp-autodeploy-retirement/backups")': f"Path({str(self.backup_dir)!r})",
            "/run/lock/mcp-autodeploy-retirement.lock": str(self.lock_dir / "retirement.lock"),
            EXPECTED: hashlib.sha256(UNIT_TEXT).hexdigest(),
        }.items():
            script = script.replace(old, new)
        script = script.replace("subprocess.run(", "systemctl_mock(")
        script = script.replace("import hashlib\n", self.mock_prelude + "\nimport hashlib\n")
        env = os.environ.copy()
        env.update({"MOCK_UNIT": str(self.unit), "MOCK_LOG": str(self.log)})
        env.update(env_delay)
        procs = [subprocess.Popen(["bash", "-c", script], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        results = [proc.communicate(timeout=10) + (proc.returncode,) for proc in procs]
        self.assertEqual([result[2] for result in results], [0, 0], results)
        self.assertEqual(sum(call.startswith("mask ") for call in self._calls()), 1)
        self.assertEqual(self.backup.read_bytes(), UNIT_TEXT)
        self.assertTrue(self.unit.is_symlink())
        self.assertFalse(self.stage.exists())


if __name__ == "__main__":
    unittest.main()
