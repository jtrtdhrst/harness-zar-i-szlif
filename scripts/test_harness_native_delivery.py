"""Fail-closed tests for the admission-gated Harness image delivery (ZARI-240).

The delivery module mirrors the audited installed controller's transport. These
tests exercise the wiring: the build stage requires ``evaluate_build``, the
deploy stage goes through ``run_promotion`` (full ``evaluate``), and the deploy
transport only ever resolves an already-prepared digest. Every denial in the
owner's list - held lane, missing/expired/stale attestation, mismatched SHA,
unauthorized UUID, unreviewed main merge - must produce zero docker build, zero
push, zero deploy and an unchanged running image.
"""
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import harness_delivery_controller as controller
import harness_native_delivery as delivery
import harness_release_admission as gate
from harness_release_admission import Denied, evaluate_build

NOW = datetime(2026, 11, 16, 12, 0, 0, tzinfo=timezone.utc)
SOURCE = "a" * 40
HEAD = "b" * 40
DIGEST = "sha256:" + "c" * 64
PREVIOUS = "sha256:" + "9" * 64
UUID = "bioufw4uxwuhmr51ueyahf0u"
COMPOSE = """services:
  mantic:
    image: local/mantic-mcp:old
    ports:
      - 8080:8080
"""


def manifest(promotion_state="hold"):
    entry = {"id": "mantic-mcp", "platform": "coolify", "coolify_kind": "service",
             "coolify_uuid": UUID, "review_required": True, "exact_sha_required": True,
             "reviewer_role": "CHO", "reviewer_agent_id": "reviewer-agent"}
    if promotion_state:
        entry["promotion_state"] = promotion_state
    return {"schema_version": 1, "owner": "CHO", "lanes": [], "other_resources": [entry],
            "cloudflare_workers": []}


def request(**overrides):
    base = {"service": "mantic-mcp", "coolify_uuid": UUID, "coolify_kind": "service",
            "pr": 112, "base_ref": "main", "head_sha": HEAD, "source_sha": SOURCE,
            "merge_sha": SOURCE, "image_digest": DIGEST,
            "approval": {"reviewer_role": "CHO", "reviewer_agent_id": "reviewer-agent",
                         "producer_agent_id": "producer-agent", "approved_sha": HEAD}}
    base.update(overrides)
    return base


def grant(**overrides):
    base = {"schema_version": 1, "revoked": False, "coolify_uuid": UUID, "service": "mantic-mcp",
            "source_sha": SOURCE, "grant_id": "grant-1", "granted_by": "owner",
            "expires_at": (NOW + timedelta(hours=4)).isoformat()}
    base.update(overrides)
    return base


def attestation(**overrides):
    base = {"schema_version": 1, "signature_verified": True, "attestor_uid": 0, "runner_uid": 1000,
            "policy_digest": "sha256:" + "e" * 64, "service": "mantic-mcp", "source_sha": SOURCE,
            "image_digest": DIGEST, "tests": [{"command": "true", "exit": 0}],
            "changed_paths": ["mcp/mantic-mcp/src/server.ts"],
            "artifact_manifest_digest": "sha256:" + "d" * 64}
    base.update(overrides)
    # Only an attestation verified against real key material is admitted; the
    # fixture models that outcome, exactly like load_artifacts does.
    return gate.VerifiedAttestation(base)


class FakeHost:
    """Records every host mutation; models one Coolify service and its image."""

    def __init__(self, compose=COMPOSE, service_status="running:healthy",
                 container_status="Up 2 minutes (healthy)", revision=SOURCE,
                 images=None, probe="200"):
        self.calls = []
        self.compose = compose
        self.service_status = service_status
        self.container_status = container_status
        self.revision = revision
        self.images = dict(images or {})
        self.probe_result = probe

    # --- docker -----------------------------------------------------------
    def docker(self, *args, timeout=3600):
        self.calls.append(("docker",) + args)
        if args[0] == "image" and args[1] == "inspect":
            fmt = args[3] if len(args) > 3 else ""
            reference = args[-1]
            if "{{.Id}}" in fmt:
                return "sha256:imageid"
            if "RepoDigests" in fmt:
                known = self.images.get(reference)
                if known is None:
                    known = reference.split("@")[1] if "@" in reference else PREVIOUS
                return reference.split("@")[0] + "@" + known
            if "Labels" in fmt:
                return self.revision
        if args[0] == "ps":
            return self.container_status
        if args[0] == "push":
            return ""
        if args[0] == "pull":
            return ""
        raise AssertionError(f"unexpected docker call {args}")

    def docker_build(self, argv, log_path):
        self.calls.append(("build",) + tuple(argv))
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
        Path(log_path).write_text("built\n", encoding="utf-8")

    # --- coolify ----------------------------------------------------------
    def coolify(self, method, path, body=None):
        self.calls.append(("coolify", method, path))
        if method == "GET" and path.startswith("/services/"):
            return 200, {"docker_compose_raw": self.compose, "status": self.service_status}
        if method == "PATCH":
            self.compose = base64.b64decode(body["docker_compose_raw"]).decode()
            return 200, {}
        if method == "POST" and path == "/deploy":
            return 200, {"deployment_uuid": "dep-1"}
        raise AssertionError(f"unexpected coolify call {method} {path}")

    def probe(self, url):
        self.calls.append(("probe", url))
        return self.probe_result

    # --- assertions -------------------------------------------------------
    def mutations(self):
        return [call for call in self.calls
                if call[0] == "build" or (call[0] == "docker" and call[1] == "push")
                or (call[0] == "coolify" and call[1] in ("PATCH", "POST"))]


def transport_for(host):
    return delivery.Transport(host)


class BuildStageTests(unittest.TestCase):
    """`--mode prepare`: evaluate_build gates docker build and push."""

    def prepare(self, host, **kwargs):
        bundle = kwargs.pop("bundle", None) or {"request": request(), "grant": grant()}
        with patch.object(delivery, "STATE_ROOT", Path(tempfile.mkdtemp())):
            return evaluate_build(kwargs.pop("manifest", manifest("approved")), bundle["request"],
                                  grant=bundle.get("grant"), now=NOW,
                                  expected_source_sha=kwargs.pop("expected_source_sha", SOURCE))

    def test_build_admission_needs_no_attestation(self):
        record = self.prepare(FakeHost())
        self.assertTrue(record["admit_build"])
        self.assertEqual(record["coolify_uuid"], UUID)

    def test_held_lane_without_grant_cannot_build(self):
        bundle = {"request": request(), "grant": None}
        with self.assertRaises(Denied) as caught:
            self.prepare(FakeHost(), bundle=bundle, manifest=manifest("hold"))
        self.assertEqual(str(caught.exception), "release_lane_on_hold")

    def test_unreviewed_merge_cannot_build(self):
        bundle = {"request": request(approval=None), "grant": grant()}
        with self.assertRaises(Denied) as caught:
            self.prepare(FakeHost(), bundle=bundle)
        self.assertEqual(str(caught.exception), "independent_review_missing")

    def test_changed_head_after_review_cannot_build(self):
        approval = request()["approval"] | {"approved_sha": "e" * 40}
        bundle = {"request": request(approval=approval), "grant": grant()}
        with self.assertRaises(Denied) as caught:
            self.prepare(FakeHost(), bundle=bundle)
        self.assertEqual(str(caught.exception), "pr_head_changed_after_review")

    def test_unauthorized_uuid_cannot_build(self):
        bundle = {"request": request(coolify_uuid="0" * 24), "grant": grant()}
        with self.assertRaises(Denied) as caught:
            self.prepare(FakeHost(), bundle=bundle)
        self.assertEqual(str(caught.exception), "coolify_uuid_mismatch")

    def test_unreviewed_main_merge_cannot_build(self):
        bundle = {"request": request(merge_sha="f" * 40), "grant": grant()}
        with self.assertRaises(Denied) as caught:
            self.prepare(FakeHost(), bundle=bundle)
        self.assertEqual(str(caught.exception), "source_sha_not_merged_source")

    def test_expired_grant_cannot_build(self):
        bundle = {"request": request(), "grant": grant(expires_at=(NOW - timedelta(minutes=1)).isoformat())}
        with self.assertRaises(Denied) as caught:
            self.prepare(FakeHost(), bundle=bundle)
        self.assertEqual(str(caught.exception), "grant_expired")

    def test_prepare_builds_and_pushes_only_after_admission(self):
        host = FakeHost()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "mcp" / "mantic-mcp").mkdir(parents=True,exist_ok=True)
            (Path(tmp) / "mcp" / "mantic-mcp" / "Dockerfile.http").write_text("FROM scratch\n", encoding="utf-8")
            with patch.object(delivery, "STATE_ROOT", Path(tmp)), \
                    patch.object(delivery, "verify_source", lambda *a: True):
                tag, digest = delivery.prepare(host, tmp, "mantic-mcp", SOURCE)
        self.assertIn("build", [call[0] for call in host.calls])
        self.assertIn(("docker", "push", tag), host.calls)
        self.assertEqual(digest, PREVIOUS)
        build_argv = [call for call in host.calls if call[0] == "build"][0]
        self.assertIn(f"org.opencontainers.image.revision={SOURCE}", build_argv)


class DeployStageTests(unittest.TestCase):
    """`--mode deploy`: run_promotion admits, the transport never rebuilds."""

    def bundle(self, **overrides):
        base = {"request": request(), "grant": grant(), "attestation": attestation()}
        base.update(overrides)
        return base

    def run_deploy(self, host, bundle, state_path=None, lock_path=None, promotion_state="approved"):
        with patch.object(delivery, "STATE_ROOT", Path(tempfile.mkdtemp())), \
                patch.object(delivery, "POLL_SECONDS", 0):
            return controller.run_promotion(manifest(promotion_state), ["mcp/mantic-mcp/src/server.ts"],
                                            lambda service: bundle, transport_for(host),
                                            now=NOW, state_path=state_path, lock_path=lock_path,
                                            source_sha=SOURCE)

    def assert_nothing_happened(self, report, host):
        self.assertFalse(report["promoted"])
        self.assertEqual(host.mutations(), [])
        self.assertIn("local/mantic-mcp:old", host.compose, "running compose must be untouched")

    def test_missing_attestation_deploys_nothing(self):
        host = FakeHost()
        report = self.run_deploy(host, self.bundle(attestation=None))
        self.assertEqual(report["decisions"][0]["reason"], "local_ci_attestation_missing")
        self.assert_nothing_happened(report, host)

    def test_stale_attestation_deploys_nothing(self):
        host = FakeHost()
        report = self.run_deploy(host, self.bundle(attestation=attestation(source_sha="f" * 40)))
        self.assertEqual(report["decisions"][0]["reason"], "attestation_stale_source_sha")
        self.assert_nothing_happened(report, host)

    def test_held_lane_deploys_nothing(self):
        host = FakeHost()
        report = self.run_deploy(host, self.bundle(grant=None), promotion_state="hold")
        self.assertEqual(report["decisions"][0]["reason"], "release_lane_on_hold")
        self.assert_nothing_happened(report, host)

    def test_expired_grant_deploys_nothing(self):
        host = FakeHost()
        report = self.run_deploy(host, self.bundle(grant=grant(expires_at=(NOW - timedelta(minutes=1)).isoformat())))
        self.assertEqual(report["decisions"][0]["reason"], "grant_expired")
        self.assert_nothing_happened(report, host)

    def test_unauthorized_uuid_deploys_nothing(self):
        host = FakeHost()
        report = self.run_deploy(host, self.bundle(request=request(coolify_uuid="0" * 24)))
        self.assertEqual(report["decisions"][0]["reason"], "coolify_uuid_mismatch")
        self.assert_nothing_happened(report, host)

    def test_unreviewed_main_merge_deploys_nothing(self):
        host = FakeHost()
        report = self.run_deploy(host, self.bundle(request=request(merge_sha="f" * 40)))
        self.assertEqual(report["decisions"][0]["reason"], "source_sha_not_merged_source")
        self.assert_nothing_happened(report, host)

    def test_admitted_deploy_patches_compose_and_reads_back(self):
        host = FakeHost(images={f"127.0.0.1:5000/harness-mantic-mcp:{SOURCE[:12]}": DIGEST})
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            with patch.object(delivery, "STATE_ROOT", Path(tmp)), patch.object(delivery, "POLL_SECONDS", 0):
                report = controller.run_promotion(
                    manifest("approved"), ["mcp/mantic-mcp/src/server.ts"], lambda service: self.bundle(),
                    transport_for(host), now=NOW, state_path=state, source_sha=SOURCE)
            self.assertTrue(state.exists())
        self.assertTrue(report["promoted"], report)
        self.assertIn(f"127.0.0.1:5000/harness-mantic-mcp@{DIGEST}", host.compose)
        self.assertNotIn(f"127.0.0.1:5000/harness-mantic-mcp:{SOURCE[:12]}", host.compose,
                         "a mutable tag must never be the deployed image reference")
        self.assertEqual([call[0] for call in host.calls].count("build"), 0,
                         "the deploy transport must never rebuild")
        ps_calls = [call for call in host.calls if call[:2] == ("docker", "ps")]
        self.assertTrue(ps_calls)
        self.assertTrue(all(f"label=coolify.serviceUuid={UUID}" in call for call in ps_calls),
                        "a healthy container from another Coolify service is not release evidence")

    def test_transport_deploys_attested_digest_not_retargetable_tag(self):
        host = FakeHost(images={
            f"127.0.0.1:5000/harness-mantic-mcp:{SOURCE[:12]}": PREVIOUS})
        with tempfile.TemporaryDirectory() as tmp, patch.object(delivery, "STATE_ROOT", Path(tmp)):
            deployment = transport_for(host).deploy("mantic-mcp", UUID, "service", DIGEST)
        self.assertEqual(deployment, "dep-1")
        self.assertIn(f"127.0.0.1:5000/harness-mantic-mcp@{DIGEST}", host.compose)
        self.assertNotIn(f"127.0.0.1:5000/harness-mantic-mcp:{SOURCE[:12]}", host.compose)
        self.assertEqual([call for call in host.calls if call[0] == "build"], [])

    def test_transport_rejects_invalid_digest_without_any_host_call(self):
        host = FakeHost()
        for invalid in ("sha256:abc", "not-a-digest", None, "sha256:" + "z" * 64):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(RuntimeError, "invalid immutable image digest"):
                    transport_for(host).deploy("mantic-mcp", UUID, "service", invalid)
        self.assertEqual(host.calls, [])
        self.assertEqual(host.compose, COMPOSE)

    def test_transport_refuses_an_image_with_a_foreign_revision(self):
        host = FakeHost(revision="f" * 40)
        with self.assertRaises(RuntimeError):
            transport_for(host).build("mantic-mcp", SOURCE)

    def test_transport_refuses_when_no_prepared_image_exists(self):
        host = FakeHost()
        host.images[f"127.0.0.1:5000/harness-mantic-mcp:{SOURCE[:12]}"] = None
        host.docker = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("no such image"))
        with self.assertRaises(RuntimeError):
            transport_for(host).build("mantic-mcp", SOURCE)


class TransportTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(delivery, "POLL_SECONDS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_compose_patch_replaces_exactly_one_image_line_and_is_backed_up(self):
        host = FakeHost()
        with tempfile.TemporaryDirectory() as tmp, patch.object(delivery, "STATE_ROOT", Path(tmp)):
            raw, backup = delivery.patch_compose(host, UUID, "mantic-mcp",
                                                 delivery.SERVICES["mantic-mcp"],
                                                 "127.0.0.1:5000/harness-mantic-mcp:" + SOURCE[:12])
            self.assertTrue(backup.exists())
            self.assertEqual(backup.read_text(encoding="utf-8"), raw)
        self.assertIn("127.0.0.1:5000/harness-mantic-mcp:" + SOURCE[:12], host.compose)

    def test_backup_filenames_are_unique_and_never_overwrite_a_previous_snapshot(self):
        host = FakeHost()
        with tempfile.TemporaryDirectory() as tmp, patch.object(delivery, "STATE_ROOT", Path(tmp)):
            _, first = delivery.patch_compose(host, UUID, "mantic-mcp",
                                              delivery.SERVICES["mantic-mcp"],
                                              "127.0.0.1:5000/harness-mantic-mcp:" + SOURCE[:12])
            first_content = first.read_text(encoding="utf-8")
            _, second = delivery.patch_compose(host, UUID, "mantic-mcp",
                                               delivery.SERVICES["mantic-mcp"],
                                               "127.0.0.1:5000/harness-mantic-mcp:" + ("f" * 12))
            self.assertNotEqual(first, second)
            self.assertTrue(first.exists())
            self.assertTrue(second.exists())
            self.assertEqual(first.read_text(encoding="utf-8"), first_content)
            self.assertEqual(first.stat().st_mode & 0o777, 0o600)
            self.assertEqual(second.stat().st_mode & 0o777, 0o600)

    def test_stale_disk_backup_cannot_be_used_as_rollback_authority(self):
        host = FakeHost()
        with tempfile.TemporaryDirectory() as tmp, patch.object(delivery, "STATE_ROOT", Path(tmp)):
            backup_dir = Path(tmp) / "backups"
            backup_dir.mkdir()
            (backup_dir / "mantic-mcp-stale.yml").write_text(
                "services:\n  mantic:\n    image: malicious-stale\n", encoding="utf-8")
            transport = transport_for(host)
            with self.assertRaisesRegex(RuntimeError, "no snapshot from this deployment attempt"):
                transport.rollback("mantic-mcp", UUID)
            self.assertEqual(host.calls, [], "stale backup must never authorize a PATCH/POST")

    def test_failed_deployment_restores_exact_snapshot_once(self):
        class FailingHost(FakeHost):
            def __init__(self):
                super().__init__()
                self.deploy_attempts = 0

            def coolify(self, method, path, body=None):
                if method == "POST" and path == "/deploy":
                    self.deploy_attempts += 1
                    if self.deploy_attempts == 1:
                        self.calls.append(("coolify", method, path))
                        raise RuntimeError("simulated deployment failure")
                return super().coolify(method, path, body)

        host = FailingHost()
        with tempfile.TemporaryDirectory() as tmp, patch.object(delivery, "STATE_ROOT", Path(tmp)):
            transport = transport_for(host)
            with self.assertRaisesRegex(RuntimeError, "simulated deployment failure"):
                transport.deploy("mantic-mcp", UUID, "service", DIGEST)
            self.assertNotEqual(host.compose, COMPOSE, "PATCH must have executed")
            transport.rollback("mantic-mcp", UUID)
            self.assertEqual(host.compose, COMPOSE)
            self.assertEqual(host.deploy_attempts, 2,
                             "one failing deploy and exactly one rollback deploy")
            with self.assertRaisesRegex(RuntimeError, "no snapshot from this deployment attempt"):
                transport.rollback("mantic-mcp", UUID)

    def test_retargeted_legacy_tag_cannot_fake_rollback_digest(self):
        # Exact Compose bytes plus a healthy NEW image are not restoration.
        host = FakeHost(images={"local/mantic-mcp:old": PREVIOUS})
        with tempfile.TemporaryDirectory() as tmp, patch.object(delivery, "STATE_ROOT", Path(tmp)):
            transport = transport_for(host)
            transport.deploy("mantic-mcp", UUID, "service", DIGEST)
            host.images["local/mantic-mcp:old"] = DIGEST
            with patch.object(delivery, "HEALTH_DEADLINE", 0.5), \
                 patch.object(delivery.time, "monotonic", side_effect=[0, 0, 1]):
                with self.assertRaisesRegex(RuntimeError, "rollback compose or live health not verified"):
                    transport.rollback("mantic-mcp", UUID)
        self.assertEqual(host.compose, COMPOSE)

    def test_rollback_coolify_accepted_is_not_success_without_live_health(self):
        host = FakeHost(service_status="running:unhealthy")
        with tempfile.TemporaryDirectory() as tmp, patch.object(delivery, "STATE_ROOT", Path(tmp)):
            transport = transport_for(host)
            delivery.patch_compose(
                host, UUID, "mantic-mcp", delivery.SERVICES["mantic-mcp"],
                f"127.0.0.1:5000/harness-mantic-mcp@{DIGEST}",
                on_backup=lambda backup: transport._rollback_snapshots.__setitem__(
                    ("mantic-mcp", UUID), (backup, PREVIOUS)))
            with patch.object(delivery, "HEALTH_DEADLINE", 0.5), \
                patch.object(delivery, "POLL_SECONDS", 0), \
                 patch.object(delivery.time, "monotonic", side_effect=[0, 0, 1]):
                with self.assertRaisesRegex(RuntimeError, "rollback compose or live health not verified"):
                    transport.rollback("mantic-mcp", UUID)
        self.assertEqual(host.compose, COMPOSE, "Compose must be restored even on failed QA")
        self.assertEqual(host.calls.count(("coolify", "POST", "/deploy")), 1,
                         "an accepted rollback POST must not be repeated or declared healthy")

    def test_compose_patch_refuses_an_ambiguous_image_set(self):
        host = FakeHost(compose=COMPOSE + "  second:\n    image: local/mantic-mcp:also-old\n")
        with tempfile.TemporaryDirectory() as tmp, patch.object(delivery, "STATE_ROOT", Path(tmp)):
            with self.assertRaises(RuntimeError):
                delivery.patch_compose(host, UUID, "mantic-mcp", delivery.SERVICES["mantic-mcp"], "x")
        self.assertEqual(host.mutations(), [])

    def test_health_reports_the_running_digest_and_revision(self):
        host = FakeHost(compose=COMPOSE.replace("local/mantic-mcp:old",
                                               "127.0.0.1:5000/harness-mantic-mcp:" + SOURCE[:12]),
                        images={f"127.0.0.1:5000/harness-mantic-mcp:{SOURCE[:12]}": DIGEST})
        health = transport_for(host).health("mantic-mcp", UUID)
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["digest"], DIGEST)
        self.assertEqual(health["source_sha"], SOURCE)

    def test_other_coolify_service_container_cannot_satisfy_health(self):
        host = FakeHost(compose=COMPOSE.replace(
            "local/mantic-mcp:old",
            f"127.0.0.1:5000/harness-mantic-mcp@{DIGEST}"))
        original_docker = host.docker

        def only_other_service_is_healthy(*args, **kwargs):
            if args[0] == "ps":
                self.assertIn(f"label=coolify.serviceUuid={UUID}", args,
                              "ps must bind healthy container to this exact resource")
                host.calls.append(("docker",) + args)
                return ""  # target UUID has no matching running container
            return original_docker(*args, **kwargs)

        host.docker = only_other_service_is_healthy
        status = transport_for(host).health("mantic-mcp", UUID)
        self.assertEqual(status["status"], "unhealthy")
        self.assertTrue(any(call[0:2] == ("docker", "ps") for call in host.calls))

    def test_multiple_uuid_matched_containers_must_not_pass_health(self):
        # A second container with the same UUID label makes runtime identity
        # ambiguous, even when one or both Docker statuses report healthy.
        for statuses in (
            "Up 2 minutes (healthy)\\nUp 1 minute (unhealthy)",
            "Up 2 minutes (healthy)\\nUp 1 minute (healthy)",
        ):
            with self.subTest(statuses=statuses):
                host = FakeHost(container_status=statuses.replace("\\n", "\n"))
                result = transport_for(host).health("mantic-mcp", UUID)
                self.assertEqual(result["status"], "unhealthy")
                self.assertEqual(host.mutations(), [])

    def test_health_is_not_ok_when_the_service_is_unhealthy(self):
        host = FakeHost(service_status="running:unhealthy",
                        images={f"127.0.0.1:5000/harness-mantic-mcp:{SOURCE[:12]}": DIGEST},
                        compose=COMPOSE.replace("local/mantic-mcp:old",
                                                "127.0.0.1:5000/harness-mantic-mcp:" + SOURCE[:12]))
        self.assertNotEqual(transport_for(host).health("mantic-mcp", UUID)["status"], "ok")

    def test_current_reads_the_deployed_digest(self):
        host = FakeHost(images={"local/mantic-mcp:old": PREVIOUS})
        self.assertEqual(transport_for(host).current("mantic-mcp", UUID), PREVIOUS)


class SourceVerificationTests(unittest.TestCase):
    """The build must run on the reviewed tree, verified before docker is invoked."""

    def repo(self):
        import subprocess

        tmp = tempfile.mkdtemp()
        run = lambda *a: subprocess.run(list(a), cwd=tmp, capture_output=True, text=True, check=True)
        run("git", "init", "-q")
        run("git", "config", "user.email", "t@example.invalid")
        run("git", "config", "user.name", "test")
        (Path(tmp) / "mcp" / "mantic-mcp").mkdir(parents=True,exist_ok=True)
        (Path(tmp) / "mcp" / "mantic-mcp" / "Dockerfile.http").write_text("FROM scratch\n", encoding="utf-8")
        run("git", "add", "-A")
        run("git", "commit", "-q", "-m", "reviewed tree")
        sha = run("git", "rev-parse", "HEAD").stdout.strip()
        return tmp, sha, run

    def test_clean_tree_at_the_exact_sha_passes(self):
        repo, sha, _ = self.repo()
        self.assertTrue(delivery.verify_source(repo, sha))

    def test_foreign_head_is_refused(self):
        repo, sha, _ = self.repo()
        with self.assertRaises(Denied) as caught:
            delivery.verify_source(repo, "f" * 40)
        self.assertEqual(str(caught.exception), "source_not_at_approved_sha")

    def test_dirty_worktree_is_refused(self):
        repo, sha, _ = self.repo()
        (Path(repo) / "mcp" / "mantic-mcp" / "Dockerfile.http").write_text("FROM busybox\n", encoding="utf-8")
        with self.assertRaises(Denied) as caught:
            delivery.verify_source(repo, sha)
        self.assertEqual(str(caught.exception), "source_worktree_dirty")

    def test_untracked_build_context_file_is_refused(self):
        repo, sha, _ = self.repo()
        # An untracked file is not in the reviewed SHA but may enter COPY .
        (Path(repo) / "mcp" / "mantic-mcp" / "unreviewed.js").write_text(
            "process.exit(1)\n", encoding="utf-8")
        host = FakeHost()
        with self.assertRaises(Denied) as caught:
            delivery.verify_source(repo, sha)
        self.assertEqual(str(caught.exception), "source_worktree_dirty")
        self.assertEqual(host.calls, [], "untracked content must not reach Docker")

    def test_gitignored_build_context_file_is_refused(self):
        repo, sha, _ = self.repo()
        # .git/info/exclude is not committed; this file would be invisible
        # to ordinary git status but still present in a Docker COPY context.
        (Path(repo) / ".git" / "info" / "exclude").write_text(
            "mcp/mantic-mcp/ignored-build-input.js\n", encoding="utf-8")
        (Path(repo) / "mcp" / "mantic-mcp" / "ignored-build-input.js").write_text(
            "console.log('unreviewed');\n", encoding="utf-8")
        with self.assertRaises(Denied) as caught:
            delivery.verify_source(repo, sha)
        self.assertEqual(str(caught.exception), "source_worktree_dirty")

    def test_non_repository_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(Denied) as caught:
                delivery.verify_source(tmp, SOURCE)
        self.assertEqual(str(caught.exception), "source_unreadable")

    def test_prepare_refuses_before_docker_when_the_tree_is_foreign(self):
        repo, _sha, _ = self.repo()
        host = FakeHost()
        with tempfile.TemporaryDirectory() as tmp, patch.object(delivery, "STATE_ROOT", Path(tmp)):
            with self.assertRaises(Denied) as caught:
                delivery.prepare(host, repo, "mantic-mcp", "f" * 40)
        self.assertEqual(str(caught.exception), "source_not_at_approved_sha")
        self.assertEqual(host.calls, [], "no docker call may happen before the source is verified")


class TransportMapTests(unittest.TestCase):
    """A manifest service the transport does not model must stop the run."""

    def test_transport_rejects_an_unmodelled_service(self):
        host = FakeHost()
        transport = transport_for(host)
        for call in (lambda: transport.build("mcp-edge", SOURCE),
                     lambda: transport.deploy("mcp-edge", UUID, "service", DIGEST),
                     lambda: transport.health("mcp-edge", UUID),
                     lambda: transport.rollback("mcp-edge", UUID)):
            with self.assertRaises(RuntimeError):
                call()
        self.assertEqual(host.calls, [])

    def test_deploy_run_refuses_a_manifest_service_outside_the_transport(self):
        host = FakeHost()
        man = manifest("approved")
        man["other_resources"].append({"id": "mcp-edge", "platform": "coolify",
                                       "coolify_kind": "service", "coolify_uuid": "z" * 24,
                                       "review_required": True, "exact_sha_required": True,
                                       "reviewer_role": "CHO", "promotion_state": "approved"})
        documents = {"request": request(), "grant": grant(), "attestation": attestation()}
        with tempfile.TemporaryDirectory() as tmp, patch.object(delivery, "STATE_ROOT", Path(tmp)), \
                patch.object(delivery, "Host", lambda *a, **k: host), \
                patch.object(delivery, "git_changed_paths",
                             lambda *a, **k: ["mcp/mantic-mcp/src/server.ts", "gateways/mcp-edge/src/x.ts"]), \
                patch.object(delivery, "load_gate_file",
                             side_effect=lambda path, label, require_root=False: (
                                 man if label == "manifest" else documents.get(label))):
            stderr = io.StringIO()
            with patch.object(sys, "stdout", io.StringIO()), patch.object(sys, "stderr", stderr):
                code = delivery.main(["--mode", "deploy", "--repo", ".", "--base-sha", "0" * 40,
                                      "--source-sha", SOURCE, "--artifact-dir", tmp])
        self.assertEqual(code, 1)
        self.assertIn("service_not_in_transport", stderr.getvalue())
        self.assertEqual(host.mutations(), [])


KEY = b"k" * 32


def signed_attestation(source_sha=SOURCE, results=None, **overrides):
    """A real HMAC attestation for the fixture service, as the attester writes it.

    The SHA is a parameter rather than an override because the signature covers
    every field: patching it after signing produces a (correctly) invalid artifact.
    """
    import harness_local_ci_attest as attester

    document = attester.build_attestation(
        "mantic-mcp", source_sha,
        results if results is not None else [{"command": "true", "exit": 0}],
        ["mcp/mantic-mcp/src/server.ts"], DIGEST, KEY, runner_uid=1000,
        policy_digest="sha256:" + "e" * 64)
    document.update(overrides)
    return document


def deliverables(documents):
    """Patch the artifact loader the delivery path uses: controller.load_artifacts."""
    return patch.object(controller, "load_gate_file",
                        side_effect=lambda path, label, require_root=True: documents.get(label))


class MainWiringTests(unittest.TestCase):
    """main() must route prepare through evaluate_build and deploy through run_promotion."""

    def run_main(self, mode, host, *, documents=None, changed=("mcp/mantic-mcp/src/server.ts",),
                 extra=(), source_sha=SOURCE, attestation_key=True,
                 manifest_override=None):
        documents = documents if documents is not None else {
            "request": request(), "grant": grant(), "attestation": signed_attestation()}
        with tempfile.TemporaryDirectory() as tmp, patch.object(delivery, "STATE_ROOT", Path(tmp)), \
                patch.object(delivery, "DELIVERY_LEDGER_OWNER_UID", os.geteuid()), \
                patch.object(delivery, "Host", lambda *a, **k: host), \
                patch.object(delivery, "git_changed_paths", lambda *a, **k: list(changed)), \
                patch.object(delivery, "load_gate_file",
                             side_effect=lambda path, label, require_root=False:
                             manifest_override if manifest_override is not None else manifest()), \
                deliverables(documents), \
                patch.object(controller, "read_trusted_bytes",
                             lambda path, label, require_root=True: KEY):
            (Path(tmp) / "mcp" / "mantic-mcp").mkdir(parents=True,exist_ok=True)
            if "--auto" in extra:
                (Path(tmp) / "delivery").mkdir(mode=0o700)
                if documents.get("request") is not None:
                    # Synthetic request fixture; never a production grant.
                    (Path(tmp) / "mantic-mcp-request.json").write_text("{}", encoding="utf-8")
            if mode == "prepare" or "--auto" in extra:
                (Path(tmp) / "mcp" / "mantic-mcp" / "Dockerfile.http").write_text("FROM scratch\n", encoding="utf-8")
            argv = ["--mode", mode, "--repo", tmp, "--base-sha", "0" * 40,
                    "--source-sha", source_sha, "--artifact-dir", tmp]
            if attestation_key:
                argv += ["--attestation-key", str(Path(tmp) / "key")]
            argv += list(extra)
            stdout = io.StringIO()
            with patch.object(sys, "stdout", stdout), patch.object(sys, "stderr", io.StringIO()):
                code = delivery.main(argv)
        return code, stdout.getvalue()


    def test_auto_missing_ci_policy_refuses_before_build(self):
        host = FakeHost()
        with patch.object(delivery, "check_upstream_source", return_value=SOURCE), \
                patch.object(delivery, "auto_ci_policy", side_effect=Denied("service_not_in_policy")), \
                patch.object(delivery, "auto_prepare_and_attest") as auto:
            code, out = self.run_main("deploy", host,
                documents={"request": request(), "grant": grant(), "attestation": None},
                extra=["--auto", "--now", NOW.isoformat()])
        self.assertEqual(code, 1, out)
        self.assertIn("service_not_in_policy", out)
        self.assertEqual(host.mutations(), [])
        auto.assert_not_called()

    def test_auto_signed_attestation_still_requires_live_ci_policy(self):
        # A valid old HMAC must NOT bypass the current root-owned policy.
        host = FakeHost()
        with patch.object(delivery, "check_upstream_source", return_value=SOURCE), \
                patch.object(delivery, "auto_ci_policy",
                             side_effect=Denied("policy_unavailable")):
            code, out = self.run_main("deploy", host,
                documents={"request": request(), "grant": grant(),
                           "attestation": signed_attestation()},
                extra=["--auto", "--now", NOW.isoformat()])
        self.assertEqual(code, 1, out)
        self.assertIn("policy_unavailable", out)
        self.assertEqual(host.mutations(), [])
        self.assertEqual(host.calls, [])

    def test_auto_signed_attestation_rejects_revoked_policy_digest(self):
        host = FakeHost()
        with patch.object(delivery, "check_upstream_source", return_value=SOURCE), \
                patch.object(delivery, "auto_ci_policy",
                             return_value={"out_dir": "/tmp",
                                           "_verified_digest": "sha256:" + "f" * 64}):
            code, out = self.run_main("deploy", host,
                documents={"request": request(), "grant": grant(),
                           "attestation": signed_attestation()},
                extra=["--auto", "--now", NOW.isoformat()])
        self.assertEqual(code, 1, out)
        self.assertIn("auto_ci_policy_digest_mismatch", out)
        self.assertEqual(host.mutations(), [])
        self.assertEqual(host.calls, [])

    def test_auto_ci_preflights_root_private_key_before_docker(self):
        import harness_local_ci_attest as ci

        host = FakeHost()
        root_policy = {"repo_root": "/tmp/approved-repo",
                       "key_file": "/tmp/root-owned-key", "out_dir": "/tmp"}
        with patch.object(delivery.os, "geteuid", return_value=0), \
                patch.object(ci, "read_trusted_file",
                             side_effect=[b"{}", Denied("signing_key_unavailable")]), \
                patch.object(ci, "validate_policy", return_value=root_policy), \
                patch.object(ci, "policy_commands", return_value=[["/bin/true"]]):
            with self.assertRaisesRegex(Denied, "signing_key_unavailable"):
                delivery.auto_ci_policy("mantic-mcp", "/tmp/approved-repo",
                                        "/tmp/root-owned-key")
        self.assertEqual(host.mutations(), [])
        self.assertEqual(host.calls, [])

    def test_auto_ci_preflights_weak_signing_key(self):
        import harness_local_ci_attest as ci

        root_policy = {"repo_root": "/tmp/approved-repo",
                       "key_file": "/tmp/root-owned-key", "out_dir": "/tmp"}
        with patch.object(delivery.os, "geteuid", return_value=0), \
                patch.object(ci, "read_trusted_file",
                             side_effect=[b"{}", b"short"]), \
                patch.object(ci, "validate_policy", return_value=root_policy), \
                patch.object(ci, "policy_commands", return_value=[["/bin/true"]]):
            with self.assertRaisesRegex(Denied, "signing_key_weak"):
                delivery.auto_ci_policy("mantic-mcp", "/tmp/approved-repo",
                                        "/tmp/root-owned-key")

    def test_auto_approved_release_builds_and_attests_before_promotion(self):
        host = FakeHost(images={
            f"{delivery.GHCR}/harness-mantic-mcp@{DIGEST}": DIGEST})
        with patch.object(delivery, "check_upstream_source", return_value=SOURCE), \
                patch.object(delivery, "auto_ci_policy", return_value={"out_dir": "/tmp"}), \
                patch.object(delivery, "auto_prepare_and_attest",
                             return_value=(attestation(), DIGEST)) as auto:
            code, out = self.run_main("deploy", host,
                documents={"request": request(), "grant": grant(), "attestation": None},
                extra=["--auto", "--now", NOW.isoformat()])
        self.assertEqual(code, 0, out)
        report = json.loads(out)
        self.assertTrue(report["prepared"]["mantic-mcp"]["signed_local_ci"])
        self.assertEqual(report["deployed"]["decisions"][0]["decision"], "promoted")
        auto.assert_called_once()
        self.assertIn(
            ("docker", "pull", f"{delivery.GHCR}/harness-mantic-mcp@{DIGEST}"),
            host.calls)
        self.assertFalse(any(call[0] == "build" or (call[0] == "docker" and call[1] in ("build", "push")) for call in host.calls), "GHCR artifact consumer must never rebuild or repush")

    def test_ghcr_transport_denies_missing_digest_before_pull(self):
        host = FakeHost()
        tx = delivery.Transport(host, registry=delivery.GHCR)
        with self.assertRaisesRegex(RuntimeError, "auto_ghcr_digest_unavailable"):
            tx.build("mantic-mcp", SOURCE)
        self.assertEqual(host.calls, [])

    def test_ghcr_transport_denies_retargeted_digest_before_deploy(self):
        pinned = f"{delivery.GHCR}/harness-mantic-mcp@{DIGEST}"
        host = FakeHost(images={pinned: PREVIOUS})
        tx = delivery.Transport(
            host, registry=delivery.GHCR, expected_digests={"mantic-mcp": DIGEST})
        with self.assertRaisesRegex(RuntimeError, "auto_ghcr_repo_digest_mismatch"):
            tx.build("mantic-mcp", SOURCE)
        self.assertFalse(any(x[0] == "coolify" for x in host.calls))

    def test_ghcr_transport_denies_image_with_wrong_revision(self):
        pinned = f"{delivery.GHCR}/harness-mantic-mcp@{DIGEST}"
        host = FakeHost(revision="f" * 40, images={pinned: DIGEST})
        tx = delivery.Transport(
            host, registry=delivery.GHCR, expected_digests={"mantic-mcp": DIGEST})
        with self.assertRaisesRegex(RuntimeError, "auto_ghcr_source_revision_mismatch"):
            tx.build("mantic-mcp", SOURCE)
        self.assertFalse(any(x[0] == "coolify" for x in host.calls))

    def test_auto_unapproved_release_never_builds(self):
        host = FakeHost()
        with patch.object(delivery, "check_upstream_source", return_value=SOURCE), \
                patch.object(delivery, "auto_ci_policy") as policy, \
                patch.object(delivery, "auto_prepare_and_attest") as auto:
            code, out = self.run_main("deploy", host,
                documents={"request": request(), "grant": None, "attestation": None},
                extra=["--auto", "--now", NOW.isoformat()])
        self.assertEqual(code, 1, out)
        self.assertEqual(host.mutations(), [])
        policy.assert_not_called()
        auto.assert_not_called()

    def test_prepare_mode_denies_a_held_lane_and_builds_nothing(self):
        host = FakeHost()
        code, out = self.run_main("prepare", host,
                                  documents={"request": request(), "grant": None,
                                             "attestation": signed_attestation()})
        self.assertEqual(code, 1)
        self.assertEqual(host.mutations(), [])
        self.assertIn("release_lane_on_hold", out)

    def test_prepare_refuses_evidence_for_another_source_sha(self):
        # CTO finding 1: the CLI --source-sha decides what is built, so a request
        # and grant naming SHA A must deny a build of SHA B before docker runs.
        host = FakeHost()
        code, out = self.run_main("prepare", host, source_sha="9" * 40)
        self.assertEqual(code, 1)
        self.assertEqual(host.mutations(), [])
        self.assertIn("admission_source_sha_mismatch", out)

    def test_multi_service_batch_denial_prevents_any_partial_release(self):
        # One authorized service + an unregistered changed service must not
        # build/push/deploy even the authorized one before the full preflight.
        changes = ("mcp/mantic-mcp/src/server.ts", "mcp/playwright-mcp/src/unreviewed.js")
        for mode in ("prepare", "deploy"):
            host = FakeHost()
            code, out = self.run_main(mode, host, changed=changes,
                                      extra=["--now", NOW.isoformat()])
            self.assertEqual(code, 1, out)
            self.assertIn("unknown_service", out)
            self.assertEqual(host.calls, [], "admission failure must precede all host calls")

    def test_plan_mode_never_mutates(self):
        host = FakeHost()
        code, out = self.run_main("plan", host, extra=["--now", NOW.isoformat()])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(host.mutations(), [])
        self.assertEqual(payload["mode"], "plan")
        self.assertEqual(list(payload["services"]), ["mantic-mcp"])
        self.assertIsNone(payload["deployed"])

    def test_held_unmodelled_resource_does_not_block_managed_plan(self):
        # An explicitly held upstream resource is not this transport's deploy
        # target; its files remain reported as pending, with no host mutation.
        host = FakeHost()
        data = manifest()
        data["other_resources"].append({
            "id": "plasmic", "promotion_state": "hold",
            "auto_deploy_expected": False, "review_required": True})
        code, out = self.run_main("plan", host,
            changed=("mcp/mantic-mcp/src/server.ts", "apps/plasmic/studio/Dockerfile"),
            extra=["--now", NOW.isoformat()], manifest_override=data)
        payload = json.loads(out)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["held_outside_transport"], ["plasmic"])
        self.assertEqual(payload["pending_paths"], ["apps/plasmic/studio/Dockerfile"])
        self.assertEqual(list(payload["services"]), ["mantic-mcp"])
        self.assertEqual(payload["result"], "partial_manual_pending")
        self.assertFalse(payload["release_complete"])
        self.assertEqual(host.mutations(), [])

    def test_manual_only_held_external_is_not_false_success(self):
        host = FakeHost()
        data = manifest()
        data["other_resources"].append({
            "id": "unregistered-fixture", "promotion_state": "hold",
            "auto_deploy_expected": False, "review_required": True})
        code, out = self.run_main("plan", host,
            changed=("unregistered-fixture/README.md",), manifest_override=data)
        payload = json.loads(out)
        self.assertEqual(code, 1, payload)
        self.assertEqual(payload["result"], "held_manual_pending")
        self.assertFalse(payload["release_complete"])
        self.assertEqual(payload["pending_paths"], ["unregistered-fixture/README.md"])
        self.assertEqual(host.mutations(), [])

    def test_unclassified_build_source_denied_before_any_promotion(self):
        # A release of a known service must never claim that an unregistered
        # runtime Dockerfile in the same source range was delivered.
        for mode in ("plan", "deploy"):
            host = FakeHost()
            code, out = self.run_main(mode, host,
                changed=("mcp/mantic-mcp/src/server.ts", "rogue-service/Dockerfile"),
                extra=["--now", NOW.isoformat()])
            self.assertEqual(code, 1, (mode, out))
            self.assertEqual(host.mutations(), [])
            self.assertEqual(out, "")

    def test_unclassified_build_denial_explicitly_reports_incomplete(self):
        host = FakeHost()
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as repo, \
             patch.object(delivery, "Host", return_value=host), \
             patch.object(delivery, "load_gate_file", return_value=manifest()), \
             patch.object(delivery, "git_changed_paths", return_value=[
                 "mcp/mantic-mcp/src/server.ts", "rogue-service/Dockerfile"]), \
             patch.object(sys, "stderr", err):
            (Path(repo) / "mcp" / "mantic-mcp").mkdir(parents=True,exist_ok=True)
            code = delivery.main([
                "--mode", "deploy", "--repo", repo, "--base-sha", "0" * 40,
                "--source-sha", SOURCE])
        self.assertEqual(code, 1)
        response = json.loads(err.getvalue())
        self.assertEqual(response["reason"],
                         "unclassified_build_source:rogue-service")
        self.assertFalse(response["release_complete"])
        self.assertEqual(host.mutations(), [])

    def test_unclassified_nonbuild_change_remains_pending_and_not_complete(self):
        host = FakeHost()
        code, out = self.run_main("plan", host,
            changed=("mcp/mantic-mcp/src/server.ts", "docs/README.md"),
            extra=["--now", NOW.isoformat()])
        payload = json.loads(out)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["pending_paths"], ["docs/README.md"])
        self.assertFalse(payload["release_complete"])
        self.assertEqual(host.mutations(), [])

    def test_ops_infrastructure_dockerfile_is_pending_not_an_unknown_service(self):
        # Regression from live production plan on merged PR #180:
        # ops/repowise/Dockerfile.publisher is infrastructure, not a new
        # runtime service root; it must remain pending and never count as delivered.
        host = FakeHost()
        code, out = self.run_main("plan", host,
            changed=("mcp/mantic-mcp/src/server.ts",
                     "ops/repowise/Dockerfile.publisher"),
            extra=["--now", NOW.isoformat()])
        self.assertEqual(code, 0, out)
        report = json.loads(out)
        self.assertEqual(report["pending_paths"],
                         ["ops/repowise/Dockerfile.publisher"])
        self.assertFalse(report["release_complete"])
        self.assertEqual(host.mutations(), [])

    def test_missing_manual_source_remains_pending_without_build(self):
        host = FakeHost()
        data = manifest()
        data["other_resources"].append({
            "id": "paperclip-mcp", "mode": "manual_pinned",
            "auto_deploy_expected": False, "review_required": True})
        code, out = self.run_main("plan", host,
            changed=("paperclip-mcp/Dockerfile",),
            manifest_override=data)
        payload = json.loads(out)
        self.assertEqual(code, 1, payload)
        self.assertEqual(payload["retired_source_pending"], ["paperclip-mcp"])
        self.assertEqual(payload["pending_paths"], ["paperclip-mcp/Dockerfile"])
        self.assertEqual(payload["result"], "held_manual_pending")
        self.assertFalse(payload["release_complete"])
        self.assertEqual(payload["admitted"], [])
        self.assertEqual(host.mutations(), [])

    def test_missing_expected_build_source_is_refused(self):
        host = FakeHost()
        data = manifest()
        data["other_resources"].append({
            "id": "paperclip-mcp", "auto_deploy_expected": True,
            "review_required": True})
        code, out = self.run_main("plan", host,
            changed=("paperclip-mcp/Dockerfile",),
            manifest_override=data)
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(host.mutations(), [])

    def test_held_unreviewed_resource_is_not_silently_skipped(self):
        host = FakeHost()
        data = manifest()
        data["other_resources"].append({
            "id": "plasmic", "promotion_state": "hold",
            "auto_deploy_expected": True, "review_required": False})
        code, out = self.run_main("plan", host,
            changed=("apps/plasmic/README.md",), manifest_override=data)
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(host.mutations(), [])

    def test_scoped_plan_admits_one_service_and_preserves_pending_paths(self):
        # Root-owned, per-UUID gates still apply; an explicitly scoped release
        # cannot claim unrelated folders were delivered.
        host = FakeHost()
        code, out = self.run_main(
            "plan", host,
            changed=("mcp/mantic-mcp/src/server.ts", "mcp/playwright-mcp/src/unreviewed.ts",
                     "apps/plasmic/src/core.ts", "unregistered-fixture/data/index.ts"),
            extra=["--service", "mantic-mcp", "--now", NOW.isoformat()])
        report = json.loads(out)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["scope"], "mantic-mcp")
        self.assertEqual(report["result"], "ok_scoped")
        self.assertEqual(list(report["services"]), ["mantic-mcp"])
        self.assertEqual(report["admitted"], ["mantic-mcp"])
        self.assertEqual(report["pending_paths"],
                         ["apps/plasmic/src/core.ts", "mcp/playwright-mcp/src/unreviewed.ts",
                          "unregistered-fixture/data/index.ts"])
        self.assertEqual(host.calls, [])

    def test_scoped_plan_does_not_skip_service_approval_or_signed_ci(self):
        host = FakeHost()
        code, out = self.run_main(
            "plan", host,
            documents={"request": request(), "grant": None,
                       "attestation": signed_attestation()},
            changed=("mcp/mantic-mcp/src/server.ts", "mcp/playwright-mcp/src/x.ts"),
            extra=["--service", "mantic-mcp", "--now", NOW.isoformat()])
        self.assertEqual(code, 1)
        self.assertIn("release_lane_on_hold", out)
        self.assertEqual(host.calls, [])

    def test_scoped_service_must_exist_in_exact_diff(self):
        host = FakeHost()
        code, out = self.run_main("plan", host,
                                  changed=("mcp/plasmic-mcp/src/index.ts",),
                                  extra=["--service", "mantic-mcp"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(host.calls, [])

    def test_scoped_deploy_only_touches_admitted_service(self):
        host = FakeHost(images={
            f"127.0.0.1:5000/harness-mantic-mcp:{SOURCE[:12]}": DIGEST})
        with patch.object(delivery.os, "geteuid", return_value=0):
            code, out = self.run_main(
                "deploy", host,
                changed=("mcp/mantic-mcp/src/server.ts",
                         "mcp/playwright-mcp/src/unapproved.ts", "unregistered-fixture/data/index.ts"),
                extra=["--service", "mantic-mcp", "--now", NOW.isoformat()])
        report = json.loads(out)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["scope"], "mantic-mcp")
        self.assertEqual(report["result"], "ok_scoped")
        self.assertEqual(report["pending_paths"],
                         ["mcp/playwright-mcp/src/unapproved.ts", "unregistered-fixture/data/index.ts"])
        decisions = report["deployed"]["decisions"]
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0]["service"], "mantic-mcp")
        self.assertEqual(decisions[0]["decision"], "promoted")

    def test_nonroot_cannot_perform_scoped_deploy(self):
        host = FakeHost()
        with patch.object(delivery.os, "geteuid", return_value=1000):
            code, out = self.run_main(
                "deploy", host, changed=("mcp/mantic-mcp/src/server.ts",),
                extra=["--service", "mantic-mcp"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(host.calls, [])

    def test_unattended_timer_cannot_use_scoped_release_flag(self):
        host = FakeHost()
        code, out = self.run_main(
            "plan", host, changed=("mcp/mantic-mcp/src/server.ts",),
            extra=["--service", "mantic-mcp", "--auto"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(host.calls, [])

    def test_deploy_mode_denies_without_attestation_and_never_deploys(self):
        host = FakeHost()
        code, out = self.run_main("deploy", host,
                                  documents={"request": request(), "grant": grant(),
                                             "attestation": None},
                                  extra=["--now", NOW.isoformat()])
        payload = json.loads(out or "{}")
        self.assertEqual(code, 1)
        self.assertEqual(host.mutations(), [])
        self.assertEqual(payload["result"], "denied")
        self.assertIn("attestation", json.dumps(payload["denied"]))
        self.assertIsNone(payload.get("deployed"))

    def test_plan_with_missing_attestation_denies_without_host_mutation(self):
        host = FakeHost()
        code, out = self.run_main("plan", host,
                                  documents={"request": request(), "grant": grant(),
                                             "attestation": None},
                                  extra=["--now", NOW.isoformat()])
        self.assertEqual(code, 1)
        self.assertIn("attestation", out)
        self.assertEqual(host.mutations(), [])

    def test_deploy_denies_a_forged_signature_verified_artifact(self):
        # CTO finding 2: a raw JSON artifact claiming signature_verified=true used
        # to satisfy admission. It is now refused before any transport call.
        host = FakeHost()
        forged = dict(attestation())
        self.assertIs(forged["signature_verified"], True)
        code, out = self.run_main("deploy", host,
                                  documents={"request": request(), "grant": grant(),
                                             "attestation": forged})
        payload = json.loads(out or "{}")
        self.assertEqual(code, 1)
        self.assertEqual(host.mutations(), [])
        self.assertIn("attestation_signature_invalid", json.dumps(payload["denied"]))
        self.assertEqual(payload["result"], "denied")

    def test_deploy_denies_when_the_attestation_key_is_missing(self):
        host = FakeHost()
        code, out = self.run_main("deploy", host, attestation_key=False)
        payload = json.loads(out or "{}")
        self.assertEqual(code, 1)
        self.assertEqual(host.mutations(), [])
        self.assertIn("attestation_key_missing", json.dumps(payload["denied"]))

    def test_attestation_test_commands_are_never_executed(self):
        # "never invoke root-host arbitrary commands": an attestation carries the
        # commands the attester ran, and the delivery path only ever reads them.
        marker = "/bin/sh -c touch /root/pwned"
        host = FakeHost()
        documents = {"request": request(), "grant": grant(),
                     "attestation": signed_attestation(results=[{"command": marker, "exit": 0}])}
        code, out = self.run_main("deploy", host, documents=documents,
                                  extra=["--now", NOW.isoformat()])
        self.assertEqual(code, 1, out)
        self.assertNotIn("pwned", json.dumps([str(call) for call in host.calls]))


class AutoModeTests(unittest.TestCase):
    """`--auto` is the timer's invocation: exact operator input or a denial."""

    def repo(self, commits=2):
        import subprocess

        tmp = tempfile.mkdtemp()
        run = lambda *a: subprocess.run(list(a), cwd=tmp, capture_output=True, text=True, check=True)
        run("git", "init", "-q")
        run("git", "config", "user.email", "t@example.invalid")
        run("git", "config", "user.name", "test")
        (Path(tmp) / "mcp" / "mantic-mcp").mkdir(parents=True,exist_ok=True)
        target = Path(tmp) / "mcp" / "mantic-mcp" / "Dockerfile.http"
        target.write_text("FROM scratch\n", encoding="utf-8")
        run("git", "add", "-A")
        run("git", "commit", "-q", "-m", "base")
        first = run("git", "rev-parse", "HEAD").stdout.strip()
        for index in range(1, commits):
            target.write_text(f"FROM scratch\n# {index}\n", encoding="utf-8")
            run("git", "add", "-A")
            run("git", "commit", "-q", "-m", f"change {index}")
        return tmp, first, run("git", "rev-parse", "HEAD").stdout.strip()

    def documents_for(self, source_sha):
        """Evidence bound to the SHA the operator's range names."""
        return {"request": request(source_sha=source_sha, merge_sha=source_sha),
                "grant": grant(source_sha=source_sha),
                "attestation": signed_attestation(source_sha=source_sha)}

    def run_auto(self, repo, state_dir, mode="plan", host=None, documents=None,
                 source_sha=SOURCE, environ=None, parity_error=None, source_error=None,
                 manifest_override=None, extra=()):
        host = host or FakeHost()
        explicit_documents = documents is not None
        documents = documents if documents is not None else self.documents_for(source_sha)
        if explicit_documents:
            # Only the real root gate writer creates request artifacts; this
            # marker models an existing request, never a new release grant.
            Path(state_dir).mkdir(parents=True, exist_ok=True)
            (Path(state_dir) / "mantic-mcp-request.json").write_text("{}", encoding="utf-8")
        environment = {k: v for k, v in (environ or {}).items() if v is not None}
        with patch.object(delivery, "STATE_ROOT", Path(state_dir)), \
                patch.object(delivery, "DELIVERY_LEDGER_OWNER_UID", os.geteuid()), \
                patch.object(delivery, "check_upstream_source",
                             side_effect=source_error, return_value=SOURCE), \
                patch.object(delivery, "POLL_SECONDS", 0), \
                patch.object(delivery, "Host", lambda *a, **k: host), \
                patch.object(delivery, "load_gate_file",
                             side_effect=lambda path, label, require_root=False:
                             manifest_override if manifest_override is not None else manifest()), \
                deliverables(documents), \
                patch.object(controller, "read_trusted_bytes",
                             lambda path, label, require_root=True: KEY), \
                patch.dict(os.environ, environment, clear=False), \
                patch.dict(os.environ, {k: v for k, v in {"HARNESS_BASE_SHA": "",
                                                          "HARNESS_SOURCE_SHA": ""}.items()
                                        if k not in environment}):
            argv = ["--mode", mode, "--auto", "--repo", repo, "--state-dir", state_dir,
                    "--artifact-dir", state_dir, "--attestation-key", str(Path(state_dir) / "key"),
                    "--now", NOW.isoformat(), *extra]
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch.object(sys, "stdout", stdout), patch.object(sys, "stderr", stderr):
                code = delivery.main(argv)
        return code, stdout.getvalue() + stderr.getvalue(), host

    def test_the_installed_timer_invocation_is_accepted(self):
        # The legacy unit ran `--auto` with nothing else; the old adapter exited 2
        # on that. The reviewed invocation must parse.
        delivery.build_parser().parse_args(["--mode", "deploy", "--auto"])
        delivery.build_parser().parse_args(["--auto"])

    def test_auto_uses_the_exact_range_from_the_unit_environment(self):
        repo, base, head = self.repo()
        code, out, host = self.run_auto(repo, tempfile.mkdtemp(), source_sha=head,
                                        environ={"HARNESS_BASE_SHA": base,
                                                 "HARNESS_SOURCE_SHA": head})
        payload = json.loads(out)
        self.assertEqual(code, 0, out)
        self.assertEqual(payload["source_sha"], head)
        self.assertEqual(list(payload["services"]), ["mantic-mcp"])
        self.assertEqual(host.mutations(), [])

    def test_auto_follows_verified_fast_forward_checkout_not_stale_pin(self):
        repo, base, head = self.repo(commits=3)
        previous = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=repo,
                                  check=True, capture_output=True, text=True).stdout.strip()
        self.assertNotEqual(previous, head)
        code, out, host = self.run_auto(
            repo, tempfile.mkdtemp(), source_sha=head,
            environ={"HARNESS_BASE_SHA": base, "HARNESS_SOURCE_SHA": previous})
        payload = json.loads(out)
        self.assertEqual(code, 0, out)
        self.assertEqual(payload["source_sha"], head)
        self.assertFalse(payload["release_complete"])
        self.assertEqual(host.mutations(), [])

    def test_auto_does_not_invent_base_or_allow_source_rewind(self):
        repo, base, head = self.repo(commits=3)
        previous = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=repo,
                                  check=True, capture_output=True, text=True).stdout.strip()
        for candidate_base, candidate_pin in (
            ("f" * 40, previous), (base, "0" * 40)):
            code, out, host = self.run_auto(
                repo, tempfile.mkdtemp(), source_sha=head,
                environ={"HARNESS_BASE_SHA": candidate_base,
                         "HARNESS_SOURCE_SHA": candidate_pin})
            self.assertEqual(code, 1, out)
            self.assertIn("auto_source_not_fast_forward", out)
            self.assertEqual(host.mutations(), [])

    def test_auto_does_not_override_explicit_operator_source_pin(self):
        repo, base, head = self.repo(commits=3)
        previous = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=repo,
                                  check=True, capture_output=True, text=True).stdout.strip()
        code, out, host = self.run_auto(
            repo, tempfile.mkdtemp(), source_sha=previous,
            environ={"HARNESS_BASE_SHA": base, "HARNESS_SOURCE_SHA": previous},
            extra=["--source-sha", previous])
        payload = json.loads(out)
        self.assertEqual(code, 0, out)
        self.assertEqual(payload["source_sha"], previous)
        self.assertEqual(host.mutations(), [])

    def test_auto_rejects_untracked_build_source_before_any_mutation(self):
        repo, base, head = self.repo(commits=3)
        previous = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=repo,
                                  check=True, capture_output=True, text=True).stdout.strip()
        rogue = Path(repo) / "rogue-service"
        rogue.mkdir()
        (rogue / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
        code, out, host = self.run_auto(
            repo, tempfile.mkdtemp(), source_sha=head,
            environ={"HARNESS_BASE_SHA": base, "HARNESS_SOURCE_SHA": previous})
        self.assertEqual(code, 1, out)
        self.assertIn("auto_checkout_dirty", out)
        self.assertEqual(host.mutations(), [])

    def test_auto_checkout_tip_always_needs_live_upstream_parity(self):
        repo, base, head = self.repo(commits=3)
        previous = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=repo,
                                  check=True, capture_output=True, text=True).stdout.strip()
        code, out, host = self.run_auto(
            repo, tempfile.mkdtemp(), source_sha=head,
            environ={"HARNESS_BASE_SHA": base, "HARNESS_SOURCE_SHA": previous},
            source_error=delivery.ParityFailure("source_range_stale"))
        self.assertEqual(code, 1, out)
        self.assertIn("source_parity:source_range_stale", out)
        self.assertEqual(host.mutations(), [])

    def test_auto_without_an_operator_range_fails_closed(self):
        repo, base, head = self.repo()
        code, out, host = self.run_auto(repo, tempfile.mkdtemp(), environ={})
        self.assertEqual(code, 1)
        self.assertIn("auto_source_range_missing", out)
        self.assertEqual(host.mutations(), [])

    def test_auto_rejects_a_malformed_range(self):
        repo, base, head = self.repo()
        code, out, host = self.run_auto(repo, tempfile.mkdtemp(),
                                        environ={"HARNESS_BASE_SHA": "not-a-sha",
                                                 "HARNESS_SOURCE_SHA": head})
        self.assertEqual(code, 1)
        self.assertIn("invalid_base_sha", out)
        self.assertEqual(host.mutations(), [])

    def test_auto_invents_no_state_and_keeps_no_baseline(self):
        # Owner constraint: no additional state system. Nothing is written that a
        # later run could mistake for a delivery baseline.
        repo, base, head = self.repo()
        state_dir = tempfile.mkdtemp()
        code, out, host = self.run_auto(repo, state_dir, mode="plan", source_sha=head,
                                        environ={"HARNESS_BASE_SHA": base,
                                                 "HARNESS_SOURCE_SHA": head})
        self.assertEqual(code, 0, out)
        state_files = sorted(p.name for p in Path(state_dir).iterdir() if p.suffix == ".json")
        self.assertEqual(state_files, [],
                         "the cycle must not create a baseline or any other JSON state")

    def test_auto_reports_no_change_when_the_range_is_empty(self):
        repo, base, head = self.repo()
        state_dir = tempfile.mkdtemp()
        (Path(state_dir) / "delivery.json").write_text(
            json.dumps({"mantic-mcp": {"source_sha": head}}), encoding="utf-8")
        (Path(state_dir) / "delivery.json").chmod(0o600)
        code, out, host = self.run_auto(repo, state_dir, source_sha=head,
                                        environ={"HARNESS_BASE_SHA": head,
                                                 "HARNESS_SOURCE_SHA": head})
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["result"], "source_range_unchanged")
        self.assertEqual(payload["runtime_parity"], "not_claimed")
        self.assertEqual(host.mutations(), [])

    def test_idle_tick_never_claims_running_service_parity(self):
        repo, base, head = self.repo()
        state_dir = tempfile.mkdtemp()
        (Path(state_dir) / "delivery.json").write_text(
            json.dumps({"mantic-mcp": {"source_sha": head}}), encoding="utf-8")
        (Path(state_dir) / "delivery.json").chmod(0o600)
        code, out, host = self.run_auto(
            repo, state_dir, source_sha=head,
            environ={"HARNESS_BASE_SHA": head, "HARNESS_SOURCE_SHA": head})
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out)["runtime_parity"], "not_claimed")
        self.assertEqual(host.mutations(), [])

    def test_empty_global_range_still_finds_service_backlog_from_delivery_ledger(self):
        repo, base, head = self.repo()
        state_dir = tempfile.mkdtemp()
        (Path(state_dir) / "delivery.json").write_text(
            json.dumps({"mantic-mcp": {"source_sha": base}}), encoding="utf-8")
        (Path(state_dir) / "delivery.json").chmod(0o600)
        code, out, host = self.run_auto(
            repo, state_dir, source_sha=head,
            environ={"HARNESS_BASE_SHA": head, "HARNESS_SOURCE_SHA": head})
        report = json.loads(out)
        self.assertEqual(code, 0, out)
        self.assertEqual(list(report["services"]), ["mantic-mcp"])
        self.assertEqual(report["unverified_service_baselines"], [])
        self.assertFalse(report["release_complete"])
        self.assertEqual(host.mutations(), [])

    def test_missing_delivery_ledger_refuses_to_claim_idleness(self):
        repo, base, head = self.repo()
        state_dir = tempfile.mkdtemp()
        code, out, host = self.run_auto(
            repo, state_dir, mode="deploy", source_sha=head,
            environ={"HARNESS_BASE_SHA": head, "HARNESS_SOURCE_SHA": head})
        report = json.loads(out)
        self.assertEqual(code, 1, out)
        self.assertEqual(report["result"], "pending_release_evidence")
        self.assertEqual(report["awaiting_release_evidence"], ["mantic-mcp"])
        self.assertEqual(report["unverified_service_baselines"], ["mantic-mcp"])
        self.assertFalse(report["release_complete"])
        self.assertEqual(host.mutations(), [])

    def test_forged_delivery_ledger_source_sha_denies_before_mutation(self):
        repo, base, head = self.repo()
        state_dir = tempfile.mkdtemp()
        (Path(state_dir) / "delivery.json").write_text(
            json.dumps({"mantic-mcp": {"source_sha": "not-a-sha"}}), encoding="utf-8")
        (Path(state_dir) / "delivery.json").chmod(0o600)
        code, out, host = self.run_auto(
            repo, state_dir, mode="deploy", source_sha=head,
            environ={"HARNESS_BASE_SHA": head, "HARNESS_SOURCE_SHA": head})
        self.assertEqual(code, 1, out)
        self.assertIn("delivery_ledger_invalid_sha:mantic-mcp", out)
        self.assertEqual(host.mutations(), [])

    def test_unmapped_dockerfile_is_not_automatically_a_live_release_target(self):
        repo, base, head = self.repo()
        # Unit fixture's directory is owned by the unprivileged test runner.
        # Production's required ledger UID remains hard-coded to root.
        with patch.object(delivery, "DELIVERY_LEDGER_OWNER_UID", os.geteuid()):
            paths, unknown = delivery.pending_per_service_source_paths(
                repo, head, tempfile.mkdtemp(), {"lanes": [], "other_resources": []})
        self.assertEqual(paths, [])
        self.assertEqual(unknown, [])

    def test_auto_promotes_only_granted_service_and_preserves_other_backlog(self):
        repo, base, head = self.repo(commits=1)
        second = Path(repo) / "mcp" / "playwright-mcp"
        second.mkdir()
        (second / "Dockerfile").write_text("FROM scratch\\n", encoding="utf-8")
        subprocess.run(["git", "-C", repo, "add", "-A"], check=True)
        subprocess.run(["git", "-C", repo, "commit", "-qm", "add second MCP"], check=True)
        head = subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()
        state_dir = tempfile.mkdtemp()
        other = {"id": "playwright-mcp", "coolify_kind": "service",
                 "coolify_uuid": "9e4fzsodixl4qzzap4zg0ntp",
                 "promotion_state": "hold", "review_required": True}
        policy = manifest()
        policy["other_resources"].append(other)
        host = FakeHost(revision=head, images={
            f"127.0.0.1:5000/harness-mantic-mcp:{head[:12]}": DIGEST})
        # The old signed fixture is paired with the current trusted policy.
        with patch.object(delivery, "auto_ci_policy",
                          return_value={"out_dir": state_dir,
                                        "_verified_digest": "sha256:" + "e" * 64}):
            code, out, host = self.run_auto(
                repo, state_dir, mode="deploy", source_sha=head,
                documents=self.documents_for(head), host=host, manifest_override=policy,
                environ={"HARNESS_BASE_SHA": head, "HARNESS_SOURCE_SHA": head})
        report = json.loads(out)
        self.assertEqual(code, 0, out)
        self.assertEqual(report["result"], "partial_release_pending")
        self.assertFalse(report["release_complete"])
        self.assertEqual(report["awaiting_release_evidence"], ["playwright-mcp"])
        self.assertEqual(len(report["deployed"]["decisions"]), 1)
        self.assertEqual(report["deployed"]["decisions"][0]["service"], "mantic-mcp")
        self.assertEqual(report["deployed"]["decisions"][0]["decision"], "promoted")
        self.assertTrue(all("9e4fzsodixl4qzzap4zg0ntp" not in str(call)
                            for call in host.mutations()), "unapproved service must stay untouched")
        ledger = json.loads((Path(state_dir) / "delivery.json").read_text())
        self.assertEqual(ledger["mantic-mcp"]["source_sha"], head)
        self.assertNotIn("playwright-mcp", ledger)

    def test_ledger_valid_sha_from_untrusted_owner_cannot_suppress_a_release(self):
        repo, base, head = self.repo()
        state_dir = tempfile.mkdtemp()
        ledger = Path(state_dir) / "delivery.json"
        ledger.write_text(json.dumps({"mantic-mcp": {"source_sha": head}}), encoding="utf-8")
        ledger.chmod(0o600)
        # Simulate a trusted UID different from the fixture owner even when
        # this suite is run by root. Production still requires fixed UID 0.
        with patch.object(delivery, "DELIVERY_LEDGER_OWNER_UID", os.geteuid() + 1):
            with self.assertRaises(Denied) as caught:
                delivery.pending_per_service_source_paths(repo, head, state_dir, manifest())
        self.assertEqual(str(caught.exception), "delivery_ledger_directory_untrusted")

    def test_symlinked_delivery_ledger_fails_closed_with_zero_mutations(self):
        repo, base, head = self.repo()
        state_dir = tempfile.mkdtemp()
        outside = Path(tempfile.mkdtemp()) / "source.json"
        outside.write_text(json.dumps({"mantic-mcp": {"source_sha": head}}))
        (Path(state_dir) / "delivery.json").symlink_to(outside)
        code, out, host = self.run_auto(
            repo, state_dir, mode="deploy", source_sha=head,
            environ={"HARNESS_BASE_SHA": head, "HARNESS_SOURCE_SHA": head})
        self.assertEqual(code, 1, out)
        self.assertIn("delivery_ledger_file_untrusted", out)
        self.assertEqual(host.mutations(), [])

    def test_unprivate_delivery_directory_denied_before_release(self):
        repo, base, head = self.repo()
        state_dir = tempfile.mkdtemp()
        Path(state_dir).chmod(0o755)
        code, out, host = self.run_auto(
            repo, state_dir, mode="deploy", source_sha=head,
            environ={"HARNESS_BASE_SHA": head, "HARNESS_SOURCE_SHA": head})
        self.assertEqual(code, 1, out)
        self.assertIn("delivery_ledger_directory_untrusted", out)
        self.assertEqual(host.mutations(), [])

    def test_world_readable_ledger_with_valid_sha_denied(self):
        repo, base, head = self.repo()
        state_dir = tempfile.mkdtemp()
        ledger = Path(state_dir) / "delivery.json"
        ledger.write_text(json.dumps({"mantic-mcp": {"source_sha": head}}))
        ledger.chmod(0o644)
        code, out, host = self.run_auto(
            repo, state_dir, mode="deploy", source_sha=head,
            environ={"HARNESS_BASE_SHA": head, "HARNESS_SOURCE_SHA": head})
        self.assertEqual(code, 1, out)
        self.assertIn("delivery_ledger_file_untrusted", out)
        self.assertEqual(host.mutations(), [])

    def test_auto_nonempty_range_rejects_stale_upstream_without_host_mutation(self):
        repo, base, head = self.repo()
        code, out, host = self.run_auto(
            repo, tempfile.mkdtemp(), source_sha=head,
            environ={"HARNESS_BASE_SHA": base, "HARNESS_SOURCE_SHA": head},
            source_error=delivery.ParityFailure("source_range_stale"))
        self.assertEqual(code, 1, out)
        self.assertIn("source_parity:source_range_stale", out)
        self.assertEqual(host.mutations(), [])

    def test_auto_denies_a_held_lane_without_touching_the_host(self):
        repo, base, head = self.repo()
        documents = self.documents_for(head)
        documents["grant"] = None
        code, out, host = self.run_auto(repo, tempfile.mkdtemp(), mode="deploy", documents=documents,
                                        source_sha=head,
                                        environ={"HARNESS_BASE_SHA": base,
                                                 "HARNESS_SOURCE_SHA": head})
        self.assertEqual(code, 1, out)
        self.assertEqual(host.mutations(), [])
        self.assertIn("release_lane_on_hold", out)

    def test_explicit_mode_still_requires_both_shas(self):
        args = delivery.build_parser().parse_args(["--mode", "plan"])
        with self.assertRaises(Denied) as caught:
            delivery.resolve_source_range(args, environ={})
        self.assertEqual(str(caught.exception), "sha_arguments_required")


if __name__ == "__main__":
    unittest.main()



class AutoMainCycleTests(unittest.TestCase):
    """Trusted-main lane: changed auto services only, plan mutates nothing."""

    BASE = "e" * 40
    DEPLOY_DIGEST = "sha256:" + "d" * 64

    def manifest(self):
        return {"lanes": [], "other_resources": [{
            "id": "mantic-mcp", "platform": "coolify", "coolify_kind": "service",
            "coolify_uuid": UUID, "auto_deploy_expected": True,
        }]}

    def cycle(self, mode, *, prepare_error=None):
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        args = SimpleNamespace(repo="/repo", mode=mode, state_dir="/state",
                               manifest="ops/release-lanes.json")
        out = io.StringIO()
        with patch.object(delivery, "sync_checkout_to_main", return_value=SOURCE) as sync, \
                patch.object(delivery, "load_gate_file",
                             return_value=self.manifest()) as load_manifest, \
                patch.object(delivery, "read_private_delivery_ledger",
                             return_value={"mantic-mcp": {"source_sha": self.BASE}}), \
                patch.object(delivery, "git_changed_paths",
                             return_value=["mcp/mantic-mcp/Dockerfile"]), \
                patch.object(delivery, "SERVICES", {"mantic-mcp": {
                    "folder": "mcp/mantic-mcp", "dockerfile": "Dockerfile",
                    "image_prefix": "local/mantic-mcp", "health_url": None}}), \
                patch.object(delivery, "Transport", return_value=object()), \
                patch.object(delivery, "prepare", side_effect=prepare_error,
                             return_value=("tag", self.DEPLOY_DIGEST)) as prepare, \
                patch.object(delivery, "run_promotion",
                             return_value={"result": "promoted",
                                           "decisions": [{"service": "mantic-mcp",
                                                          "decision": "promoted"}]}) as promote:
            with redirect_stdout(out):
                try:
                    code = delivery.auto_main_cycle(args, self.manifest(), object())
                except Denied as exc:
                    code = 1
                    print(json.dumps({"result": "denied", "reason": str(exc),
                                      "mode": mode}))
        if mode == "plan":
            load_manifest.assert_called_once_with(
                "/repo/ops/release-lanes.json", "manifest", require_root=False)
            sync.assert_called_once_with("/repo")
        else:
            load_manifest.assert_not_called()
            sync.assert_not_called()
        return code, json.loads(out.getvalue()), prepare, promote

    def test_auto_main_deploy_does_not_build_without_signed_release(self):
        code, report, prepare, promote = self.cycle("deploy")
        self.assertEqual(code, 1)
        self.assertEqual(report["reason"],
                         "auto_main_requires_signed_release_artifacts")
        prepare.assert_not_called()
        promote.assert_not_called()

    def test_auto_main_prepare_does_not_build_or_promote(self):
        code, report, prepare, promote = self.cycle("prepare")
        self.assertEqual(code, 1)
        self.assertEqual(report["reason"],
                         "auto_main_requires_signed_release_artifacts")
        prepare.assert_not_called()
        promote.assert_not_called()

    def test_plan_reports_change_and_never_builds(self):
        code, report, prepare, promote = self.cycle("plan")
        self.assertEqual(code, 0)
        self.assertEqual(report["services"][0]["decision"], "would_deploy")
        self.assertEqual(report["result"], "plan")
        prepare.assert_not_called()
        promote.assert_not_called()

    def test_plan_does_not_create_a_pre_admitted_release(self):
        code, report, prepare, promote = self.cycle("plan")
        self.assertEqual(code, 0)
        self.assertEqual(report["result"], "plan")
        prepare.assert_not_called()
        promote.assert_not_called()


class OwnedCoolifyMcpRoutingTests(unittest.TestCase):
    """Source routing is owner-scoped; the running legacy image is matchable."""

    def test_github_ops_mcp_transport_is_modeled_without_release_authorization(self):
        """Transport knowledge must never become release authorization."""
        self.assertIn("github-ops-mcp", delivery.SERVICES)
        # ZARI-557 retired its redundant OCI publication: the app is built
        # natively from Git, so no GHCR source can be admitted for it.
        self.assertNotIn("github-ops-mcp", delivery.GHCR_SOURCE_SERVICES)
        spec = delivery.SERVICES["github-ops-mcp"]
        self.assertEqual((spec["folder"], spec["dockerfile"]),
                         ("mcp/github-mcp", "Dockerfile"))
        self.assertIsNone(spec["health_url"])
        self.assertEqual(
            delivery.image_reference("github-ops-mcp", DIGEST, delivery.GHCR),
            f"ghcr.io/jtrtdhrst/harness-github-ops-mcp@{DIGEST}")

    def test_canonical_owner_and_owned_digest(self):
        self.assertEqual(delivery.REPO, "jtrtdhrst/harness-zar-i-szlif")
        self.assertEqual(delivery.GHCR, "ghcr.io/jtrtdhrst")
        self.assertIn("coolify-mcp", delivery.GHCR_SOURCE_SERVICES)
        spec = delivery.SERVICES["coolify-mcp"]
        self.assertEqual((spec["folder"], spec["dockerfile"]),
                         ("mcp/coolify-mcp", "Dockerfile"))
        self.assertIsNone(spec["health_url"])
        self.assertEqual(delivery.image_reference("coolify-mcp", DIGEST, delivery.GHCR),
                         f"ghcr.io/jtrtdhrst/coolify-mcp@{DIGEST}")
        self.assertEqual(delivery.image_reference("mantic-mcp", DIGEST, delivery.GHCR),
                         f"ghcr.io/jtrtdhrst/harness-mantic-mcp@{DIGEST}")

    def test_target_compose_images_and_unrelated_image_refusal(self):
        pattern = delivery.image_pattern(
            "coolify-mcp", delivery.SERVICES["coolify-mcp"], delivery.GHCR)
        self.assertIsNotNone(pattern.search(
            "    image: ghcr.io/stumason/coolify-mcp:3.9.0\n"))
        self.assertIsNotNone(pattern.search(
            f"    image: ghcr.io/jtrtdhrst/coolify-mcp@{DIGEST}\n"))
        self.assertIsNone(pattern.search(
            "    image: ghcr.io/jtrtdhrst/unrelated@sha256:bad\n"))

    def test_trusted_origin_denies_previous_owner(self):
        import re
        good = "https://github.com/jtrtdhrst/harness-zar-i-szlif.git"
        old = "https://github.com/miloszspyrka-code/harness-zar-i-szlif.git"
        self.assertTrue(any(re.fullmatch(expr, good, flags=re.IGNORECASE)
                            for expr in delivery.TRUSTED_ORIGINS))
        self.assertFalse(any(re.fullmatch(expr, old, flags=re.IGNORECASE)
                             for expr in delivery.TRUSTED_ORIGINS))

    def test_cutover_preserves_state_volume_and_removes_only_legacy_bind(self):
        original = (
            "services:\n"
            "  coolify-mcp:\n"
            "    image: ghcr.io/stumason/coolify-mcp:3.9.0\n"
            "    volumes:\n"
            "    - coolify-mcp-oauth:/data\n"
            "    - /opt/coolify-mcp/oauth.js:/app/dist/lib/oauth.js:ro\n"
            "volumes:\n"
            "  coolify-mcp-oauth:\n"
        )
        host = FakeHost(compose=original)
        target = delivery.image_reference("coolify-mcp", DIGEST, delivery.GHCR)
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                delivery, "STATE_ROOT", Path(tmp)):
            raw, snapshot = delivery.patch_compose(
                host, UUID, "coolify-mcp", delivery.SERVICES["coolify-mcp"], target)
            self.assertEqual(raw, original)
            self.assertEqual(snapshot.read_text(encoding="utf-8"), original)
        self.assertIn(f"image: {target}", host.compose)
        self.assertIn("- coolify-mcp-oauth:/data", host.compose)
        self.assertIn("  coolify-mcp-oauth:", host.compose)
        self.assertNotIn("/app/dist/lib/oauth.js", host.compose)

    def test_coolify_emitted_quoted_oauth_shadow_bind_and_image(self):
        # Real Coolify-generated Compose wraps scalar image and mount in
        # single quotes. Preserve the OAuth state volume, remove only the
        # legacy mount, and keep exact private rollback snapshot bytes.
        for quote in ("'", '"'):
            with self.subTest(quote=quote):
                original = (
                    "services:\n"
                    "  coolify-mcp:\n"
                    f"    image: {quote}ghcr.io/stumason/coolify-mcp:3.9.0{quote}\n"
                    "    volumes:\n"
                    f"      - {quote}coolify-mcp-oauth:/data{quote}\n"
                    f"      - {quote}/opt/coolify-mcp/oauth.js:/app/dist/lib/oauth.js:ro{quote}\n"
                    "volumes:\n"
                    "  coolify-mcp-oauth:\n"
                )
                host = FakeHost(compose=original)
                target = delivery.image_reference("coolify-mcp", DIGEST, delivery.GHCR)
                with tempfile.TemporaryDirectory() as tmp, patch.object(
                        delivery, "STATE_ROOT", Path(tmp)):
                    raw, snapshot = delivery.patch_compose(
                        host, UUID, "coolify-mcp", delivery.SERVICES["coolify-mcp"], target)
                    self.assertEqual(raw, original)
                    self.assertEqual(snapshot.read_text(encoding="utf-8"), original)
                self.assertIn(f"image: {quote}{target}{quote}", host.compose)
                self.assertIn(f"- {quote}coolify-mcp-oauth:/data{quote}", host.compose)
                self.assertNotIn("/app/dist/lib/oauth.js", host.compose)

    def test_mixed_quote_legacy_bind_denies_before_write(self):
        original = (
            "services:\n  coolify-mcp:\n"
            "    image: ghcr.io/stumason/coolify-mcp:3.9.0\n"
            "    volumes:\n"
            "      - coolify-mcp-oauth:/data\n"
            "      - '/opt/coolify-mcp/oauth.js:/app/dist/lib/oauth.js:ro\"\n"
        )
        host = FakeHost(compose=original)
        with self.assertRaisesRegex(RuntimeError, "unexpected OAuth shadow bind"):
            delivery.patch_compose(
                host, UUID, "coolify-mcp", delivery.SERVICES["coolify-mcp"],
                delivery.image_reference("coolify-mcp", DIGEST, delivery.GHCR))
        self.assertEqual(host.compose, original)

    def test_unrecognized_oauth_shadow_bind_denies_before_provider_write(self):
        original = (
            "services:\n"
            "  coolify-mcp:\n"
            "    image: ghcr.io/stumason/coolify-mcp:3.9.0\n"
            "    volumes:\n"
            "    - coolify-mcp-oauth:/data\n"
            "    - /unexpected/oauth.js:/app/dist/lib/oauth.js:ro\n"
        )
        host = FakeHost(compose=original)
        with self.assertRaisesRegex(RuntimeError, "unexpected OAuth shadow bind"):
            delivery.patch_compose(
                host, UUID, "coolify-mcp", delivery.SERVICES["coolify-mcp"],
                delivery.image_reference("coolify-mcp", DIGEST, delivery.GHCR))
        self.assertEqual(host.compose, original)
        self.assertFalse(any(call[0] == "coolify" and call[1] == "PATCH"
                             for call in host.calls))

    def test_multiple_legacy_oauth_binds_deny_before_provider_write(self):
        original = (
            "services:\n"
            "  coolify-mcp:\n"
            "    image: ghcr.io/stumason/coolify-mcp:3.9.0\n"
            "    volumes:\n"
            "    - coolify-mcp-oauth:/data\n"
            "    - /opt/coolify-mcp/oauth.js:/app/dist/lib/oauth.js:ro\n"
            "    - /opt/coolify-mcp/oauth.js:/app/dist/lib/oauth.js:ro\n"
        )
        host = FakeHost(compose=original)
        with self.assertRaisesRegex(RuntimeError, "unexpected OAuth shadow bind"):
            delivery.patch_compose(
                host, UUID, "coolify-mcp", delivery.SERVICES["coolify-mcp"],
                delivery.image_reference("coolify-mcp", DIGEST, delivery.GHCR))
        self.assertEqual(host.compose, original)
        self.assertFalse(any(call[0] == "coolify" and call[1] == "PATCH"
                             for call in host.calls))

    def test_rejects_repository_prefix_collisions_and_invalid_digests(self):
        pattern = delivery.image_pattern(
            "coolify-mcp", delivery.SERVICES["coolify-mcp"], delivery.GHCR)
        invalid = (
            "ghcr.io/jtrtdhrst/coolify-mcp-attacker:latest",
            "ghcr.io/jtrtdhrst/coolify-mcp.evil:latest",
            "ghcr.io/stumason/coolify-mcp-evil:3.9.0",
            "ghcr.io/jtrtdhrst/coolify-mcp@sha256:bad",
            "ghcr.io/jtrtdhrst/coolify-mcp@sha256:" + "a" * 63 + "X",
            "ghcr.io/jtrtdhrst/coolify-mcp:tag/other",
        )
        for image in invalid:
            with self.subTest(image=image):
                self.assertIsNone(pattern.search(f"    image: {image}\n"))
                host = FakeHost(compose=(
                    "services:\n  coolify-mcp:\n"
                    f"    image: {image}\n"
                    "    volumes:\n"
                    "    - coolify-mcp-oauth:/data\n"
                    "    - /opt/coolify-mcp/oauth.js:/app/dist/lib/oauth.js:ro\n"
                ))
                with self.assertRaisesRegex(RuntimeError, "expected exactly one"):
                    delivery.patch_compose(
                        host, UUID, "coolify-mcp",
                        delivery.SERVICES["coolify-mcp"],
                        delivery.image_reference("coolify-mcp", DIGEST, delivery.GHCR))
                self.assertFalse(any(call[0] == "coolify" and call[1] == "PATCH"
                                     for call in host.calls))

    def test_foreign_service_duplicate_legacy_bind_denied_with_zero_write(self):
        original = (
            "services:\n"
            "  coolify-mcp:\n"
            "    image: ghcr.io/stumason/coolify-mcp:3.9.0\n"
            "    volumes:\n"
            "    - coolify-mcp-oauth:/data\n"
            "    - /opt/coolify-mcp/oauth.js:/app/dist/lib/oauth.js:ro\n"
            "  unrelated-service:\n"
            "    image: example/other:stable\n"
            "    volumes:\n"
            "    - /opt/coolify-mcp/oauth.js:/app/dist/lib/oauth.js:ro\n"
        )
        host = FakeHost(compose=original)
        with self.assertRaisesRegex(RuntimeError, "unexpected OAuth shadow bind"):
            delivery.patch_compose(
                host, UUID, "coolify-mcp", delivery.SERVICES["coolify-mcp"],
                delivery.image_reference("coolify-mcp", DIGEST, delivery.GHCR))
        self.assertEqual(host.compose, original)
        self.assertFalse(any(call[0] == "coolify" and call[1] == "PATCH"
                             for call in host.calls))

    def test_only_target_mount_removed_sibling_service_unchanged(self):
        sibling = (
            "  unrelated-service:\n"
            "    image: example/other:stable\n"
            "    volumes:\n"
            "    - /opt/other/config.yml:/app/config.yml:ro\n"
        )
        original = (
            "services:\n"
            "  coolify-mcp:\n"
            "    image: ghcr.io/stumason/coolify-mcp:3.9.0\n"
            "    volumes:\n"
            "    - coolify-mcp-oauth:/data\n"
            "    - /opt/coolify-mcp/oauth.js:/app/dist/lib/oauth.js:ro\n"
            + sibling
            + "volumes:\n"
            "  coolify-mcp-oauth:\n"
        )
        host = FakeHost(compose=original)
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                delivery, "STATE_ROOT", Path(tmp)):
            source, backup = delivery.patch_compose(
                host, UUID, "coolify-mcp", delivery.SERVICES["coolify-mcp"],
                delivery.image_reference("coolify-mcp", DIGEST, delivery.GHCR))
            self.assertEqual(source, original)
            self.assertEqual(backup.read_text(encoding="utf-8"), original)
        self.assertIn(sibling, host.compose)
        self.assertIn("    - coolify-mcp-oauth:/data", host.compose)
        self.assertNotIn("/app/dist/lib/oauth.js", host.compose)

    def test_shadow_outside_target_volumes_denied_without_write(self):
        original = (
            "services:\n"
            "  coolify-mcp:\n"
            "    image: ghcr.io/stumason/coolify-mcp:3.9.0\n"
            "    volumes:\n"
            "    - coolify-mcp-oauth:/data\n"
            "    environment:\n"
            "    - /opt/coolify-mcp/oauth.js:/app/dist/lib/oauth.js:ro\n"
        )
        host = FakeHost(compose=original)
        with self.assertRaisesRegex(RuntimeError, "ambiguous volumes section"):
            delivery.patch_compose(
                host, UUID, "coolify-mcp", delivery.SERVICES["coolify-mcp"],
                delivery.image_reference("coolify-mcp", DIGEST, delivery.GHCR))
        self.assertEqual(host.compose, original)
        self.assertFalse(any(call[0] == "coolify" and call[1] == "PATCH"
                             for call in host.calls))
