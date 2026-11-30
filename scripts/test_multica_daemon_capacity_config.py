"""Guard the Git-backed Multica daemon concurrency override without touching upstream source."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
OVERRIDE = ROOT / "ops/systemd/multica-daemon-zar-prod.service.d/60-concurrency.conf"


class MulticaDaemonCapacityConfigTests(unittest.TestCase):
    def test_only_supported_service_environment_setting(self):
        self.assertTrue(OVERRIDE.is_file())
        active_lines = [line.strip() for line in OVERRIDE.read_text().splitlines()
                        if line.strip() and not line.lstrip().startswith("#")]
        self.assertEqual(active_lines, [
            "[Service]",
            'Environment="MULTICA_DAEMON_MAX_CONCURRENT_TASKS=10"',
        ])

    def test_ordered_after_existing_runtime_safety_override(self):
        self.assertGreater(int(OVERRIDE.name.split("-", 1)[0]), 10)


if __name__ == "__main__":
    unittest.main()
