#!/usr/bin/env python3
"""Isolated tests for the Mautic Sablier activation contract (ZARI-721)."""
import copy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mautic_sablier_activation as activation  # noqa: E402

SCRIPT = Path(__file__).with_name("mautic_sablier_activation.py")
ROUTE = Path(__file__).resolve().parent.parent / "ops" / "caddy" / "mautic-sablier-on-demand.caddyfile"


def live_compose():
    """Verified live structure: web/db/worker/cron, six legacy external volumes, service network."""
    volumes = {
        key: {"external": True, "name": f"{activation.VOLUME_PREFIX}_{key}"}
        for key in activation.EXPECTED_VOLUMES
    }
    mautic_env = {
        "MAUTIC_DB_HOST": "db",
        "MAUTIC_DB_PASSWORD": "${MAUTIC_DB_PASSWORD}",
        "PHP_INI_VALUE_MAX_EXECUTION_TIME": "${PHP_INI_VALUE_MAX_EXECUTION_TIME:-300}",
    }
    web_volumes = [
        "mautic-prod-config:/var/www/html/config",
        "mautic-prod-logs:/var/www/html/var/logs",
        "mautic-prod-media:/var/www/html/docroot/media",
        "mautic-prod-media-files:/var/www/html/docroot/media/files",
        "mautic-prod-media-images:/var/www/html/docroot/media/images",
    ]
    return {
        "services": {
            "db": {
                "image": "mariadb:11.4.13",
                "environment": {"MARIADB_PASSWORD": "${MAUTIC_DB_PASSWORD}"},
                "volumes": ["mautic-prod-db:/var/lib/mysql"],
                "healthcheck": {"test": ["CMD", "healthcheck.sh", "--connect"]},
                "networks": [activation.SERVICE_UUID],
            },
            "web": {
                "image": "${MAUTIC_IMAGE:-mautic/mautic:7.2.0-20260902-apache}",
                "environment": dict(mautic_env, DOCKER_MAUTIC_ROLE="mautic_web"),
                "volumes": web_volumes,
                "ports": ["8080:80"],
                "healthcheck": {"test": ["CMD-SHELL", "curl -fsS http://127.0.0.1/s/login >/dev/null"]},
                "networks": [activation.SERVICE_UUID],
            },
            "worker": {
                "image": "${MAUTIC_IMAGE:-mautic/mautic:7.2.0-20260902-apache}",
                "environment": dict(mautic_env, DOCKER_MAUTIC_ROLE="mautic_worker"),
                "volumes": web_volumes[:2],
                "healthcheck": {"test": ["CMD-SHELL", "pgrep -f messenger:consume >/dev/null"]},
                "networks": [activation.SERVICE_UUID],
            },
            "cron": {
                "image": "${MAUTIC_IMAGE:-mautic/mautic:7.2.0-20260902-apache}",
                "environment": dict(mautic_env, DOCKER_MAUTIC_ROLE="mautic_cron"),
                "volumes": web_volumes[:2],
                "healthcheck": {"test": ["CMD-SHELL", "pgrep -f cron >/dev/null"]},
                "networks": [activation.SERVICE_UUID],
            },
        },
        "volumes": volumes,
        "networks": {activation.SERVICE_UUID: {"external": True}},
    }


class ContractTest(unittest.TestCase):
    def test_ready_compose_adds_labels_only_to_web(self):
        compose = live_compose()
        self.assertEqual([], activation.validate(compose, activated=False))
        patched = activation.activate(copy.deepcopy(compose))
        self.assertEqual(activation.SABLIER_LABELS, activation._sablier_labels(patched["services"]["web"]))
        for name in activation.UNLABELED_SERVICES:
            self.assertEqual({}, activation._sablier_labels(patched["services"][name]))
        self.assertEqual([], activation.validate(patched, activated=True))

    def test_activation_preserves_every_other_field(self):
        compose = live_compose()
        patched = activation.activate(copy.deepcopy(compose))
        patched["services"]["web"].pop("labels")
        self.assertEqual(compose, patched)

    def test_activation_is_idempotent_for_mapping_and_list_labels(self):
        for labels in (None, ["coolify.managed=true"]):
            compose = live_compose()
            if labels is not None:
                compose["services"]["web"]["labels"] = labels
            once = activation.activate(copy.deepcopy(compose))
            twice = activation.activate(copy.deepcopy(once))
            self.assertEqual(once, twice)
            self.assertEqual(activation.SABLIER_LABELS, activation._sablier_labels(twice["services"]["web"]))
        self.assertEqual(2, sum(1 for key in twice["services"]["web"]["labels"] if key.startswith("sablier.")))

    def test_rejects_missing_or_extra_service(self):
        for mutate in (
            lambda c: c["services"].pop("cron"),
            lambda c: c["services"].update({"extra": {"image": "x"}}),
        ):
            compose = live_compose()
            mutate(compose)
            self.assertTrue(activation.validate(compose, activated=False))

    def test_rejects_volume_drift(self):
        for mutate in (
            lambda c: c["volumes"]["mautic-prod-media"].update({"name": "other_mautic-prod-media"}),
            lambda c: c["volumes"]["mautic-prod-db"].update({"external": False}),
            lambda c: c["volumes"].pop("mautic-prod-logs"),
            lambda c: c["volumes"].update({"unexpected": {"external": True, "name": "x"}}),
        ):
            compose = live_compose()
            mutate(compose)
            self.assertTrue(activation.validate(compose, activated=False))

    def test_rejects_unprotected_volume_mount(self):
        compose = live_compose()
        compose["services"]["web"]["volumes"].append("/var/run/docker.sock:/var/run/docker.sock")
        self.assertTrue(activation.validate(compose, activated=False))

    def test_rejects_missing_service_network(self):
        compose = live_compose()
        compose["networks"] = {"other-network": {"external": True}}
        self.assertTrue(activation.validate(compose, activated=False))

    def test_rejects_sablier_labels_on_worker_or_wrong_group_on_web(self):
        compose = live_compose()
        compose["services"]["worker"]["labels"] = {"sablier.enable": "true", "sablier.group": "other"}
        self.assertTrue(activation.validate(compose, activated=False))
        compose = live_compose()
        compose["services"]["web"]["labels"] = {"sablier.enable": "true", "sablier.group": "other"}
        self.assertTrue(activation.validate(compose, activated=False))
        self.assertTrue(activation.validate(compose, activated=True))

    def test_rejects_web_that_is_not_a_pure_http_role(self):
        for mutate in (
            lambda c: c["services"]["web"]["environment"].update({"DOCKER_MAUTIC_ROLE": "mautic_worker"}),
            lambda c: c["services"]["web"].update({"command": ["php", "bin/console", "messenger:consume", "email"]}),
            lambda c: c["services"]["web"].pop("healthcheck"),
        ):
            compose = live_compose()
            mutate(compose)
            self.assertTrue(activation.validate(compose, activated=False))


class CliTest(unittest.TestCase):
    def _run(self, path, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(path), *args],
            capture_output=True,
            text=True,
        )

    def test_requires_wake_route_proof_before_emitting_labels(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "docker-compose.yml"
            path.write_text(yaml.safe_dump(live_compose()))
            refused = self._run(path)
            self.assertEqual(2, refused.returncode)
            self.assertEqual("", refused.stdout)
            checked = self._run(path, "--check")
            self.assertEqual(0, checked.returncode, checked.stderr)
            self.assertIn("ready for activation", checked.stdout)

            emitted = self._run(path, "--wake-route-verified")
            self.assertEqual(0, emitted.returncode, emitted.stderr)
            patched = yaml.safe_load(emitted.stdout)
            self.assertEqual(activation.SABLIER_LABELS, activation._sablier_labels(patched["services"]["web"]))
            path.write_text(emitted.stdout)
            self.assertIn("already activated", self._run(path, "--check").stdout)

            diff = self._run(path, "--wake-route-verified", "--diff")
            self.assertEqual(0, diff.returncode, diff.stderr)
            self.assertEqual("", diff.stdout)

    def test_fails_closed_on_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "docker-compose.yml"
            compose = live_compose()
            compose["volumes"]["mautic-prod-db"]["name"] = "new-prefix_mautic-prod-db"
            path.write_text(yaml.safe_dump(compose))
            result = self._run(path, "--wake-route-verified")
            self.assertEqual(1, result.returncode)
            self.assertIn("mautic-prod-db", result.stderr)
            self.assertEqual("", result.stdout)


class RouteContractTest(unittest.TestCase):
    def test_route_wakes_the_same_group_the_labels_stop(self):
        text = ROUTE.read_text(encoding="utf-8")
        self.assertIn(f"group={activation.GROUP}", text)
        self.assertIn("/api/strategies/blocking", text)
        self.assertIn("session_duration=30m", text)
        self.assertIn("timeout=45s", text)
        self.assertLess(text.index("forward_auth"), text.index("reverse_proxy"))
        self.assertNotIn("sablier.enable", text)
        for placeholder in ("<sablier-upstream>", "<mautic-web-upstream>"):
            self.assertIn(placeholder, text)


if __name__ == "__main__":
    unittest.main()
