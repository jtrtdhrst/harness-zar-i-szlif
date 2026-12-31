"""Owner-local regressions for native GitHub Actions image workflow path selection."""
import fnmatch
import json
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
WF = ROOT / ".github" / "workflows"


def load(name):
    return yaml.safe_load((WF / name).read_text(encoding="utf-8"))


def on_section(data):
    return data.get("on") or data.get(True) or {}


class ImageWorkflowPathTests(unittest.TestCase):
    def test_main_push_publishes_hindsight_and_shared_recipe_only(self):
        data = load("mcp-images-ghcr.yml")
        push = on_section(data)["push"]
        self.assertEqual(push["branches"], ["main"])
        paths = push["paths"]
        self.assertEqual(paths, ["mcp/hindsight-mcp/**",
                                 ".github/workflows/mcp-images-build.yml"])
        for changed in ("mcp/hindsight-mcp/Dockerfile", "mcp/hindsight-mcp/server.py",
                        ".github/workflows/mcp-images-build.yml"):
            self.assertTrue(any(fnmatch.fnmatchcase(changed, pattern) for pattern in paths))
        for unrelated in ("mcp/comfy-mcp/Dockerfile", "mcp/mantic-mcp/Dockerfile",
                          "mcp/plasmic-mcp/Dockerfile", "mcp/supabase-mcp/Dockerfile",
                          "mcp/opik-mcp/backend/Dockerfile", "scripts/removed.py",
                          ".github/workflows/mcp-images-ghcr.yml", "docs/README.md"):
            self.assertFalse(any(fnmatch.fnmatchcase(unrelated, pattern) for pattern in paths))

    def test_dispatch_checkout_precedes_sha_check_and_reads_catalog(self):
        data = load("mcp-images-ghcr.yml")
        steps = data["jobs"]["select"]["steps"]
        self.assertTrue(steps[0]["uses"].startswith("actions/checkout@"))
        run_text = "\n".join(str(step.get("run", "")) for step in steps[1:])
        self.assertIn("git", run_text)
        self.assertIn("rev-parse", run_text)
        self.assertIn("ops/service-build-roots.json", run_text)
        self.assertIn("workflow_dispatch", on_section(data))
        self.assertIn("hindsight-mcp", on_section(data)["workflow_dispatch"]["inputs"]["service"]["options"])
        self.assertEqual(data["jobs"]["build-and-push"]["uses"], "./.github/workflows/mcp-images-build.yml")
        recipe = load("mcp-images-build.yml")
        self.assertIn("workflow_call", on_section(recipe))
        self.assertIn("build-and-push", recipe["jobs"])

    def test_fixed_pr_build_workflows_use_native_path_filters(self):
        expected = {
            "hindsight-mcp": ("mcp/hindsight-mcp/Dockerfile", "mcp/hindsight-mcp"),
            "mantic-mcp": ("mcp/mantic-mcp/Dockerfile.http", "mcp/mantic-mcp"),
            "plasmic-mcp": ("mcp/plasmic-mcp/Dockerfile", "mcp/plasmic-mcp"),
            "supabase-mcp": ("mcp/supabase-mcp/Dockerfile", "mcp/supabase-mcp"),
            "comfy-mcp": ("mcp/comfy-mcp/Dockerfile", "mcp/comfy-mcp"),
            "opik-mcp": ("mcp/opik-mcp/backend/Dockerfile", "mcp/opik-mcp"),
        }
        for service, (dockerfile, context) in expected.items():
            with self.subTest(service=service):
                data = load("pr-build-" + service + ".yml")
                paths = on_section(data)["pull_request"]["paths"]
                self.assertIn("mcp/" + service + "/**", paths)
                self.assertIn("ops/service-build-roots.json", paths)
                self.assertIn(".github/workflows/mcp-images-build.yml", paths)
                self.assertNotIn(".github/workflows/mcp-images-ghcr.yml", paths)
                run_text = "\n".join(
                    str(step.get("run", ""))
                    for step in data["jobs"]["build"]["steps"])
                self.assertIn("--file " + dockerfile, run_text)
                self.assertIn(" " + context + "\n", run_text + "\n")
        for name, service in (("native-coolify-health-ci.yml", "emailens-mcp"),
                              ("playwright-mcp-ci.yml", "playwright-mcp")):
            paths = on_section(load(name))["pull_request"]["paths"]
            self.assertIn(".github/workflows/mcp-images-build.yml", paths)

    def test_unregistered_mcp_root_guard_is_native_and_fail_closed(self):
        data = load("mcp-unregistered-root-guard.yml")
        paths = on_section(data)["pull_request"]["paths"]
        self.assertEqual(paths[0], "mcp/**")
        self.assertIn("!mcp/README.md", paths)
        catalog = json.loads((ROOT / "ops" / "service-build-roots.json").read_text(encoding="utf-8"))
        for row in catalog["resources"]:
            root = row.get("source_root")
            if isinstance(root, str) and root.startswith("mcp/") and root.count("/") == 1:
                self.assertIn("!" + root + "/**", paths)
        self.assertIn("!mcp/harness-scoped-mcp/**", paths)
        run_text = "".join(str(step.get("run", "")) for step in data["jobs"]["reject-unregistered-root"]["steps"])
        self.assertIn("exit 1", run_text)

    def test_required_check_names_and_pr_baseline_regressions_are_preserved(self):
        data = load("pr-merge-gate.yml")
        jobs = data["jobs"]
        self.assertEqual(jobs["checkout-verification"]["name"], "Verify GitHub PR and main checkout")
        self.assertEqual(jobs["pr-baseline"]["name"], "PR baseline")
        names = [step.get("name") for step in jobs["pr-baseline"]["steps"]]
        self.assertIn("Validate owner-local HOLD and rollback contract regressions", names)
        run_text = "\n".join(str(step.get("run", "")) for step in jobs["pr-baseline"]["steps"])
        self.assertIn("ops/caddy", run_text)
        self.assertIn("test_mautic_sablier_route.py", run_text)
        self.assertIn("git diff --name-only -z", run_text)


if __name__ == "__main__":
    unittest.main()
