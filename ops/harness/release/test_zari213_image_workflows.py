"""Owner-local regressions for native GitHub Actions image workflow path selection."""
import fnmatch
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
WF = ROOT / ".github" / "workflows"

BASE_RECIPE = """name: Recipe
on:
  workflow_call:
    inputs:
      matrix:
        required: true
        type: string
permissions:
  contents: read
jobs:
  build-and-push:
    runs-on: ubuntu-latest
    steps:
      - run: echo base
"""

METADATA_RECIPE = """# Metadata-only change: comments and top-level metadata must not rebuild.
name: Recipe metadata changed
run-name: Metadata only
on:
  workflow_call:
    inputs:
      matrix:
        description: Metadata description changed
        required: true
        type: string
permissions:
  contents: read
jobs:
  build-and-push:
    # Comment inside the job does not alter executable recipe semantics.
    runs-on: ubuntu-latest
    steps:
      - run: echo base
"""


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
        run_text = " ".join(str(step.get("run", "")) for step in steps[1:])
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
        run_text = " ".join(str(step.get("run", "")) for step in steps)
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
        for name in ("service", "shared", "shared_recipe_file", "shared_recipe_job"):
            self.assertIn(name, inputs)
        self.assertIn("build", data["jobs"])
        self.assertEqual(data["jobs"]["build"]["if"], "needs.check.outputs.build == 'true'")
        run_text = " ".join(
            str(step.get("run", ""))
            for job in data["jobs"].values() for step in job.get("steps", []))
        self.assertIn("ops/service-build-roots.json", run_text)
        self.assertIn("git show HEAD^1:ops/service-build-roots.json", run_text)
        self.assertIn("source_build_ready", run_text)
        self.assertIn("missing_registered_build_context", run_text)
        self.assertIn('git diff --name-only --no-renames HEAD^1 HEAD -- "$root"', run_text)
        self.assertIn('git diff --name-only HEAD^1 HEAD -- "$RECIPE_FILE"', run_text)
        self.assertIn("yaml.safe_load", run_text)
        self.assertIn("shared_recipe_job", inputs)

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


class SharedRecipeSelectionFixtureTests(unittest.TestCase):
    def git(self, repo, *args):
        subprocess.run(["git", *args], cwd=str(repo), check=True,
                       capture_output=True, text=True)

    def run_selector(self, repo, service="hindsight-mcp", shared="mcp",
                     recipe_file=".github/workflows/mcp-images-build.yml",
                     recipe_job="build-and-push", event="pull_request"):
        output = repo / "github-output.txt"
        output.write_text("", encoding="utf-8")
        runner_temp = repo / "runner-temp"
        runner_temp.mkdir(exist_ok=True)
        environment = os.environ.copy()
        environment.update({
            "GITHUB_REPOSITORY": "jtrtdhrst/harness-zar-i-szlif",
            "GITHUB_EVENT_NAME": event,
            "SERVICE": service,
            "SHARED": shared,
            "RECIPE_FILE": recipe_file,
            "RECIPE_JOB": recipe_job,
            "RUNNER_TEMP": str(runner_temp),
            "GITHUB_OUTPUT": str(output),
        })
        workflow = load("pr-build-service.yml")
        step = next(item for item in workflow["jobs"]["check"]["steps"]
                    if item.get("id") == "check")
        completed = subprocess.run(
            ["bash", "-c", step["run"]],
            cwd=str(repo),
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        outputs = {}
        for line in output.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                outputs[key] = value
        return completed, outputs

    def test_metadata_only_recipe_change_skips_but_real_recipe_change_builds(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            self.git(repo, "init", "-q")
            self.git(repo, "config", "user.email", "fixture@example.invalid")
            self.git(repo, "config", "user.name", "Fixture")
            catalog = {
                "resources": [
                    {
                        "id": "hindsight-mcp",
                        "source_root": "mcp/hindsight-mcp",
                        "build_dockerfile": "mcp/hindsight-mcp/Dockerfile",
                        "source_build_ready": True,
                    }
                ]
            }
            (repo / "ops").mkdir()
            (repo / "mcp" / "hindsight-mcp").mkdir(parents=True)
            (repo / ".github" / "workflows").mkdir(parents=True)
            (repo / "ops" / "service-build-roots.json").write_text(
                json.dumps(catalog), encoding="utf-8")
            (repo / "mcp" / "hindsight-mcp" / "Dockerfile").write_text(
                "FROM scratch", encoding="utf-8")
            recipe_path = repo / ".github" / "workflows" / "mcp-images-build.yml"
            recipe_path.write_text(BASE_RECIPE, encoding="utf-8")
            self.git(repo, "add", "-A")
            self.git(repo, "commit", "-q", "-m", "base")
            recipe_path.write_text(METADATA_RECIPE, encoding="utf-8")
            self.git(repo, "add", "-A")
            self.git(repo, "commit", "-q", "-m", "metadata only")
            completed, outputs = self.run_selector(repo)
            self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
            self.assertEqual(outputs.get("build"), "false")
            recipe_path.write_text(
                METADATA_RECIPE.replace("echo base", "echo changed"),
                encoding="utf-8")
            self.git(repo, "add", "-A")
            self.git(repo, "commit", "-q", "-m", "real recipe change")
            completed, outputs = self.run_selector(repo)
            self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
            self.assertEqual(outputs.get("build"), "true")

    def test_selected_real_recipe_change_failure_propagates_to_required_baseline(self):
        gate = load("pr-merge-gate.yml")
        jobs = gate["jobs"]
        baseline = jobs["pr-baseline"]
        self.assertEqual(baseline["name"], "PR baseline")
        self.assertIn("build-hindsight-mcp", baseline["needs"])
        self.assertEqual(jobs["build-hindsight-mcp"]["uses"],
                         "./.github/workflows/pr-build-service.yml")
        self.assertEqual(jobs["build-hindsight-mcp"]["with"]["service"], "hindsight-mcp")
        self.assertEqual(jobs["build-hindsight-mcp"]["with"]["shared_recipe_file"],
                         ".github/workflows/mcp-images-build.yml")
        service = load("pr-build-service.yml")
        self.assertEqual(service["jobs"]["build"]["if"],
                         "needs.check.outputs.build == 'true'")
        propagation = next(step for step in baseline["steps"]
                           if step.get("name") == "Propagate required native build job failures")
        self.assertIn("contains(needs.*.result, 'failure')", propagation["if"])
        self.assertIn("contains(needs.*.result, 'cancelled')", propagation["if"])
        self.assertIn("exit 1", propagation["run"])


if __name__ == "__main__":
    unittest.main()
