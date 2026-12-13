"""Regression tests for file-level Docker layer mismatch diagnostics."""

import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DIAGNOSTIC = ROOT / "mcp/emailens-mcp/compare-docker-image-layers.py"


def write_image_archive(path: Path, content: bytes) -> None:
    layer = io.BytesIO()
    with tarfile.open(fileobj=layer, mode="w") as archive:
        info = tarfile.TarInfo("var/lib/dpkg/status")
        info.size = len(content)
        info.mtime = 0
        archive.addfile(info, io.BytesIO(content))

    layer_bytes = layer.getvalue()
    manifest = json.dumps([{
        "Config": "config.json",
        "RepoTags": ["test:local"],
        "Layers": ["layer/layer.tar"],
    }]).encode()
    with tarfile.open(path, mode="w") as archive:
        for name, data in (("manifest.json", manifest), ("layer/layer.tar", layer_bytes)):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


class DockerImageLayerDiagnosticTests(unittest.TestCase):
    def compare_archives(self, first: Path, second: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(DIAGNOSTIC), str(first), str(second)],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_reports_the_exact_file_and_content_delta(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            first, second = Path(temp_dir) / "first.tar", Path(temp_dir) / "second.tar"
            write_image_archive(first, b"Version: 1\n")
            write_image_archive(second, b"Version: 2\n")

            result = self.compare_archives(first, second)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Layer 1: 1 changed/added/removed entries", result.stdout)
        self.assertIn("var/lib/dpkg/status", result.stdout)
        self.assertIn("content_sha256", result.stdout)

    def test_identical_layer_archives_have_no_delta_output(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            first, second = Path(temp_dir) / "first.tar", Path(temp_dir) / "second.tar"
            write_image_archive(first, b"Version: 1\n")
            write_image_archive(second, b"Version: 1\n")

            result = self.compare_archives(first, second)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_owned_dockerfiles_remove_diagnostic_nondeterministic_caches(self):
        for service in ("emailens-mcp", "ubuntu-mcp"):
            with self.subTest(service=service):
                dockerfile = (ROOT / "mcp" / service / "Dockerfile").read_text()
                self.assertIn("rm -f /var/cache/ldconfig/aux-cache", dockerfile)
                self.assertGreater(
                    dockerfile.index("rm -f /var/cache/ldconfig/aux-cache"),
                    dockerfile.index("apt-get install"),
                )
                self.assertIn("rm -rf /root/.npm /tmp/node-compile-cache", dockerfile)
                self.assertGreater(
                    dockerfile.index("/tmp/node-compile-cache"),
                    dockerfile.index("npm ci"),
                )


if __name__ == "__main__":
    unittest.main()
