"""Static regression checks for the Mautic Sablier activation contract artifacts.

These checks validate only the source-controlled route and checklist. Live
Compose validation remains mandatory before activation and the fail-closed HOLD
is preserved for unverified wake routes and queue services.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROUTE = Path(__file__).with_name("mautic-sablier-on-demand.caddyfile")
DOC = ROOT / "coolify" / "mautic-sablier.md"


class MauticSablierRouteContractTests(unittest.TestCase):
    def test_wake_route_preserves_group_and_timeouts(self):
        text = ROUTE.read_text(encoding="utf-8")
        self.assertIn("forward_auth <sablier-upstream>", text)
        self.assertIn("reverse_proxy <mautic-web-upstream>:80", text)
        self.assertIn("group=mautic-on-demand", text)
        self.assertIn("session_duration=30m", text)
        self.assertIn("timeout=45s", text)
        self.assertIn("copy_headers X-Sablier-Session-Status", text)
        self.assertIn("flush_interval -1", text)
        self.assertNotIn("scripts/", text)

    def test_queue_safety_and_rollback_checklist_remain_documented(self):
        doc = DOC.read_text(encoding="utf-8")
        for marker in ("db", "worker", "cron", "never labeled",
                       "mautic_web", "readiness", "auto-stop-externally-started=true",
                       "cold start", "Rollback",
                       "Live Compose validation remains mandatory",
                       "fail-closed HOLD"):
            with self.subTest(marker=marker):
                self.assertIn(marker, doc)


if __name__ == "__main__":
    unittest.main()
