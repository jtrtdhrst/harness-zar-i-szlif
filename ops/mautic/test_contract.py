import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parent


class MauticBuildContractTests(unittest.TestCase):
    def test_build_is_pinned_to_verified_upstream_recipe_and_release(self):
        build = json.loads((ROOT / "build.json").read_text())
        self.assertEqual(build["upstream_repository"], "https://github.com/mautic/docker-mautic.git")
        self.assertEqual(build["upstream_commit"], "78ddcb1463d61e431202c651a3f316786de95d16")
        self.assertEqual(build["mautic_version"], "7.3.0")
        self.assertEqual(build["flavour"], "apache")
        self.assertEqual(build["base_image"]["repository"], "php")
        self.assertEqual(build["base_image"]["tag"], "8.3-apache-bookworm")
        self.assertEqual(build["base_image"]["digest"], "sha256:353569a793b80b5e7e90bd750f5939e21b9f2a96b22cf77d6fa86cb0fc23570f")
        self.assertEqual(build["base_image"]["platform"], "linux/amd64")
        self.assertEqual(build["base_image"]["platform_digest"], "sha256:e17c5a8006e8d155507c48655ea9a293cd7e5a17f4c5035f1e3e9bb9f5066af0")

    def _run_build(self, version_output):
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            temp_path = Path(temp)
            docker = temp_path / "docker"
            docker.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$*\" >> \"$DOCKER_LOG\"\n"
                "if [ \"$1\" = run ]; then printf '%s\\n' \"$MAUTIC_TEST_VERSION\"; fi\n"
            )
            docker.chmod(0o755)
            log = temp_path / "docker.log"
            env = os.environ | {
                "DOCKER": str(docker),
                "DOCKER_LOG": str(log),
                "MAUTIC_TEST_VERSION": version_output,
            }
            result = subprocess.run(
                ["bash", str(ROOT / "build-image.sh")],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            return result, log.read_text() if log.exists() else ""

    def test_build_verifies_version_offline_and_never_publishes(self):
        result, commands = self._run_build("Mautic 7.3.0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("buildx build", commands)
        self.assertIn("--load", commands)
        self.assertIn("--build-arg MAUTIC_VERSION=7.3.0", commands)
        self.assertIn(
            "--build-arg BASE_TAG=8.3-apache-bookworm@sha256:353569a793b80b5e7e90bd750f5939e21b9f2a96b22cf77d6fa86cb0fc23570f",
            commands,
        )
        self.assertIn("docker-mautic.git#78ddcb1463d61e431202c651a3f316786de95d16", commands)
        self.assertIn("run --rm --network none --read-only", commands)
        self.assertIn("/var/www/html/docroot/bin/console --version", commands)
        self.assertNotIn("--push", commands)
        self.assertNotIn("--env-file", commands)

    def test_build_rejects_wrong_version_in_image(self):
        result, _ = self._run_build("Mautic 7.2.4")
        self.assertNotEqual(result.returncode, 0)

    def test_build_does_not_accept_a_version_with_a_different_major(self):
        result, _ = self._run_build("Mautic 17.3.0")
        self.assertNotEqual(result.returncode, 0)


class MauticLifecycleContractTests(unittest.TestCase):
    def test_only_web_is_lazy_and_scheduler_roles_remain_running(self):
        policy = json.loads((ROOT / "lifecycle.json").read_text())
        self.assertEqual(policy["coolify_uuid"], "8byf8qjxdixpwp7lsnr8zpto")
        self.assertEqual(policy["database"], "always_on")
        self.assertEqual(policy["roles"]["web"]["lifecycle"], "sablier_lazy_after_ingress_proof")
        self.assertEqual(policy["roles"]["worker"]["lifecycle"], "always_on")
        self.assertEqual(policy["roles"]["cron"]["lifecycle"], "always_on")
        self.assertFalse(policy["roles"]["web"]["sablier_active_label_enabled"])
        self.assertEqual(policy["persistent_volumes"], "preserve_existing_six_unchanged")
        self.assertFalse(policy["stop_worker_when_http_idle"])
        self.assertFalse(policy["stop_cron_when_http_idle"])
        self.assertFalse(policy["stop_database_when_http_idle"])
        self.assertTrue(policy["test_safety"]["network_egress"].startswith("disabled"))
        self.assertEqual(policy["test_safety"]["outbound_email"], "disabled")
        self.assertEqual(policy["test_safety"]["production_credentials"], "absent")
        self.assertEqual(policy["test_safety"]["campaign_activation"], "forbidden")
        self.assertEqual(policy["test_safety"]["webhook_delivery"], "disabled")


if __name__ == "__main__":
    unittest.main(verbosity=2)
