"""Evaluate only the current required GitHub ruleset checks at an exact SHA."""

from __future__ import annotations


def required_check_policy(rulesets: dict, check_runs: dict, expected_sha: str) -> bool:
    """Return true only when every active required context succeeds at expected_sha.

    Inputs are GitHub REST-shaped ruleset/check-runs responses. Unrelated checks
    (including optional action_required checks) do not participate in the result.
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
    for name in required:
        matches = [run for run in runs if isinstance(run, dict) and run.get("name") == name
                   and run.get("head_sha") == expected_sha]
        if not any(run.get("status") == "completed" and run.get("conclusion") == "success"
                   for run in matches):
            return False
    return True
