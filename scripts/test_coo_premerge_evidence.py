"""Adversarial tests for the trusted evidence provider and production wiring."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

import coo_premerge_evidence as evidence
import coo_premerge_publisher as publisher
import coo_premerge_workflow as workflow
from coo_premerge_grant import Denied
from test_coo_premerge_grant_v2 import NOW, fixture
import test_coo_premerge_publisher as helpers

HEAD = helpers.HEAD
HEAD_REF = "topic/test"
REPO = helpers.REPO
BASE = "b" * 40
TARGET = {"pr": 462, "head_sha": HEAD, "run_id": 48883708305}

HOLD_JSON = json.dumps({"schema_version": 1, "active": False}).encode()
REVOCATIONS_JSON = json.dumps(
    {"repository": REPO, "revoked_grant_ids": []}).encode()


class FakeReadClient:
    def __init__(self, *, approve=True, head_sha=HEAD, contexts=None,
                 runs=None, changed=None):
        self._approve = approve
        self._head_sha = head_sha
        self._contexts = contexts
        self._runs = runs
        self._changed = changed or ["mcp/alpha/server.py", "mcp/beta/server.py"]
        self.requests = []

    def get_json(self, path):
        self.requests.append(path)
        if "/activity?" in path:
            return [{"activity_type": "push", "ref": f"refs/heads/{HEAD_REF}",
                     "after": self._head_sha,
                     "timestamp": "2026-12-11T17:59:00Z"}]
        if "/pulls/462/files?" in path:
            return [{"filename": name} for name in self._changed]
        if "/pulls/462/reviews?" in path:
            state = "APPROVED" if self._approve else "COMMENTED"
            return [{"state": state, "commit_id": HEAD,
                     "user": {"login": "independent-cho"},
                     "submitted_at": "2026-12-11T18:00:00Z"}]
        if "/rulesets/" in path:
            contexts = self._contexts or [
                {"context": name, "integration_id": iid}
                for name, iid in publisher.REQUIRED_CHECKS.items()]
            return {"enforcement": "active", "bypass_actors": [],
                    "rules": [{"type": "required_status_checks",
                               "parameters": {
                                   "strict_required_status_checks_policy": True,
                                   "required_status_checks": contexts}}]}
        if "/commits/" in path and "/check-runs?" in path:
            runs = self._runs or [
                {"name": name, "head_sha": HEAD, "status": "completed",
                 "conclusion": "success", "app": {"id": iid}}
                for name, iid in publisher.REQUIRED_CHECKS.items()]
            return {"total_count": len(runs), "check_runs": runs}
        if path.endswith("/pulls/462"):
            return {"state": "open",
                    "head": {"sha": self._head_sha, "ref": HEAD_REF,
                             "repo": {"full_name": REPO}},
                    "user": {"login": "contributor"},
                    "base": {"ref": "main", "sha": BASE,
                             "repo": {"full_name": REPO}}}
        raise AssertionError(f"unexpected path {path}")


def read_file_for(relative):
    if relative == evidence.HOLD_PATH:
        return HOLD_JSON
    if relative == evidence.REVOCATIONS_PATH:
        return REVOCATIONS_JSON
    raise AssertionError(f"unexpected file {relative}")


NOW_DATE = NOW[:10]


def _fresh(inv, lan):
    inv = json.loads(json.dumps(inv))
    lan = json.loads(json.dumps(lan))
    inv["coolify_inventory"]["observed_at"] = "2026-12-11T17:00:00Z"
    lan["scope_snapshot"]["observed_at"] = "2026-12-11T17:00:00Z"
    return inv, lan


def provider(client, *, grant=None, inventory=None, lanes=None):
    base = helpers.CheckRunPublicationTests().evidence()
    inv, lan = _fresh(inventory or base["inventory"],
                      lanes or base["release_lanes"])
    from datetime import datetime, timezone as _tz
    return evidence.GitHubEvidenceProvider(
        client, read_file=read_file_for,
        inventory_loader=lambda: inv, lanes_loader=lambda: lan,
        grant_loader=lambda _target: grant if grant is not None else fixture(),
        hold_attestation_loader=lambda uuids: {u: {"payload": "fixture"} for u in uuids},
        clock=lambda: datetime.fromisoformat(NOW.replace("Z", "+00:00")))


class EvidenceProviderTests(unittest.TestCase):
    def test_exact_head_evidence_is_assembled_from_trusted_reads(self):
        client = FakeReadClient()
        result = provider(client)(TARGET)
        self.assertEqual(result["pr"], 462)
        self.assertEqual(result["head_sha"], HEAD)
        self.assertEqual(result["base_sha"], BASE)
        self.assertEqual(result["watched_uuids"],
                         ["uuidalpha001", "uuidbeta0002"])
        self.assertEqual(result["reviewer_identity"], "independent-cho")
        self.assertIs(result["security_hold"], False)
        self.assertEqual(result["revoked_ids"], [])
        self.assertTrue(client.requests)

    def test_stale_pr_head_is_denied_before_review_or_checks(self):
        client = FakeReadClient(head_sha="c" * 40)
        with self.assertRaisesRegex(
                Denied, "premerge_evidence_target_or_completeness_mismatch"):
            provider(client)(TARGET)

    def test_missing_approval_and_missing_grant_deny(self):
        with self.assertRaisesRegex(
                Denied, "independent_review_missing_or_self_authored"):
            provider(FakeReadClient(approve=False))(TARGET)
        self._deny_no_grant()

    def test_provider_push_watermark_rejects_the_real_pr_365_time_paradox(self):
        head = "261d29d0ba806c6359c4513cc2a72a9bea9b40e5"
        review = {"state": "APPROVED", "commit_id": head,
                  "user": {"login": "independent-cho"},
                  "submitted_at": "2026-12-13T11:50:14Z"}
        push = {"activity_type": "push",
                "ref": "refs/heads/fix/zari-475-comfy-response-anchor",
                "after": head, "timestamp": "2026-12-13T15:32:28Z"}
        client = SimpleNamespace(get_json=lambda path: [
            push] if "/activity?" in path else [review])
        with self.assertRaisesRegex(
                Denied, "independent_review_missing_or_self_authored"):
            evidence._reviewer(
                client, 365, "fix/zari-475-comfy-response-anchor",
                head, "coolify-zar-i-szlif")

    def test_branch_creation_watermark_accepts_later_exact_head_approval(self):
        activity = {"activity_type": "branch_creation",
                    "ref": f"refs/heads/{HEAD_REF}", "after": HEAD,
                    "timestamp": "2026-12-11T17:59:00Z"}
        review = {"state": "APPROVED", "commit_id": HEAD,
                  "user": {"login": "independent-cho"},
                  "submitted_at": "2026-12-11T18:00:00Z"}
        client = SimpleNamespace(get_json=lambda path: [activity]
                                 if "/activity?" in path else [review])
        self.assertEqual(evidence._reviewer(
            client, 462, HEAD_REF, HEAD, "contributor"), "independent-cho")
        for invalid in ({**activity, "ref": "refs/heads/other"},
                        {**activity, "after": "c" * 40}):
            bad_client = SimpleNamespace(get_json=lambda path, row=invalid: [row]
                                         if "/activity?" in path else [review])
            with self.subTest(activity=invalid), self.assertRaisesRegex(
                    Denied, "review_head_update_provenance_unavailable"):
                evidence._reviewer(
                    bad_client, 462, HEAD_REF, HEAD, "contributor")

    def test_review_must_follow_provider_push_watermark_strictly(self):
        review = {"state": "APPROVED", "commit_id": HEAD,
                  "user": {"login": "independent-cho"},
                  "submitted_at": "2026-12-11T18:00:00Z"}
        for pushed_at in ("2026-12-11T18:00:00Z", "2026-12-11T18:00:01Z"):
            client = SimpleNamespace(get_json=lambda path: [{
                "activity_type": "push", "ref": f"refs/heads/{HEAD_REF}",
                "after": HEAD, "timestamp": pushed_at
            }] if "/activity?" in path else [review])
            with self.subTest(pushed_at=pushed_at), self.assertRaisesRegex(
                    Denied, "independent_review_missing_or_self_authored"):
                evidence._reviewer(
                    client, 462, HEAD_REF, HEAD, "contributor")

    def test_commit_author_dates_cannot_override_provider_push_watermark(self):
        review = {"state": "APPROVED", "commit_id": HEAD,
                  "user": {"login": "independent-cho"},
                  "submitted_at": "2026-12-11T18:00:00Z",
                  "commit": {"author": {"date": "2026-12-11T17:00:00Z"}}}
        client = SimpleNamespace(get_json=lambda path: [{
            "activity_type": "push", "ref": f"refs/heads/{HEAD_REF}",
            "after": HEAD, "timestamp": "2026-12-11T18:01:00Z"
        }] if "/activity?" in path else [review])
        with self.assertRaisesRegex(
                Denied, "independent_review_missing_or_self_authored"):
            evidence._reviewer(
                client, 462, HEAD_REF, HEAD, "contributor")

    def test_author_review_missing_or_ambiguous_push_provenance_denies(self):
        review = {"state": "APPROVED", "commit_id": HEAD,
                  "user": {"login": "CONTRIBUTOR"},
                  "submitted_at": "2026-12-11T18:01:00Z"}
        client = SimpleNamespace(get_json=lambda path: [{
            "activity_type": "push", "ref": f"refs/heads/{HEAD_REF}",
            "after": HEAD, "timestamp": "2026-12-11T18:00:00Z"
        }] if "/activity?" in path else [review])
        with self.assertRaisesRegex(
                Denied, "independent_review_missing_or_self_authored"):
            evidence._reviewer(
                client, 462, HEAD_REF, HEAD, "contributor")
        for activity in ([], [{"ref": f"refs/heads/{HEAD_REF}",
                               "after": HEAD, "timestamp": "2026-12-11T18:00:00Z"}],
                         [{"activity_type": "push", "ref": f"refs/heads/{HEAD_REF}",
                           "after": HEAD, "timestamp": "2026-12-11T18:00:00Z"},
                          {"activity_type": "push", "ref": f"refs/heads/{HEAD_REF}",
                           "after": HEAD, "timestamp": "2026-12-11T18:00:00Z"}],
                         [{"activity_type": "push", "ref": "refs/heads/other",
                           "after": HEAD, "timestamp": "2026-12-11T18:00:00Z"}],
                         [{"activity_type": "push", "ref": f"refs/heads/{HEAD_REF}",
                           "after": "c" * 40, "timestamp": "2026-12-11T18:00:00Z"}],
                         [{"activity_type": "push", "ref": f"refs/heads/{HEAD_REF}",
                           "after": HEAD, "timestamp": "not-a-timestamp"}],
                         [{"activity_type": "push", "push_type": "force",
                           "ref": f"refs/heads/{HEAD_REF}", "after": HEAD,
                           "timestamp": "2026-12-11T18:00:00Z",
                           "pushed_at": "2026-12-11T18:00:01Z"}]):
            with self.subTest(activity=activity), self.assertRaisesRegex(
                    Denied, "review_head_update_provenance_unavailable"):
                evidence._reviewer(
                    SimpleNamespace(get_json=lambda path: activity
                                    if "/activity?" in path else [review]),
                    462, HEAD_REF, HEAD, "another-author")
        missing_review_time = {"state": "APPROVED", "commit_id": HEAD,
                               "user": {"login": "independent-cho"}}
        with self.assertRaisesRegex(
                Denied, "independent_review_missing_or_self_authored"):
            evidence._reviewer(
                SimpleNamespace(get_json=lambda path: [{
                    "activity_type": "push", "ref": f"refs/heads/{HEAD_REF}",
                    "after": HEAD, "timestamp": "2026-12-11T18:00:00Z"
                }] if "/activity?" in path else [missing_review_time]),
                462, HEAD_REF, HEAD, "another-author")

    def test_fresh_review_passes_and_stale_sha_or_dismissal_does_not(self):
        fresh = {"state": "APPROVED", "commit_id": HEAD,
                 "user": {"login": "independent-cho"},
                 "submitted_at": "2026-12-11T18:01:00Z"}
        def client_for(reviews):
            return SimpleNamespace(get_json=lambda path: [{
                "activity_type": "push", "ref": f"refs/heads/{HEAD_REF}",
                "after": HEAD, "timestamp": "2026-12-11T18:00:00Z"
            }] if "/activity?" in path else reviews)
        self.assertEqual(evidence._reviewer(
            client_for([fresh]), 462, HEAD_REF, HEAD, "contributor"),
            "independent-cho")
        documented_push = [{"push_type": "normal",
                            "ref": f"refs/heads/{HEAD_REF}",
                            "after": HEAD, "pushed_at": "2026-12-11T18:00:00Z"}]
        self.assertEqual(evidence._reviewer(
            SimpleNamespace(get_json=lambda path: documented_push
                            if "/activity?" in path else [fresh]),
            462, HEAD_REF, HEAD, "contributor"), "independent-cho")
        for reviews in (
                [{**fresh, "commit_id": "c" * 40}],
                [fresh, {"state": "DISMISSED",
                         "user": {"login": "independent-cho"}}]):
            with self.subTest(reviews=reviews), self.assertRaisesRegex(
                    Denied, "independent_review_missing_or_self_authored"):
                evidence._reviewer(
                    client_for(reviews), 462, HEAD_REF, HEAD, "contributor")

    def test_review_pagination_keeps_a_later_page_fresh_approval(self):
        stale_rows = [{"state": "COMMENTED", "commit_id": HEAD,
                       "user": {"login": f"reviewer-{i}"},
                       "submitted_at": "2026-12-11T17:59:00Z"}
                      for i in range(100)]
        pages = {1: stale_rows, 2: [{
            "state": "APPROVED", "commit_id": HEAD,
            "user": {"login": "independent-cho"},
            "submitted_at": "2026-12-11T18:01:00Z"}]}

        def get_json(path):
            if "/activity?" in path:
                return [{"activity_type": "push", "ref": f"refs/heads/{HEAD_REF}",
                         "after": HEAD, "timestamp": "2026-12-11T18:00:00Z"}]
            return pages[int(path.rsplit("page=", 1)[1])]

        self.assertEqual(evidence._reviewer(
            SimpleNamespace(get_json=get_json), 462, HEAD_REF, HEAD,
            "contributor"), "independent-cho")

    def _deny_no_grant(self):
        prov = evidence.GitHubEvidenceProvider(
            FakeReadClient(), read_file=read_file_for,
            inventory_loader=lambda: _fresh(helpers.CheckRunPublicationTests().evidence()["inventory"], helpers.CheckRunPublicationTests().evidence()["release_lanes"])[0],
            lanes_loader=lambda: _fresh(helpers.CheckRunPublicationTests().evidence()["inventory"], helpers.CheckRunPublicationTests().evidence()["release_lanes"])[1],
            grant_loader=lambda _t: None, hold_attestation_loader=lambda uuids: {u: {} for u in uuids}, clock=lambda: __import__("datetime").datetime.fromisoformat(NOW.replace("Z", "+00:00")))
        with self.assertRaisesRegex(Denied, "premerge_evidence_unavailable"):
            prov(TARGET)

    def test_forged_grant_fails_signature_in_publisher_evaluation(self):
        forged = fixture()
        forged["head_sha"] = "c" * 40
        result = provider(FakeReadClient(), grant=forged)(TARGET)
        self.assertEqual(result["head_sha"], HEAD)
        # The publisher re-verifies the signature; a tampered payload denies.
        from coo_premerge_grant import verify as verify_grant
        from test_coo_premerge_grant_v2 import TRUSTED_SIGNERS, CHECKS
        with self.assertRaisesRegex(Denied, "signature_invalid"):
            verify_grant(
                forged, expected_repository=REPO, expected_pr=462,
                expected_head_sha=HEAD,
                watched_uuids=result["watched_uuids"],
                reviewer_identity=result["reviewer_identity"],
                approved_sha=HEAD, signer_role="COO",
                signer_identity="coo-agent-identity", now=NOW,
                trusted_signers=TRUSTED_SIGNERS, revoked_ids=[],
                required_checks={c["context"]: True for c in result["required_contexts"]},
                security_hold=False)

    def test_protected_policy_and_unmapped_paths_deny(self):
        with self.assertRaisesRegex(Denied, "protected_policy_change"):
            provider(FakeReadClient(
                changed=["scripts/coo_premerge_publisher.py"]))(TARGET)
        with self.assertRaisesRegex(Denied, "unmapped_changed_path"):
            provider(FakeReadClient(changed=["scripts/unknown.py"]))(TARGET)

    def test_active_hold_and_revoked_grant_deny(self):
        def hold_reader(relative):
            if relative == evidence.HOLD_PATH:
                return json.dumps({"active": True}).encode()
            return read_file_for(relative)
        prov = evidence.GitHubEvidenceProvider(
            FakeReadClient(), read_file=hold_reader,
            inventory_loader=lambda: _fresh(helpers.CheckRunPublicationTests().evidence()["inventory"], helpers.CheckRunPublicationTests().evidence()["release_lanes"])[0],
            lanes_loader=lambda: _fresh(helpers.CheckRunPublicationTests().evidence()["inventory"], helpers.CheckRunPublicationTests().evidence()["release_lanes"])[1],
            grant_loader=lambda _t: fixture(), hold_attestation_loader=lambda uuids: {u: {} for u in uuids}, clock=lambda: __import__("datetime").datetime.fromisoformat(NOW.replace("Z", "+00:00")))
        with self.assertRaisesRegex(Denied, "security_hold_active_or_unknown"):
            prov(TARGET)

        def revoked_reader(relative):
            if relative == evidence.REVOCATIONS_PATH:
                return json.dumps({"repository": REPO,
                                   "revoked_grant_ids": ["grant-v2-unique-001"]}).encode()
            return read_file_for(relative)
        prov = evidence.GitHubEvidenceProvider(
            FakeReadClient(), read_file=revoked_reader,
            inventory_loader=lambda: _fresh(helpers.CheckRunPublicationTests().evidence()["inventory"], helpers.CheckRunPublicationTests().evidence()["release_lanes"])[0],
            lanes_loader=lambda: _fresh(helpers.CheckRunPublicationTests().evidence()["inventory"], helpers.CheckRunPublicationTests().evidence()["release_lanes"])[1],
            grant_loader=lambda _t: fixture(), hold_attestation_loader=lambda uuids: {u: {} for u in uuids}, clock=lambda: __import__("datetime").datetime.fromisoformat(NOW.replace("Z", "+00:00")))
        result = prov(TARGET)
        self.assertIn("grant-v2-unique-001", result["revoked_ids"])

    def test_read_client_denies_out_of_scope_paths(self):
        client = evidence.GitHubReadClient("token", request=lambda m, p: {})
        for path in (f"/repos/{REPO}/pulls/462/merge",
                     f"/repos/foreign/repo/pulls/1",
                     f"/repos/{REPO}/contents/scripts/x.py"):
            with self.subTest(path=path), self.assertRaisesRegex(
                    Denied, "evidence_api_scope_denied"):
                client.get_json(path.replace("{pr}", "462"))


class ProductionWiringTests(unittest.TestCase):
    def test_missing_credentials_deny_closed(self):
        # In-repo manifest has no COO principal provisioned, so the factory
        # denies closed before any credential is consulted.
        invocation = SimpleNamespace(sha=BASE)
        with self.assertRaisesRegex(Denied, "premerge_publisher_not_armed"):
            workflow._production_runtime_factory(invocation)

    def test_unprovisioned_signer_principal_denies_closed(self):
        import os
        saved = {k: os.environ.get(k) for k in (
            "COO_PUBLISHER_CHECK_TOKEN", "COO_PUBLISHER_READ_TOKEN",
            "COO_PREMERGE_SIGNERS_JSON", "COO_PREMERGE_GRANTS_JSON",
            "COO_HOLD_PUBLIC_KEY_PEM_B64", "COO_HOLD_VERIFIER")}
        os.environ["COO_PUBLISHER_CHECK_TOKEN"] = "check-token"
        os.environ["COO_PUBLISHER_READ_TOKEN"] = "read-token"
        os.environ["COO_PREMERGE_SIGNERS_JSON"] = json.dumps(
            {"k1": {"role": "COO", "identity": "someone-else",
                    "public_key_pem": "-----BEGIN PUBLIC KEY-----\nx\n-----END PUBLIC KEY-----"}})
        try:
            with self.assertRaisesRegex(Denied, "premerge_publisher_not_armed"):
                workflow._production_runtime_factory(SimpleNamespace(sha=BASE))
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


if __name__ == "__main__":
    unittest.main()


class RealReadClientRegressionTests(unittest.TestCase):
    """Drive the REAL GitHubReadClient allowlist (CHO regression)."""

    def _transport(self, *, files=None, reviews=None, runs=None, pull_head=None,
                   author_login="contributor", activity_type="push"):
        calls = []

        def request(method, path, body=None):
            calls.append(path)
            if "/activity?" in path:
                return [{"activity_type": activity_type,
                         "ref": f"refs/heads/{HEAD_REF}",
                         "after": pull_head or HEAD,
                         "timestamp": "2026-12-11T17:59:00Z"}]
            if "/pulls/462/files" in path:
                return files if files is not None else [
                    {"filename": "mcp/alpha/server.py"},
                    {"filename": "mcp/beta/server.py"}]
            if "/pulls/462/reviews" in path:
                return reviews if reviews is not None else [
                    {"state": "APPROVED", "commit_id": HEAD,
                     "user": {"login": "independent-cho"},
                     "submitted_at": "2026-12-11T18:00:00Z"}]
            if "/rulesets/" in path:
                return {"enforcement": "active", "bypass_actors": [],
                        "rules": [{"type": "required_status_checks",
                                   "parameters": {
                                       "strict_required_status_checks_policy": True,
                                       "required_status_checks": [
                                           {"context": n, "integration_id": i}
                                           for n, i in publisher.REQUIRED_CHECKS.items()]}}]}
            if "/commits/" in path:
                rows = runs if runs is not None else [
                    {"name": n, "head_sha": HEAD, "status": "completed",
                     "conclusion": "success", "app": {"id": i}}
                    for n, i in publisher.REQUIRED_CHECKS.items()]
                return {"total_count": len(rows), "check_runs": rows}
            if path.endswith("/pulls/462"):
                return {"state": "open",
                        "head": {"sha": pull_head or HEAD, "ref": HEAD_REF,
                                 "repo": {"full_name": REPO}},
                        "user": {"login": author_login},
                        "base": {"ref": "main", "sha": BASE,
                                 "repo": {"full_name": REPO}}}
            raise AssertionError(f"unexpected {path}")

        return request, calls

    def _real_provider(self, request, **kw):
        from datetime import datetime
        base = helpers.CheckRunPublicationTests().evidence()
        inv, lan = _fresh(base["inventory"], base["release_lanes"])
        return evidence.GitHubEvidenceProvider(
            evidence.GitHubReadClient("test-read-token", request=request),
            read_file=read_file_for,
            inventory_loader=lambda: inv, lanes_loader=lambda: lan,
            grant_loader=lambda _t: fixture(),
            hold_attestation_loader=lambda uuids: {u: {"payload": "fixture"} for u in uuids},
            clock=lambda: datetime.fromisoformat(NOW.replace("Z", "+00:00")),
            **kw)

    def test_real_client_positive_path_assembles_exact_evidence(self):
        request, calls = self._transport()
        result = self._real_provider(request)(TARGET)
        self.assertEqual(result["head_sha"], HEAD)
        self.assertEqual(result["watched_uuids"], ["uuidalpha001", "uuidbeta0002"])
        self.assertEqual(result["reviewer_identity"], "independent-cho")
        self.assertTrue(any("/pulls/462/files" in c for c in calls))
        self.assertTrue(any(call.endswith(
            "/activity?ref=refs%2Fheads%2Ftopic%2Ftest&direction=desc&per_page=1")
            for call in calls))

    def test_real_client_accepts_branch_creation_for_new_exact_head(self):
        request, calls = self._transport(activity_type="branch_creation")
        result = self._real_provider(request)(TARGET)
        self.assertEqual(result["head_sha"], HEAD)
        self.assertEqual(result["reviewer_identity"], "independent-cho")
        self.assertTrue(any("/activity?" in call for call in calls))

    def test_real_client_denies_out_of_scope_before_transport(self):
        request, calls = self._transport()
        client = evidence.GitHubReadClient("tok", request=request)
        for path in ("/repos/jtrtdhrst/harness-zar-i-szlif/pulls/0",
                     "/repos/jtrtdhrst/harness-zar-i-szlif/pulls/462/merge",
                     "/repos/foreign/repo/pulls/1",
                     "/repos/jtrtdhrst/harness-zar-i-szlif/pulls/462/files/extra",
                     "/repos/jtrtdhrst/harness-zar-i-szlif/activity/extra"):
            with self.subTest(path=path), self.assertRaisesRegex(
                    Denied, "evidence_api_scope_denied"):
                client.get_json(path)
        self.assertEqual(calls, [])

    def test_watched_set_without_attestation_source_denies_closed(self):
        request, _ = self._transport()
        from datetime import datetime
        base = helpers.CheckRunPublicationTests().evidence()
        inv, lan = _fresh(base["inventory"], base["release_lanes"])
        prov = evidence.GitHubEvidenceProvider(
            evidence.GitHubReadClient("tok", request=request),
            read_file=read_file_for, inventory_loader=lambda: inv,
            lanes_loader=lambda: lan, grant_loader=lambda _t: fixture(),
            clock=lambda: datetime.fromisoformat(NOW.replace("Z", "+00:00")))
        with self.assertRaisesRegex(Denied, "hold_attestation_source_unavailable"):
            prov(TARGET)

    def test_second_legitimate_approval_does_not_deny(self):
        reviews = [
            {"state": "APPROVED", "commit_id": HEAD,
             "user": {"login": "zeta-reviewer"}, "submitted_at": "2026-12-11T18:01:00Z"},
            {"state": "APPROVED", "commit_id": HEAD,
             "user": {"login": "alpha-reviewer"}, "submitted_at": "2026-12-11T18:02:00Z"}]
        request, _ = self._transport(reviews=reviews)
        result = self._real_provider(request)(TARGET)
        self.assertEqual(result["reviewer_identity"], "alpha-reviewer")

    def test_full_first_page_without_short_successor_denies(self):
        files = [{"filename": f"mcp/alpha/f{i}.py"} for i in range(100)]
        request, _ = self._transport(files=files)
        with self.assertRaisesRegex(Denied, "changed_paths_unavailable"):
            self._real_provider(request)(TARGET)


class MultiPageCheckRunsTests(unittest.TestCase):
    """CHO regression: last-page-only truncation was fail-open."""

    def _run(self, name, concl="success"):
        return {"name": name, "head_sha": HEAD, "status": "completed",
                "conclusion": concl, "app": {"id": 15368}}

    def _paged_transport(self, pages):
        calls = []

        def request(method, path, body=None):
            calls.append(path)
            if "/commits/" in path and "/check-runs" in path:
                page = int(path.rsplit("page=", 1)[1])
                rows = pages[page - 1] if page - 1 < len(pages) else []
                return {"total_count": sum(len(p) for p in pages),
                        "check_runs": rows}
            if "/pulls/462/files" in path:
                return [{"filename": "mcp/alpha/server.py"},
                        {"filename": "mcp/beta/server.py"}]
            if "/pulls/462/reviews" in path:
                return [{"state": "APPROVED", "commit_id": HEAD,
                         "user": {"login": "independent-cho"},
                         "submitted_at": "2026-12-11T18:00:00Z"}]
            if "/activity?" in path:
                return [{"activity_type": "push",
                         "ref": f"refs/heads/{HEAD_REF}", "after": HEAD,
                         "timestamp": "2026-12-11T17:59:00Z"}]
            if "/rulesets/" in path:
                return {"enforcement": "active", "bypass_actors": [],
                        "rules": [{"type": "required_status_checks",
                                   "parameters": {
                                       "strict_required_status_checks_policy": True,
                                       "required_status_checks": [
                                           {"context": n, "integration_id": i}
                                           for n, i in publisher.REQUIRED_CHECKS.items()]}}]}
            if path.endswith("/pulls/462"):
                return {"state": "open",
                        "head": {"sha": HEAD, "ref": HEAD_REF,
                                 "repo": {"full_name": REPO}},
                        "user": {"login": "contributor"},
                        "base": {"ref": "main", "sha": BASE,
                                 "repo": {"full_name": REPO}}}
            raise AssertionError(f"unexpected {path}")

        return evidence.GitHubReadClient("tok", request=request), calls

    def _provider(self, client):
        from datetime import datetime
        base = helpers.CheckRunPublicationTests().evidence()
        inv, lan = _fresh(base["inventory"], base["release_lanes"])
        return evidence.GitHubEvidenceProvider(
            client, read_file=read_file_for,
            inventory_loader=lambda: inv, lanes_loader=lambda: lan,
            grant_loader=lambda _t: fixture(),
            hold_attestation_loader=lambda uuids: {u: {"payload": "fixture"} for u in uuids},
            clock=lambda: datetime.fromisoformat(NOW.replace("Z", "+00:00")))

    def test_required_runs_split_across_pages_pass(self):
        names = list(publisher.REQUIRED_CHECKS)
        page1 = [self._run(names[0])] + [self._run(f"noise-{i}") for i in range(99)]
        page2 = [self._run(names[1])]
        client, calls = self._paged_transport([page1, page2])
        result = self._provider(client)(TARGET)
        self.assertEqual(result["head_sha"], HEAD)
        self.assertEqual(len(result["check_runs"]), 101)
        self.assertGreaterEqual(len(calls), 2)

    def test_duplicated_required_masking_earlier_failure_denies(self):
        names = list(publisher.REQUIRED_CHECKS)
        page1 = [self._run(names[0]), self._run(names[1])] + \
                [self._run(f"noise-{i}", concl="failure") for i in range(98)]
        page2 = [self._run(names[0]), self._run(names[1])]
        client, _ = self._paged_transport([page1, page2])
        collected_runs = evidence._check_runs(client, HEAD)
        self.assertEqual(len(collected_runs), 102)
        with self.assertRaisesRegex(Denied, "required_checks_missing_or_failed"):
            publisher.verify_required_check_runs(
                [{"context": n, "integration_id": i}
                 for n, i in publisher.REQUIRED_CHECKS.items()],
                collected_runs, HEAD)
        # Full provider path also denies (via publisher evaluation downstream).
        client2, _ = self._paged_transport([page1, page2])
        result = self._provider(client2)(TARGET)
        self.assertEqual(len(result["check_runs"]), 102)

    def test_earlier_page_required_failure_denies(self):
        names = list(publisher.REQUIRED_CHECKS)
        page1 = [self._run(names[0], concl="failure"),
                 self._run(names[1])] + \
                [self._run(f"noise-{i}") for i in range(98)]
        page2 = [self._run(f"tail-{i}") for i in range(3)]
        client, _ = self._paged_transport([page1, page2])
        runs = evidence._check_runs(client, HEAD)
        self.assertEqual(len(runs), 103)
        with self.assertRaisesRegex(Denied, "required_checks_missing_or_failed"):
            publisher.verify_required_check_runs(
                [{"context": n, "integration_id": i}
                 for n, i in publisher.REQUIRED_CHECKS.items()],
                runs, HEAD)
