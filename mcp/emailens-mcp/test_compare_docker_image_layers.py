"""Regression tests for Docker image config and layer diagnostics."""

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


def write_image_archive(
    path: Path, content: bytes, config=None, pretty_config=False
) -> None:
    layer = io.BytesIO()
    with tarfile.open(fileobj=layer, mode="w") as archive:
        info = tarfile.TarInfo("var/lib/dpkg/status")
        info.size = len(content)
        info.mtime = 0
        archive.addfile(info, io.BytesIO(content))

    layer_bytes = layer.getvalue()
    image_config = {
        "architecture": "amd64",
        "os": "linux",
        "created": "1970-01-01T00:00:00Z",
        "config": {"Env": ["PATH=/usr/bin"]},
        "rootfs": {"type": "layers", "diff_ids": ["sha256:test"]},
        "history": [],
    }
    if config is not None:
        image_config.update(config)
    manifest = json.dumps([{
        "Config": "config.json",
        "RepoTags": ["test:local"],
        "Layers": ["layer/layer.tar"],
    }]).encode()
    config_data = json.dumps(
        image_config, indent=2 if pretty_config else None
    ).encode()
    with tarfile.open(path, mode="w") as archive:
        files = (
            ("manifest.json", manifest),
            ("config.json", config_data),
            ("layer/layer.tar", layer_bytes),
        )
        for name, data in files:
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

    def test_reports_image_config_delta_when_rootfs_layers_match(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            first, second = Path(temp_dir) / "first.tar", Path(temp_dir) / "second.tar"
            write_image_archive(
                first,
                b"same layer\n",
                {
                    "created": "1970-01-01T00:00:00Z",
                    "config": {"Env": ["PRIVATE_VALUE_FIRST"]},
                },
            )
            write_image_archive(
                second,
                b"same layer\n",
                {
                    "created": "1970-01-01T00:00:01Z",
                    "config": {"Env": ["PRIVATE_VALUE_SECOND"]},
                },
            )

            result = self.compare_archives(first, second)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Image config differs in 2 field", result.stdout)
        self.assertIn("$.created", result.stdout)
        self.assertIn("1970-01-01T00:00:00Z", result.stdout)
        self.assertIn("1970-01-01T00:00:01Z", result.stdout)
        self.assertIn("$.config.Env[0]: <redacted> -> <redacted>", result.stdout)
        self.assertNotIn("PRIVATE_VALUE", result.stdout)

    def test_reports_raw_config_delta_when_fields_and_layers_match(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            first, second = Path(temp_dir) / "first.tar", Path(temp_dir) / "second.tar"
            write_image_archive(first, b"same layer\n")
            write_image_archive(second, b"same layer\n", pretty_config=True)

            result = self.compare_archives(first, second)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Image config raw bytes differ", result.stdout)
        self.assertIn("parsed fields are identical", result.stdout)
        self.assertIn("first differing byte", result.stdout)

    def test_repeat_build_script_disables_run_specific_provenance_attestations(self):
        script = (ROOT / "mcp/emailens-mcp/test-reproducible-build.sh").read_text()
        self.assertIn("--provenance=false", script)

    def test_repeat_build_script_asserts_the_built_source_revision(self):
        script = (ROOT / "mcp/emailens-mcp/test-reproducible-build.sh").read_text()
        self.assertIn('org.opencontainers.image.revision', script)
        self.assertIn('"$actual_revision" != "$SOURCE_SHA"', script)
        self.assertGreater(
            script.index("actual_revision="), script.index("docker buildx build")
        )
        self.assertLess(
            script.index("actual_revision="), script.index("expected_id=$actual_id")
        )
        # The assertion must print only the revision, never the full label set.
        self.assertNotIn("json .Config.Labels", script)

    def test_owned_build_inputs_are_digest_pinned_and_lockfile_complete(self):
        for service in ("emailens-mcp", "ubuntu-mcp"):
            with self.subTest(service=service):
                dockerfile = (ROOT / "mcp" / service / "Dockerfile").read_text()
                self.assertRegex(
                    dockerfile, r"(?m)^FROM node:\S+@sha256:[0-9a-f]{64}$"
                )
                self.assertRegex(
                    dockerfile,
                    r"snapshot\.debian\.org/archive/debian/\d{8}T\d{6}Z trixie main",
                )
                self.assertIn(
                    "rm -f /etc/apt/sources.list "
                    "/etc/apt/sources.list.d/debian.sources",
                    dockerfile,
                )
                self.assertNotIn("deb.debian.org", dockerfile)
                package = json.loads(
                    (ROOT / "mcp" / service / "package.json").read_text()
                )
                for name, version in package["dependencies"].items():
                    self.assertRegex(version, r"^\d+\.\d+\.\d+$", name)
                lock = json.loads(
                    (ROOT / "mcp" / service / "package-lock.json").read_text()
                )
                self.assertEqual(lock["lockfileVersion"], 3)
                for name, entry in lock["packages"].items():
                    if not name or entry.get("link"):
                        continue
                    self.assertIn("resolved", entry, name)
                    self.assertIn("integrity", entry, name)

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
