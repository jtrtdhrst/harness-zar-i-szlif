#!/usr/bin/env python3
"""Static checks for the CPU-only ComfyUI candidate pin set."""

import hashlib
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "Dockerfile.comfyui"
PATCH = ROOT / "patches" / "arkcodex_image_compat.py"


class CandidatePins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = DOCKERFILE.read_text(encoding="utf-8")

    def _install_blocks(self, prefix):
        lines = self.text.splitlines()
        blocks = []
        index = 0
        while index < len(lines):
            line = lines[index]
            if line.startswith(prefix) and "--dry-run" not in line:
                block = [line[len(prefix):]]
                while lines[index].rstrip().endswith("\\"):
                    index += 1
                    block.append(lines[index])
                tokens = " ".join(block).replace("\\", " ").split()
                blocks.append([t for t in tokens if not t.startswith(("-", "http"))])
            index += 1
        return blocks

    def test_base_is_digest_pinned(self):
        self.assertRegex(
            self.text,
            r"(?m)^ARG PYTHON_BASE=python:3\.12-slim@sha256:[0-9a-f]{64}$",
        )
        self.assertIn("FROM ${PYTHON_BASE}", self.text)
        self.assertNotRegex(self.text, r"(?m)^FROM\s+python:3\.12-slim\s*$")
        self.assertNotIn(":latest", self.text)

    def test_debian_is_snapshot_pinned(self):
        self.assertRegex(self.text, r"(?m)^ARG DEBIAN_SNAPSHOT=\d{8}T\d{6}Z$")
        self.assertIn("snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}", self.text)
        self.assertIn("snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}", self.text)

    def test_comfyui_commit_is_exact_and_has_no_fallback(self):
        self.assertRegex(self.text, r"(?m)^ARG COMFYUI_COMMIT=[0-9a-f]{40}$")
        self.assertIn('git -C /app fetch --depth 1 origin "${COMFYUI_COMMIT}"', self.text)
        self.assertIn('test "$(git -C /app rev-parse HEAD)" = "${COMFYUI_COMMIT}"', self.text)
        self.assertNotIn("|| git clone", self.text)
        self.assertNotIn("--branch", self.text)

    def test_node_and_codex_are_pinned(self):
        self.assertRegex(self.text, r"(?m)^ARG NODE_VERSION=\d+\.\d+\.\d+$")
        self.assertRegex(self.text, r"(?m)^ARG NODE_SHA256=[0-9a-f]{64}$")
        self.assertIn("sha256sum -c -", self.text)
        self.assertRegex(self.text, r"(?m)^ARG CODEX_VERSION=\d+\.\d+\.\d+$")
        self.assertIn('npm install -g "@openai/codex@${CODEX_VERSION}"', self.text)
        self.assertNotIn("deb.nodesource.com", self.text)

    def test_every_pip_package_is_exact(self):
        blocks = self._install_blocks("RUN python -m pip install --no-cache-dir ")
        self.assertGreaterEqual(len(blocks), 2)
        # The last block is the main lock; a low count means only torch was checked.
        self.assertGreater(len(blocks[-1]), 50)
        for tokens in blocks:
            self.assertTrue(tokens)
            for token in tokens:
                self.assertIn("==", token, token)

    def test_patch_hash_matches_repository_file(self):
        match = re.search(r"(?m)^ARG ARKCODEX_PATCH_SHA256=([0-9a-f]{64})$", self.text)
        self.assertIsNotNone(match)
        actual = hashlib.sha256(PATCH.read_bytes()).hexdigest()
        self.assertEqual(match.group(1), actual)


if __name__ == "__main__":
    unittest.main()
