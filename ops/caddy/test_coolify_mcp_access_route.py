"""Regression tests for the one-shot Coolify MCP Caddy route patch."""
import subprocess
import tempfile
import unittest
from pathlib import Path

PATCH = Path(__file__).with_name("coolify-mcp-access-jwt-first.patch")
BASELINE = """coolify-mcp.kompaszbiorek.pl {
    encode zstd gzip
    # Native Hermes on the VPS reaches the rootful Docker gateway 172.19.0.1;
    # serve the MCP's own OAuth 2.1 metadata and bearer challenge internally.
    # Other peers retain their existing Cloudflare Access origin bridge.
    @local_hermes remote_ip 172.19.0.1/32
    handle @local_hermes {
        reverse_proxy coolify-mcp:8080 {
            flush_interval -1
        }
    }
    handle {
        uri query -access_token
        reverse_proxy coolify-mcp-access-bridge:9102 {
            flush_interval -1
        }
    }
}
"""


class CoolifyAccessRouteTest(unittest.TestCase):
    def test_signed_jwt_first_and_other_routes_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "Caddyfile"
            target.write_text(BASELINE)
            dry = subprocess.run(
                ["patch", "--batch", "--no-backup-if-mismatch", "--dry-run", "-p1", "-i", str(PATCH)],
                cwd=directory, capture_output=True, text=True,
            )
            self.assertEqual(0, dry.returncode, dry.stdout + dry.stderr)
            applied = subprocess.run(
                ["patch", "--batch", "--no-backup-if-mismatch", "-p1", "-i", str(PATCH)],
                cwd=directory, capture_output=True, text=True,
            )
            self.assertEqual(0, applied.returncode, applied.stdout + applied.stderr)
            text = target.read_text()
            self.assertLess(text.index("@access_jwt"), text.index("@local_hermes"))
            self.assertIn("@access_jwt header Cf-Access-Jwt-Assertion *", text)
            self.assertIn("reverse_proxy coolify-mcp-access-bridge:9102", text)
            self.assertIn("reverse_proxy coolify-mcp:8080", text)
            self.assertEqual(2, text.count("reverse_proxy coolify-mcp-access-bridge:9102"))
            reverse = subprocess.run(
                ["patch", "--batch", "--no-backup-if-mismatch", "-R", "-p1", "-i", str(PATCH)],
                cwd=directory, capture_output=True, text=True,
            )
            self.assertEqual(0, reverse.returncode, reverse.stdout + reverse.stderr)
            self.assertEqual(BASELINE, target.read_text())

    def test_rejects_missing_expected_anchor(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "Caddyfile").write_text("example.com { respond ok }\n")
            result = subprocess.run(
                ["patch", "--batch", "--no-backup-if-mismatch", "--dry-run", "-p1", "-i", str(PATCH)],
                cwd=directory, capture_output=True, text=True,
            )
            self.assertNotEqual(0, result.returncode)


if __name__ == "__main__":
    unittest.main()
