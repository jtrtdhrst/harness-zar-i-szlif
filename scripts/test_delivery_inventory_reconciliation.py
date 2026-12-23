"""Reconcile every owned-source delivery target into one explicit route.

This checks the two delivery classes individually against the versioned
inventory, the release contract, the publisher selectors and the delivery
transport:

* image-only Coolify services - exactly one trusted-main OCI publisher and one
  ``coolify_auto_main_digest`` release lane with a reviewed Compose template;
* Git-backed Coolify applications - exactly one native Git build and no OCI
  publication of their source root.

It also fails closed when an owned, source-ready Coolify target has neither a
release lane nor a recorded non-production disposition.

Structural only: it does NOT read live Coolify, attest an image digest,
authorize promotion or prove production E2E.
"""
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import harness_native_delivery as delivery  # noqa: E402
import native_watch_paths as watch_contract  # noqa: E402
from harness_source_roots import source_path_prefix  # noqa: E402
from select_mcp_builds import MCP_BUILD_CONTEXTS  # noqa: E402
from select_owned_runtime_builds import (NATIVE_GIT_APPS,  # noqa: E402
                                        PUSH_PUBLISH_EXCLUDED, SERVICE_ROOTS)

WORKFLOWS = ROOT / ".github" / "workflows"
# A source-ready target outside the production release contract must say why.
ALLOWED_DISPOSITIONS = {"staging_publisher_only"}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def entries_of(manifest):
    return {entry["id"]: entry
            for entry in manifest["lanes"] + manifest["other_resources"]}


def assert_image_routes(image_uuids, entries, ghcr_services):
    """The six image-only services are held rollback identities after cutover."""
    image_ids = set(image_uuids)
    digest_lanes = {entry["id"] for entry in entries.values()
                    if entry.get("release_route") == "coolify_auto_main_digest"}
    assert digest_lanes == image_ids, (
        "digest lanes and image-service templates differ: "
        f"{sorted(digest_lanes)} != {sorted(image_ids)}")
    assert set(ghcr_services) == image_ids | {"coolify-mcp"}, (
        "GHCR source services must be exactly the image services plus coolify-mcp")
    for name, uuid in image_uuids.items():
        lane = entries[name]
        assert lane.get("coolify_uuid") == uuid, name
        assert lane.get("coolify_kind") == "service", name
        # The native Git application is the active production target; the
        # image service is preserved for rollback and must not auto-promote.
        assert lane.get("post_cutover_role") == "rollback_only", name
        assert lane.get("promotion_state") == "hold", name
        assert lane.get("auto_deploy_expected") is False, name
        assert lane.get("review_required") is True, name
        assert lane.get("reviewer_role") == "CHO", name


def assert_watch_contract(name, watch_paths):
    """The narrowed native watch list must match the reviewed audit."""
    try:
        watch_contract.validate_app(name, watch_paths)
    except watch_contract.WatchPathContractError as error:
        raise AssertionError(f"{name}: {error}") from error


def assert_native_routes(entries, native_apps, *, promotion_state="hold"):
    """Git-backed applications have one native Git route and no OCI lane.

    A held target expects the native push trigger off; an explicitly
    authorized auto-main target expects it on.
    """
    auto = promotion_state == "auto_main"
    for name, root in native_apps.items():
        entry = entries[name]
        assert entry.get("coolify_kind") == "application", name
        assert entry.get("release_route") == "coolify_auto_main_git", name
        assert entry.get("promotion_state") == promotion_state, name
        # The live Coolify auto-deploy readback was reconciled to false while
        # held on 2026-12-17; flipping it needs explicit target approval, not
        # just a manifest edit.
        assert entry.get("auto_deploy_expected") is auto, name
        assert entry.get("source_repository") == "jtrtdhrst/harness-zar-i-szlif", name
        assert entry.get("git_branch") == "main", name
        assert entry.get("source_root") == root, name
        assert_watch_contract(name, entry.get("watch_paths"))
        assert name not in MCP_BUILD_CONTEXTS, name
        assert name not in SERVICE_ROOTS, name
        assert name not in delivery.GHCR_SOURCE_SERVICES, name


class DeliveryInventoryReconciliationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.roots = {row["id"]: row
                     for row in load(ROOT / "ops/service-build-roots.json")["resources"]}
        cls.manifest = load(ROOT / "ops/release-lanes.json")
        cls.entries = entries_of(cls.manifest)
        cls.by_uuid = {entry["coolify_uuid"]: entry for entry in cls.entries.values()}
        cls.image_rows = load(ROOT / "ops/coolify/image-services.json")["services"]
        cls.image_ids = {row["id"] for row in cls.image_rows}
        cls.image_uuids = {row["id"]: row["coolify_uuid"] for row in cls.image_rows}
        cls.ghcr_services = set(delivery.GHCR_SOURCE_SERVICES)

    def workflow(self, name):
        return (WORKFLOWS / name).read_text(encoding="utf-8")

    def push_paths_block(self, name):
        text = self.workflow(name)
        self.assertIn("  push:\n", text)
        return text.split("  push:\n", 1)[1].split("  workflow_dispatch:", 1)[0]

    def test_image_and_native_routes_are_reconciled(self):
        assert_image_routes(self.image_uuids, self.entries, self.ghcr_services)
        assert_native_routes(self.entries, NATIVE_GIT_APPS, promotion_state="auto_main")
        for name in NATIVE_GIT_APPS:
            self.assertIs(self.entries[name].get("auto_main_authorized"), True, name)

    def test_hermes_gateway_is_scoped_native_git_main_with_preserved_rollback(self):
        """The owner-authorized auto-main target is one exact, evidence-bound app."""
        lane = self.entries["hermes-gateway"]
        roots = self.roots["hermes-gateway"]
        self.assertEqual(lane["mode"], "git_main")
        self.assertEqual(lane["coolify_uuid"], "2sganhxhhnioiqh4an9g2f4k")
        self.assertEqual(lane["repository"], "jtrtdhrst/harness-zar-i-szlif")
        self.assertEqual(lane["git_branch"], "main")
        self.assertEqual(lane["source_root"], roots["source_root"])
        self.assertEqual(lane["build_dockerfile"], roots["build_dockerfile"])
        assert_watch_contract("hermes-gateway", lane["watch_paths"])
        self.assertEqual(lane["ci_workflow"], ".github/workflows/hermes-gateway-image.yml")
        self.assertEqual(lane["promotion_state"], "auto_main")
        self.assertIs(lane["auto_deploy_expected"], True)
        self.assertIs(lane["runtime_source_verified"], False)
        self.assertRegex(lane["runtime_image_id"], r"^sha256:[0-9a-f]{64}$")
        self.assertRegex(lane["rollback_image_id"], r"^sha256:[0-9a-f]{64}$")
        self.assertNotEqual(lane["runtime_image_id"], lane["rollback_image_id"])
        self.assertEqual(lane["runtime_volume"],
                         "2sganhxhhnioiqh4an9g2f4k-hermes-gateway-poc-v2-data:/opt/data")
        self.assertEqual(lane["release_ticket"], "ZARI-578")
        self.assertEqual(lane["reviewer_role"], "CHO")
        # The native Git application is the sole automatic production route:
        # no automatic OCI publication may return for this source root.
        self.assertIn("hermes-gateway", PUSH_PUBLISH_EXCLUDED)
        workflow = self.workflow("owned-runtime-images-ghcr.yml")
        push_block = self.push_paths_block("owned-runtime-images-ghcr.yml")
        self.assertNotIn(f"'{roots['source_root']}/**'", push_block,
                         "hermes-gateway: automatic OCI push path returned")
        pr_block = workflow.split("  pull_request:\n", 1)[1].split(
            "  push:\n", 1)[0]
        self.assertIn(f"'{roots['source_root']}/**'", pr_block,
                      "hermes-gateway: PR source/build regression lost")

    def test_route_reconciliation_rejects_mutations(self):
        """Prove the reconciliation is not vacuous for any owned route field."""

        def drop_template(image_uuids, entries, ghcr):
            image_uuids.pop("playwright-mcp")

        def extra_auto_lane(image_uuids, entries, ghcr):
            entries["coolify-mcp"]["release_route"] = "coolify_auto_main_digest"

        def retarget_uuid(image_uuids, entries, ghcr):
            entries["mantic-mcp"]["coolify_uuid"] = "wronguuidwronguuidwrong"

        def unhold_auto(image_uuids, entries, ghcr):
            # The rollback image service must never become the active target.
            entries["mantic-mcp"].update(promotion_state="auto_main",
                                         auto_deploy_expected=True)

        def drop_reviewer(image_uuids, entries, ghcr):
            entries["mantic-mcp"]["reviewer_role"] = "CTO"

        def readd_ghcr(image_uuids, entries, ghcr):
            ghcr.add("github-ops-mcp")

        def drop_ghcr(image_uuids, entries, ghcr):
            ghcr.discard("coolify-mcp")

        for label, mutate in {
            "missing-template": drop_template,
            "extra-auto-main-lane": extra_auto_lane,
            "retargeted-uuid": retarget_uuid,
            "rollback-lane-activated": unhold_auto,
            "wrong-reviewer": drop_reviewer,
            "native-app-in-ghcr-sources": readd_ghcr,
            "coolify-mcp-source-dropped": drop_ghcr,
        }.items():
            with self.subTest(mutation=label):
                image_uuids = dict(self.image_uuids)
                entries = copy.deepcopy(self.entries)
                ghcr = set(self.ghcr_services)
                mutate(image_uuids, entries, ghcr)
                with self.assertRaises(AssertionError):
                    assert_image_routes(image_uuids, entries, ghcr)

        for label, mutate in {
            "watch-path-drift": lambda e: e["multica-mcp"].update(watch_paths=["other/**"]),
            "hold-restored-with-auto-deploy": lambda e: e["github-ops-mcp"].update(promotion_state="hold"),
            "authorized-auto-deploy-disabled": lambda e: e["multica-mcp"].update(auto_deploy_expected=False),
            "native-repo-drift": lambda e: e["github-ops-mcp"].update(source_repository="other/repo"),
        }.items():
            with self.subTest(mutation=label):
                entries = copy.deepcopy(self.entries)
                mutate(entries)
                with self.assertRaises(AssertionError):
                    assert_native_routes(entries, NATIVE_GIT_APPS, promotion_state="auto_main")

    def test_native_git_auto_deploy_matches_explicit_authorization(self):
        """Authorized targets expect auto deploy on; a safe hold expects it off."""
        assert_native_routes(self.entries, NATIVE_GIT_APPS, promotion_state="auto_main")
        for name in NATIVE_GIT_APPS:
            with self.subTest(service=name, case="authorized-disabled"):
                entries = copy.deepcopy(self.entries)
                entries[name]["auto_deploy_expected"] = False
                with self.assertRaises(AssertionError):
                    assert_native_routes(entries, NATIVE_GIT_APPS,
                                         promotion_state="auto_main")

        held = copy.deepcopy(self.entries)
        for name in NATIVE_GIT_APPS:
            held[name].update(promotion_state="hold", auto_deploy_expected=False)
        assert_native_routes(held, NATIVE_GIT_APPS)
        for name in NATIVE_GIT_APPS:
            with self.subTest(service=name, case="held-enabled"):
                entries = copy.deepcopy(held)
                entries[name]["auto_deploy_expected"] = True
                with self.assertRaises(AssertionError):
                    assert_native_routes(entries, NATIVE_GIT_APPS)

    def test_image_services_keep_exact_uuid_template_and_publisher(self):
        publisher = self.workflow("mcp-images-ghcr.yml")
        for row in self.image_rows:
            name = row["id"]
            with self.subTest(service=name):
                lane = self.entries[name]
                self.assertEqual(lane["coolify_uuid"], row["coolify_uuid"])
                self.assertTrue((ROOT / row["template"]).is_file())
                root = self.roots[name]["source_root"]
                self.assertEqual(root, "mcp/" + name)
                self.assertEqual(MCP_BUILD_CONTEXTS[name], root)
                self.assertIn(name, delivery.SERVICES)
                self.assertEqual(delivery.SERVICES[name]["folder"], root)
                self.assertIn(f"'mcp/{name}/**'", publisher,
                              f"{name}: main push must build its exact source root")
        self.assertIn("'mcp/coolify-mcp/**'", self.workflow("coolify-mcp-ci.yml"))

    def test_native_git_apps_have_no_oci_push_path(self):
        for name, root in NATIVE_GIT_APPS.items():
            with self.subTest(application=name):
                self.assertTrue((ROOT / root).is_dir())
                self.assertNotIn(name, self.image_ids)
                for flow in ("mcp-images-ghcr.yml", "owned-runtime-images-ghcr.yml"):
                    self.assertNotIn(f"'{root}/**'", self.push_paths_block(flow),
                                     f"{name}: retired OCI push path returned in {flow}")
                # The per-service PR source test is the remaining native evidence.
                if name == "github-ops-mcp":
                    self.assertIn("'mcp/github-mcp/**'",
                                  self.workflow("github-ops-mcp-ci.yml"))
                else:
                    self.assertIn("'mcp/multica-mcp/**'",
                                  self.workflow("owned-runtime-images-ghcr.yml"))

    def test_every_ready_source_root_has_a_release_lane_or_recorded_disposition(self):
        for name, row in self.roots.items():
            if row.get("source_build_ready") is not True:
                continue
            with self.subTest(service=name):
                lane = self.entries.get(name) or self.by_uuid.get(row["uuid"])
                if lane is not None:
                    self.assertEqual(lane["coolify_uuid"], row["uuid"])
                    self.assertTrue(lane.get("release_route") or lane.get("mode"))
                    continue
                self.assertIn(row.get("release_disposition"), ALLOWED_DISPOSITIONS,
                              f"{name}: no release lane and no recorded disposition")
                self.assertGreater(len(row.get("release_reason", "")), 30,
                                   f"{name}: disposition needs a precise reason")

    def test_native_git_migration_inventory_pairs_each_managed_service(self):
        """The live cutover maps the original service to rollback, Git app to production."""
        migrations = self.manifest.get("native_git_migrations")
        self.assertEqual(len(migrations), len(self.image_ids) + 3)
        self.assertEqual({m["service"] for m in migrations},
                         self.image_ids | {"coolify-mcp", "comfy-mcp", "opik-mcp"})
        known_uuids = set(self.by_uuid)
        production = set()
        for migration in migrations:
            name = migration["service"]
            with self.subTest(service=name):
                rollback_uuid = (self.image_uuids[name] if name in self.image_uuids
                                 else self.entries[name]["coolify_uuid"])
                self.assertEqual(migration["rollback_coolify_uuid"], rollback_uuid)
                self.assertEqual(migration["production_coolify_kind"], "application")
                self.assertRegex(migration["production_coolify_uuid"], r"^[a-z0-9]{20,32}$")
                self.assertNotEqual(migration["production_coolify_uuid"],
                                    migration["rollback_coolify_uuid"])
                self.assertNotIn(migration["production_coolify_uuid"], known_uuids)
                self.assertNotIn(migration["production_coolify_uuid"], production)
                production.add(migration["production_coolify_uuid"])
                row = self.roots[name]
                self.assertEqual(migration["source_root"], row["source_root"])
                self.assertEqual(migration["build_dockerfile"], row["build_dockerfile"])
                assert_watch_contract(name, migration["watch_paths"])
                image_row = next((r for r in self.image_rows if r["id"] == name), None)
                if image_row is None:
                    # No non-secret Compose template was captured for the
                    # source-owned Coolify MCP rollback service.
                    self.assertIsNone(migration["preserved_template"])
                else:
                    self.assertEqual(migration["preserved_template"], image_row["template"])
                native_compose = {
                    # Both are delivered as native Git-backed Docker Compose;
                    # each Compose file stays inside its service watch path.
                    "ubuntu-mcp": "mcp/ubuntu-mcp/compose.candidate.yml",
                    "opik-mcp": "mcp/opik-mcp/compose.native.yml",
                }
                if name in native_compose:
                    self.assertEqual(migration.get("native_compose_candidate"),
                                     native_compose[name])
                    self.assertTrue((ROOT / migration["native_compose_candidate"]).is_file())
                else:
                    self.assertNotIn("native_compose_candidate", migration)
                self.assertEqual(migration["source_repository"],
                                 "jtrtdhrst/harness-zar-i-szlif")
                self.assertEqual(migration["git_branch"], "main")
                self.assertEqual(migration["state"], "cutover_complete")
                if name == "comfy-mcp":
                    # Auto-deploy was enabled by the operator (readback is
                    # operator-attested, not independently verifiable from any
                    # agent runtime). The deployment was manual and no watched
                    # push has produced webhook evidence yet.
                    self.assertEqual(migration["promotion_state"], "auto_main")
                    self.assertIs(migration["auto_deploy_expected"], True)
                    self.assertEqual(migration["deployment_trigger"], "manual")
                    self.assertIs(migration["post_activation_webhook_verified"], False)
                else:
                    # The operator enabled the native push trigger after the
                    # verified cutover; the source records the observed activation.
                    self.assertEqual(migration["promotion_state"], "auto_main")
                    self.assertIs(migration["auto_deploy_expected"], True)
                self.assertEqual(migration["cutover_observed_at"], "2026-12-17")
                self.assertRegex(migration["runtime_image_id"], r"^sha256:[0-9a-f]{64}$")
                self.assertRegex(migration["deployment_id"], r"^[a-z0-9]{20,32}$")
                self.assertIn(migration["authenticated_positive"],
                              ("pass", "pass_synthetic_jwt", "pass_owner_attested"))
                self.assertEqual(migration["anonymous_negative"], "pass")

    def test_native_git_cutover_auto_main_authorization_is_explicit(self):
        """Every QA-eligible target is authorized and activated."""
        migrations = {m["service"]: m for m in self.manifest["native_git_migrations"]}
        self.assertEqual({name for name, m in migrations.items() if m["auto_main_authorized"]},
                         set(migrations))
        for name, migration in migrations.items():
            with self.subTest(service=name):
                self.assertEqual(migration["promotion_state"], "auto_main")
                self.assertIs(migration["auto_deploy_expected"], True)
                self.assertEqual(migration["coo_acceptance"], "accepted")
                # Opik MCP keeps QA acceptance pending: the live positive path
                # and rollback E2E were operator-executed only, and no QA-usable
                # Access mechanism exists. The other targets are QA-eligible.
                expected_qa = "pending" if name == "opik-mcp" else "eligible"
                self.assertEqual(migration["qa_acceptance"], expected_qa)
                expected_positive = (
                    "pass_owner_attested" if name in ("coolify-mcp", "comfy-mcp", "opik-mcp")
                    else "pass")
                self.assertEqual(migration["authenticated_positive"], expected_positive)
                self.assertIsNotNone(migration["source_sha"])
                self.assertIsNotNone(migration["rollback_image_id"])
                self.assertNotIn("hold_reason", migration)

    def test_native_git_cutover_authorization_rejects_mutations(self):
        """A manifest-only edit cannot invent authorization or reuse stale evidence."""
        import importlib.util
        path = SCRIPTS / "check-release-lanes.py"
        spec = importlib.util.spec_from_file_location("check_release_lanes", path)
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        checker.check(copy.deepcopy(self.manifest))

        def migration(manifest, service="emailens-mcp"):
            return next(m for m in manifest["native_git_migrations"]
                        if m["service"] == service)

        for label, edit in {
            "authorization-dropped": lambda x: migration(x, "supabase-mcp").update(auto_main_authorized=False),
            "authorized-source-dropped": lambda x: migration(x).update(source_sha=None),
            "authorized-qa-dropped": lambda x: migration(x, "plasmic-mcp").update(qa_acceptance="open"),
            "hold-reason-invented": lambda x: migration(x, "mantic-mcp").update(hold_reason="held after all"),
            "synthetic-jwt-broadened": lambda x: migration(x).update(authenticated_positive="pass_synthetic_jwt"),
            "supabase-service-role-http-invented": lambda x: migration(x, "supabase-mcp").update(service_role_http_admission="pass"),
            "stale-evidence": lambda x: migration(x).update(source_sha="cbe496160029b75beef0efa7cbe30884da8063d2"),
            "runtime-digest-drift": lambda x: migration(x).update(runtime_image_id="sha256:" + "0" * 64),
            "production-uuid-remapped": lambda x: migration(x).update(production_coolify_uuid=migration(x)["rollback_coolify_uuid"]),
            "trigger-disabled": lambda x: migration(x, "playwright-mcp").update(auto_deploy_expected=False),
            "hold-with-auto-deploy": lambda x: migration(x, "ubuntu-mcp").update(promotion_state="hold"),
            "watch-widened": lambda x: migration(x).update(watch_paths=["mcp/**"]),
            "coolify-owner-attested-broadened": lambda x: migration(x, "coolify-mcp").update(authenticated_positive="pass"),
            "coolify-rollback-lane-promoted": lambda x: next(r for r in x["other_resources"] if r["id"] == "coolify-mcp").update(promotion_state="approved"),
            "comfy-manual-deploy-claimed-webhook": lambda x: migration(x, "comfy-mcp").update(post_activation_webhook_verified=True),
            "comfy-rollback-lane-promoted": lambda x: next(r for r in x["other_resources"] if r["id"] == "comfy-mcp").update(promotion_state="approved"),
            "comfy-source-sha-stale": lambda x: migration(x, "comfy-mcp").update(source_sha="0" * 40),
        }.items():
            with self.subTest(mutation=label):
                mutated = copy.deepcopy(self.manifest)
                edit(mutated)
                with self.assertRaises((ValueError, KeyError, TypeError)):
                    checker.check(mutated)

    def test_coolify_mcp_cutover_is_recorded_as_the_accepted_migration(self):
        """ZARI-577: the Git app is production, the old service is rollback only."""
        migration = next(m for m in self.manifest["native_git_migrations"]
                         if m["service"] == "coolify-mcp")
        lane = self.entries["coolify-mcp"]
        self.assertEqual(migration["production_coolify_uuid"],
                         "gmhjl0et6iq9jqcwyatpmbbb")
        self.assertEqual(migration["rollback_coolify_uuid"], lane["coolify_uuid"])
        self.assertEqual(lane["coolify_uuid"], "f7smgdueq8frlex9lfhp9iji")
        self.assertEqual(lane["post_cutover_role"], "rollback_only")
        self.assertEqual(lane["promotion_state"], "hold")
        self.assertIs(lane["auto_deploy_expected"], False)
        self.assertEqual(
            lane["rollback_image_ref"],
            "127.0.0.1:5000/harness-coolify-mcp@sha256:46c9b8d6bdfdded4df1337cfc179c5c2a5bc0938fb4029f3f376afeed0e3ffd6")
        self.assertEqual(migration["state"], "cutover_complete")
        self.assertEqual(migration["promotion_state"], "auto_main")
        self.assertIs(migration["auto_deploy_expected"], True)
        self.assertIs(migration["auto_main_authorized"], True)
        self.assertEqual(migration["coo_acceptance"], "accepted")
        self.assertEqual(migration["qa_acceptance"], "eligible")
        # Owner-attested facts stay labelled; the public negative is independent.
        self.assertEqual(migration["authenticated_positive"], "pass_owner_attested")
        self.assertEqual(migration["anonymous_negative"], "pass")
        self.assertIsNone(migration["preserved_template"])
        # The preserved rollback record commits no credential value.
        self.assertNotIn("token", json.dumps(migration).lower())
        self.assertIn("  publish:", self.workflow("coolify-mcp-ci.yml"))

    def test_transport_models_only_real_or_recorded_retired_sources(self):
        for service, spec in delivery.SERVICES.items():
            with self.subTest(service=service):
                self.assertEqual(spec["folder"],
                                 source_path_prefix(service).rstrip("/"))
                row = self.roots.get(service)
                if row is not None:
                    self.assertEqual(spec["folder"], row["source_root"])
                if (ROOT / spec["folder"]).is_dir():
                    continue
                # No source in this repository: the transport may model it only
                # for a reviewed manual lane, never an automatic route.
                lane = self.entries[service]
                self.assertEqual(lane.get("mode"), "manual_pinned")
                self.assertIs(lane.get("auto_deploy_expected"), False)


if __name__ == "__main__":
    unittest.main()
