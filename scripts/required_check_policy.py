"""Evaluate only the current required GitHub ruleset checks at an exact SHA."""

from __future__ import annotations

from datetime import datetime, timezone


def _timestamp(value):
    """Return an aware UTC datetime for a GitHub timestamp, else None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def check_run_order(run):
    """Sort key matching GitHub's latest-check-suite selection.

    GitHub evaluates a required context against the latest check suite for
    the workflow that emits it ("Troubleshooting required status checks":
    only the latest check suite for each workflow is evaluated). Check suites
    and check runs are created in increasing id order, so the highest
    suite/run id is the current one; timestamps break ties when a provider
    response carries them. Missing fields sort first.
    """
    if not isinstance(run, dict):
        return (datetime.min.replace(tzinfo=timezone.utc), 0,
                datetime.min.replace(tzinfo=timezone.utc), 0)
    suite = run.get("check_suite")
    suite = suite if isinstance(suite, dict) else {}
    suite_created = _timestamp(suite.get("created_at"))
    suite_id = suite.get("id")
    started = _timestamp(run.get("started_at"))
    run_id = run.get("id")
    return (suite_created or datetime.min.replace(tzinfo=timezone.utc),
            suite_id if isinstance(suite_id, int) and not isinstance(suite_id, bool) else 0,
            started or datetime.min.replace(tzinfo=timezone.utc),
            run_id if isinstance(run_id, int) and not isinstance(run_id, bool) else 0)


def latest_check_run(check_runs):
    """Return the current check run from a list of runs for one context.

    GitHub's check-runs API returns the newest run first. When two runs carry
    no ordering metadata the first (newest) entry therefore wins; otherwise
    the highest check-suite/run order wins.
    """
    latest = None
    if not isinstance(check_runs, list):
        return latest
    for run in check_runs:
        if not isinstance(run, dict):
            continue
        if latest is None or check_run_order(run) > check_run_order(latest):
            latest = run
    return latest


def latest_check_run_per_context(check_runs):
    """Return the current check run for each context name.

    A context can have several check runs on one commit (an obsolete failed
    run plus the fresh run of the same workflow, or a re-run). Only the run
    from the latest check suite counts, so an obsolete conclusion must never
    decide the gate in either direction.
    """
    latest = {}
    if not isinstance(check_runs, list):
        return latest
    for run in check_runs:
        if not isinstance(run, dict):
            continue
        name = run.get("name")
        if not isinstance(name, str) or not name:
            continue
        if name not in latest or check_run_order(run) > check_run_order(latest[name]):
            latest[name] = run
    return latest


def required_check_policy(rulesets: dict, check_runs: dict, expected_sha: str) -> bool:
    """Return true only when every active required context succeeds at expected_sha.

    Inputs are GitHub REST-shaped ruleset/check-runs responses. Unrelated checks
    (including optional action_required checks) do not participate in the result.
    For a context with several runs, only the latest check-suite run counts.
    """
    if not isinstance(expected_sha, str) or not expected_sha:
        return False
    if not isinstance(rulesets, dict) or not isinstance(check_runs, dict):
        return False
    active = [item for item in rulesets.get("rulesets", [])
              if isinstance(item, dict) and item.get("enforcement") == "active"]
    if not active or not isinstance(rulesets.get("rulesets"), list):
        return False

    required = set()
    for ruleset in active:
        rules = ruleset.get("rules")
        if not isinstance(rules, list):
            return False
        for rule in rules:
            if not isinstance(rule, dict):
                return False
            if rule.get("type") != "required_status_checks":
                continue
            params = rule.get("parameters")
            contexts = params.get("required_status_checks") if isinstance(params, dict) else None
            if not isinstance(contexts, list):
                return False
            for context in contexts:
                name = context.get("context") if isinstance(context, dict) else None
                if not isinstance(name, str) or not name:
                    return False
                required.add(name)
    if not required:
        return False

    runs = check_runs.get("check_runs")
    if not isinstance(runs, list):
        return False
    current = latest_check_run_per_context(
        [run for run in runs if isinstance(run, dict)
         and run.get("head_sha") == expected_sha])
    for name in required:
        run = current.get(name)
        if (run is None or run.get("status") != "completed"
                or run.get("conclusion") != "success"):
            return False
    return True
