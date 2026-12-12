"""Installer transaction tests; no system paths or services are touched."""
from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

import install_mcp_preauth as installer


UNIT = """[Unit]
Description=Internal MCP scale-to-zero bearer pre-auth (fail closed)
Wants=docker.service
After=docker.service
[Service]
Type=simple
ExecStart=/usr/bin/python3 /opt/mcp-activation/mcp-preauth.py
User=root
Group=root
Restart=always
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ProtectControlGroups=true
ProtectKernelTunables=true
ProtectKernelModules=true
RestrictSUIDSGID=true
CapabilityBoundingSet=
MemoryMax=67108864
UMask=0077
[Install]
WantedBy=multi-user.target
"""
DROPIN = """[Service]
RuntimeDirectory=mcp-preauth
RuntimeDirectoryMode=0700
Environment=DOCKER_CONFIG=/run/mcp-preauth
"""


class PreauthInstallerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.candidate = (Path(__file__).parent / "mcp_preauth.py").read_bytes()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.destination = root / "opt/mcp-activation/mcp-preauth.py"
        self.destination.parent.mkdir(parents=True)
        self.baseline = b"verified previous source bytes\n"
        self.destination.write_bytes(self.baseline)
        self.destination.chmod(0o700)
        self.backup_dir = root / "var/lib/mcp-activation/backups"
        self.unit = root / "etc/systemd/system/mcp-preauth.service"
        self.unit.parent.mkdir(parents=True)
        self.unit.write_text(UNIT, encoding="utf-8")
        self.dropin = root / "etc/systemd/system/mcp-preauth.service.d/20-docker-config.conf"
        self.dropin.parent.mkdir(parents=True)
        self.dropin.write_text(DROPIN, encoding="utf-8")
        self.unit_bytes = self.unit.read_bytes()
        self.dropin_bytes = self.dropin.read_bytes()
        self.baseline_sha = hashlib.sha256(self.baseline).hexdigest()
        self.candidate_sha = installer.PINNED_SOURCE_SHA256

    def tearDown(self):
        self.temp.cleanup()

    def install(self, **overrides):
        args = {
            "candidate": self.candidate,
            "destination": self.destination,
            "backup_dir": self.backup_dir,
            "unit_file": self.unit,
            "docker_dropin": self.dropin,
            "approved_sha256": self.candidate_sha,
            "baseline_sha256": self.baseline_sha,
        }
        args.update(overrides)
        return installer.install_source(**args)

    def test_installs_exact_pinned_source_and_preserves_unit_and_docker_dropin(self):
        self.assertEqual(
            hashlib.sha256(self.candidate).hexdigest(), self.candidate_sha
        )
        self.install()
        self.assertEqual(self.destination.read_bytes(), self.candidate)
        self.assertEqual(self.unit.read_bytes(), self.unit_bytes)
        self.assertEqual(self.dropin.read_bytes(), self.dropin_bytes)
        self.assertEqual(self.destination.stat().st_mode & 0o777, 0o700)
        self.assertEqual(
            hashlib.sha256(
                (self.backup_dir / "mcp-preauth.py.before-zari-446").read_bytes()
            ).hexdigest(),
            self.baseline_sha,
        )

    def test_install_refuses_unapproved_or_modified_candidate(self):
        with self.assertRaisesRegex(ValueError, "approved source digest"):
            self.install(approved_sha256="0" * 64)
        with self.assertRaisesRegex(ValueError, "pinned source digest"):
            self.install(candidate=self.candidate + b"# modified\n")
        self.assertEqual(self.destination.read_bytes(), self.baseline)

    def test_install_refuses_changed_execstart_or_docker_dropin(self):
        self.unit.write_text(UNIT.replace("mcp-preauth.py", "other.py"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "ExecStart"):
            self.install()
        self.unit.write_bytes(self.unit_bytes)
        self.unit.write_text(
            UNIT + "ExecStart=/usr/bin/python3 /tmp/other.py\n", encoding="utf-8"
        )
        with self.assertRaisesRegex(ValueError, "ExecStart"):
            self.install()
        self.unit.write_bytes(self.unit_bytes)
        self.dropin.write_text(DROPIN.replace("/run/mcp-preauth", "/tmp"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Docker config drop-in"):
            self.install()
        self.assertEqual(self.destination.read_bytes(), self.baseline)

    def test_install_refuses_drifted_or_symlinked_target(self):
        self.destination.write_bytes(b"unexpected current bytes")
        with self.assertRaisesRegex(ValueError, "current source digest"):
            self.install()
        self.destination.unlink()
        outside = self.destination.parent / "outside.py"
        outside.write_bytes(self.baseline)
        self.destination.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "symlink path component"):
            self.install()

    def test_rollback_restores_exact_previous_bytes_and_preserves_unit_files(self):
        self.install()
        installer.rollback_source(
            destination=self.destination,
            backup_dir=self.backup_dir,
            unit_file=self.unit,
            docker_dropin=self.dropin,
            approved_sha256=self.candidate_sha,
            baseline_sha256=self.baseline_sha,
        )
        self.assertEqual(self.destination.read_bytes(), self.baseline)
        self.assertEqual(self.destination.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.unit.read_bytes(), self.unit_bytes)
        self.assertEqual(self.dropin.read_bytes(), self.dropin_bytes)

    def test_install_is_idempotent_but_rollback_requires_managed_source(self):
        self.install()
        self.assertEqual(self.install(), "already installed")
        self.destination.write_bytes(b"unexpected replacement")
        with self.assertRaisesRegex(ValueError, "managed source digest"):
            installer.rollback_source(
                destination=self.destination,
                backup_dir=self.backup_dir,
                unit_file=self.unit,
                docker_dropin=self.dropin,
                approved_sha256=self.candidate_sha,
                baseline_sha256=self.baseline_sha,
            )


if __name__ == "__main__":
    unittest.main()
