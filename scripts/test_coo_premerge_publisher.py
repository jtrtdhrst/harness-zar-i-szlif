"""Adversarial tests for the trusted base-only COO check publisher."""
import unittest
from datetime import datetime

import coo_premerge_publisher as publisher
from coo_premerge_grant import Denied
from test_coo_premerge_grant_v2 import NOW, TRUSTED_SIGNERS, fixture

HEAD = "a" * 40
REPO = "jtrtdhrst/harness-zar-i-szlif"


def workflow_event():
    return {
        "action": "completed",
        "repository": {"full_name": REPO},
        "workflow": {"id": 426228938, "path": ".github/workflows/pr-merge-gate.yml"},
        "workflow_run": {
            "id": 48883708305,
            "name": "PR Merge Gate",
            "workflow_id": 426228938,
            "path": ".github/workflows/pr-merge-gate.yml@refs/pull/462/merge",
            "event": "pull_request",
            "status": "completed",
            "conclusion": "success",
            "head_sha": HEAD,
            "head_branch": "agent/zari-462-example",
            "repository": {"full_name": REPO},
            "head_repository": {"full_name": REPO},
            "pull_requests": [{
                "number": 462,
                "base": {"ref": "main", "repo": {"full_name": REPO}},
                "head": {"sha": HEAD, "repo": {"full_name": REPO}},
            }],
        }
    }


class FakeChecksAPI:
    def __init__(self, *, app_id=5398752, prior_runs=None):
        self.app_id = app_id
        self.prior_runs = prior_runs or []
        self.calls = []

    def request(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET":
            return {"total_count": len(self.prior_runs), "check_runs": self.prior_runs}
        if method == "POST":
            return {"id": 91, "name": body["name"], "head_sha": body["head_sha"],
                    "status": "in_progress", "external_id": body["external_id"],
                    "app": {"id": self.app_id}}
        if method == "PATCH":
            return {"id": 91, "name": body["name"], "head_sha": HEAD,
                    "status": "completed", "conclusion": body["conclusion"],
                    "external_id": body["external_id"], "app": {"id": self.app_id}}
        raise AssertionError("unexpected API method")


class TrustedWorkflowTests(unittest.TestCase):
    def test_default_branch_workflow_run_resolves_one_exact_pr_head(self):
        result = publisher.select_pr_from_workflow_run(
            workflow_event(), repository=REPO, github_repository=REPO,
            github_ref="refs/heads/main", github_sha="b" * 40)
        self.assertEqual(result, {"pr": 462, "head_sha": HEAD, "run_id": 48883708305})

    def test_merge_commit_run_targets_the_associated_pr_head(self):
        event = workflow_event()
        event["workflow_run"]["head_sha"] = "c" * 40
        result = publisher.select_pr_from_workflow_run(
            event, repository=REPO, github_repository=REPO,
            github_ref="refs/heads/main", github_sha="b" * 40)
        self.assertEqual(result["head_sha"], HEAD)

    def test_webhook_envelope_and_forked_pr_are_validated(self):
        event = workflow_event()
        event["sender"] = {"login": "github-actions[bot]"}
        self.assertEqual(publisher.select_pr_from_workflow_run(
            event, repository=REPO, github_repository=REPO,
            github_ref="refs/heads/main", github_sha="b" * 40)["pr"], 462)
        event["workflow_run"]["head_repository"]["full_name"] = "attacker/fork"
        with self.assertRaisesRegex(Denied, "workflow_run_repository_or_head_mismatch"):
            publisher.select_pr_from_workflow_run(
                event, repository=REPO, github_repository=REPO,
                github_ref="refs/heads/main", github_sha="b" * 40)

    def test_untrusted_event_source_or_branch_denied(self):
        event = workflow_event()
        for changes in (
            {"event_name": "pull_request"},
            {"github_ref": "refs/pull/462/merge"},
            {"github_repository": "other/repo"},
        ):
            with self.subTest(changes=changes):
                kwargs = dict(repository=REPO, github_repository=REPO,
                              github_ref="refs/heads/main", github_sha="b" * 40)
                kwargs.update(changes)
                with self.assertRaises(Denied):
                    publisher.select_pr_from_workflow_run(event, **kwargs)

    def test_pr_workflow_path_head_or_multiple_prs_denied(self):
        cases = []
        event = workflow_event()
        event["workflow_run"]["path"] = ".github/workflows/untrusted.yml@refs/pull/462/merge"
        cases.append(event)
        event = workflow_event()
        event["workflow_run"]["pull_requests"][0]["head"]["sha"] = "invalid"
        cases.append(event)
        event = workflow_event()
        event["workflow_run"]["pull_requests"].append(event["workflow_run"]["pull_requests"][0])
        cases.append(event)
        for value in cases:
            with self.subTest(value=value):
                with self.assertRaises(Denied):
                    publisher.select_pr_from_workflow_run(
                        value, repository=REPO, github_repository=REPO,
                        github_ref="refs/heads/main", github_sha="b" * 40)

    def test_stale_event_head_is_rejected_against_current_pr_evidence(self):
        event = workflow_event()
        event["workflow_run"]["pull_requests"][0]["head"]["sha"] = "c" * 40
        api = FakeChecksAPI()
        service = CheckRunPublicationTests().publisher(
            publisher.GitHubChecksClient("issuer-token", request=api.request))
        with self.assertRaisesRegex(Denied, "premerge_evidence_target_or_completeness_mismatch"):
            service.publish_workflow_run(
                event, repository=REPO, github_repository=REPO,
                github_ref="refs/heads/main", github_sha="b" * 40,
                evidence_provider=lambda target: {
                    **CheckRunPublicationTests().evidence(), "grant_payload": fixture()})
        self.assertEqual(api.calls, [])


class WatchedUUIDTests(unittest.TestCase):
    def inventory(self):
        return {
            "repo": REPO,
            "branch": "main",
            "coolify_inventory": {
                "observed_at": "2026-12-11",
                "counts": {"applications": 2, "services": 0},
                "resources": [
                    {"id": "alpha", "uuid": "uuidalpha001", "source": "owned-code",
                     "source_root": "mcp/alpha"},
                    {"id": "beta", "uuid": "uuidbeta0002", "source": "owned-code",
                     "source_root": "mcp/beta"},
                ],
            },
        }

    def lanes(self):
        return {"scope_snapshot": {"coolify_applications": 2, "coolify_services": 0,
                                   "coolify_total": 2, "observed_at": "2026-12-11"},
                "lanes": [{"coolify_uuid": "uuidalpha001"},
                          {"coolify_uuid": "uuidbeta0002"}],
                "other_resources": []}

    def test_paths_resolve_sorted_exact_uuid_set_and_docs_resolve_empty(self):
        result = publisher.compute_watched_uuids(
            ["mcp/alpha/server.py", "mcp/alpha/README.md"],
            self.inventory(), self.lanes(), now="2026-12-11T22:00:00Z")
        self.assertEqual(result, ["uuidalpha001"])
        self.assertEqual(publisher.compute_watched_uuids(
            ["docs/overview.md"], self.inventory(), self.lanes()), [])

    def test_unmapped_paths_and_incomplete_live_inventory_fail_closed(self):
        with self.assertRaisesRegex(Denied, "unmapped_changed_path"):
            publisher.compute_watched_uuids(["scripts/unknown.py"], self.inventory(), self.lanes(),
                                            now="2026-12-11T22:00:00Z")
        stale = self.lanes()
        stale["lanes"][0]["coolify_uuid"] = "uuidwrong001"
        with self.assertRaisesRegex(Denied, "coolify_inventory_mismatch"):
            publisher.compute_watched_uuids(["mcp/alpha/server.py"], self.inventory(), stale,
                                            now="2026-12-11T22:00:00Z")

    def test_publisher_and_hold_policy_files_cannot_self_authorize(self):
        for path in (".github/workflows/mcp-images-ghcr.yml",
                     "ops/harness/release/security-hold.json",
                     "ops/release-lanes.json", "scripts/coo_premerge_publisher.py"):
            with self.subTest(path=path), self.assertRaisesRegex(Denied, "protected_policy_change"):
                publisher.compute_watched_uuids([path], self.inventory(), self.lanes(),
                                                now="2026-12-11T22:00:00Z")

    def test_empty_or_stale_live_inventory_is_not_treated_as_no_affected_services(self):
        with self.assertRaisesRegex(Denied, "changed_path_set_invalid"):
            publisher.compute_watched_uuids([], self.inventory(), self.lanes(),
                                            now="2026-12-11T22:00:00Z")
        with self.assertRaisesRegex(Denied, "coolify_inventory_stale_or_unknown"):
            publisher.compute_watched_uuids(["mcp/alpha/server.py"], self.inventory(),
                                            self.lanes(), now="2026-12-13T00:00:00Z")

    def test_hold_attestations_must_cover_exact_set_and_be_fresh_clear(self):
        envelopes = {"uuidalpha001": {"payload": "fixture"}}
        verifier = lambda envelope, key, **kwargs: {"decision": "CLEAR"}
        self.assertTrue(publisher.verify_hold_attestations(
            ["uuidalpha001"], envelopes, b"public", verifier, now="2026-12-11T22:00:00Z"))
        with self.assertRaisesRegex(Denied, "hold_attestation_set_mismatch"):
            publisher.verify_hold_attestations(
                ["uuidalpha001", "uuidbeta0002"], envelopes, b"public", verifier,
                now="2026-12-11T22:00:00Z")
        with self.assertRaisesRegex(Denied, "hold_attestation_key_unavailable"):
            publisher.verify_hold_attestations(
                ["uuidalpha001"], envelopes, None, verifier, now="2026-12-11T22:00:00Z")
        with self.assertRaisesRegex(Denied, "security_hold_active_or_unknown"):
            publisher.verify_hold_attestations(
                ["uuidalpha001"], envelopes, b"public",
                lambda *args, **kwargs: {"decision": "DENY"},
                now="2026-12-11T22:00:00Z")


class CheckRunPublicationTests(unittest.TestCase):
    def required_check_evidence(self):
        contexts = [{"context": name, "integration_id": integration_id}
                    for name, integration_id in publisher.REQUIRED_CHECKS.items()]
        runs = [{"name": name, "head_sha": HEAD, "status": "completed",
                 "conclusion": "success", "app": {"id": integration_id}}
                for name, integration_id in publisher.REQUIRED_CHECKS.items()]
        return contexts, runs

    def evidence(self):
        contexts, runs = self.required_check_evidence()
        return {"watched_uuids": ["uuidalpha001", "uuidbeta0002"],
                "repository": REPO, "pr": 462, "head_sha": HEAD, "base_sha": "b" * 40,
                "changed_paths_complete": True,
                "changed_paths": ["mcp/alpha/server.py", "mcp/beta/server.py"],
                "inventory": {"repo": REPO, "branch": "main", "coolify_inventory": {
                    "observed_at": "2026-12-11", "counts": {"applications": 2, "services": 0},
                    "resources": [
                        {"uuid": "uuidalpha001", "source": "owned-code", "source_root": "mcp/alpha"},
                        {"uuid": "uuidbeta0002", "source": "owned-code", "source_root": "mcp/beta"},
                    ],
                }},
                "release_lanes": {"scope_snapshot": {"coolify_total": 2,
                    "observed_at": "2026-12-11"},
                    "lanes": [{"coolify_uuid": "uuidalpha001"},
                              {"coolify_uuid": "uuidbeta0002"}],
                    "other_resources": []},
                "hold_attestations": {"uuidalpha001": {"payload": "fixture"},
                                       "uuidbeta0002": {"payload": "fixture"}},
                "reviewer_identity": "independent-cho", "approved_sha": HEAD,
                "required_contexts": contexts, "check_runs": runs,
                "security_hold": False, "revoked_ids": [],
                "publisher_source_sha": "b" * 40, "trusted_base_sha": "b" * 40}

    def revalidate(self):
        return self.evidence()

    def publisher(self, client):
        return publisher.TrustedCheckPublisher(
            client, trusted_signers=TRUSTED_SIGNERS,
            trusted_hold_public_key=b"trusted-hold-public-key",
            hold_verifier=lambda *args, **kwargs: {"decision": "CLEAR"},
            clock=lambda: datetime.fromisoformat(NOW.replace("Z", "+00:00")))

    def publish(self, api, *, evidence=None, revalidate=None, grant=None):
        client = publisher.GitHubChecksClient("issuer-token", request=api.request)
        return self.publisher(client).publish(
            repository=REPO, pr=462, head_sha=HEAD, grant_payload=grant or fixture(),
            evidence=evidence or self.evidence(), revalidate=revalidate or self.revalidate)

    def test_check_stays_pending_until_publisher_identity_and_freshness_pass(self):
        api = FakeChecksAPI()
        result = self.publish(api)
        self.assertEqual(result["conclusion"], "success")
        self.assertEqual([call[0] for call in api.calls], ["GET", "POST", "PATCH"])
        self.assertEqual(api.calls[1][2]["status"], "in_progress")
        self.assertEqual(api.calls[2][2]["conclusion"], "success")

    def test_workflow_run_entrypoint_uses_only_exact_trusted_base_event(self):
        api = FakeChecksAPI()
        client = publisher.GitHubChecksClient("issuer-token", request=api.request)
        service = self.publisher(client)
        provider_calls = []

        def provider(target):
            provider_calls.append(target)
            return {**self.evidence(), "grant_payload": fixture()}

        result = service.publish_workflow_run(
            workflow_event(), repository=REPO, github_repository=REPO,
            github_ref="refs/heads/main", github_sha="b" * 40,
            evidence_provider=provider)
        self.assertEqual(result["conclusion"], "success")
        self.assertEqual(len(provider_calls), 2)
        self.assertTrue(all(target == {"pr": 462, "head_sha": HEAD,
                                      "run_id": 48883708305} for target in provider_calls))

        rejected_api = FakeChecksAPI()
        rejected_service = self.publisher(publisher.GitHubChecksClient(
            "issuer-token", request=rejected_api.request))
        with self.assertRaisesRegex(Denied, "publisher_source_untrusted"):
            rejected_service.publish_workflow_run(
                workflow_event(), repository=REPO, github_repository=REPO,
                github_ref="refs/pull/462/merge", github_sha="b" * 40,
                evidence_provider=provider)
        self.assertEqual(rejected_api.calls, [])

        for path in (".github/workflows/pr-merge-gate.yml",
                     "scripts/coo_premerge_publisher.py"):
            rejected_api = FakeChecksAPI()
            rejected_service = self.publisher(publisher.GitHubChecksClient(
                "issuer-token", request=rejected_api.request))
            with self.subTest(path=path), self.assertRaisesRegex(Denied, "protected_policy_change"):
                rejected_service.publish_workflow_run(
                    workflow_event(), repository=REPO, github_repository=REPO,
                    github_ref="refs/heads/main", github_sha="b" * 40,
                    evidence_provider=lambda target: {
                        **self.evidence(), "grant_payload": fixture(), "changed_paths": [path]})
            self.assertEqual(rejected_api.calls, [])

    def test_wrong_app_identity_never_gets_success(self):
        api = FakeChecksAPI(app_id=15368)
        with self.assertRaisesRegex(Denied, "publisher_app_identity_mismatch"):
            self.publish(api)
        self.assertEqual([call[0] for call in api.calls], ["GET", "POST", "PATCH"])
        self.assertEqual(api.calls[-1][2]["conclusion"], "failure")

    def test_replayed_grant_missing_token_and_stale_revalidation_denied(self):
        prior = [{"name": publisher.CHECK_NAME, "head_sha": HEAD,
                  "external_id": "grant-v2-unique-001", "app": {"id": 5398752}}]
        api = FakeChecksAPI(prior_runs=prior)
        with self.assertRaisesRegex(Denied, "grant_replayed"):
            self.publish(api)
        self.assertEqual([call[0] for call in api.calls], ["GET"])
        with self.assertRaisesRegex(Denied, "publisher_token_unavailable"):
            publisher.GitHubChecksClient("")
        api = FakeChecksAPI()
        with self.assertRaisesRegex(Denied, "security_hold_active_or_unknown"):
            self.publish(api, revalidate=lambda: {**self.evidence(), "security_hold": True})
        self.assertEqual(api.calls[-1][2]["conclusion"], "failure")

    def test_unsigned_decision_wrong_repository_or_head_never_calls_api(self):
        api = FakeChecksAPI()
        cases = [
            {"repository": "other/repo", "pr": 462, "head_sha": HEAD},
            {"repository": REPO, "pr": 462, "head_sha": "bad"},
            {"repository": REPO, "pr": 462, "head_sha": "c" * 40},
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs), self.assertRaises(Denied):
                self.publisher(publisher.GitHubChecksClient("issuer-token", request=api.request)).publish(
                    **kwargs, grant_payload=fixture(), evidence=self.evidence(),
                    revalidate=self.revalidate)
        self.assertEqual(api.calls, [])

    def test_missing_public_key_forged_grant_and_wrong_uuid_never_call_api(self):
        api = FakeChecksAPI()
        client = publisher.GitHubChecksClient("issuer-token", request=api.request)
        with self.assertRaisesRegex(Denied, "trust_key_unavailable"):
            publisher.TrustedCheckPublisher(client, trusted_hold_public_key=b"hold-key",
                hold_verifier=lambda *args, **kwargs: {"decision": "CLEAR"},
                clock=lambda: datetime.fromisoformat(NOW.replace("Z", "+00:00"))).publish(
                    repository=REPO, pr=462, head_sha=HEAD, grant_payload=fixture(),
                    evidence=self.evidence(), revalidate=self.revalidate)
        forged = fixture()
        forged["head_sha"] = "c" * 40
        with self.assertRaisesRegex(Denied, "signature_invalid"):
            self.publish(api, grant=forged)
        with self.assertRaisesRegex(Denied, "watched_uuids_mismatch"):
            self.publish(api, evidence={**self.evidence(), "watched_uuids": ["wrongservice001"]})
        self.assertEqual(api.calls, [])

    def test_required_checks_are_pinned_to_live_context_and_exact_head(self):
        contexts, runs = self.required_check_evidence()
        self.assertEqual(publisher.verify_required_check_runs(contexts, runs, HEAD),
                         {name: True for name in publisher.REQUIRED_CHECKS})
        cases = [
            (contexts[:-1], runs),
            ([*contexts, {"context": "unrelated", "integration_id": 15368}], runs),
            (contexts, [{**runs[0], "head_sha": "c" * 40}, runs[1]]),
            (contexts, [{**runs[0], "app": {"id": 7}}, runs[1]]),
            (contexts, [{**runs[0], "conclusion": "failure"}, runs[1]]),
            ([{"context": "PR baseline", "integration_id": True}, contexts[1]], runs),
        ]
        for required, observed in cases:
            with self.subTest(required=required, observed=observed), self.assertRaises(Denied):
                publisher.verify_required_check_runs(required, observed, HEAD)

    def test_duplicate_check_runs_use_only_the_latest_run_per_context(self):
        contexts, runs = self.required_check_evidence()
        # Reproduced on PR #357: the push run failed PR baseline before the
        # independent review; the later review run succeeded on the same head.
        obsolete = {**runs[0], "conclusion": "failure", "id": 10,
                    "check_suite": {"id": 100},
                    "started_at": "2026-12-19T15:31:52Z"}
        fresh = {**runs[0], "id": 11, "check_suite": {"id": 101},
                 "started_at": "2026-12-19T15:35:17Z"}
        self.assertEqual(
            publisher.verify_required_check_runs(contexts, [obsolete, fresh, runs[1]], HEAD),
            {name: True for name in publisher.REQUIRED_CHECKS})
        # The latest run decides: an older success must not mask a new failure.
        stale_success = {**runs[0], "id": 10, "check_suite": {"id": 100}}
        latest_failure = {**runs[0], "conclusion": "failure", "id": 11,
                          "check_suite": {"id": 101}}
        with self.assertRaisesRegex(Denied, "required_checks_missing_or_failed"):
            publisher.verify_required_check_runs(
                contexts, [stale_success, latest_failure, runs[1]], HEAD)
        # A latest duplicate from a foreign app is not the pinned context.
        wrong_app = {**fresh, "app": {"id": 5398752}}
        with self.assertRaisesRegex(Denied, "required_checks_missing_or_failed"):
            publisher.verify_required_check_runs(contexts, [obsolete, wrong_app, runs[1]], HEAD)
        # A duplicate at another head is not evidence for this head.
        other_head = {**fresh, "head_sha": "c" * 40}
        with self.assertRaisesRegex(Denied, "required_checks_missing_or_failed"):
            publisher.verify_required_check_runs(contexts, [obsolete, other_head, runs[1]], HEAD)

    def test_github_client_is_limited_to_the_exact_check_runs_api_surface(self):
        calls = []
        client = publisher.GitHubChecksClient(
            "issuer-token", request=lambda method, path, body: calls.append((method, path, body)) or {})
        client.request("GET", f"/repos/{REPO}/commits/{HEAD}/check-runs?check_name="
                       f"{publisher.urllib.parse.quote(publisher.CHECK_NAME)}&per_page=100")
        for method, path, body in (
            ("POST", f"/repos/{REPO}/contents/file", {}),
            ("POST", "/repos/foreign/repo/check-runs", {}),
            ("DELETE", f"/repos/{REPO}/check-runs/1", {}),
        ):
            with self.subTest(method=method, path=path), self.assertRaisesRegex(
                    Denied, "github_api_scope_denied"):
                client.request(method, path, body)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
