"""Coolify 4.7.5 native watch-path matching and the reviewed Harness contract.

This is an exact Python port of the installed native matcher, not an invented
glob dialect:

* ``app/Models/Application.php::matchPaths()`` - newline-separated patterns,
  ``!`` negation, last matching pattern wins, and an exclusion-only list
  includes by default.
* ``app/Models/Application.php::globToRegex()`` - ``*`` never crosses ``/``,
  ``**`` crosses directories (an optional following ``/`` is folded in),
  ``?`` is one non-``/`` character and ``[abc]`` / ``[!abc]`` are classes.
* ``bootstrap/helpers/github.php::getGithubCommitRangeFiles()`` - a GitHub App
  push compares before...after and feeds both ``filename`` and
  ``previous_filename`` for a rename. A compare list of 300 files or an API
  failure is *unknown*, and unknown changed files deploy.

``ops/native-watch-paths.json`` records the per-application audit; the exact
patterns live once in ``ops/release-lanes.json`` and are validated here.
Structural contract only: this module never calls Coolify, GitHub or Docker.
"""
from __future__ import annotations

import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUDIT_PATH = ROOT / "ops" / "native-watch-paths.json"

# Exact Coolify 4.7.5 source identity of the ported matcher.
COOLIFY_VERSION = "4.7.5"
MATCHER_SOURCE = (
    "coollabsio/coolify v4.7.5 app/Models/Application.php "
    "matchPaths()/globToRegex(); bootstrap/helpers/github.php "
    "getGithubCommitRangeFiles()"
)

# The compare API returns at most this many files and cannot paginate them;
# Coolify then treats the changed-file list as unknown and deploys.
GITHUB_COMPARE_FILE_LIMIT = 300


class WatchPathContractError(ValueError):
    """A watch-path contract differs from the reviewed native audit."""


def glob_to_regex(pattern: str) -> str:
    """Port of ``Application::globToRegex()`` (Coolify 4.7.5)."""
    regex = []
    in_group = False
    chars = list(pattern)
    length = len(chars)
    index = 0
    while index < length:
        char = chars[index]
        if char == "*":
            if index + 1 < length and chars[index + 1] == "*":
                regex.append(".*")
                index += 1
                if index + 1 < length and chars[index + 1] == "/":
                    index += 1
            else:
                regex.append("[^/]*")
        elif char == "?":
            regex.append("[^/]")
        elif char == "[":
            in_group = True
            regex.append("[")
            if index + 1 < length and chars[index + 1] in ("!", "^"):
                regex.append("^")
                index += 1
        elif char == "]":
            if in_group:
                in_group = False
                regex.append("]")
            else:
                regex.append(r"\]")
        elif char in ".()+{}$^|\\":
            regex.append("\\" + char)
        else:
            regex.append(char)
        index += 1
    return "^" + "".join(regex) + "$"


def glob_match(pattern: str, path: str) -> bool:
    """Port of ``Application::globMatch()``."""
    return re.search(glob_to_regex(pattern), path) is not None


def match_paths(modified_files, watch_paths) -> list:
    """Port of ``Application::matchPaths()``; returns the matching files."""
    patterns = []
    for pattern in watch_paths or []:
        if not isinstance(pattern, str):
            continue
        pattern = pattern.strip()
        if pattern:
            patterns.append(pattern)
    if not patterns:
        return []
    has_inclusion = any(not pattern.startswith("!") for pattern in patterns)
    matched = []
    for file in modified_files or []:
        if not isinstance(file, str):
            continue
        should_include = None
        for pattern in patterns:
            exclusion = pattern.startswith("!")
            match_pattern = pattern[1:] if exclusion else pattern
            if glob_match(match_pattern, file):
                should_include = not exclusion
        if should_include is None:
            should_include = not has_inclusion
        if should_include:
            matched.append(file)
    return matched


def is_watch_paths_triggered(modified_files, watch_paths) -> bool:
    """Port of ``Application::isWatchPathsTriggered()`` for a non-empty list."""
    if watch_paths is None:
        return False
    return bool(match_paths(modified_files, watch_paths))


def webhook_should_deploy(modified_files, watch_paths) -> bool:
    """Port of ``webhookPushMatchesWatchPaths()``.

    ``modified_files`` is ``None`` when the push changed-file list is unknown
    (no commit list, compare API failure or a truncated 300-file compare):
    Coolify then deploys instead of skipping.
    """
    if not watch_paths or modified_files is None:
        return True
    return is_watch_paths_triggered(modified_files, watch_paths)


def github_compare_changed_files(filenames, previous_filenames=()) -> list:
    """Model of ``getGithubCommitRangeFiles()`` output: both rename names.

    ``filenames`` are the compare API ``filename`` values, ``previous_filenames``
    the ``previous_filename`` values of renamed entries. Duplicates collapse
    and order is preserved. A compare result at or above the API cap is
    unknown (``None``), exactly like an API failure.
    """
    all_names = []
    for name in list(filenames) + list(previous_filenames):
        if isinstance(name, str) and name and name not in all_names:
            all_names.append(name)
    if len(filenames) >= GITHUB_COMPARE_FILE_LIMIT:
        return None
    return all_names


def commit_list_changed_files(commits) -> list:
    """Model of the ``commits[]`` fallback: added, removed and modified."""
    changed = []
    for commit in commits or []:
        if not isinstance(commit, dict):
            continue
        for kind in ("added", "removed", "modified"):
            values = commit.get(kind)
            if not isinstance(values, list):
                continue
            for value in values:
                if isinstance(value, str) and value and value not in changed:
                    changed.append(value)
    return changed


@lru_cache(maxsize=1)
def load_audit() -> dict:
    return json.loads(AUDIT_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def application_contracts() -> dict:
    return {app["service"]: app for app in load_audit()["applications"]}


def application(service: str) -> dict:
    try:
        return application_contracts()[service]
    except KeyError:
        raise WatchPathContractError(f"unknown_watch_path_application:{service}") from None


@lru_cache(maxsize=1)
def tracked_files() -> tuple:
    """Tracked paths of this checkout, relative to the repository root."""
    result = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"],
        check=True, capture_output=True, text=True,
    )
    return tuple(sorted(path for path in result.stdout.split("\0") if path))


def classify_files(service: str, files=None) -> dict:
    """Map every tracked file under the app root to input/non_input or None."""
    app = application(service)
    root = app["root"].rstrip("/") + "/"
    classification = {}
    for path in files if files is not None else tracked_files():
        if not path.startswith(root):
            continue
        relative = path[len(root):]
        kinds = []
        if any(glob_match(pattern, relative) for pattern in app["inputs"]):
            kinds.append("input")
        if any(glob_match(pattern, relative) for pattern in app["non_inputs"]):
            kinds.append("non_input")
        classification[relative] = kinds[0] if len(kinds) == 1 else (
            None if not kinds else "ambiguous")
    return classification


def expected_watch_paths(service: str) -> list:
    """The reviewed pattern list: the exact root, then proven non-inputs."""
    app = application(service)
    root = app["root"].rstrip("/")
    return [root + "/**"] + ["!" + root + "/" + pattern
                             for pattern in app["non_inputs"]]


def validate_patterns(service: str, watch_paths) -> None:
    """Structural rules for a narrowed native watch-path list."""
    app = application(service)
    root = app["root"].rstrip("/")
    if not isinstance(watch_paths, list) or not watch_paths:
        raise WatchPathContractError(f"{service}: watch paths must be a non-empty list")
    for pattern in watch_paths:
        if not isinstance(pattern, str) or not pattern or pattern != pattern.strip():
            raise WatchPathContractError(f"{service}: invalid watch pattern {pattern!r}")
        if pattern.startswith("/"):
            raise WatchPathContractError(f"{service}: watch pattern must not start with '/': {pattern}")
    if watch_paths[0] != root + "/**":
        raise WatchPathContractError(
            f"{service}: first watch pattern must be the exact root {root}/**")
    if len(set(watch_paths)) != len(watch_paths):
        raise WatchPathContractError(f"{service}: duplicate watch pattern")
    for pattern in watch_paths[1:]:
        if not pattern.startswith("!"):
            raise WatchPathContractError(
                f"{service}: only the root inclusion is allowed, got {pattern}")
        if not pattern[1:].startswith(root + "/"):
            raise WatchPathContractError(
                f"{service}: exclusion outside the app root: {pattern}")


def validate_against_tree(service: str, watch_paths) -> None:
    """Every audited input matches and every audited non-input does not."""
    app = application(service)
    root = app["root"].rstrip("/")
    classification = classify_files(service)
    if not classification:
        raise WatchPathContractError(f"{service}: no tracked files under {root}")
    for relative, kind in sorted(classification.items()):
        path = root + "/" + relative
        matched = bool(match_paths([path], watch_paths))
        if kind is None:
            raise WatchPathContractError(
                f"{service}: unclassified tracked file {path}")
        if kind == "ambiguous":
            raise WatchPathContractError(
                f"{service}: file matches both input and non-input: {path}")
        if kind == "input" and not matched:
            raise WatchPathContractError(
                f"{service}: build/verification input would not trigger: {path}")
        if kind == "non_input" and matched:
            raise WatchPathContractError(
                f"{service}: proven non-input would still trigger: {path}")


def validate_app(service: str, watch_paths) -> None:
    validate_patterns(service, watch_paths)
    validate_against_tree(service, watch_paths)


def validate_audit_patterns() -> None:
    """Every audited input/non-input pattern matches at least one real file."""
    for service, app in application_contracts().items():
        root = app["root"].rstrip("/") + "/"
        relative_files = [path[len(root):] for path in tracked_files()
                          if path.startswith(root)]
        for group in ("inputs", "non_inputs"):
            for pattern in app[group]:
                if not any(glob_match(pattern, relative) for relative in relative_files):
                    raise WatchPathContractError(
                        f"{service}: dead {group} pattern {pattern}")
