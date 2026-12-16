#!/usr/bin/env python3
"""Protected-base workflow adapter for the dormant COO publisher.

No workflow currently invokes this adapter: the former workflow_run entrypoint
was removed as redundant automation after producing only skipped runs. The
shared evidence/publisher/grant modules remain for the native COO status path;
wiring this adapter again requires a separately reviewed protected-base
workflow with checks:write authority.

A caller must execute this module from the protected default-branch checkout.
The PR head is parsed as data only: this adapter never checks out or executes
PR-controlled source. No grant, evidence bundle, token, or provider can be
supplied through command-line arguments or the workflow event payload.
"""
from dataclasses import dataclass
from collections.abc import Mapping
from types import SimpleNamespace
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import coo_premerge_evidence as evidence_module
import coo_premerge_publisher as publisher
from coo_premerge_grant import Denied

REPOSITORY = publisher.REPOSITORY
MAIN_REF = publisher.MAIN_REF
SHA = publisher.SHA
MAX_EVENT_BYTES = 1_048_576
MAX_MANIFEST_BYTES = 16_384


@dataclass(frozen=True)
class WorkflowInvocation:
    """Validated default-branch context and one PR target from workflow_run."""

    event: dict
    event_name: str
    repository: str
    ref: str
    sha: str
    target: dict


def _deny(reason):
    raise Denied(reason)


def _read_regular_file(path, *, limit, reason):
    if not isinstance(path, str) or not path:
        _deny(reason)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        _deny(reason)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size < 0 or info.st_size > limit:
            _deny(reason)
        chunks = []
        remaining = limit + 1
        while remaining:
            chunk = os.read(fd, min(65_536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        if len(raw) > limit:
            _deny(reason)
        return raw
    except OSError:
        _deny(reason)
    finally:
        os.close(fd)


def load_invocation(environ, *, checkout_sha):
    """Read and validate only the GitHub workflow_run envelope and base checkout."""
    if not isinstance(environ, Mapping):
        _deny("publisher_source_untrusted")
    event_name = environ.get("GITHUB_EVENT_NAME")
    repository = environ.get("GITHUB_REPOSITORY")
    ref = environ.get("GITHUB_REF")
    sha = environ.get("GITHUB_SHA")
    if (event_name != "workflow_run" or repository != REPOSITORY
            or ref != MAIN_REF or not isinstance(sha, str) or not SHA.fullmatch(sha)
            or checkout_sha != sha):
        _deny("publisher_source_untrusted")
    raw = _read_regular_file(environ.get("GITHUB_EVENT_PATH"),
                             limit=MAX_EVENT_BYTES, reason="workflow_event_unavailable")
    try:
        event = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        _deny("workflow_event_invalid")
    if not isinstance(event, dict):
        _deny("workflow_event_invalid")
    target = publisher.select_pr_from_workflow_run(
        event, repository=repository, github_repository=repository,
        github_ref=ref, github_sha=sha, event_name=event_name)
    return WorkflowInvocation(event, event_name, repository, ref, sha, target)


def run_from_environment(environ=None, *, checkout_sha, runtime_factory):
    """Invoke the publisher with a code-supplied trusted runtime only.

    ``runtime_factory`` is deliberately not resolved from event fields, CLI
    flags, or environment variables. Production callers must import it from
    protected default-branch code; tests inject a deterministic fake runtime.
    """
    environment = os.environ if environ is None else environ
    invocation = load_invocation(environment, checkout_sha=checkout_sha)
    if not callable(runtime_factory):
        _deny("premerge_runtime_not_provisioned")
    runtime = runtime_factory(invocation)
    service = getattr(runtime, "publisher", None)
    evidence_provider = getattr(runtime, "evidence_provider", None)
    if (not callable(getattr(service, "publish_workflow_run", None))
            or not callable(evidence_provider)):
        _deny("premerge_evidence_provider_unavailable")
    return service.publish_workflow_run(
        invocation.event, repository=invocation.repository,
        github_repository=invocation.repository, github_ref=invocation.ref,
        github_sha=invocation.sha, event_name=invocation.event_name,
        evidence_provider=evidence_provider)


def _load_json_file(path, *, limit, reason):
    raw = _read_regular_file(path, limit=limit, reason=reason)
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        _deny(reason)


def _repo_file_reader(*, checkout_sha):
    """Read protected-base repository files pinned to the trusted checkout."""
    root = Path(__file__).resolve().parent.parent

    def read_file(relative):
        return _read_regular_file(
            str(root / relative), limit=MAX_MANIFEST_BYTES,
            reason="premerge_evidence_unavailable")

    return read_file


def _production_runtime_factory(_invocation):
    """Build the publisher runtime from protected-base code only.

    Credentials and trust material are resolved only through the protected
    environment: ``COO_PUBLISHER_CHECK_TOKEN`` (coo-check-publisher token),
    ``COO_PUBLISHER_READ_TOKEN`` (read-only evidence token),
    ``COO_PREMERGE_SIGNERS_JSON`` (key_id -> {role, identity,
    public_key_pem}), ``COO_PREMERGE_GRANTS_JSON`` (keyed by
    "repo#pr#head_sha"), ``COO_HOLD_PUBLIC_KEY_PEM_B64`` and
    ``COO_HOLD_VERIFIER`` (module:callable resolving to a trusted verifier).
    Missing material denies closed; nothing is taken from the event payload.
    """
    manifest = _load_json_file(
        str(Path(__file__).with_name("coo_premerge_activation_manifest.json")),
        limit=MAX_MANIFEST_BYTES,
        reason="premerge_activation_manifest_invalid")
    publisher_config = manifest.get("trusted_publisher") if isinstance(manifest, dict) else None
    signer_config = manifest.get("coo_signer") if isinstance(manifest, dict) else None
    if (not isinstance(manifest, dict)
            or not isinstance(publisher_config, dict)
            or publisher_config.get("integration_id") != publisher.PUBLISHER_APP_ID
            or isinstance(publisher_config.get("integration_id"), bool)
            or not isinstance(signer_config, dict)
            or not isinstance(signer_config.get("principal"), str)
            or not signer_config["principal"]):
        _deny("premerge_publisher_not_armed")

    check_token = os.environ.get("COO_PUBLISHER_CHECK_TOKEN", "")
    read_token = os.environ.get("COO_PUBLISHER_READ_TOKEN", "")
    if not check_token.strip():
        _deny("publisher_token_unavailable")
    if not read_token.strip():
        _deny("evidence_reader_token_unavailable")

    try:
        signers = json.loads(os.environ.get("COO_PREMERGE_SIGNERS_JSON", ""))
    except ValueError:
        _deny("trust_key_unavailable")
    if not isinstance(signers, dict) or not signers:
        _deny("trust_key_unavailable")
    principal = signer_config["principal"]
    if not any(isinstance(v, dict) and v.get("identity") == principal
               for v in signers.values()):
        _deny("trust_key_unavailable")

    try:
        grants = json.loads(os.environ.get("COO_PREMERGE_GRANTS_JSON", "{}"))
    except ValueError:
        _deny("premerge_evidence_unavailable")
    if not isinstance(grants, dict):
        _deny("premerge_evidence_unavailable")

    def grant_loader(target):
        key = f"{REPOSITORY}#{target['pr']}#{target['head_sha']}"
        payload = grants.get(key)
        return payload if isinstance(payload, dict) else None

    hold_b64 = os.environ.get("COO_HOLD_PUBLIC_KEY_PEM_B64", "")
    try:
        import base64 as _b64
        hold_key = _b64.b64decode(hold_b64, validate=True) if hold_b64 else b""
    except Exception:
        _deny("hold_attestation_key_unavailable")
    hold_ref = os.environ.get("COO_HOLD_VERIFIER", "")
    hold_verifier = None
    if ":" in hold_ref:
        module_name, _, attr = hold_ref.partition(":")
        try:
            import importlib
            hold_verifier = getattr(importlib.import_module(module_name), attr, None)
        except Exception:
            hold_verifier = None
    if not callable(hold_verifier):
        _deny("hold_attestation_key_unavailable")

    root = Path(__file__).resolve().parent.parent
    read_file = _repo_file_reader(checkout_sha=_invocation.sha)

    def inventory_loader():
        return _load_json_file(str(root / "ops/service-build-roots.json"),
                               limit=1_048_576,
                               reason="coolify_inventory_incomplete")

    def lanes_loader():
        return _load_json_file(str(root / "ops/release-lanes.json"),
                               limit=1_048_576,
                               reason="coolify_inventory_incomplete")

    hold_attestation_loader = None
    hold_attestations_env = os.environ.get("COO_HOLD_ATTESTATIONS_JSON", "")
    if hold_attestations_env:
        try:
            stored_attestations = json.loads(hold_attestations_env)
        except ValueError:
            _deny("hold_attestation_source_unavailable")
        if not isinstance(stored_attestations, dict):
            _deny("hold_attestation_source_unavailable")

        def hold_attestation_loader(watched_uuids):
            return {uuid: stored_attestations[uuid]
                    for uuid in watched_uuids
                    if uuid in stored_attestations}

    evidence_provider = evidence_module.GitHubEvidenceProvider(
        evidence_module.GitHubReadClient(read_token),
        read_file=read_file, inventory_loader=inventory_loader,
        lanes_loader=lanes_loader, grant_loader=grant_loader,
        hold_attestation_loader=hold_attestation_loader)
    service = publisher.TrustedCheckPublisher(
        publisher.GitHubChecksClient(check_token),
        trusted_signers=signers, trusted_hold_public_key=hold_key,
        hold_verifier=hold_verifier)
    return SimpleNamespace(publisher=service, evidence_provider=evidence_provider)


def _checkout_sha():
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], check=True, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        _deny("publisher_source_untrusted")
    value = result.stdout.strip()
    if not SHA.fullmatch(value):
        _deny("publisher_source_untrusted")
    return value


def main(argv=None, *, environ=None, checkout_sha=None):
    """CLI: consume only GitHub's event envelope and fail closed when unarmed."""
    args = sys.argv[1:] if argv is None else argv
    try:
        if args:
            _deny("cli_arguments_not_supported")
        environment = os.environ if environ is None else environ
        actual_sha = _checkout_sha() if checkout_sha is None else checkout_sha
        run_from_environment(
            environment, checkout_sha=actual_sha,
            runtime_factory=_production_runtime_factory)
        return 0
    except Denied as exc:
        print(json.dumps({"decision": "DENY", "reason": str(exc)},
                         separators=(",", ":")), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
