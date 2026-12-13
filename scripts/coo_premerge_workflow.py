#!/usr/bin/env python3
"""Protected-base workflow adapter for the dormant COO publisher.

A caller must execute this module from the protected default-branch checkout.
The PR head is parsed as data only: this adapter never checks out or executes
PR-controlled source. No grant, evidence bundle, token, or provider can be
supplied through command-line arguments or the workflow event payload.
"""
from dataclasses import dataclass
from collections.abc import Mapping
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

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


def _production_runtime_factory(_invocation):
    """Refuse live execution until independently provisioned sources are ready."""
    manifest_path = Path(__file__).with_name("coo_premerge_activation_manifest.json")
    raw = _read_regular_file(str(manifest_path), limit=MAX_MANIFEST_BYTES,
                             reason="premerge_activation_manifest_unavailable")
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        _deny("premerge_activation_manifest_invalid")
    publisher_config = manifest.get("trusted_publisher") if isinstance(manifest, dict) else None
    signer_config = manifest.get("coo_signer") if isinstance(manifest, dict) else None
    if (not isinstance(manifest, dict) or manifest.get("status") != "ARMED"
            or not isinstance(publisher_config, dict)
            or not isinstance(publisher_config.get("integration_id"), int)
            or isinstance(publisher_config.get("integration_id"), bool)
            or not isinstance(signer_config, dict)
            or not isinstance(signer_config.get("principal"), str)
            or not signer_config["principal"]):
        _deny("premerge_publisher_not_armed")
    # The manifest intentionally has no evidence-source URI or signer key today.
    # Activation requires a separately reviewed protected authority adapter.
    _deny("premerge_evidence_authority_unavailable")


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
