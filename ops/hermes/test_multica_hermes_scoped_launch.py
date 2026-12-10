"""Regression suite for the native COO-only Hermes secret-scope launcher."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location(
    "scoped_hermes", Path(__file__).with_name("multica_hermes_scoped_launch.py"))
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


class ScopeBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / mod.COO_AGENT_ID
        self.root.mkdir()
        self.home = self.root / "h_scoped123" / "01a22488-97f3-75d5-9979-e50b636e6181"
        self.home.mkdir(parents=True)
        (self.home / ".env").write_text(
            "HERMES_HOME=/tmp/task\nGATEWAY_MULTIPLEX_PROFILES=false\n")
        (self.home / ".env").chmod(0o600)
        self.env = {
            "MULTICA_AGENT_ID": mod.COO_AGENT_ID,
            "MULTICA_TASK_ID": "test-run-123",
            "HERMES_HOME": str(self.home),
        }
        self.env.update({
            k: "syntheticvalue" + str(i) + "EXTRAchars"
            for i, k in enumerate(mod.COO_SECRET_KEYS)
        })

    def test_authorized_scope_permissions_and_idempotence(self):
        self.assertEqual("coo_profile_credentials_scoped",
                         mod.hydrate_scope(self.env, root=self.root))
        p = self.home / ".env"
        self.assertEqual(0o600, p.stat().st_mode & 0o777)
        first = p.read_text()
        self.assertIn("GATEWAY_MULTIPLEX_PROFILES=false", first)
        self.assertEqual(3, sum(x.startswith("COOLIFY_MCP_") for x in first.splitlines()))
        self.assertEqual("coo_profile_credentials_scoped",
                         mod.hydrate_scope(self.env, root=self.root))
        self.assertEqual(first, p.read_text())

    def test_non_coo_passthrough(self):
        self.env["MULTICA_AGENT_ID"] = "3a54e0b4-6526-4de5-a1fd-e66e205cb3b4"
        initial = (self.home / ".env").read_text()
        self.assertEqual("non_coo_passthrough", mod.hydrate_scope(self.env, root=self.root))
        self.assertEqual(initial, (self.home / ".env").read_text())

    def test_cross_agent_path_refused(self):
        self.env["HERMES_HOME"] = str(Path(self.temp.name) / "foreign" / "other" / "issue")
        with self.assertRaises(mod.ScopePreparationError):
            mod.hydrate_scope(self.env, root=self.root)

    def test_symlink_home_and_dotenv_refused(self):
        redirect = self.root / "h_elsewhere"
        redirect.symlink_to(self.home.parent, target_is_directory=True)
        self.env["HERMES_HOME"] = str(redirect / self.home.name)
        with self.assertRaises(mod.ScopePreparationError):
            mod.hydrate_scope(self.env, root=self.root)
        self.env["HERMES_HOME"] = str(self.home)
        (self.home / ".env").unlink()
        outside = Path(self.temp.name) / "outside"
        outside.write_text("secrets_do_not_belong_here\n")
        (self.home / ".env").symlink_to(outside)
        with self.assertRaises(mod.ScopePreparationError):
            mod.hydrate_scope(self.env, root=self.root)
        self.assertEqual("secrets_do_not_belong_here\n", outside.read_text())

    def test_missing_secret_clears_prior_credential(self):
        mod.hydrate_scope(self.env, root=self.root)
        self.env.pop("COOLIFY_MCP_AGENT_TOKEN")
        self.assertEqual("coo_profile_credentials_incomplete",
                         mod.hydrate_scope(self.env, root=self.root))
        self.assertNotIn("COOLIFY_MCP_AGENT_TOKEN=", (self.home / ".env").read_text())

    def test_invalid_secret_rejected_without_mutation(self):
        initial = (self.home / ".env").read_text()
        self.env["COOLIFY_MCP_AGENT_TOKEN"] = "oops\nINJECT=1"
        with self.assertRaises(mod.ScopePreparationError):
            mod.hydrate_scope(self.env, root=self.root)
        self.assertEqual(initial, (self.home / ".env").read_text())

    def test_world_readable_dotenv_refused(self):
        (self.home / ".env").chmod(0o644)
        with self.assertRaises(mod.ScopePreparationError):
            mod.hydrate_scope(self.env, root=self.root)


if __name__ == "__main__":
    unittest.main()
