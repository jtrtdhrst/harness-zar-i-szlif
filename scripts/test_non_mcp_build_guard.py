"""Regression guard: source-only directories never trigger automatic Docker image builds.

The allowlist is intentionally narrow. MCP image tests may build on PRs,
non-MCP image jobs must be manual and run on the dedicated local runner.
"""
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
AUTO_MCP_IMAGE_WORKFLOWS = {"github-ops-mcp-ci.yml", "opik-mcp-access-guard.yml"}
# Reviewed inventory: deleting a workflow must require an explicit policy update.
EXPECTED_DOCKER_BUILD_JOBS = {
    ("github-ops-mcp-ci.yml", "verify"),
    ("hermes-gateway-image.yml", "candidate-image-plugin-lsp"),
    ("native-coolify-health-ci.yml", "image-health-tools"),
    ("hermes-gateway-image.yml", "validate-hermes-gateway-image"),
    ("opik-mcp-access-guard.yml", "jwt-regression"),
    ("mcp-images-ghcr.yml", "build-and-push"),
    ("coolify-mcp-ci.yml", "verify"),
    ("playwright-mcp-ci.yml", "docker-browser-smoke"),
    ("coolify-mcp-ci.yml", "publish"),
    ("owned-runtime-images-ghcr.yml", "source-regressions"),
    ("owned-runtime-images-ghcr.yml", "publish"),
    ("release-lanes-policy.yml", "validate-release-lanes"),
    ("vendor-repowise-source.yml", "verify-immutable-source-and-build"),
    ("vendor-repowise-source.yml", "publish-reviewed-main-image"),
}
DOCKER_BUILD = re.compile(r"\bdocker\s+build\b|docker/build-push-action@|buildah\s+bud\b")

def image_build_jobs(content):
    if "\njobs:\n" not in "\n" + content:
        return []
    segment = ("\n" + content).split("\njobs:\n", 1)[1]
    jobs, current, lines = [], None, []
    for line in segment.splitlines():
        match = re.match(r"^  ([A-Za-z][A-Za-z0-9_-]*):\s*$", line)
        if match:
            if current is not None and DOCKER_BUILD.search("\n".join(lines)):
                jobs.append((current, "\n".join(lines)))
            current, lines = match.group(1), []
        elif current is not None:
            lines.append(line)
    if current is not None and DOCKER_BUILD.search("\n".join(lines)):
        jobs.append((current, "\n".join(lines)))
    return jobs

def compliant(workflow_name, job):
    if workflow_name == "playwright-mcp-ci.yml":
        # Isolated test of the existing MCP image on a GitHub-hosted runner.
        # Building this disposable image cannot grant registry or release rights.
        forbidden = (
            "self-hosted", "secrets.", "github.token", "github_token",
            "packages: write", "id-token: write", "attestations: write",
            "/var/run/docker.sock", "/api/v1/deploy", "coolify deploy",
            "docker push ", "docker/build-push-action@", "buildah bud",
            "--privileged", "--network host", "curl -x post", "curl -x patch",
        )
        required = (
            "    runs-on: ubuntu-latest",
            "    timeout-minutes: 25",
            "actions/checkout@11d5960a326750d5838078e36cf38b85af677262",
            "persist-credentials: false",
            "docker build --tag playwright-mcp-e2e:${{ github.sha }} ./mcp/playwright-mcp",
        )
        return (all(value in job for value in required)
                and not any(value in job.lower() for value in forbidden)
                and len(re.findall(r"\bdocker build\b", job)) == 1)
    if (workflow_name == "hermes-gateway-image.yml"
            and "hermes-gateway-candidate:${{ github.sha }}" in job):
        forbidden = (
            "self-hosted", "secrets.", "github.token", "github_token",
            "packages: write", "id-token: write", "attestations: write",
            "/var/run/docker.sock", "/api/v1/deploy", "coolify deploy",
            "docker push ", "docker/build-push-action@", "buildah bud",
            "--privileged", "--network host", "curl -x post", "curl -x patch",
        )
        required = (
            "    if: github.event_name == 'pull_request'",
            "    runs-on: ubuntu-latest",
            "    timeout-minutes: 45",
            "persist-credentials: false",
            "docker build",
            "--file integrations/hermes-paperclip/gateway/Dockerfile",
            "integrations/hermes-paperclip/gateway",
            'dst=/mnt/clone"',
            "dst=/tests,readonly",
            "docker run --rm --network none",
            "--phase sync --home /mnt/clone",
            "--phase doctor --home /mnt/clone",
            "lsp_edit_check_smoke.py",
        )
        builds = [line.strip() for line in job.splitlines()
                  if line.strip().startswith("docker build")]
        return (all(value in job for value in required)
                and not any(item.lower() in job.lower() for item in forbidden)
                and builds == ["docker build"])
    if workflow_name == "vendor-repowise-source.yml":
        # Narrow, audited exception: exact vendored RepoWise app source, NOT
        # arbitrary non-MCP builds. PR may smoke-build only on a disposable
        # GitHub runner; trusted main may publish immutable OCI by SHA.
        # Neither job is authorized to deploy to Coolify.
        forbidden = (
            "self-hosted", "/var/run/docker.sock", "/api/v1/deploy",
            "curl -X PATCH", "curl -X POST", "coolify deploy",
            "git push ", "docker push ", ":latest", "tags: latest",
        )
        if any(item.lower() in job.lower() for item in forbidden):
            return False
        if "    if: github.event_name == 'pull_request'" in job:
            required = (
                "    runs-on: ubuntu-latest",
                "      contents: read",
                "actions/checkout@v4",
                "persist-credentials: false",
                "python3 -m unittest discover -s scripts -p test_repowise_app_source.py",
                "docker build --pull --progress=plain -f apps/repowise/docker/Dockerfile",
                "-t repowise-zari-286-ci:${{ github.sha }} apps/repowise",
                "docker run --rm --entrypoint repowise",
            )
            return (all(value in job for value in required)
                    and "packages: write" not in job
                    and "id-token: write" not in job
                    and "attestations: write" not in job
                    and "docker/build-push-action@" not in job)
        main_guard = ("    if: github.repository == 'jtrtdhrst/harness-zar-i-szlif'"
                      " && github.event_name == 'push'"
                      " && github.ref == 'refs/heads/main'")
        required = (
            main_guard,
            "    runs-on: ubuntu-latest",
            "      contents: read",
            "      packages: write",
            "actions/checkout@11d5960a326750d5838078e36cf38b85af677262",
            "persist-credentials: false",
            "test \"$GITHUB_REPOSITORY\" = 'jtrtdhrst/harness-zar-i-szlif'",
            "test \"$GITHUB_REF\" = 'refs/heads/main'",
            'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"',
            "test \"$(git rev-parse HEAD:apps/repowise)\" = 'fe223cb9efd9ed04583522b132089c4770c66ea0'",
            "python3 -m unittest discover -s scripts -p test_repowise_app_source.py",
            "context: ./apps/repowise",
            "file: ./apps/repowise/docker/Dockerfile",
            "docker/build-push-action@v6",
            "push: true",
            "org.opencontainers.image.source=https://github.com/jtrtdhrst/harness-zar-i-szlif",
            "org.opencontainers.image.revision=${{ github.sha }}",
            "DIGEST: ${{ steps.image.outputs.digest }}",
            '[[ "$DIGEST" =~ ^sha256:[a-f0-9]{64}$ ]]',
            "Production promotion: NOT AUTHORIZED",
        )
        expected_tag = "ghcr.io/jtrtdhrst/harness-repowise:sha-${{ github.sha }}"
        tags = re.findall(r"(?m)^\s+tags: (.+)$", job)
        return (all(value in job for value in required)
                and tags == [expected_tag]
                and job.count("docker/build-push-action@") == 1
                and "docker build --pull" not in job
                and "      - uses: docker/login-action@v3" in job
                and "password: ${{ secrets.GITHUB_TOKEN }}" in job)
    if workflow_name == "coolify-mcp-ci.yml":
        # PR Docker smoke is allowed only for this service, on a disposable
        # hosted runner with pull-request-only steps and no release privileges.
        # Publishing remains a separate exact-main SHA-bound job.
        if "docker build --tag coolify-mcp:ci ./mcp/coolify-mcp" in job:
            forbidden = (
                "self-hosted", "/var/run/docker.sock", "/api/v1/deploy",
                "curl -X PATCH", "curl -X POST", "coolify deploy",
                "docker push ", "packages: write", "id-token: write",
                "attestations: write", "docker/build-push-action@",
            )
            if any(item.lower() in job.lower() for item in forbidden):
                return False
            required = (
                "    runs-on: ubuntu-latest",
                "docker build --tag coolify-mcp:ci ./mcp/coolify-mcp",
                "if: github.event_name == 'pull_request'",
                "docker image inspect --format '{{json .Config.Volumes}}' coolify-mcp:ci",
                "docker run --rm --network none --volume \"$volume:/data\"",
                "--env MCP_OAUTH_STATE_FILE=/data/oauth-state.json",
                "docker run --detach --network none --name \"$container\"",
                "docker exec \"$container\" node -e",
            )
            return (all(value in job for value in required)
                    and job.count("if: github.event_name == 'pull_request'") == 2
                    and job.count("--network none") == 3)
        # OCI publication is explicit-dispatch only for rollback recovery:
        # the native Git-backed Coolify application owns main deployment.
        required = (
            "    if: github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'",
            "    runs-on: ubuntu-latest",
            "      packages: write",
            "      - uses: docker/build-push-action@",
            "          context: ./mcp/coolify-mcp",
            "          file: ./mcp/coolify-mcp/Dockerfile",
            "          push: true",
            "          tags: ghcr.io/${{ github.repository_owner }}/coolify-mcp:sha-${{ github.sha }}",
            "          org.opencontainers.image.revision=${{ github.sha }}",
            "      - name: Verify immutable GHCR digest and exact trusted source",
            'test "$GITHUB_REF" = "refs/heads/main"',
            'test "$SOURCE_REPO" = "jtrtdhrst/harness-zar-i-szlif"',
            'test "$(git rev-parse HEAD)" = "$SOURCE_SHA"',
            "      - name: Attest SHA-bound OCI image provenance",
        )
        return (all(value in job for value in required)
                and "! test -w /var/run/docker.sock" not in job
                and "self-hosted" not in job
                and "/api/v1/deploy" not in job.lower()
                and "curl -X PATCH" not in job)
    if workflow_name == "native-coolify-health-ci.yml":
        # PR smoke builds exactly TWO owned MCP Docker contexts on an
        # ephemeral hosted runner. Never broaden this to arbitrary image work.
        forbidden = (
            "self-hosted", "secrets.", "github_token", "packages: write",
            "id-token: write", "attestations: write", "/var/run/docker.sock",
            "/api/v1/deploy", "coolify deploy", "docker push ",
            "docker/build-push-action@", "buildah bud", "--privileged",
            "--network host", "curl -x post", "curl -x patch",
        )
        if any(term in job.lower() for term in forbidden):
            return False
        required = (
            "    if: github.event_name == 'pull_request' && github.base_ref == 'main'",
            "    runs-on: ubuntu-latest",
            "    timeout-minutes: 25",
            "actions/checkout@v4",
            "persist-credentials: false",
            "node --check mcp/emailens-mcp/bridge.mjs",
            "node --check mcp/ubuntu-mcp/server.mjs",
            'docker run --rm --network none --entrypoint curl "$image" --version',
            "docker image inspect native-emailens-health:pr",
            "docker image inspect native-ubuntu-health:pr",
        )
        expected_builds = {
            "docker build --pull -f mcp/emailens-mcp/Dockerfile -t native-emailens-health:pr mcp/emailens-mcp",
            "docker build --pull -f mcp/ubuntu-mcp/Dockerfile -t native-ubuntu-health:pr mcp/ubuntu-mcp",
        }
        actual_builds = [
            line.strip() for line in job.splitlines()
            if line.strip().startswith("docker build ")
        ]
        return (all(term in job for term in required)
                and len(actual_builds) == 2
                and set(actual_builds) == expected_builds)
    if workflow_name in AUTO_MCP_IMAGE_WORKFLOWS:
        return True
    if workflow_name == "release-lanes-policy.yml":
        # Path-scoped, non-publishing Multica MCP Docker build on trusted main.
        # The native Coolify push trigger is disabled while the target is held,
        # so this is the only automatic main build of that source root. It must
        # never publish, deploy or receive release credentials.
        forbidden = (
            "self-hosted", "secrets.", "github.token", "github_token",
            "packages: write", "id-token: write", "attestations: write",
            "/var/run/docker.sock", "/api/v1/deploy", "coolify deploy",
            "docker push", "docker/build-push-action@", "buildah bud",
            "--privileged", "--network host",
        )
        if any(item.lower() in job.lower() for item in forbidden):
            return False
        required = (
            "    if: github.ref == 'refs/heads/main' && (github.event_name == 'push' || github.event_name == 'workflow_dispatch')",
            "    runs-on: ubuntu-latest",
            "          fetch-depth: 0",
            "        id: multica-source",
            "        if: steps.multica-source.outputs.changed == 'true'",
            "docker build --pull -f mcp/multica-mcp/Dockerfile -t multica-mcp:ci ./mcp/multica-mcp",
        )
        return all(value in job for value in required)
    if workflow_name == "owned-runtime-images-ghcr.yml":
        # Explicit review of the new OWNED path. PR Docker smoke is isolated
        # on a disposable GitHub-hosted runner with zero release permissions.
        # Main publication may push SHA-bound OCI artifacts, never deploy.
        forbidden = ("/api/v1/deploy", "curl -X PATCH", "coolify deploy",
                     "/var/run/docker.sock", "GITHUB_TOKEN: write")
        if any(needle in job for needle in forbidden):
            return False
        if "    if: github.event_name == 'pull_request'" in job:
            return ("    runs-on: ubuntu-latest" in job
                    and "docker build --pull -f integrations/hermes-paperclip/gateway/Dockerfile" in job
                    and "hermes-paperclip/gateway" in job
                    and "docker run --rm --network none" in job
                    and "docker push " not in job)
        return ("    if: github.ref == 'refs/heads/main'" in job
                and "    runs-on: ubuntu-latest" in job
                and "      packages: write" in job
                and "context: ./${{ matrix.directory }}" in job
                and "file: ./${{ matrix.dockerfile }}" in job
                and "docker/build-push-action@v6" in job
                and "push: true" in job
                and "test \"$GITHUB_REF\" = \"refs/heads/main\"" in job
                and "test \"$(git rev-parse HEAD)\" = \"$GITHUB_SHA\"" in job)
    if workflow_name == "mcp-images-ghcr.yml":
        # Only the trusted main ref may publish SHA-tagged artifacts to GHCR and
        # the local Coolify registry from the dedicated local-build runner using
        # rootless Buildah. No production Docker socket or Coolify promotion.
        required = (
            "    runs-on: [self-hosted, linux, x64, local-build]",
            "    if: needs.select.outputs.matrix != '[]' && github.ref == 'refs/heads/main'",
            "      packages: write",
            "      id-token: write",
            "      attestations: write",
            "buildah login --username",
            "buildah bud --pull=newer",
            "buildah push --digestfile",
            "buildah push --tls-verify=false --digestfile",
            "127.0.0.1:5000/harness-${{ matrix.service }}",
            "ghcr.io/${{ github.repository_owner }}/harness-${{ matrix.service }}",
            "SOURCE_SHA: ${{ github.sha }}",
            "BUILD_ROOT: ${{ matrix.directory }}",
            "DOCKERFILE: ${{ matrix.dockerfile }}",
            "org.opencontainers.image.revision=$SOURCE_SHA",
            'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"',
            'test "$GITHUB_REF" = refs/heads/main',
            'test "$GITHUB_REPOSITORY" = jtrtdhrst/harness-zar-i-szlif',
            "local_registry_digest",
            "export REGISTRY_AUTH_FILE=\"$RUNNER_TEMP/buildah-auth-",
            "trap cleanup EXIT",
            'rm -f -- "$REGISTRY_AUTH_FILE"',
            "printf '{\"auths\":{}}\\n' > \"$REGISTRY_AUTH_FILE\"",
            "chmod 600 \"$REGISTRY_AUTH_FILE\"",
            'build_ref="$GHCR_IMAGE:job-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"',
            '--tag "$build_ref"',
            'buildah rmi "$build_ref"',
            'buildah rmi "$image_id"',
            "      group: mcp-image-${{ matrix.service }}",
            "      cancel-in-progress: false",
            "--iidfile",
            "image_id=$(tr -d '\\n' < \"$iidfile\")",
            'buildah push --digestfile "$ghcr_digest_file" "$image_id" "docker://$ghcr_ref"',
            'buildah push --tls-verify=false --digestfile "$local_digest_file" "$image_id" "docker://$local_ref"',
            "actions/attest@1e69f48acb82d1966a394da916b4c1698aa569d6",
            "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02",
        )
        forbidden = (
            "/var/run/docker.sock",
            "docker build", "docker push", "docker/build-push-action@",
            "docker/setup-buildx-action@", "docker/login-action@",
            "/api/v1/deploy", "coolify deploy",
            "curl -x post", "curl -x patch",
            "--privileged", "--network host", "continue-on-error: true",
            "ghp_", "github_pat_", "ghs_", ":latest",
            ": > \"$REGISTRY_AUTH_FILE\"",
            # Cleanup must stay exact and non-destructive: no global prune,
            # no forced removal of an image another job may still reference.
            "buildah prune", "buildah system prune", "buildah image prune",
            "buildah rmi --force", "buildah rmi --all",
        )
        return (all(value in job for value in required)
                and 'test -z "${DOCKER_HOST:-}"' in job
                and not any(value.lower() in job.lower() for value in forbidden)
                and job.count("buildah bud ") == 1
                and job.count("buildah push ") == 2
                and job.count("buildah rmi ") == 2
                and "push: true" not in job)
    return (re.search(r"(?m)^    if: .*workflow_dispatch.*refs/heads/main", job) is not None
            and re.search(r"(?m)^    runs-on: \[self-hosted,.*local-build.*\]", job) is not None)

class NonMcpBuildGuardTests(unittest.TestCase):
    def test_hermes_candidate_pr_build_is_isolated_and_nonpromoting(self):
        source = (WORKFLOWS / "hermes-gateway-image.yml").read_text(encoding="utf8")
        header = source.split("\njobs:\n", 1)[0]
        job = dict(image_build_jobs(source))["candidate-image-plugin-lsp"]
        self.assertIn("permissions:\n  contents: read", header)
        self.assertTrue(compliant("hermes-gateway-image.yml", job))
        for original, replacement in (
            ("github.event_name == 'pull_request'", "github.event_name == 'push'"),
            ("runs-on: ubuntu-latest", "runs-on: [self-hosted, linux]"),
            ("persist-credentials: false", "persist-credentials: true"),
            ("--network none", "--network host"),
            ("docker build", "docker buildx bake"),
            ('dst=/mnt/clone"', 'dst=/mnt/clone,rw=true"'),
            ("dst=/tests,readonly", "dst=/tests,ro"),
        ):
            self.assertIn(original, job)
            self.assertFalse(
                compliant("hermes-gateway-image.yml", job.replace(original, replacement)),
                f"unsafe Hermes candidate build mutation accepted: {original}",
            )
        for injected in (
            "secrets.GH_TOKEN",
            "packages: write",
            "id-token: write",
            "docker push ghcr.io/example:latest",
            "curl -X POST https://host/api/v1/deploy",
            "/var/run/docker.sock",
        ):
            self.assertFalse(compliant("hermes-gateway-image.yml", job + "\n" + injected))

    def test_playwright_image_smoke_is_disposable_and_nonpromoting(self):
        source = (WORKFLOWS / "playwright-mcp-ci.yml").read_text(encoding="utf8")
        header, _ = source.split("\njobs:\n", 1)
        jobs = dict(image_build_jobs(source))
        self.assertIn("permissions:\n  contents: read", header)
        self.assertEqual(set(jobs), {"docker-browser-smoke"})
        job = jobs["docker-browser-smoke"]
        self.assertTrue(compliant("playwright-mcp-ci.yml", job))
        for original, replacement in (
            ("runs-on: ubuntu-latest", "runs-on: [self-hosted, linux]"),
            ("persist-credentials: false", "persist-credentials: true"),
            ("timeout-minutes: 25", "timeout-minutes: 600"),
            ("./mcp/playwright-mcp", "."),
        ):
            self.assertIn(original, job)
            self.assertFalse(compliant("playwright-mcp-ci.yml", job.replace(original, replacement)))
        for unsafe in (
            "secrets.RELEASE_TOKEN", "packages: write", "docker push ghcr.io/example:latest",
            "--network host", "curl -X POST /api/v1/deploy", "/var/run/docker.sock",
        ):
            self.assertFalse(compliant("playwright-mcp-ci.yml", job + "\n" + unsafe))

    def test_no_automatic_builds_from_non_mcp_sources(self):
        observed = set()
        for workflow in sorted(WORKFLOWS.glob("*.yml")):
            for job_name, block in image_build_jobs(workflow.read_text(encoding="utf8")):
                observed.add((workflow.name, job_name))
                self.assertTrue(compliant(workflow.name, block),
                                f"{workflow.name}/{job_name} can build outside local manual release")
        self.assertEqual(observed, EXPECTED_DOCKER_BUILD_JOBS,
                         "Docker build workflow inventory changed without explicit review")

    def test_release_lanes_multica_build_is_path_scoped_and_nonpublishing(self):
        workflow = (WORKFLOWS / "release-lanes-policy.yml").read_text(encoding="utf8")
        jobs = dict(image_build_jobs(workflow))
        self.assertEqual(set(jobs), {"validate-release-lanes"})
        job = jobs["validate-release-lanes"]
        self.assertTrue(compliant("release-lanes-policy.yml", job))
        for injected in (
            "docker push ghcr.io/example:latest",
            "packages: write",
            "id-token: write",
            "secrets.RELEASE_TOKEN",
            "/var/run/docker.sock",
            "curl -X POST https://host/api/v1/deploy",
            "--privileged",
        ):
            self.assertFalse(compliant("release-lanes-policy.yml", job + "\n" + injected))
        for original, replacement in (
            ("        if: steps.multica-source.outputs.changed == 'true'", "        if: true"),
            ("./mcp/multica-mcp", "."),
            ("          fetch-depth: 0", "          fetch-depth: 1"),
        ):
            self.assertIn(original, job)
            self.assertFalse(compliant("release-lanes-policy.yml",
                                       job.replace(original, replacement, 1)))

    def test_release_lanes_provisions_the_dockerfile_pinned_multica_cli(self):
        workflow = (WORKFLOWS / "release-lanes-policy.yml").read_text(encoding="utf8")
        provision = "      - name: Provision pinned Multica CLI from the Multica MCP image source\n"
        adapter_test = "      - name: Test Multica MCP adapter on trusted main\n"
        self.assertIn(provision, workflow)
        self.assertIn(adapter_test, workflow)
        # The CLI must exist before the adapter tests run.
        self.assertLess(workflow.index(provision), workflow.index(adapter_test))
        # The Dockerfile is the single pin: the workflow repeats no CLI version
        # and reads the digest-pinned multica-backend stage from that source.
        self.assertNotIn("multica-backend:v", workflow)
        self.assertNotIn("v0.15.1", workflow)
        self.assertIn('$2 ~ /^ghcr\\.io\\/multica-ai\\/multica-backend:/ { print $2; exit }', workflow)
        self.assertIn('docker cp "$container:/app/multica" "$RUNNER_TEMP/multica-cli/multica"', workflow)
        self.assertIn('"$RUNNER_TEMP/multica-cli/multica" --version', workflow)
        self.assertIn("          MULTICA_CLI: ${{ runner.temp }}/multica-cli/multica\n", workflow)

    def test_native_coolify_health_pr_builder_is_mcp_only_and_unprivileged(self):
        source = (WORKFLOWS / "native-coolify-health-ci.yml").read_text(encoding="utf8")
        header = source.split("\njobs:\n", 1)[0]
        jobs = dict(image_build_jobs(source))
        self.assertEqual(set(jobs), {"image-health-tools"})
        self.assertIn("pull_request:", header)
        self.assertIn("permissions:\n  contents: read", header)
        self.assertNotIn("push:\n", header)
        body = jobs["image-health-tools"]
        self.assertTrue(compliant("native-coolify-health-ci.yml", body))
        for original, replacement in (
            ("github.event_name == 'pull_request'", "github.event_name == 'push'"),
            ("runs-on: ubuntu-latest", "runs-on: [self-hosted, linux]"),
            ("mcp/emailens-mcp/Dockerfile", "ops/foreign/Dockerfile"),
            ("mcp/ubuntu-mcp/Dockerfile", "ops/foreign/Dockerfile"),
            ("--network none", "--network host"),
        ):
            self.assertIn(original, body)
            self.assertFalse(
                compliant("native-coolify-health-ci.yml", body.replace(original, replacement, 1)),
                f"unsafe MCP health build mutation accepted: {original}",
            )
        for injected in (
            "docker build --pull -f apps/plasmic/Dockerfile -t foreign:pr apps/plasmic",
            "docker push ghcr.io/foreign/latest",
            "packages: write",
            "curl -X POST https://coolify.invalid/api/v1/deploy",
        ):
            self.assertFalse(compliant("native-coolify-health-ci.yml", body + "\n" + injected))

    def test_coolify_mcp_pr_image_smoke_is_readonly_and_path_scoped(self):
        source = (WORKFLOWS / "coolify-mcp-ci.yml").read_text(encoding="utf8")
        header = source.split("\njobs:\n", 1)[0]
        jobs = dict(image_build_jobs(source))
        verify = jobs["verify"]
        self.assertTrue(compliant("coolify-mcp-ci.yml", verify))
        self.assertIn("permissions:\n  contents: read", header)
        self.assertNotIn("packages: write", header)
        for original, replacement in (
            ("if: github.event_name == 'pull_request'", "if: github.event_name == 'push'"),
            ("docker build --tag coolify-mcp:ci ./mcp/coolify-mcp", "docker build --tag other:ci ."),
            ("--network none", ""),
        ):
            self.assertFalse(
                compliant("coolify-mcp-ci.yml", verify.replace(original, replacement, 1)),
                f"unsafe Coolify MCP PR smoke mutation accepted: {original}",
            )

    def test_coolify_mcp_publisher_is_dispatch_only_and_source_scoped(self):
        source = (WORKFLOWS / "coolify-mcp-ci.yml").read_text(encoding="utf8")
        jobs = dict(image_build_jobs(source))
        publish = jobs["publish"]
        self.assertTrue(compliant("coolify-mcp-ci.yml", publish))
        for original in (
            "github.event_name == 'workflow_dispatch'",
            "github.ref == 'refs/heads/main'",
            "    runs-on: ubuntu-latest",
            "      packages: write",
            "          context: ./mcp/coolify-mcp",
            "          file: ./mcp/coolify-mcp/Dockerfile",
            "          push: true",
            "          org.opencontainers.image.revision=${{ github.sha }}",
            'test "$SOURCE_REPO" = "jtrtdhrst/harness-zar-i-szlif"',
            'test "$(git rev-parse HEAD)" = "$SOURCE_SHA"',
            "      - name: Attest SHA-bound OCI image provenance",
        ):
            self.assertIn(original, publish)
            self.assertFalse(compliant("coolify-mcp-ci.yml", publish.replace(original, "REMOVED", 1)),
                             f"policy silently allows removal of {original!r}")
        for forbidden in ("self-hosted", "/api/v1/deploy", "curl -X PATCH"):
            self.assertFalse(compliant("coolify-mcp-ci.yml", publish + "\n" + forbidden))

    def test_mcp_image_workflow_uses_ephemeral_github_hosted_runner(self):
        text = (WORKFLOWS / "mcp-images-ghcr.yml").read_text(encoding="utf8")
        # Selector stays on a standard hosted runner; the build/publish job runs on
        # the dedicated local-build runner so it can push to the loopback registry.
        self.assertEqual(text.count("runs-on: ubuntu-latest"), 1)
        self.assertIn("runs-on: [self-hosted, linux, x64, local-build]", text)
        self.assertIn("rootless Buildah", text)
        self.assertIn('REGISTRY_AUTH_FILE="$RUNNER_TEMP/buildah-auth-', text)
        self.assertIn("trap cleanup EXIT", text)
        self.assertIn('rm -f -- "$REGISTRY_AUTH_FILE"', text)
        self.assertIn("printf '{\"auths\":{}}\\n' > \"$REGISTRY_AUTH_FILE\"", text)
        self.assertIn('chmod 600 "$REGISTRY_AUTH_FILE"', text)
        self.assertNotIn(': > "$REGISTRY_AUTH_FILE"', text)
        self.assertIn("--iidfile", text)
        self.assertIn('"$image_id" "docker://$ghcr_ref"', text)
        self.assertIn("github.ref == 'refs/heads/main'", text)
        self.assertIn("      packages: write", text)
        self.assertIn("scripts/select_mcp_builds.py", text)
        # No workflow-level group (a newer push must never replace a pending
        # build for another MCP), but one job-level group per service so
        # post-publication cleanup cannot race an active build of that image.
        self.assertNotRegex(text, r"(?m)^concurrency:")
        self.assertIn("    concurrency:\n", text)
        self.assertIn("      group: mcp-image-${{ matrix.service }}\n", text)
        self.assertIn("      cancel-in-progress: false", text)
        self.assertNotIn("/var/run/docker.sock", text)
        for action, commit in {
            "actions/checkout": "11d5960a326750d5838078e36cf38b85af677262",
            "actions/attest": "1e69f48acb82d1966a394da916b4c1698aa569d6",
            "actions/upload-artifact": "ea165f8d65b6e75b540449e92b4886f43607fa02",
        }.items():
            self.assertIn("uses: " + action + "@" + commit, text)
            self.assertNotRegex(text, r"uses: " + re.escape(action) + r"@v\d")
        for forbidden_action in ("docker/setup-buildx-action", "docker/login-action", "docker/build-push-action"):
            self.assertNotIn(forbidden_action, text)
        job = dict(image_build_jobs(text))["build-and-push"]
        self.assertTrue(compliant("mcp-images-ghcr.yml", job))
        for original, replacement in (
            ("runs-on: [self-hosted, linux, x64, local-build]", "runs-on: ubuntu-latest"),
            ("packages: write", "packages: read"),
            ("id-token: write", "id-token: read"),
            ("attestations: write", "attestations: read"),
            ("buildah bud --pull=newer", "docker build"),
            ("buildah push --digestfile", "docker push"),
            ("127.0.0.1:5000/harness-${{ matrix.service }}", "docker.io/harness-${{ matrix.service }}"),
            ("${{ github.sha }}", "latest"),
            ("${{ matrix.directory }}", "."),
            ("${{ matrix.dockerfile }}", "Dockerfile.missing"),
            ('export REGISTRY_AUTH_FILE="$RUNNER_TEMP/buildah-auth-', 'export REGISTRY_AUTH_FILE="$HOME/.config/containers/auth.json #'),
            ("trap cleanup EXIT", "# no trap"),
            ('rm -f -- "$REGISTRY_AUTH_FILE"', '# no cleanup'),
            ("printf '{\"auths\":{}}\\n' > \"$REGISTRY_AUTH_FILE\"", ": > \"$REGISTRY_AUTH_FILE\""),
            ("chmod 600 \"$REGISTRY_AUTH_FILE\"", "# no chmod"),
            ("--iidfile", "--no-iidfile"),
            ('"$image_id" "docker://$ghcr_ref"', '"$ghcr_ref" "docker://$ghcr_ref"'),
            # Cleanup must name the private build ref and the exact image ID,
            # never the published tag or a broad selector.
            ('--tag "$build_ref"', '--tag "$ghcr_ref"'),
            ('buildah rmi "$build_ref"', 'buildah rmi --force "$build_ref"'),
            ('buildah rmi "$image_id"', 'buildah prune -a'),
            ('buildah rmi "$image_id"', 'buildah rmi --all'),
            ("      group: mcp-image-${{ matrix.service }}",
             "      group: mcp-image"),
        ):
            self.assertIn(original, job)
            self.assertFalse(compliant("mcp-images-ghcr.yml", job.replace(original, replacement)),
                             f"unsafe local publisher mutation accepted: {original}")
        # Removal is only in the EXIT trap, so every push and digest capture
        # above completes (or the job fails first) before local cleanup runs.
        self.assertIn("trap cleanup EXIT", job)
        self.assertEqual(job.count('buildah rmi "$build_ref"'), 1)
        self.assertEqual(job.count('buildah rmi "$image_id"'), 1)
        for injected in ("curl -X POST /api/v1/deploy", "docker push :latest",
                         "--privileged", "/var/run/docker.sock",
                         "continue-on-error: true", "github_pat_EXAMPLE"):
            self.assertFalse(compliant("mcp-images-ghcr.yml", job + "\n" + injected))
        self.assertNotIn("curl -X PATCH", text)
        self.assertNotIn("/api/v1/deploy", text.lower())

    def test_mcp_image_cleanup_is_exact_for_success_failure_and_concurrent_jobs(self):
        """Behavioral regression for the disk-exhaustion cleanup contract.

        Runs the workflow's own ``cleanup`` function against a stub Buildah:
        the exact private ref and image ID are attempted, a refused removal is
        tolerated, the auth file is always removed, and a concurrent job's
        ref/image is never touched.
        """
        text = (WORKFLOWS / "mcp-images-ghcr.yml").read_text(encoding="utf8")
        match = re.search(r"(?ms)^          cleanup\(\) \{\n(.*?)^          \}\n", text)
        self.assertIsNotNone(match, "cleanup function missing from publish step")
        function = textwrap.dedent(
            "cleanup() {\n" + textwrap.dedent(match.group(1)) + "}\n")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            binary = tmp / "bin"
            binary.mkdir()
            log = tmp / "calls.log"
            stub = binary / "buildah"
            stub.write_text(
                "#!/bin/sh\n"
                'printf "%s\\n" "$*" >> "$CALL_LOG"\n'
                'case "$1:$CLEANUP_MODE" in rmi:fail) exit 125 ;; esac\n'
                "exit 0\n", encoding="utf8")
            stub.chmod(0o755)
            auth = tmp / "auth.json"
            one, two = "sha256:" + "a" * 64, "sha256:" + "b" * 64
            script = function + textwrap.dedent(f"""
            REGISTRY_AUTH_FILE='{auth}'
            build_ref='registry.example/harness-one:job-1-1'
            image_id='{one}'
            cleanup
            build_ref='registry.example/harness-two:job-2-1'
            image_id='{two}'
            cleanup
            """)
            for mode in ("ok", "fail"):
                with self.subTest(mode=mode):
                    log.write_text("", encoding="utf8")
                    auth.write_text("{}", encoding="utf8")
                    subprocess.run(
                        ["bash", "-euo", "pipefail", "-c", script], check=True,
                        env={**os.environ, "PATH": f"{binary}:{os.environ['PATH']}",
                             "CALL_LOG": str(log), "CLEANUP_MODE": mode})
                    calls = log.read_text(encoding="utf8").splitlines()
                    self.assertEqual(calls, [
                        "rmi registry.example/harness-one:job-1-1", f"rmi {one}",
                        "rmi registry.example/harness-two:job-2-1", f"rmi {two}",
                    ], "cleanup must touch only its own private refs and exact image IDs")
                    self.assertFalse(auth.exists(), "auth file must always be removed")
                    self.assertFalse(any(
                        token in call for call in calls
                        for token in ("--force", "--all", "prune")), calls)

    def test_mcp_image_buildah_auth_file_is_valid_json_before_login(self):
        """Regression: empty REGISTRY_AUTH_FILE breaks Buildah auth parsing (ZARI-550)."""
        text = (WORKFLOWS / "mcp-images-ghcr.yml").read_text(encoding="utf8")
        self.assertIn("printf '{\"auths\":{}}\\n' > \"$REGISTRY_AUTH_FILE\"", text)
        self.assertNotIn(': > "$REGISTRY_AUTH_FILE"', text)

        buildah = shutil.which("buildah")
        if not buildah:
            self.skipTest("buildah not installed; workflow contract assertions above still ran")

        with tempfile.TemporaryDirectory() as td:
            empty = Path(td) / "empty.json"
            empty.write_text("", encoding="utf-8")
            empty_proc = subprocess.run(
                [buildah, "login", "--get-login", "ghcr.io"],
                env={**os.environ, "REGISTRY_AUTH_FILE": str(empty)},
                capture_output=True,
                text=True,
                check=False,
            )
            empty_combined = (empty_proc.stdout or "") + (empty_proc.stderr or "")
            self.assertNotEqual(empty_proc.returncode, 0)
            self.assertIn("unexpected end of JSON input", empty_combined)

            valid = Path(td) / "valid.json"
            valid.write_text('{"auths":{}}\n', encoding="utf-8")
            valid_proc = subprocess.run(
                [buildah, "login", "--get-login", "ghcr.io"],
                env={**os.environ, "REGISTRY_AUTH_FILE": str(valid)},
                capture_output=True,
                text=True,
                check=False,
            )
            valid_combined = (valid_proc.stdout or "") + (valid_proc.stderr or "")
            self.assertNotIn("unexpected end of JSON input", valid_combined)
            self.assertNotIn("unmarshal", valid_combined.lower())
            # No credentials stored: Buildah reports not logged in, not a parse error.
            self.assertNotEqual(valid_proc.returncode, 0)
            self.assertIn("not logged into", valid_combined.lower())

    def test_duplicate_all_root_pr_builder_stays_retired(self):
        # The all-14-root PR rebuild duplicated the targeted PR baseline and
        # rebuilt every owned image on documentation/test changes.
        self.assertFalse((WORKFLOWS / "source-build-roots-pr.yml").exists())
        gate = (WORKFLOWS / "pr-merge-gate.yml").read_text(encoding="utf8")
        self.assertIn(
            "docker compose -f ops/repowise/compose.publisher.owned.yaml config --quiet",
            gate)

    def test_owned_runtime_main_build_is_narrowly_allowed(self):
        workflow = (WORKFLOWS / "owned-runtime-images-ghcr.yml").read_text(encoding="utf8")
        jobs = dict(image_build_jobs(workflow))
        self.assertEqual(set(jobs), {"source-regressions", "publish"})
        self.assertTrue(compliant("owned-runtime-images-ghcr.yml", jobs["source-regressions"]))
        self.assertTrue(compliant("owned-runtime-images-ghcr.yml", jobs["publish"]))
        for mutated in (
            jobs["publish"].replace("refs/heads/main", "refs/heads/feature"),
            jobs["publish"].replace("context: ./${{ matrix.directory }}", "context: ."),
            jobs["publish"].replace("runs-on: ubuntu-latest", "runs-on: [self-hosted, linux]"),
            jobs["publish"].replace("test \"$(git rev-parse HEAD)\" = \"$GITHUB_SHA\"", "echo unchecked"),
        ):
            self.assertFalse(compliant("owned-runtime-images-ghcr.yml", mutated))
        self.assertFalse(compliant("ordinary-service.yml", jobs["publish"]))

    def test_repowise_vendor_ci_is_sha_bound_and_cannot_deploy(self):
        workflow = (WORKFLOWS / "vendor-repowise-source.yml").read_text(encoding="utf8")
        jobs = dict(image_build_jobs(workflow))
        self.assertEqual(
            set(jobs),
            {"verify-immutable-source-and-build", "publish-reviewed-main-image"},
        )
        smoke, publisher = (jobs["verify-immutable-source-and-build"],
                            jobs["publish-reviewed-main-image"])
        self.assertTrue(compliant("vendor-repowise-source.yml", smoke))
        self.assertTrue(compliant("vendor-repowise-source.yml", publisher))
        for original, replacement in (
            ("github.event_name == 'pull_request'", "github.event_name == 'push'"),
            ("runs-on: ubuntu-latest", "runs-on: [self-hosted, linux]"),
            ("persist-credentials: false", "persist-credentials: true"),
            ("apps/repowise/docker/Dockerfile", "Dockerfile"),
        ):
            self.assertFalse(compliant(
                "vendor-repowise-source.yml", smoke.replace(original, replacement, 1)
            ), f"unsafe PR smoke mutation accepted: {original}")
        for injected in ("packages: write", "docker push ghcr.io/other",
                         "curl -X POST https://host/api/v1/deploy"):
            self.assertFalse(compliant("vendor-repowise-source.yml", smoke + "\n" + injected))
        for original, replacement in (
            ("github.event_name == 'push'", "github.event_name == 'pull_request'"),
            ("refs/heads/main", "refs/heads/feature"),
            ("runs-on: ubuntu-latest", "runs-on: [self-hosted, linux]"),
            ("push: true", "push: false"),
            ("org.opencontainers.image.revision=${{ github.sha }}", "org.opencontainers.image.revision=latest"),
            ("test \"$(git rev-parse HEAD)\" = \"$GITHUB_SHA\"", "echo source-not-verified"),
            ("tags: ghcr.io/jtrtdhrst/harness-repowise:sha-${{ github.sha }}",
             "tags: ghcr.io/jtrtdhrst/harness-repowise:latest"),
        ):
            self.assertFalse(compliant(
                "vendor-repowise-source.yml", publisher.replace(original, replacement, 1)
            ), f"unsafe trusted-main mutation accepted: {original}")
        for injected in (
            "          tags: ghcr.io/jtrtdhrst/harness-repowise:latest",
            "curl -X PATCH https://host/api/v1/deploy",
            "docker push ghcr.io/other",
        ):
            self.assertFalse(compliant("vendor-repowise-source.yml", publisher + "\n" + injected))
        self.assertFalse(compliant("ordinary-service.yml", publisher))

    def test_retired_paperclip_mcp_ci_stays_absent(self):
        self.assertFalse((WORKFLOWS / "paperclip-mcp-ci.yml").exists(),
                         "Paperclip MCP CI must not re-enter the Multica pipeline")

    def test_retired_paperclip_overlay_workflows_stay_absent(self):
        # ZARI-601: no active or rollback consumer remains for their published
        # images, and their publish jobs were unreachable without a declared
        # workflow_dispatch event. Source and historical evidence stay in Git.
        for name in ("hermes-paperclip-adapter-overlay.yml",
                     "paperclip-core-review-recovery.yml"):
            self.assertFalse((WORKFLOWS / name).exists(),
                             f"{name} must not re-enter the Multica pipeline")

    def test_new_non_mcp_workflow_build_is_rejected(self):
        automatic = "jobs:\n  accidental:\n    runs-on: ubuntu-latest\n    steps:\n      - run: docker build .\n"
        blocks = image_build_jobs(automatic)
        self.assertEqual(len(blocks), 1)
        self.assertFalse(compliant("ordinary-service.yml", blocks[0][1]))

    def test_manual_local_build_accepted(self):
        manual = ("jobs:\n  publish:\n"
                  "    if: github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'\n"
                  "    runs-on: [self-hosted, linux, x64, local-build]\n"
                  "    steps:\n      - uses: docker/build-push-action@v6\n")
        blocks = image_build_jobs(manual)
        self.assertEqual(len(blocks), 1)
        self.assertTrue(compliant("ordinary-service.yml", blocks[0][1]))

if __name__ == "__main__":
    unittest.main()
