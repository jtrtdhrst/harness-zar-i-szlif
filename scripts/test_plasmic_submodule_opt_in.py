"""Regression: the Plasmic upstream submodule is opt-in during Git checkout.

Coolify 4.7.5 clones a Git application with ``--recurse-submodules`` when its
per-application ``is_git_submodules_enabled`` setting is true (the database
default), then runs ``git submodule update --init --recursive``. The Plasmic
upstream is unrelated to every other Harness application, so the repository
default must skip it while ``apps/plasmic/bootstrap-source.sh`` still checks out
the exact pinned commit when it builds Plasmic.
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GITMODULES = ROOT / ".gitmodules"
BOOTSTRAP = ROOT / "apps" / "plasmic" / "bootstrap-source.sh"
SUBMODULE = "plasmic-upstream"
SUBMODULE_PATH = "apps/plasmic/upstream"


def git(*args, cwd=None):
    env = dict(
        os.environ,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_AUTHOR_NAME="Test",
        GIT_AUTHOR_EMAIL="test@example.invalid",
        GIT_COMMITTER_NAME="Test",
        GIT_COMMITTER_EMAIL="test@example.invalid",
    )
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True,
        capture_output=True, text=True,
    )


class PlasmicSubmoduleOptInTests(unittest.TestCase):
    def test_repository_default_skips_the_submodule(self):
        update = git(
            "config", "--file", str(GITMODULES), "--get",
            f"submodule.{SUBMODULE}.update",
        ).stdout.strip()
        self.assertEqual(update, "none")
        path = git(
            "config", "--file", str(GITMODULES), "--get",
            f"submodule.{SUBMODULE}.path",
        ).stdout.strip()
        self.assertEqual(path, SUBMODULE_PATH)

    def test_bootstrap_explicitly_opts_in(self):
        source = BOOTSTRAP.read_text(encoding="utf-8")
        self.assertIn(
            "submodule update --init --checkout -- plasmic/upstream", source)

    def test_coolify_clone_skips_and_bootstrap_can_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            upstream = base / "upstream"
            upstream.mkdir()
            git("init", "-q", cwd=upstream)
            (upstream / "payload.txt").write_text("payload\n", encoding="utf-8")
            git("add", "payload.txt", cwd=upstream)
            git("commit", "-qm", "upstream", cwd=upstream)
            sha = git("rev-parse", "HEAD", cwd=upstream).stdout.strip()

            gitmodules = GITMODULES.read_text(encoding="utf-8").replace(
                "https://github.com/plasmicapp/plasmic.git", str(upstream))
            superproject = base / "super"
            superproject.mkdir()
            git("init", "-q", cwd=superproject)
            (superproject / ".gitmodules").write_text(
                gitmodules, encoding="utf-8")
            git(
                "update-index", "--add", "--cacheinfo",
                f"160000,{sha},{SUBMODULE_PATH}", cwd=superproject,
            )
            git("add", ".gitmodules", cwd=superproject)
            git("commit", "-qm", "super", cwd=superproject)

            def clone(name):
                target = base / name
                git(
                    "-c", "protocol.file.allow=always", "clone",
                    "--recurse-submodules", str(superproject), str(target),
                )
                return target

            def submodule(target):
                return target / SUBMODULE_PATH

            def populated(target):
                return (submodule(target) / "payload.txt").is_file()

            # Coolify's recursive clone and its second update command skip it.
            skipped = clone("skipped")
            self.assertFalse(populated(skipped))
            git("-c", "protocol.file.allow=always",
                "submodule", "sync", cwd=skipped)
            git("-c", "protocol.file.allow=always",
                "submodule", "update", "--init", "--recursive", cwd=skipped)
            self.assertFalse(populated(skipped))

            # The Plasmic bootstrap runs from apps/ with the relative path and
            # an explicit --checkout; it still fetches the pinned commit.
            git(
                "-c", "protocol.file.allow=always", "submodule", "update",
                "--init", "--checkout", "--", "plasmic/upstream",
                cwd=skipped / "apps",
            )
            self.assertTrue(populated(skipped))
            self.assertEqual(
                git("rev-parse", "HEAD", cwd=submodule(skipped)).stdout.strip(),
                sha,
            )

            # Negative control: the same fixture fetches when the skip is
            # removed, so the assertions above detect the real failure.
            control = clone("control")
            self.assertFalse(populated(control))
            git("config", f"submodule.{SUBMODULE}.update", "checkout",
                cwd=control)
            git("-c", "protocol.file.allow=always",
                "submodule", "update", "--init", "--recursive", cwd=control)
            self.assertTrue(populated(control))


if __name__ == "__main__":
    unittest.main()
