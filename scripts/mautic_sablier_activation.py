#!/usr/bin/env python3
"""Queue-safe Sablier activation contract for the Mautic Coolify service (ZARI-721).

The Mautic Coolify service is runtime-owned: its Compose lives on the Coolify
host, not in this repository. This tool therefore never guesses that Compose.
It takes the live definition, proves that the protected resources (six external
legacy volumes, service network, services) are unchanged, and emits the same
definition with the Sablier opt-in labels added to the `web` service only.

`db`, `worker` and `cron` are never labeled: stopping them would stop queue
processing and scheduled work just because HTTP was idle. `web` must be a pure
HTTP role with a real healthcheck, otherwise activation is refused.

Reference: docs/operations/MCP-SABLIER-ON-DEMAND.md and ops/coolify/mautic-sablier.md.
"""
import argparse
import difflib
import sys
from pathlib import Path

import yaml

SERVICE_UUID = "8byf8qjxdixpwp7lsnr8zpto"
VOLUME_PREFIX = "tknr3lq7m6qhgdak6tqzmawg"
GROUP = "mautic-on-demand"
SABLIER_LABELS = {"sablier.enable": "true", "sablier.group": GROUP}
LABELED_SERVICE = "web"
UNLABELED_SERVICES = ("db", "worker", "cron")
EXPECTED_SERVICES = (LABELED_SERVICE,) + UNLABELED_SERVICES
EXPECTED_VOLUMES = (
    "mautic-prod-config",
    "mautic-prod-db",
    "mautic-prod-logs",
    "mautic-prod-media",
    "mautic-prod-media-files",
    "mautic-prod-media-images",
)
QUEUE_COMMAND_MARKERS = (
    "messenger:consume",
    "mautic:cron",
    "mautic:campaigns",
    "mautic:segments",
)


class ContractError(Exception):
    """The live definition does not match the reviewed Mautic structure."""


def _mapping(value, where):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ContractError(f"{where}: expected a mapping, got {type(value).__name__}")
    return value


def _key_values(value, where):
    """Normalize Compose environment/labels (mapping or KEY=VALUE list) to a dict."""
    if value is None:
        return {}
    if isinstance(value, dict):
        return {str(key): "" if item is None else str(item) for key, item in value.items()}
    if isinstance(value, list):
        result = {}
        for entry in value:
            key, _, item = str(entry).partition("=")
            result[key] = item
        return result
    raise ContractError(f"{where}: unsupported value type {type(value).__name__}")


def _sablier_labels(service):
    labels = _key_values(service.get("labels"), "labels")
    return {key: value for key, value in labels.items() if key.startswith("sablier.")}


def validate(compose, *, activated):
    """Return the list of contract violations for a Mautic Compose definition."""
    problems = []
    compose = _mapping(compose, "compose")
    services = compose.get("services")
    if not isinstance(services, dict):
        return ["compose has no services mapping"]
    if tuple(sorted(services)) != tuple(sorted(EXPECTED_SERVICES)):
        problems.append(
            f"services must be exactly {sorted(EXPECTED_SERVICES)}, got {sorted(services)}"
        )

    volumes = compose.get("volumes")
    if not isinstance(volumes, dict):
        problems.append("compose has no volumes mapping")
        volumes = {}
    for key in EXPECTED_VOLUMES:
        if key not in volumes:
            problems.append(f"missing external volume {key}")
    for key, spec in volumes.items():
        if key not in EXPECTED_VOLUMES:
            problems.append(f"unexpected volume {key}")
            continue
        if not isinstance(spec, dict):
            problems.append(f"volume {key}: expected a mapping")
            continue
        if spec.get("external") is not True:
            problems.append(f"volume {key}: must stay external")
        if spec.get("name") != f"{VOLUME_PREFIX}_{key}":
            problems.append(
                f"volume {key}: name must stay {VOLUME_PREFIX}_{key}, got {spec.get('name')!r}"
            )

    networks = compose.get("networks")
    if not isinstance(networks, dict) or not networks:
        problems.append("compose has no networks mapping")
    else:
        network_names = set()
        for key, spec in networks.items():
            network_names.add(str(key))
            if isinstance(spec, dict) and spec.get("name"):
                network_names.add(str(spec["name"]))
        if SERVICE_UUID not in network_names:
            problems.append(f"service network {SERVICE_UUID} not found in networks {sorted(network_names)}")

    for name in EXPECTED_SERVICES:
        service = services.get(name)
        if service is None:
            continue
        if not isinstance(service, dict):
            problems.append(f"service {name}: expected a mapping")
            continue
        labels = _sablier_labels(service)
        if name == LABELED_SERVICE:
            if activated and labels != SABLIER_LABELS:
                problems.append(f"service web: expected Sablier labels {SABLIER_LABELS}, got {labels}")
            if not activated and labels:
                problems.append(f"service web: Sablier labels already present before activation: {labels}")
        elif labels:
            problems.append(f"service {name}: must never carry Sablier labels, got {labels}")

        for mount in service.get("volumes") or []:
            source = str(mount).split(":", 1)[0]
            if volumes and source not in volumes:
                problems.append(f"service {name}: volume mount {source!r} is not one of the protected volumes")

    web = services.get(LABELED_SERVICE)
    if isinstance(web, dict):
        environment = _key_values(web.get("environment"), "web environment")
        role = environment.get("DOCKER_MAUTIC_ROLE")
        if role is not None and role != "mautic_web":
            problems.append(f"service web: DOCKER_MAUTIC_ROLE must be mautic_web, got {role!r}")
        command = " ".join(str(web.get(key, "")) for key in ("command", "entrypoint"))
        for marker in QUEUE_COMMAND_MARKERS:
            if marker in command:
                problems.append(f"service web: runs {marker}; it is not a pure HTTP role")
        healthcheck = web.get("healthcheck")
        if not isinstance(healthcheck, dict) or not healthcheck.get("test"):
            problems.append("service web: a real readiness healthcheck is required before Sablier may stop it")
    return problems


def activate(compose):
    """Add the Sablier labels to `web` only, preserving every other field and label."""
    compose = _mapping(compose, "compose")
    web = compose["services"][LABELED_SERVICE]
    existing = web.get("labels")
    if _sablier_labels(web) == SABLIER_LABELS:
        return compose
    if isinstance(existing, list):
        web["labels"] = list(existing) + [f"{key}={value}" for key, value in SABLIER_LABELS.items()]
    else:
        labels = dict(_key_values(existing, "web labels"))
        labels.update(SABLIER_LABELS)
        web["labels"] = labels
    return compose


def _dump(compose):
    return yaml.safe_dump(compose, sort_keys=False, default_flow_style=False, allow_unicode=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Queue-safe Sablier activation contract for Mautic (ZARI-721)")
    parser.add_argument("compose", type=Path, help="live Mautic docker-compose.yml read from Coolify")
    parser.add_argument("--check", action="store_true", help="validate only; never print a patch")
    parser.add_argument("--diff", action="store_true", help="print a unified diff instead of the full file")
    parser.add_argument(
        "--wake-route-verified",
        action="store_true",
        help="required to emit a patch: the Sablier wake route for group %s is live and verified" % GROUP,
    )
    args = parser.parse_args(argv)

    original_text = args.compose.read_text(encoding="utf-8")
    try:
        compose = yaml.safe_load(original_text)
        already_active = (
            isinstance(compose, dict)
            and isinstance(compose.get("services"), dict)
            and isinstance(compose["services"].get(LABELED_SERVICE), dict)
            and _sablier_labels(compose["services"][LABELED_SERVICE]) == SABLIER_LABELS
        )
        problems = validate(compose, activated=already_active)
    except ContractError as error:
        problems = [str(error)]
        compose = None
        already_active = False
    if problems:
        for problem in problems:
            print(f"FAIL: {problem}", file=sys.stderr)
        return 1
    if args.check:
        print("OK: already activated" if already_active else "OK: ready for activation")
        return 0
    if not args.wake_route_verified:
        print(
            "refusing: --wake-route-verified is required; sablier.enable=true stops the container "
            "after the session and an unverified wake route would leave Mautic down",
            file=sys.stderr,
        )
        return 2
    patched = _dump(activate(compose))
    if args.diff:
        sys.stdout.writelines(
            difflib.unified_diff(
                original_text.splitlines(keepends=True),
                patched.splitlines(keepends=True),
                fromfile=str(args.compose),
                tofile=f"{args.compose} (Sablier-activated)",
            )
        )
    else:
        sys.stdout.write(patched)
    return 0


if __name__ == "__main__":
    sys.exit(main())
