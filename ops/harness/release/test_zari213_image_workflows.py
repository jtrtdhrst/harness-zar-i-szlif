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

    def test_required_baseline_depends_on_all_active_build_owners_and_propagates_failure(self):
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
        caller_jobs = {
            "ci-github-ops-mcp": "./.github/workflows/github-ops-mcp-ci.yml",
            "ci-coolify-mcp": "./.github/workflows/coolify-mcp-ci.yml",
            "ci-native-coolify-health": "./.github/workflows/native-coolify-health-ci.yml",
            "ci-playwright-mcp": "./.github/workflows/playwright-mcp-ci.yml",
            "ci-owned-runtime": "./.github/workflows/owned-runtime-images-ghcr.yml",
        }
        for job_id, uses in caller_jobs.items():
            self.assertIn(job_id, needs)
            self.assertEqual(jobs[job_id]["uses"], uses)
            self.assertIn("pull_request", jobs[job_id]["if"])
            self.assertIn("pull_request_review", jobs[job_id]["if"])
        self.assertIn("always()", jobs["pr-baseline"]["if"])
        steps = jobs["pr-baseline"]["steps"]
        propagation = next(step for step in steps
                           if step.get("name") == "Propagate required native build job failures")
        self.assertIn("needs.*.result", propagation["if"])
        self.assertIn("contains(needs.*.result, 'failure')", propagation["if"])
        self.assertIn("contains(needs.*.result, 'cancelled')", propagation["if"])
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
        jobs = data["jobs"]
        direct_jobs = {name: job for name, job in jobs.items()
                       if name.startswith("build-") and job.get("uses") == "./.github/workflows/pr-build-service.yml"}
        direct_services = {job["with"]["service"] for job in direct_jobs.values()}
        self.assertEqual(direct_services, {"comfy-mcp", "hindsight-mcp", "mantic-mcp",
                                           "multica-mcp", "opik-mcp", "plasmic-mcp", "supabase-mcp"})
        shared_recipe_services = {"comfy-mcp", "emailens-mcp", "mantic-mcp", "plasmic-mcp",
                                  "playwright-mcp", "opik-mcp", "hindsight-mcp",
                                  "supabase-mcp", "ubuntu-mcp"}
        for job in direct_jobs.values():
            service = job["with"]["service"]
            if service in shared_recipe_services:
                self.assertEqual(job["with"].get("shared_recipe_file"),
                                 ".github/workflows/mcp-images-build.yml")
            else:
                self.assertNotIn("shared_recipe_file", job["with"])
        existing = {
            "github-ops-mcp-ci.yml": ("ci-github-ops-mcp", {"github-ops-mcp"}),
            "coolify-mcp-ci.yml": ("ci-coolify-mcp", {"coolify-mcp"}),
            "native-coolify-health-ci.yml": ("ci-native-coolify-health", {"emailens-mcp", "ubuntu-mcp"}),
            "playwright-mcp-ci.yml": ("ci-playwright-mcp", {"playwright-mcp"}),
            "owned-runtime-images-ghcr.yml": ("ci-owned-runtime", {"hermes-gateway", "multica-mcp"}),
        }
        gate_needs = jobs["pr-baseline"]["needs"]
        for workflow, (job_id, expected_checks) in existing.items():
            self.assertIn(job_id, gate_needs)
            self.assertEqual(jobs[job_id]["uses"], "./.github/workflows/" + workflow)
            workflow_data = load(workflow)
            triggers = on_section(workflow_data)
            self.assertIn("workflow_call", triggers)
            self.assertNotIn("pull_request", triggers)
            check_jobs = [job for job in workflow_data["jobs"].values()
                          if job.get("uses") == "./.github/workflows/pr-check-service.yml"]
            self.assertEqual({job["with"]["service"] for job in check_jobs}, expected_checks)
            for job in check_jobs:
                service = job["with"]["service"]
                if service in shared_recipe_services:
                    self.assertEqual(job["with"].get("shared_recipe_file"),
                                     ".github/workflows/mcp-images-build.yml")
                    self.assertEqual(job["with"].get("shared_recipe_job"), "build-and-push")
                else:
                    self.assertNotIn("shared_recipe_file", job["with"])
        gated = {
            "github-ops-mcp-ci.yml": ("verify",),
            "coolify-mcp-ci.yml": ("verify",),
            "native-coolify-health-ci.yml": ("emailens-health", "ubuntu-health"),
            "playwright-mcp-ci.yml": ("fixture-tests", "docker-browser-smoke"),
            "owned-runtime-images-ghcr.yml": ("hermes-regressions", "multica-regressions"),
        }
        for workflow, job_names in gated.items():
            workflow_data = load(workflow)
            for job_name in job_names:
                job = workflow_data["jobs"][job_name]
                self.assertTrue(str(job.get("needs", "")).startswith("check"))
                self.assertIn("outputs.build == 'true'", job.get("if", ""))
        build_owners = direct_services | {"github-ops-mcp", "coolify-mcp", "emailens-mcp",
                                         "ubuntu-mcp", "playwright-mcp", "hermes-gateway"}
        self.assertEqual(build_owners, active)
        self.assertFalse(direct_services & {"github-ops-mcp", "coolify-mcp", "emailens-mcp",
                                           "ubuntu-mcp", "playwright-mcp", "hermes-gateway"})
        owned = load("owned-runtime-images-ghcr.yml")
        multica_steps = " ".join(str(step.get("run", ""))
                                 for step in owned["jobs"]["multica-regressions"]["steps"])
        self.assertNotIn("docker build", multica_steps)
        self.assertIn("npm --prefix mcp/multica-mcp test", multica_steps)

    def test_service_build_workflow_uses_standard_git_and_shared_recipe_semantics(self):
        data = load("pr-build-service.yml")
        self.assertIn("workflow_call", on_section(data))
        inputs = on_section(data)["workflow_call"]["inputs"]
        for name in ("service", "shared", "shared_recipe_file", "shared_recipe_job"):
            self.assertIn(name, inputs)
        self.assertEqual(data["jobs"]["check"]["uses"], "./.github/workflows/pr-check-service.yml")
        self.assertEqual(data["jobs"]["build"]["if"], "needs.check.outputs.build == 'true'")
        check = load("pr-check-service.yml")
        check_inputs = on_section(check)["workflow_call"]["inputs"]
        for name in ("service", "shared", "shared_recipe_file", "shared_recipe_job", "extra_watch_paths"):
            self.assertIn(name, check_inputs)
        check_steps = check["jobs"]["check"]["steps"]
        run_text = " ".join(str(step.get("run", "")) for step in check_steps)
        self.assertIn("ops/service-build-roots.json", run_text)
        self.assertIn("git show HEAD^1:ops/service-build-roots.json", run_text)
        self.assertIn("source_build_ready", run_text)
        self.assertIn("missing_registered_build_context", run_text)
        self.assertIn('git diff --quiet --no-renames HEAD^1 HEAD -- "${paths[@]}"', run_text)
        self.assertIn("source_diff_failed", run_text)
        self.assertIn('git diff --name-only --no-renames HEAD^1 HEAD -- "$RECIPE_FILE"', run_text)
        self.assertIn("yaml.safe_load", run_text)
        self.assertIn("RECIPE_JOB", run_text)
        self.assertIn("EXTRA_WATCH_PATHS", run_text)
        self.assertTrue(any("PyYAML" in str(step) for step in check_steps))

    def test_unregistered_mcp_root_guard_is_native_and_fail_closed(self):
        self.assertFalse((WF / "mcp-unregistered-root-guard.yml").exists())
        data = load("pr-merge-gate.yml")
        steps = data["jobs"]["pr-baseline"]["steps"]
        step = next(item for item in steps
                    if item.get("name") == "Reject unregistered MCP source roots")
        run_text = str(step.get("run", ""))
        self.assertIn("--no-renames", run_text)
        self.assertIn("--diff-filter=ACMR", run_text)
        self.assertIn("git diff --name-only -z --no-renames --diff-filter=ACMR HEAD^1 HEAD -- mcp", run_text)
        self.assertIn("mcp/*)", run_text)
        self.assertIn("unregistered MCP source path: $file", run_text)
        self.assertIn("exit 1", run_text)
        catalog = json.loads((ROOT / "ops" / "service-build-roots.json").read_text(encoding="utf-8"))
        for row in catalog["resources"]:
            root = row.get("source_root")
            if isinstance(root, str) and root.startswith("mcp/") and root.count("/") == 1:
                self.assertIn(root + "/*", run_text)
        self.assertNotIn("mcp/harness-scoped-mcp/*", run_text)


class SharedRecipeSelectionFixtureTests(unittest.TestCase):
    def git(self, repo, *args):
        subprocess.run(["git", *args], cwd=str(repo), check=True,
                       capture_output=True, text=True)

    def commit(self, repo, message):
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", message)

    def new_repo(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        repo = Path(temporary.name) / "repo"
        repo.mkdir()
        return repo

    def init_repo(self, repo):
        catalog = {
            "resources": [
                {
                    "id": "hindsight-mcp",
                    "source_root": "mcp/hindsight-mcp",
                    "build_dockerfile": "mcp/hindsight-mcp/Dockerfile",
                    "source_build_ready": True,
                },
                {
                    "id": "comfy-mcp",
                    "source_root": "mcp/comfy-mcp",
                    "build_dockerfile": "mcp/comfy-mcp/Dockerfile",
                    "source_build_ready": True,
                },
            ]
        }
        (repo / "ops").mkdir()
        for root in ("mcp/hindsight-mcp", "mcp/comfy-mcp"):
            (repo / root).mkdir(parents=True)
            (repo / root / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
            (repo / root / "Dockerfile.alt").write_text("FROM scratch\n", encoding="utf-8")
            (repo / root / "server.py").write_text("print(1)\n", encoding="utf-8")
        (repo / ".github" / "workflows").mkdir(parents=True)
        (repo / "ops" / "service-build-roots.json").write_text(
            json.dumps(catalog), encoding="utf-8")
        (repo / "ops" / "watch.json").write_text("{}\n", encoding="utf-8")
        (repo / ".github" / "workflows" / "mcp-images-build.yml").write_text(
            BASE_RECIPE, encoding="utf-8")
        self.git(repo, "init", "-q")
        self.git(repo, "config", "user.email", "fixture@example.invalid")
        self.git(repo, "config", "user.name", "Fixture")
        self.commit(repo, "base")

    def run_selector(self, repo, service="hindsight-mcp", shared="mcp",
                     recipe_file=".github/workflows/mcp-images-build.yml",
                     recipe_job="build-and-push", extra_watch_paths="",
                     event="pull_request"):
        output = repo.parent / "github-output.txt"
        output.write_text("", encoding="utf-8")
        runner_temp = repo.parent / "runner-temp"
        runner_temp.mkdir(exist_ok=True)
        environment = os.environ.copy()
        environment.update({
            "GITHUB_REPOSITORY": "jtrtdhrst/harness-zar-i-szlif",
            "GITHUB_EVENT_NAME": event,
            "SERVICE": service,
            "SHARED": shared,
            "RECIPE_FILE": recipe_file,
            "RECIPE_JOB": recipe_job,
            "EXTRA_WATCH_PATHS": extra_watch_paths,
            "RUNNER_TEMP": str(runner_temp),
            "GITHUB_OUTPUT": str(output),
        })
        workflow = load("pr-check-service.yml")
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

    def assertBuild(self, repo, expected, **kwargs):
        completed, outputs = self.run_selector(repo, **kwargs)
        self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
        self.assertEqual(outputs.get("build"), "true" if expected else "false",
                         completed.stderr + completed.stdout)
        return outputs

    def test_metadata_only_recipe_change_skips_but_real_change_builds_only_users(self):
        repo = self.new_repo()
        self.init_repo(repo)
        recipe = repo / ".github" / "workflows" / "mcp-images-build.yml"
        recipe.write_text(METADATA_RECIPE, encoding="utf-8")
        self.commit(repo, "metadata-only recipe edit")
        self.assertBuild(repo, False)
        self.assertBuild(repo, False, service="comfy-mcp", recipe_file="")
        recipe.write_text(METADATA_RECIPE.replace("echo base", "echo changed"), encoding="utf-8")
        self.commit(repo, "real recipe edit")
        self.assertBuild(repo, True)
        self.assertBuild(repo, False, service="comfy-mcp", recipe_file="")

    def test_shared_recipe_rename_rebuilds_recipe_users(self):
        repo = self.new_repo()
        self.init_repo(repo)
        self.git(repo, "mv", ".github/workflows/mcp-images-build.yml",
                 ".github/workflows/mcp-images-build-renamed.yml")
        self.commit(repo, "rename shared recipe")
        self.assertBuild(repo, True)
        self.assertBuild(repo, False, service="comfy-mcp", recipe_file="")

    def test_unrelated_service_change_does_not_build_selected_service(self):
        repo = self.new_repo()
        self.init_repo(repo)
        (repo / "mcp" / "comfy-mcp" / "server.py").write_text("print(2)\n", encoding="utf-8")
        self.commit(repo, "comfy change")
        self.assertBuild(repo, False, service="hindsight-mcp")
        self.assertBuild(repo, True, service="comfy-mcp")

    def test_add_delete_and_rename_build_affected_service_only(self):
        repo = self.new_repo()
        self.init_repo(repo)
        target = repo / "mcp" / "hindsight-mcp"
        (target / "added.txt").write_text("add\n", encoding="utf-8")
        self.commit(repo, "add file under root")
        self.assertBuild(repo, True)
        self.assertBuild(repo, False, service="comfy-mcp")
        (target / "server.py").unlink()
        self.commit(repo, "delete file under root")
        self.assertBuild(repo, True)
        self.assertBuild(repo, False, service="comfy-mcp")
        (target / "renamed-source.txt").write_text("move\n", encoding="utf-8")
        self.commit(repo, "seed rename source")
        self.git(repo, "mv", "mcp/hindsight-mcp/renamed-source.txt",
                 "mcp/hindsight-mcp/renamed.txt")
        self.commit(repo, "rename within root")
        self.assertBuild(repo, True)
        self.git(repo, "mv", "mcp/hindsight-mcp/renamed.txt", "renamed-outside.txt")
        self.commit(repo, "rename out of root")
        self.assertBuild(repo, True)
        self.assertBuild(repo, False, service="comfy-mcp")

    def test_large_changed_path_set_builds_affected_service(self):
        repo = self.new_repo()
        self.init_repo(repo)
        generated = repo / "mcp" / "hindsight-mcp" / "generated"
        generated.mkdir()
        for index in range(20000):
            (generated / f"file-{index:05d}.txt").write_text("x\n", encoding="utf-8")
        self.commit(repo, "large changed path set")
        self.assertBuild(repo, True)
        self.assertBuild(repo, False, service="comfy-mcp")

    def test_extra_watch_path_and_mapping_changes_build_selected_service_only(self):
        repo = self.new_repo()
        self.init_repo(repo)
        (repo / "ops" / "watch.json").write_text('{"changed": true}\n', encoding="utf-8")
        self.commit(repo, "change extra watch path")
        self.assertBuild(repo, True, extra_watch_paths="ops/watch.json")
        self.assertBuild(repo, False, service="comfy-mcp", extra_watch_paths="")
        catalog_path = repo / "ops" / "service-build-roots.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        for row in catalog["resources"]:
            if row["id"] == "hindsight-mcp":
                row["build_dockerfile"] = "mcp/hindsight-mcp/Dockerfile.alt"
        catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
        self.commit(repo, "change mapping")
        outputs = self.assertBuild(repo, True)
        self.assertEqual(outputs.get("dockerfile"), "Dockerfile.alt")
        self.assertBuild(repo, False, service="comfy-mcp")

    def test_affected_coolify_failure_propagates_to_required_baseline(self):
        gate = load("pr-merge-gate.yml")
        jobs = gate["jobs"]
        baseline = jobs["pr-baseline"]
        self.assertEqual(baseline["name"], "PR baseline")
        self.assertIn("build-hindsight-mcp", baseline["needs"])
        self.assertIn("ci-coolify-mcp", baseline["needs"])
        self.assertEqual(jobs["ci-coolify-mcp"]["uses"],
                         "./.github/workflows/coolify-mcp-ci.yml")
        coolify = load("coolify-mcp-ci.yml")
        self.assertIn("workflow_call", on_section(coolify))
        self.assertNotIn("pull_request", on_section(coolify))
        verify = coolify["jobs"]["verify"]
        self.assertEqual(verify["needs"], "check")
        self.assertIn("needs.check.outputs.build == 'true'", verify["if"])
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
