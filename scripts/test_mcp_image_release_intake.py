"""Fail-closed contract tests for MCP image publication -> Coolify release intake.

Each negative case is the control for a way a non-authorizing publisher artifact
could be turned into a promotion for the wrong service, UUID, SHA, digest or
review. The intake never deploys: the positive cases prove the produced request
is exactly what the existing admission gate consumes.
"""
import copy
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import harness_release_admission as gate  # noqa: E402
import mcp_image_release_intake as intake_mod  # noqa: E402

SOURCE = "a" * 40
HEAD = "b" * 40
DIGEST = "sha256:" + "c" * 64
NOW = datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc)
SIX = {
    "emailens-mcp": "16qnapdkj0qqqmeokepdechk",
    "plasmic-mcp": "a6ci2beifbinzckfnneiqnjd",
    "supabase-mcp": "tjit4c8m0kjh8brkmdhyvkde",
    "ubuntu-mcp": "lcnjb3vreec7saihkhan6akh",
    "mantic-mcp": "bioufw4uxwuhmr51ueyahf0u",
    "playwright-mcp": "9e4fzsodixl4qzzap4zg0ntp",
}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


MANIFEST = load(ROOT / "ops/release-lanes.json")
IMAGE_SERVICES = load(ROOT / "ops/coolify/image-services.json")


def lane(manifest, service):
    return next(entry for entry in manifest["other_resources"] if entry["id"] == service)


def template(service, image_services=IMAGE_SERVICES):
    row = next(row for row in image_services["services"] if row["id"] == service)
    return (ROOT / row["template"]).read_text(encoding="utf-8")


def evidence(service="emailens-mcp", **overrides):
    root = "mcp/" + service
    image = "ghcr.io/jtrtdhrst/harness-" + service
    local = "127.0.0.1:5000/harness-" + service
    base = {
        "schema_version": 1,
        "service": service,
        "source_repository": "jtrtdhrst/harness-zar-i-szlif",
        "source_sha": SOURCE,
        "source_root": root,
        "dockerfile": root + "/Dockerfile",
        "image": image,
        "image_digest": DIGEST,
        "local_registry_image": local,
        "local_registry_digest": DIGEST,
        "local_registry_subject": local + "@" + DIGEST,
        "subject": image + "@" + DIGEST,
        "release_authorized": False,
        "production_verified": False,
    }
    base.update(overrides)
    return base


def make_plan(service="emailens-mcp", *, manifest=None, image_services=None,
              template_text=None, **overrides):
    kwargs = {
        "source_sha": SOURCE,
        "pr": 562,
        "head_sha": HEAD,
        "reviewer_agent_id": "cho-agent",
        "producer_agent_id": "harness-engineer",
    }
    kwargs.update(overrides)
    if template_text is None:
        rows = (image_services or IMAGE_SERVICES)["services"]
        row = next((row for row in rows if row["id"] == service), None)
        path = ROOT / row["template"] if row else None
        template_text = path.read_text(encoding="utf-8") if path and path.is_file() else ""
    return intake_mod.intake(
        evidence(service), manifest or MANIFEST, image_services or IMAGE_SERVICES,
        template_text, **kwargs)


def grant(service="emailens-mcp", uuid=None, source_sha=SOURCE, **overrides):
    base = {
        "schema_version": 1,
        "revoked": False,
        "coolify_uuid": uuid or SIX[service],
        "service": service,
        "source_sha": source_sha,
        "grant_id": "grant-zari-562-" + service,
        "granted_by": "coo",
        "expires_at": (NOW + timedelta(hours=4)).isoformat(),
    }
    base.update(overrides)
    return base


def attestation(service="emailens-mcp", digest=DIGEST, source_sha=SOURCE, **overrides):
    base = {
        "schema_version": 1,
        "signature_verified": True,
        "attestor_uid": 0,
        "runner_uid": 1000,
        "policy_digest": "sha256:" + "e" * 64,
        "service": service,
        "source_sha": source_sha,
        "image_digest": digest,
        "tests": [{"command": "python3 -m unittest", "exit": 0}],
        "changed_paths": ["mcp/" + service + "/Dockerfile"],
        "artifact_manifest_digest": "sha256:" + "d" * 64,
    }
    base.update(overrides)
    return gate.VerifiedAttestation(base)


class PositiveIntakeTests(unittest.TestCase):
    def test_every_image_service_gets_one_exact_target(self):
        for service, uuid in SIX.items():
            with self.subTest(service=service):
                plan = make_plan(service)
                self.assertEqual(plan["coolify_uuid"], uuid)
                self.assertEqual(plan["coolify_kind"], "service")
                self.assertEqual(plan["release_image"],
                                 "127.0.0.1:5000/harness-" + service + "@" + DIGEST)
                self.assertIn("image: '127.0.0.1:5000/harness-" + service + "@" + DIGEST,
                              plan["rendered_compose"])
                self.assertNotIn(intake_mod.PLACEHOLDER, plan["rendered_compose"])
                self.assertFalse(plan["release_authorized"])
                self.assertFalse(plan["production_verified"])
                self.assertEqual(plan["request"]["coolify_uuid"], uuid)
                self.assertEqual(plan["request"]["image_digest"], DIGEST)
                self.assertEqual(plan["request"]["merge_sha"], SOURCE)
                self.assertEqual(plan["request"]["approval"]["approved_sha"], HEAD)

    def test_plan_never_claims_a_deploy_or_a_credential(self):
        plan = make_plan()
        self.assertEqual([op["method"] for op in plan["coolify_operations"]],
                         ["GET", "PATCH", "POST"])
        self.assertEqual(plan["coolify_operations"][1]["path"],
                         "/api/v1/services/" + SIX["emailens-mcp"])
        serialized = json.dumps({k: v for k, v in plan.items() if k != "rendered_compose"})
        for forbidden in ("token", "password", "Bearer"):
            self.assertNotIn(forbidden, serialized)
        self.assertIn("rollback_identity", plan["required_external_evidence"])

    def test_generated_request_passes_the_existing_build_admission_gate(self):
        plan = make_plan()
        record = intake_mod.check_admissible(
            plan, MANIFEST, grant(uuid=plan["coolify_uuid"]))
        self.assertTrue(record["admit_build"])
        self.assertEqual(record["source_sha"], SOURCE)
        self.assertEqual(record["coolify_uuid"], SIX["emailens-mcp"])

    def test_generated_request_passes_the_existing_full_admission_gate(self):
        plan = make_plan()
        record = intake_mod.check_admissible(
            plan, MANIFEST, grant(uuid=plan["coolify_uuid"]), attestation())
        self.assertTrue(record["admit"])
        self.assertEqual(record["image_digest"], DIGEST)

    def test_admission_still_rejects_foreign_grant_and_attestation(self):
        plan = make_plan()
        with self.assertRaises(gate.Denied) as caught:
            intake_mod.check_admissible(plan, MANIFEST, grant(uuid="0" * 24))
        self.assertEqual(str(caught.exception), "grant_uuid_mismatch")
        # A grant for another SHA is not evidence for this merged source.
        with self.assertRaises(gate.Denied) as caught:
            intake_mod.check_admissible(plan, MANIFEST, grant(source_sha="d" * 40))
        self.assertEqual(str(caught.exception), "grant_source_sha_mismatch")
        with self.assertRaises(gate.Denied) as caught:
            intake_mod.check_admissible(plan, MANIFEST, grant(),
                                        attestation(digest="sha256:" + "e" * 64))
        self.assertEqual(str(caught.exception), "image_digest_mismatch")


class NegativeIntakeTests(unittest.TestCase):
    def deny(self, reason, service="emailens-mcp", **kwargs):
        with self.assertRaises(gate.Denied) as caught:
            make_plan(service, **kwargs)
        self.assertEqual(str(caught.exception), reason)

    def mutated_manifest(self, service="emailens-mcp", **fields):
        manifest = copy.deepcopy(MANIFEST)
        lane(manifest, service).update(fields)
        return manifest

    def mutated_image_services(self, service="emailens-mcp", **fields):
        image_services = copy.deepcopy(IMAGE_SERVICES)
        next(row for row in image_services["services"]
             if row["id"] == service).update(fields)
        return image_services

    def test_only_the_six_image_auto_main_targets_are_accepted(self):
        self.deny("unknown_service", service="no-such-service")
        self.deny("unsupported_target_kind", service="github-ops-mcp")
        self.deny("release_lane_on_hold",
                  manifest=self.mutated_manifest(promotion_state="hold"))
        self.deny("auto_deploy_not_expected",
                  manifest=self.mutated_manifest(auto_deploy_expected=False))
        self.deny("release_route_not_image_auto_main",
                  manifest=self.mutated_manifest(release_route="coolify_reviewed_digest_manual"))
        self.deny("wrong_reviewer_role",
                  manifest=self.mutated_manifest(reviewer_role="CTO"))
        self.deny("immutable_digest_gate_missing",
                  manifest=self.mutated_manifest(exact_image_digest_required=False))
        self.deny("source_commit_gate_missing",
                  manifest=self.mutated_manifest(source_commit_required_when_source_built=False))

    def test_manifest_and_template_map_must_agree(self):
        self.deny("image_service_mapping_ambiguous",
                  image_services=self.mutated_image_services(
                      coolify_uuid="wronguuidwronguuidwrong"))
        self.deny("template_path_invalid",
                  image_services=self.mutated_image_services(
                      template="ops/coolify/../secret.compose.yaml"))
        duplicate = copy.deepcopy(MANIFEST)
        duplicate["other_resources"].append(copy.deepcopy(lane(duplicate, "emailens-mcp")))
        self.deny("ambiguous_service", manifest=duplicate)

    def test_publisher_evidence_is_bound_to_exact_source_and_identity(self):
        with self.assertRaises(gate.Denied) as caught:
            intake_mod.intake(evidence(source_repository="other/repo"), MANIFEST,
                              IMAGE_SERVICES, template("emailens-mcp"),
                              source_sha=SOURCE, pr=562, head_sha=HEAD,
                              reviewer_agent_id="cho-agent",
                              producer_agent_id="harness-engineer")
        self.assertEqual(str(caught.exception), "publisher_repository_mismatch")
        self.deny("publisher_source_sha_mismatch", source_sha="d" * 40)
        with self.assertRaises(gate.Denied) as caught:
            intake_mod.intake(evidence(source_root="mcp/other"), MANIFEST,
                              IMAGE_SERVICES, template("emailens-mcp"),
                              source_sha=SOURCE, pr=562, head_sha=HEAD,
                              reviewer_agent_id="cho-agent",
                              producer_agent_id="harness-engineer")
        self.assertEqual(str(caught.exception), "publisher_source_root_mismatch")
        with self.assertRaises(gate.Denied) as caught:
            intake_mod.intake(evidence(dockerfile="/etc/passwd"), MANIFEST,
                              IMAGE_SERVICES, template("emailens-mcp"),
                              source_sha=SOURCE, pr=562, head_sha=HEAD,
                              reviewer_agent_id="cho-agent",
                              producer_agent_id="harness-engineer")
        self.assertEqual(str(caught.exception), "publisher_dockerfile_mismatch")
        with self.assertRaises(gate.Denied) as caught:
            intake_mod.intake(evidence(image="ghcr.io/jtrtdhrst/harness-emailens-mcp:latest"),
                              MANIFEST, IMAGE_SERVICES, template("emailens-mcp"),
                              source_sha=SOURCE, pr=562, head_sha=HEAD,
                              reviewer_agent_id="cho-agent",
                              producer_agent_id="harness-engineer")
        self.assertEqual(str(caught.exception), "publisher_image_mismatch")
        with self.assertRaises(gate.Denied) as caught:
            intake_mod.intake(evidence(schema_version=2), MANIFEST, IMAGE_SERVICES,
                              template("emailens-mcp"), source_sha=SOURCE, pr=562,
                              head_sha=HEAD, reviewer_agent_id="cho-agent",
                              producer_agent_id="harness-engineer")
        self.assertEqual(str(caught.exception), "publisher_evidence_schema_invalid")

    def test_shared_consumers_must_see_one_immutable_digest(self):
        with self.assertRaises(gate.Denied) as caught:
            intake_mod.intake(evidence(local_registry_digest="sha256:" + "f" * 64),
                              MANIFEST, IMAGE_SERVICES, template("emailens-mcp"),
                              source_sha=SOURCE, pr=562, head_sha=HEAD,
                              reviewer_agent_id="cho-agent",
                              producer_agent_id="harness-engineer")
        self.assertEqual(str(caught.exception), "publisher_digest_ambiguous")
        with self.assertRaises(gate.Denied) as caught:
            intake_mod.intake(evidence(image_digest="sha256:" + "f" * 64),
                              MANIFEST, IMAGE_SERVICES, template("emailens-mcp"),
                              source_sha=SOURCE, pr=562, head_sha=HEAD,
                              reviewer_agent_id="cho-agent",
                              producer_agent_id="harness-engineer")
        self.assertEqual(str(caught.exception), "publisher_digest_ambiguous")

    def test_publisher_evidence_cannot_claim_authorization(self):
        for field, reason in (("release_authorized", "publisher_evidence_claims_authorization"),
                              ("production_verified", "publisher_evidence_claims_production")):
            with self.subTest(field=field):
                with self.assertRaises(gate.Denied) as caught:
                    intake_mod.intake(evidence(**{field: True}), MANIFEST,
                                      IMAGE_SERVICES, template("emailens-mcp"),
                                      source_sha=SOURCE, pr=562, head_sha=HEAD,
                                      reviewer_agent_id="cho-agent",
                                      producer_agent_id="harness-engineer")
                self.assertEqual(str(caught.exception), reason)

    def test_review_identity_is_independent_and_head_bound(self):
        self.deny("self_review_forbidden", producer_agent_id="cho-agent")
        self.deny("wrong_reviewer_role", reviewer_role="CTO")
        self.deny("invalid_head_sha", head_sha="main")
        self.deny("invalid_pr", pr=0)
        self.deny("invalid_pr", pr=True)

    def test_template_cannot_widen_the_release(self):
        base = template("emailens-mcp")
        self.deny("template_placeholder_count", template_text=base.replace(
            intake_mod.PLACEHOLDER, "127.0.0.1:5000/harness-emailens-mcp:latest"))
        self.deny("template_placeholder_count", template_text=base + "\n# " + intake_mod.PLACEHOLDER)
        self.deny("template_build_context",
                  template_text=base.replace("    pull_policy: missing",
                                             "    pull_policy: missing\n    build: ."))
        self.deny("template_image_mismatch",
                  template_text="# " + intake_mod.PLACEHOLDER + "\n" + base.replace(
                      "'" + intake_mod.PLACEHOLDER + "'",
                      "'127.0.0.1:5000/harness-other-mcp@" + DIGEST + "'"))
        self.deny("template_service_missing",
                  template_text=base.replace("  emailens-mcp:", "  renamed-mcp:"))


if __name__ == "__main__":
    unittest.main()
