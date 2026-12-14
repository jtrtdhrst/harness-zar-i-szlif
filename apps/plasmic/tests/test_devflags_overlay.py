import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "apply-devflags-overlay.py"
CLIENT_ID = 'githubClientId: "Iv1.8a4a47b0b0d4bf88"'
APP_NAME = 'githubAppName: "plasmic-app"'
LOCAL_CLIENT_ID = 'githubClientId: "Iv23liSTuaCYEcPYaUZ6"'
LOCAL_APP_NAME = 'githubAppName: "plasmic-zar-i-szlif"'


class DevflagsOverlayTest(unittest.TestCase):
    def run_overlay(self, source):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "devflags.ts"
        path.write_text(source, encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(SCRIPT), str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        return result, path

    def test_replaces_only_the_two_public_app_identifiers(self):
        original = f"{CLIENT_ID}\n{APP_NAME}\n"
        result, path = self.run_overlay(original)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(path.read_text(encoding="utf-8"), f"{LOCAL_CLIENT_ID}\n{LOCAL_APP_NAME}\n")

    def test_missing_anchor_fails_without_partial_write(self):
        original = f"{CLIENT_ID}\ngithubAppName: \"renamed-upstream-app\"\n"
        result, path = self.run_overlay(original)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_duplicate_anchor_fails_closed(self):
        original = f"{CLIENT_ID}\n{CLIENT_ID}\n{APP_NAME}\n"
        result, path = self.run_overlay(original)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(path.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
