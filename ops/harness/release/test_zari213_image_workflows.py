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

    def test_dispatch_checkout_selects_catalog_roots_without_inline_python(self):
        data = load("mcp-images-ghcr.yml")
        steps = data["jobs"]["select"]["steps"]
        self.assertTrue(steps[0]["uses"].startswith("actions/checkout@"))
        run_text = "\n".join(str(step.get("run", "")) for step in steps[1:])
        self.assertNotIn("python3", run_text)
        self.assertIn("ops/service-build-roots.json", run_text)
        self.assertIn("jq", run_text)
        self.assertIn("workflow_dispatch", on_section(data))
        self.assertIn("hindsight-mcp", on_section(data)["workflow_dispatch"]["inputs"]["service"]["options"])
        self.assertEqual(data["jobs"]["build-and-push"]["uses"], "./.github/workflows/mcp-images-build.yml")
        recipe = load("mcp-images-build.yml")
        self.assertIn("workflow_call", on_section(recipe))
        self.assertIn("build-and-push", recipe["jobs"])

    def test_required_baseline_depends_on_missing_active_builds_and_propagates_failure(self):
        data = load("pr-merge-gate.yml")
        jobs = data["jobs"]
        self.assertEqual(jobs["checkout-verification"]["name"], "Verify GitHub PR and main checkout")
        self.assertEqual(jobs["pr-baseline"]["name"], "PR baseline")
        expected_services = ("comfy-mcp", "hindsight-mcp", "mantic-mcp",
                             "multica-mcp", "opik-mcp", "plasmic-mcp", "supabase-mcp")
        needs = jobs["pr-baseline"]["needs"]
        for service in expected_services:
            job_id = "build-" + service
            self.assertIn(job_id, needs)
            self.assertEqual(jobs[job_id]["uses"], "./.github/workflows/pr-build-service.yml")
            self.assertEqual(jobs[job_id]["with"]["service"], service)
        self.assertIn("always()", jobs["pr-baseline"]["if"])
        steps = jobs["pr-baseline"]["steps"]
        propagation = next(step for step in steps
                           if step.get("name") == "Propagate required native build job failures")
        self.assertIn("needs.*.result", propagation["if"])
        self.assertIn("exit 1", propagation["run"])
        names = [step.get("name") for step in steps]
        self.assertIn("Validate owner-local HOLD and rollback contract regressions", names)
        run_text = "\n".join(str(step.get("run", "")) for step in steps)
        self.assertIn("ops/caddy", run_text)
        self.assertIn("test_mautic_sablier_route.py", run_text)
        self.assertIn("git diff --name-only -z", run_text)
        self.assertIn("unregistered MCP source path", run_text)
        for service in expected_services + ("emailens-mcp", "playwright-mcp", "ubuntu-mcp", "hermes-gateway"):
            self.assertFalse((WF / ("pr-build-" + service + ".yml")).exists())

    def test_full_active_catalog_is_covered_without_duplicate_pr_builds(self):
        catalog = json.loads((ROOT / "ops" / "service-build-roots.json").read_text(encoding="utf-8"))
        active = {row["id"] for row in catalog["resources"]
                  if row.get("source_build_ready") is True}
        data = load("pr-merge-gate.yml")
        required_jobs = {job["with"]["service"] for name, job in data["jobs"].items()
                         if name.startswith("build-") and "with" in job}
        existing = {
            "github-ops-mcp": ("github-ops-mcp-ci.yml", "mcp/github-mcp"),
            "coolify-mcp": ("coolify-mcp-ci.yml", "mcp/coolify-mcp"),
            "emailens-mcp": ("native-coolify-health-ci.yml", "mcp/emailens-mcp"),
            "ubuntu-mcp": ("native-coolify-health-ci.yml", "mcp/ubuntu-mcp"),
            "playwright-mcp": ("playwright-mcp-ci.yml", "mcp/playwright-mcp"),
            "hermes-gateway": ("owned-runtime-images-ghcr.yml", "integrations/hermes-paperclip/gateway"),
        }
        self.assertFalse(required_jobs & set(existing))
        self.assertEqual(required_jobs | set(existing), active)
        for service, (workflow, root) in existing.items():
            paths = on_section(load(workflow))["pull_request"]["paths"]
            self.assertIn(root + "/**", paths, service)

    def test_service_build_workflow_compares_mapping_and_shared_recipe(self):
        data = load("pr-build-service.yml")
        self.assertIn("workflow_call", on_section(data))
        inputs = on_section(data)["workflow_call"]["inputs"]
        for name in ("service", "shared", "shared_recipe_file"):
            self.assertIn(name, inputs)
        self.assertIn("build", data["jobs"])
        self.assertEqual(data["jobs"]["build"]["if"], "needs.check.outputs.build == 'true'")
        run_text = "\n".join(
            str(step.get("run", ""))
            for job in data["jobs"].values() for step in job.get("steps", []))
        self.assertIn("ops/service-build-roots.json", run_text)
        self.assertIn("git show HEAD^1:ops/service-build-roots.json", run_text)
        self.assertIn("source_build_ready", run_text)
        self.assertIn("missing_registered_build_context", run_text)
        self.assertIn("git diff --name-only --no-renames HEAD^1 HEAD -- \"$root\"", run_text)
        self.assertIn("git diff --name-only HEAD^1 HEAD -- \"$RECIPE_FILE\"", run_text)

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


if __name__ == "__main__":
    unittest.main()
