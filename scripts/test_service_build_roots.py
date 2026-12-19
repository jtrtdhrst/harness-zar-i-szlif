"""Fail-closed structural inventory of all Harness Coolify build roots.

This is only a source-layout assertion, not image build / release proof.
"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "ops" / "service-build-roots.json"
# Fail closed on local Docker COPY/ADD instructions escaping the build context.
# A literal "\\s" in this pattern would silently disable the guard.
PARENT_CONTEXT_COPY_RE = re.compile(r"(?im)^\s*(?:ADD|COPY)\s+[^\n]*\.\./")

class HarnessBuildRootsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(MANIFEST.read_text(encoding="utf-8"))
        cls.rows = cls.data["resources"]

    def test_exactly_15_in_repo_build_root_resources(self):
        self.assertEqual(self.data["schema_version"], 1)
        self.assertEqual(self.data["repo"], "jtrtdhrst/harness-zar-i-szlif")
        self.assertEqual(len(self.rows), 15)
        self.assertEqual(len({r["id"] for r in self.rows}), 15)
        self.assertEqual(len({r["uuid"] for r in self.rows}), 15)

    def test_every_source_root_is_non_root_and_explicit(self):
        for r in self.rows:
            with self.subTest(service=r["id"]):
                self.assertRegex(r["uuid"], r"^[a-z0-9]{24}$")
                path = r["source_root"]
                self.assertNotIn(path, ("", ".", "/"))
                self.assertNotIn("..", Path(path).parts)
                self.assertFalse(Path(path).is_absolute())
                self.assertTrue(path.strip())
                self.assertTrue(r.get("source_build_ready") is True or r.get("source_build_ready") is False)
                if not r["source_build_ready"]:
                    self.assertGreater(len(r.get("reason", "")), 30)

    def test_ready_dockerfiles_exist_inside_owned_context(self):
        ready = [r for r in self.rows if r["source_build_ready"]]
        self.assertGreaterEqual(len(ready), 10)
        for r in ready:
            with self.subTest(service=r["id"]):
                folder = (ROOT / r["source_root"]).resolve()
                dockerfile = (ROOT / r["build_dockerfile"]).resolve()
                self.assertTrue(folder.is_dir())
                self.assertTrue(dockerfile.is_file())
                self.assertTrue(dockerfile.is_relative_to(folder))
                source = dockerfile.read_text(encoding="utf-8")
                self.assertNotRegex(source, PARENT_CONTEXT_COPY_RE)

    def test_parent_context_guard_rejects_real_dockerfile_syntax(self):
        for offending in (
            "COPY ../private.env /app/private.env",
            "   ADD  ../state /state",
            'COPY ["../outside", "/app/outside"]',
            "COPY --chown=1000:1000 ../internal /app/internal",
        ):
            with self.subTest(instruction=offending):
                self.assertRegex(offending, PARENT_CONTEXT_COPY_RE)
        for safe in (
            "COPY --from=builder /app/dist ./dist",
            "COPY src ./src",
            "ADD assets /app/assets",
        ):
            with self.subTest(instruction=safe):
                self.assertNotRegex(safe, PARENT_CONTEXT_COPY_RE)

    def test_exact_fourteen_source_ready_and_unreleased_coolify(self):
        approved = {
            "github-ops-mcp", "hermes-gateway", "multica-mcp",
            "repowise-deployment-publisher-staging", "emailens-mcp",
            "plasmic-mcp", "supabase-mcp", "ubuntu-mcp",
            "mantic-mcp", "playwright-mcp", "comfy-mcp",
            "coolify-mcp", "hindsight-mcp", "opik-mcp",
        }
        ready = {row["id"] for row in self.rows if row["source_build_ready"]}
        self.assertEqual(ready, approved)
        coolify = next(row for row in self.rows if row["id"] == "coolify-mcp")
        self.assertEqual(coolify["source_root"], "mcp/coolify-mcp")
        self.assertEqual(coolify["build_dockerfile"], "mcp/coolify-mcp/Dockerfile")
        # PR #221 source is now in main; production release parity remains unverified.
        self.assertTrue(coolify["source_build_ready"])

    def test_staging_compose_has_owned_context_without_mount_drift(self):
        """A safe staged migration never silently changes active Compose or host mounts."""
        folder = ROOT / "ops" / "repowise"
        active = (folder / "compose.publisher.coolify.yaml").read_text(encoding="utf-8")
        owned = (folder / "compose.publisher.owned.yaml").read_text(encoding="utf-8")
        self.assertIn("      context: ./ops/repowise", active.splitlines())
        self.assertIn("      context: .", owned.splitlines())
        self.assertNotIn("context: ./ops/repowise", owned)
        self.assertIn("      dockerfile: Dockerfile.publisher", owned)
        self.assertIn("base_directory=/ops/repowise", owned)
        self.assertIn("docker_compose_location=/compose.publisher.owned.yaml", owned)
        # The only Compose configuration difference is the relative build
        # context. This prevents unnoticed data/volume/auth changes at cutover.
        def non_comment_lines(text):
            return [line for line in text.splitlines()
                    if line.strip() and not line.lstrip().startswith("#")]
        self.assertEqual(non_comment_lines(owned),
                         non_comment_lines(active.replace(
                             "      context: ./ops/repowise", "      context: .")))
        self.assertTrue((folder / "Dockerfile.publisher").is_file())

    def test_missing_or_external_sources_are_never_marked_as_ready(self):
        for service in ("plasmic",):
            row = next(r for r in self.rows if r["id"] == service)
            self.assertFalse(row["source_build_ready"], service)
        self.assertTrue(next(r for r in self.rows if r["id"] == "github-ops-mcp")["source_build_ready"])
        self.assertTrue(next(r for r in self.rows if r["id"] == "multica-mcp")["source_build_ready"])

MANAGED_COOLIFY_UUIDS = {
    "t09dqe2eppn2eiqmhzlf8xzp", "o968ndolpcfecgswerjjeg6j",
    "sf67p2qio3qf31dwvkp5gcfw", "2sganhxhhnioiqh4an9g2f4k",
    "g0xdkztpmjnhgwms7qelzxqd", "5o4edyfjo0wftfg08mtkknir",
    "oea9obpkhzbgkmipxwqmz2hj", "gl8bvfjtw2af8hkox4mguzzr",
    "cs847jiwtuq5rlm8ntjeohgf", "e8rnh91jkim7cladg7lqdmfu",
    "xevk2uwgf7lgbnflyvwkaoqp", "z4ikllc2j5zvhjr2tyloovmg",
    "k0vwdsjazxguvgmh4qixjgxn", "mzmlcorgkfgdy44hqfmmtxgw",
    "hjda7ckq5z4luhd1vpdepi0r", "aglen8ervlo2lpi30oz8iii9",
    "s7a4rwqbij7w4fxlnauriblo", "8byf8qjxdixpwp7lsnr8zpto",
    "r2gnunvpkqwmuew1tupbf7lx", "egasedqaofxnzcqppuxi805h",
    "16qnapdkj0qqqmeokepdechk", "a6ci2beifbinzckfnneiqnjd",
    "f7smgdueq8frlex9lfhp9iji",
    "tjit4c8m0kjh8brkmdhyvkde",
    "kkhfw0napmeaqewgdirwhc1h", "26aqp0flyvdinjn6dklxnb1c",
    "lcnjb3vreec7saihkhan6akh", "hdn0rl4wznbvaoizna61bbyy",
    "3byzyvjxsycixyzcpxbujzev", "ra0iy2xs7abgms1r0phx4iqg",
    "g16yynrbdpkab4hnmaoj7vxk", "bioufw4uxwuhmr51ueyahf0u",
    "9e4fzsodixl4qzzap4zg0ntp", "6ihjnudsifbcvklz5hqxdldc",
    "vwe5lv4bniosxug34uhyf0ag", "lecwi3emh9hjxir7gphmalie",
    "eciprwgeyol4znmdd0dpu3xc",
    "5mumw6f62yi5dc9sfap52bvc", "gmhjl0et6iq9jqcwyatpmbbb",
    "b9kopl6rohgzvt4xe2n1nb2g", "dnyp0dbldofwwrqpmabkkm2i",
    "oolcak2xzdboybjcm6fv2egk", "3kevwusafarwlt1iezkrqrej",
    "hpezz8jvsjqfwm6u4s3swohu", "mpmmvldtd18vko7ipxyapb6g",
    "tsuax1haqlunwut2nsw8oou5", "1rv74bqb5vsttoaa47yvp2v7",
    "j2cgtpvno54pjdchn9jvmte0", "mq7dlbs5kdrytj81tmqth984",
    "06rcwr3t8tmhhmelsoif5vxa", "dbavqyzvq0gdphef6lxkln5b",
    "ggddhuhsy4t4jvpapp11fsxa", "9tdz15eqmvskyv1fechj1ijy",
    "vd8p9vvwbmlbf2drqtfmwczt", "o7l8u5avvcqqjcxpspcojkww",
    "ajnzjiuxhbkdhxv5vxjwof3l", "uogo6putwxkzzudg3nexcqtn",
    "igmdjielzry2w57yzobfskle", "coptyslkstj2g2s9rttshkoi",
    "too8t4yimvuyue1gsuffqfay", "rx47jgk75jsv6rkawnodjwhz",
}
# The owner post-merge 2026-12-17 readback is 30 applications + 31 services = 61.
OWNER_DECLARED_COUNTS = {"applications": 30, "services": 31, "total": 61}
EXTERNAL_OTEL_UUID = "rx47jgk75jsv6rkawnodjwhz"
OTEL_PIN = "otel/opentelemetry-collector-contrib@sha256:f563e1c93442c64c14b6922c9ec92ef611b74af509987e17014e685d64f2b8d0"
PRODUCTION_GIT_APPS = {
    "b9kopl6rohgzvt4xe2n1nb2g": "16qnapdkj0qqqmeokepdechk",
    "tsuax1haqlunwut2nsw8oou5": "a6ci2beifbinzckfnneiqnjd",
    "j2cgtpvno54pjdchn9jvmte0": "tjit4c8m0kjh8brkmdhyvkde",
    "mq7dlbs5kdrytj81tmqth984": "lcnjb3vreec7saihkhan6akh",
    "oolcak2xzdboybjcm6fv2egk": "bioufw4uxwuhmr51ueyahf0u",
    "too8t4yimvuyue1gsuffqfay": "9e4fzsodixl4qzzap4zg0ntp",
    "5mumw6f62yi5dc9sfap52bvc": "kkhfw0napmeaqewgdirwhc1h",
}
PIN_RE = re.compile(r"^[^@\s]+@sha256:[a-f0-9]{64}$")
COMMIT_RE = re.compile(r"^[a-f0-9]{40}$")


def inventory_errors(data, registry, root):
    errors = []
    inventory = data.get("coolify_inventory", {})
    entries = inventory.get("resources", [])
    ids = [row.get("uuid") for row in entries]
    expected = {row["uuid"]: row for row in registry["resources"]}
    source_roots = {row["uuid"]: row for row in data.get("resources", [])}
    if len(entries) != 61 or len(set(ids)) != 61 or set(ids) != MANAGED_COOLIFY_UUIDS:
        errors.append("live_uuid_coverage_mismatch")
    if set(ids) != set(expected):
        errors.append("registry_uuid_coverage_mismatch")
    # The owner post-merge readback identifies every live resource. No
    # unresolved placeholder may survive, and no row may be silently dropped.
    declared = inventory.get("owner_declared_counts") or {}
    if inventory.get("unresolved_live_resources"):
        errors.append("stale_unresolved_live_resource")
    if (declared.get("applications") != OWNER_DECLARED_COUNTS["applications"] or
            declared.get("services") != OWNER_DECLARED_COUNTS["services"] or
            declared.get("total") != OWNER_DECLARED_COUNTS["total"]):
        errors.append("owner_declared_count_mismatch")
    entry_apps = sum(row.get("type") == "application" for row in entries)
    entry_services = sum(row.get("type") == "service" for row in entries)
    if entry_apps != declared.get("applications"):
        errors.append("application_count_mismatch")
    if entry_services != declared.get("services"):
        errors.append("service_count_mismatch")
    if len(entries) != declared.get("total"):
        errors.append("total_count_mismatch")
    lanes = json.loads((root / "ops" / "release-lanes.json").read_text(encoding="utf-8"))
    native = {row.get("service"): row for row in lanes.get("native_git_migrations", [])}
    production_seen = set()
    for row in entries:
        reference = expected.get(row.get("uuid"))
        if not reference:
            continue
        for field in ("name", "type", "source"):
            if row.get(field) != reference.get(field):
                errors.append("registry_metadata_mismatch:" + str(row.get("uuid")))
        kind = row.get("provenance_kind")
        roots_row = source_roots.get(row.get("uuid"))
        if kind != "owned-source" and row.get("source_root"):
            errors.append("non_owned_source_root_forbidden:" + row["uuid"])
        if kind != "owned-source" and row.get("source_build_ready") is not False:
            errors.append("non_owned_source_must_not_build:" + row["uuid"])
        if kind == "owned-source":
            if reference["source"] not in {"owned-code", "non-mcp-custom-code"}:
                errors.append("owned_source_misclassified:" + row["uuid"])
            if not roots_row:
                errors.append("owned_source_missing_build_root:" + row["uuid"])
                continue
            for field in ("source_root", "build_dockerfile", "source_build_ready"):
                if row.get(field) != roots_row.get(field):
                    errors.append("owned_source_manifest_mismatch:" + row["uuid"])
                    break
            source_root = (root / roots_row["source_root"]).resolve()
            dockerfile = (root / roots_row["build_dockerfile"]).resolve()
            if not source_root.is_dir():
                errors.append("owned_source_root_missing:" + row["uuid"])
            if not dockerfile.is_file() or not dockerfile.is_relative_to(source_root):
                errors.append("owned_source_dockerfile_missing_or_outside_root:" + row["uuid"])
        elif kind == "retired-runtime":
            if (reference["source"] != "retired-runtime" or
                    row.get("source_build_ready") is not False or
                    row.get("release_eligible") is not False or
                    row.get("source_root") or row.get("build_dockerfile")):
                errors.append("retired_runtime_must_not_build_or_release:" + row["uuid"])
            if (root / "mcp" / row["name"]).exists():
                errors.append("retired_runtime_code_still_present:" + row["uuid"])
        elif kind == "vendor-image":
            pins = row.get("pinned_images", [])
            configured = set(row.get("configured_images", []))
            pinned_config = {x.get("configured_ref") for x in pins}
            if reference["source"] != "vendor-image" or row.get("source_build_ready") is not False:
                errors.append("vendor_image_misclassified:" + row["uuid"])
            if (not pins or configured != pinned_config or
                    any(not PIN_RE.fullmatch(x.get("pinned_ref", "")) for x in pins)):
                errors.append("vendor_image_missing_digest_pin:" + row["uuid"])
        elif kind == "upstream-pinned":
            if (reference["source"] != "upstream-git" or
                    not row.get("source_repository") or
                    not COMMIT_RE.fullmatch(row.get("source_commit", ""))):
                errors.append("upstream_source_missing_exact_commit:" + row["uuid"])
        elif kind == "external-repo-pin":
            if (reference["source"] != "other-repository" or
                    not row.get("source_repository") or
                    not COMMIT_RE.fullmatch(row.get("source_commit", ""))):
                errors.append("external_repo_missing_exact_commit:" + row["uuid"])
        elif kind == "unknown-local-image":
            if (reference["source"] != "local-image-unknown-source" or
                    row.get("source_build_ready") is not False or
                    row.get("release_eligible") is not False or
                    row.get("source_root") or row.get("build_dockerfile")):
                errors.append("unknown_local_image_must_not_build_or_release:" + row["uuid"])
        elif kind == "unverified-candidate":
            if (reference["source"] != "unverified-candidate" or
                    row.get("source_build_ready") is not False or
                    row.get("release_eligible") is not False or
                    row.get("source_root") or row.get("build_dockerfile")):
                errors.append("unverified_candidate_must_not_build_or_release:" + row["uuid"])
        elif kind == "unverified-external":
            if (reference["source"] != "unverified-external" or
                    row.get("source_build_ready") is not False or
                    row.get("release_eligible") is not False or
                    row.get("source_root") or row.get("build_dockerfile")):
                errors.append("unverified_external_must_not_build_or_release:" + row["uuid"])
        elif kind == "production-git-app":
            production_seen.add(row["uuid"])
            lane = native.get(row.get("release_lane"))
            canonical = source_roots.get(row.get("canonical_source_uuid"))
            if (reference["source"] != "production-git-app" or
                    reference.get("canonical_source_uuid") != row.get("canonical_source_uuid") or
                    reference.get("release_lane") != row.get("release_lane")):
                errors.append("production_git_app_registry_mismatch:" + row["uuid"])
            if (row.get("source_build_ready") is not False or
                    row.get("release_eligible") is not False or
                    row.get("source_root") or row.get("build_dockerfile")):
                errors.append("production_git_app_must_not_build_or_release:" + row["uuid"])
            if not lane or lane.get("production_coolify_uuid") != row["uuid"]:
                errors.append("production_git_app_not_release_lane_target:" + row["uuid"])
            elif lane.get("rollback_coolify_uuid") != row.get("canonical_source_uuid"):
                errors.append("production_git_app_canonical_source_mismatch:" + row["uuid"])
            if not canonical:
                errors.append("production_git_app_missing_canonical_root:" + row["uuid"])
            else:
                observed = row.get("observed") or {}
                root_path = canonical.get("source_root", "")
                expected_dockerfile = canonical.get("build_dockerfile", "")
                prefix = root_path + "/"
                if not expected_dockerfile.startswith(prefix):
                    errors.append("canonical_dockerfile_outside_root:" + row["uuid"])
                else:
                    relative = expected_dockerfile[len(prefix):]
                    if (observed.get("repo") != "jtrtdhrst/harness-zar-i-szlif" or
                            observed.get("branch") != "main" or
                            observed.get("base") != "/" + root_path or
                            observed.get("dockerfile") != "/" + relative or
                            observed.get("watch_paths") != root_path + "/**"):
                        errors.append("production_git_app_observed_root_drift:" + row["uuid"])
                if canonical.get("source_build_ready") is not True or not canonical.get("uuid"):
                    errors.append("production_git_app_canonical_not_ready:" + row["uuid"])
        elif kind == "owned-image-pin":
            pins = row.get("pinned_images", [])
            origin = row.get("origin_root")
            configured = set(row.get("configured_images", []))
            pinned_config = {x.get("configured_ref") for x in pins}
            if (reference["source"] != "owned-image" or not origin or
                    not (root / origin).is_dir() or not pins or configured != pinned_config or
                    any(not PIN_RE.fullmatch(x.get("pinned_ref", "")) for x in pins)):
                errors.append("owned_image_missing_verified_origin_or_digest:" + row["uuid"])
        else:
            errors.append("unknown_provenance_kind:" + str(row.get("uuid")))
        if row.get("release_eligible") is not False:
            errors.append("inventory_release_not_authorized:" + row["uuid"])
    if production_seen != set(PRODUCTION_GIT_APPS):
        errors.append("production_git_app_set_mismatch")
    if production_seen & {row.get("uuid") for row in data.get("resources", [])}:
        errors.append("production_git_app_duplicates_build_root")
    return errors


class FullCoolifyInventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(MANIFEST.read_text(encoding="utf-8"))
        cls.registry = json.loads((ROOT / "ops" / "coolify-service-registry.json").read_text(encoding="utf-8"))

    def test_all_61_live_application_and_service_uuids_are_classified(self):
        rows = self.data["coolify_inventory"]["resources"]
        self.assertEqual(len(rows), 61)
        self.assertEqual(len({row["uuid"] for row in rows}), 61)
        self.assertEqual({row["uuid"] for row in rows}, MANAGED_COOLIFY_UUIDS)
        self.assertEqual(sum(row["type"] == "application" for row in rows), 30)
        self.assertEqual(sum(row["type"] == "service" for row in rows), 31)
        self.assertEqual(self.data["coolify_inventory"]["counts"],
                         {"applications": 30, "services": 31})
        self.assertEqual(inventory_errors(self.data, self.registry, ROOT), [])

    def test_owner_declared_61_is_exactly_identified_without_placeholder(self):
        inventory = self.data["coolify_inventory"]
        self.assertEqual(inventory["owner_declared_counts"]["applications"], 30)
        self.assertEqual(inventory["owner_declared_counts"]["services"], 31)
        self.assertEqual(inventory["owner_declared_counts"]["total"], 61)
        self.assertNotIn("unresolved_live_resources", inventory)
        broken = json.loads(json.dumps(self.data))
        broken["coolify_inventory"]["unresolved_live_resources"] = [
            {"kind": "service", "count": 1, "reason": "stale placeholder"}]
        self.assertIn("stale_unresolved_live_resource",
                      inventory_errors(broken, self.registry, ROOT))
        broken = json.loads(json.dumps(self.data))
        broken["coolify_inventory"]["resources"] = [
            row for row in broken["coolify_inventory"]["resources"]
            if row["uuid"] != EXTERNAL_OTEL_UUID]
        errors = inventory_errors(broken, self.registry, ROOT)
        self.assertIn("live_uuid_coverage_mismatch", errors)
        self.assertIn("service_count_mismatch", errors)

    def test_external_otel_service_is_pinned_and_never_buildable_or_releasable(self):
        rows = {row["uuid"]: row for row in self.data["coolify_inventory"]["resources"]}
        row = rows[EXTERNAL_OTEL_UUID]
        self.assertEqual(row["name"], "multica-opik-otel")
        self.assertEqual(row["type"], "service")
        self.assertEqual(row["provenance_kind"], "vendor-image")
        self.assertEqual(row["configured_images"], [OTEL_PIN])
        self.assertEqual([pin["pinned_ref"] for pin in row["pinned_images"]], [OTEL_PIN])
        self.assertFalse(row["source_build_ready"])
        self.assertFalse(row["release_eligible"])
        self.assertNotIn("source_root", row)
        self.assertNotIn("build_dockerfile", row)
        self.assertNotIn(EXTERNAL_OTEL_UUID,
                         {source["uuid"] for source in self.data["resources"]})
        for label, mutate, prefix in (
            ("build-ready", lambda r: r.update(source_build_ready=True),
             "vendor_image_misclassified:"),
            ("release-eligible", lambda r: r.update(release_eligible=True),
             "inventory_release_not_authorized:"),
            ("unpinned", lambda r: r.update(configured_images=["otel/opentelemetry-collector-contrib:latest"],
                                            pinned_images=[]),
             "vendor_image_missing_digest_pin:"),
        ):
            with self.subTest(mutation=label):
                broken = json.loads(json.dumps(self.data))
                target = next(r for r in broken["coolify_inventory"]["resources"]
                              if r["uuid"] == EXTERNAL_OTEL_UUID)
                mutate(target)
                errors = inventory_errors(broken, self.registry, ROOT)
                self.assertTrue(any(e.startswith(prefix) for e in errors), errors)

    def test_seven_production_git_apps_are_distinct_from_rollback_sources(self):
        rows = {row["uuid"]: row for row in self.data["coolify_inventory"]["resources"]}
        lanes = json.loads((ROOT / "ops" / "release-lanes.json").read_text(encoding="utf-8"))
        migrations = {row["service"]: row for row in lanes["native_git_migrations"]}
        self.assertEqual(set(PRODUCTION_GIT_APPS), {
            "b9kopl6rohgzvt4xe2n1nb2g", "tsuax1haqlunwut2nsw8oou5",
            "j2cgtpvno54pjdchn9jvmte0", "mq7dlbs5kdrytj81tmqth984",
            "oolcak2xzdboybjcm6fv2egk", "too8t4yimvuyue1gsuffqfay",
            "5mumw6f62yi5dc9sfap52bvc",
        })
        for uuid, canonical in PRODUCTION_GIT_APPS.items():
            with self.subTest(uuid=uuid):
                row = rows[uuid]
                self.assertEqual(row["provenance_kind"], "production-git-app")
                self.assertEqual(row["canonical_source_uuid"], canonical)
                self.assertEqual(migrations[row["release_lane"]]["production_coolify_uuid"], uuid)
                self.assertEqual(migrations[row["release_lane"]]["rollback_coolify_uuid"], canonical)
                self.assertFalse(row["source_build_ready"])
                self.assertFalse(row["release_eligible"])
                self.assertNotIn("source_root", row)
                self.assertNotIn("build_dockerfile", row)
                # The rollback source remains the one canonical build entry.
                canonical_rows = [r for r in self.data["resources"] if r["uuid"] == canonical]
                self.assertEqual(len(canonical_rows), 1)

    def test_production_git_app_mutations_fail_closed(self):
        rows = self.data["coolify_inventory"]["resources"]
        target = next(r for r in rows if r["provenance_kind"] == "production-git-app")
        for label, mutate, prefix in (
            ("build-ready", lambda r: r.update(source_build_ready=True),
             "production_git_app_must_not_build_or_release:"),
            ("release-eligible", lambda r: r.update(release_eligible=True),
             "production_git_app_must_not_build_or_release:"),
            ("duplicate-root", lambda r: r.update(source_root="mcp/emailens-mcp"),
             "production_git_app_must_not_build_or_release:"),
            ("remapped-canonical", lambda r: r.update(canonical_source_uuid="mq7dlbs5kdrytj81tmqth984"),
             "production_git_app_canonical_source_mismatch:"),
            ("wrong-lane", lambda r: r.update(release_lane="ubuntu-mcp"),
             "production_git_app_not_release_lane_target:"),
        ):
            with self.subTest(mutation=label):
                broken = json.loads(json.dumps(self.data))
                row = next(r for r in broken["coolify_inventory"]["resources"]
                           if r["uuid"] == target["uuid"])
                mutate(row)
                errors = inventory_errors(broken, self.registry, ROOT)
                self.assertTrue(any(e.startswith(prefix) for e in errors), errors)

    def test_qdrant_database_is_inventory_only_and_retired_mcp_is_absent(self):
        rows = self.data["coolify_inventory"]["resources"]
        self.assertFalse(any(row["id"] == "qdrant-mcp" for row in rows))
        db = next(row for row in rows if row["uuid"] == "eciprwgeyol4znmdd0dpu3xc")
        self.assertEqual(db["id"], "qdrant")
        self.assertEqual(db["source"], "vendor-image")
        self.assertFalse(db["source_build_ready"])
        self.assertFalse(db["release_eligible"])
        self.assertTrue(db["pinned_images"])

    def test_missing_uuid_fails_closed(self):
        broken = json.loads(json.dumps(self.data))
        broken["coolify_inventory"]["resources"].pop()
        self.assertIn("live_uuid_coverage_mismatch", inventory_errors(broken, self.registry, ROOT))

    def test_owned_source_without_existing_root_or_dockerfile_fails_closed(self):
        broken = json.loads(json.dumps(self.data))
        owned = next(row for row in broken["coolify_inventory"]["resources"]
                     if row["provenance_kind"] == "owned-source")
        owned["source_root"] = "missing-owned-root"
        source_row = next(row for row in broken["resources"] if row["uuid"] == owned["uuid"])
        source_row["source_root"] = "missing-owned-root"
        source_row["build_dockerfile"] = "missing-owned-root/Dockerfile"
        errors = inventory_errors(broken, self.registry, ROOT)
        self.assertTrue(any(error.startswith("owned_source_root_missing:") for error in errors))
        self.assertTrue(any(error.startswith("owned_source_dockerfile_missing_or_outside_root:")
                            for error in errors))

    def test_vendor_image_without_digest_pin_fails_closed(self):
        broken = json.loads(json.dumps(self.data))
        vendor = next(row for row in broken["coolify_inventory"]["resources"]
                      if row["provenance_kind"] == "vendor-image")
        vendor["pinned_images"] = []
        self.assertTrue(any(error.startswith("vendor_image_missing_digest_pin:")
                            for error in inventory_errors(broken, self.registry, ROOT)))

    def test_unknown_local_image_cannot_be_build_ready_or_release_eligible(self):
        broken = json.loads(json.dumps(self.data))
        unknown = next(row for row in broken["coolify_inventory"]["resources"]
                       if row["provenance_kind"] == "unknown-local-image")
        unknown["source_build_ready"] = True
        unknown["release_eligible"] = True
        self.assertTrue(any(error.startswith("unknown_local_image_must_not_build_or_release:")
                            for error in inventory_errors(broken, self.registry, ROOT)))

    def test_unverified_candidates_and_external_apps_are_not_promotable(self):
        for kind in ("unverified-candidate", "unverified-external"):
            with self.subTest(kind=kind):
                broken = json.loads(json.dumps(self.data))
                row = next(r for r in broken["coolify_inventory"]["resources"]
                           if r["provenance_kind"] == kind)
                row["source_build_ready"] = True
                row["release_eligible"] = True
                errors = inventory_errors(broken, self.registry, ROOT)
                prefix = ("unverified_candidate_must_not_build_or_release:" if kind == "unverified-candidate"
                          else "unverified_external_must_not_build_or_release:")
                self.assertTrue(any(error.startswith(prefix) for error in errors))


if __name__ == "__main__":
    unittest.main()
