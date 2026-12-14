"""Verify native Hermes plugin migration on a marked, credential-free home clone.

This is a non-promoting compatibility test. It deliberately delegates all Python
resolution and installation to Hermes' existing PM; no second dependency manager.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from typing import Callable

CLONE_MARKER = ".zari506-plugin-home-clone"
CLONE_MARKER_VALUE = "credential-free-clone-v1"
REQUIRED_ENABLED = frozenset({"hindsight", "opik", "tokenwatch"})
REQUIRED_DISABLED = frozenset({"ponytail"})
EXPECTED_VERSIONS = {"hindsight": "1.2.3", "opik": "0.1.0",
                     "tokenwatch": "0.1.0", "ponytail": "5.3.3"}


class CloneHomeError(RuntimeError):
    """The isolated compatibility test could not safely complete."""


def _home_path(home: Path) -> Path:
    requested = Path(home).expanduser()
    if not requested.is_absolute() or requested.is_symlink():
        raise CloneHomeError("home must be an absolute non-symlink clone")
    resolved = requested.resolve(strict=True)
    if resolved == Path("/opt/data") or Path("/opt/data") in resolved.parents:
        raise CloneHomeError("refusing the gateway's live /opt/data home")
    if not resolved.is_dir():
        raise CloneHomeError("clone home is not a directory")
    marker = resolved / CLONE_MARKER
    if marker.is_symlink() or not marker.is_file():
        raise CloneHomeError("credential-free clone marker is missing or unsafe")
    if marker.read_text(encoding="utf-8").strip() != CLONE_MARKER_VALUE:
        raise CloneHomeError("credential-free clone marker is invalid")
    config = resolved / "config.yaml"
    plugins = resolved / "plugins"
    if config.is_symlink() or not config.is_file() or plugins.is_symlink() or not plugins.is_dir():
        raise CloneHomeError("clone needs regular config.yaml and plugins directory")
    if not os.access(resolved, os.W_OK | os.X_OK) or not os.access(config, os.W_OK):
        raise CloneHomeError("clone home is not writable by the current user")
    return resolved


def _plugin_selection(home: Path) -> tuple[frozenset[str], frozenset[str]]:
    import hermes_yaml  # bundled with pinned Hermes; no PyYAML bootstrap dependency

    try:
        data = hermes_yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
    except Exception as exc:
        raise CloneHomeError("invalid cloned Hermes config") from exc
    plugins = data.get("plugins") if isinstance(data, dict) else None
    if not isinstance(plugins, dict):
        raise CloneHomeError("missing cloned plugin configuration")
    enabled, disabled = plugins.get("enabled"), plugins.get("disabled")
    if not isinstance(enabled, list) or not all(isinstance(s, str) for s in enabled):
        raise CloneHomeError("invalid cloned enabled plugin list")
    if not isinstance(disabled, list) or not all(isinstance(s, str) for s in disabled):
        raise CloneHomeError("invalid cloned disabled plugin list")
    enabled_set, disabled_set = frozenset(enabled), frozenset(disabled)
    if not REQUIRED_ENABLED.issubset(enabled_set) or not REQUIRED_DISABLED.issubset(disabled_set):
        raise CloneHomeError("required plugin enable/disable parity missing")
    if enabled_set & disabled_set:
        raise CloneHomeError("contradictory enabled/disabled plugin selection")
    # Native Hermes may enable bundled plugins such as google during startup.
    # Block only NEW third-party sources that have an on-disk user plugin tree.
    unreviewed_custom = [name for name in enabled_set - REQUIRED_ENABLED
                         if (home / "plugins" / name).exists()]
    if unreviewed_custom:
        raise CloneHomeError("unreviewed third-party plugin enabled in clone")
    return enabled_set, disabled_set


def _check_sources(home: Path) -> None:
    import hermes_yaml

    for name, version in EXPECTED_VERSIONS.items():
        directory = home / "plugins" / name
        manifest = directory / "plugin.yaml"
        if directory.is_symlink() or not directory.is_dir() or manifest.is_symlink() or not manifest.is_file():
            raise CloneHomeError(f"missing regular installed source for {name}")
        try:
            data = hermes_yaml.safe_load(manifest.read_text(encoding="utf-8"))
        except Exception as exc:
            raise CloneHomeError(f"invalid manifest for {name}") from exc
        if not isinstance(data, dict) or data.get("version") != version:
            raise CloneHomeError(f"unreviewed plugin version for {name}")


def _env(home: Path) -> dict[str, str]:
    allowed = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env["HERMES_HOME"] = str(home)
    env["PYTHONPATH"] = "/opt/hermes"
    return env


def _verify_no_mutation(home: Path, config_before: bytes, mode_before: int) -> None:
    config = home / "config.yaml"
    if config.is_symlink() or not config.is_file():
        raise CloneHomeError("clone config was replaced with an unsafe file")
    if config.read_bytes() != config_before or stat.S_IMODE(config.stat().st_mode) != mode_before:
        raise CloneHomeError("Hermes altered clone config during compatibility test")
    _plugin_selection(home)
    _check_sources(home)


def sync_plugin_home(home: Path, *, runner: Callable = subprocess.run) -> str:
    """Let Hermes PM resolve the ORIGINAL manifest/pyproject dependencies."""
    clone = _home_path(home)
    _plugin_selection(clone)
    _check_sources(clone)
    original = (clone / "config.yaml").read_bytes()
    mode = stat.S_IMODE((clone / "config.yaml").stat().st_mode)
    command = [sys.executable, "-c", "import pm; pm.sync_venv(explicit=True)"]
    try:
        result = runner(command, env=_env(clone), check=False, capture_output=True,
                        text=True, timeout=1800, cwd="/opt/hermes")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CloneHomeError("native Hermes PM failed to start or timed out") from exc
    _verify_no_mutation(clone, original, mode)
    if result.returncode != 0:
        raise CloneHomeError(f"native Hermes PM exited {result.returncode}")
    return result.stdout or ""


def _require_network_disabled(path: Path = Path("/sys/class/net")) -> None:
    try:
        entries = {item.name for item in path.iterdir()}
    except OSError as exc:
        raise CloneHomeError("cannot verify no-network doctor container") from exc
    if entries != {"lo"}:
        raise CloneHomeError("plugin doctor requires --network none")


def doctor_plugin_home(home: Path, *, hermes: str,
                       runner: Callable = subprocess.run,
                       network_check: Callable = _require_network_disabled) -> list[str]:
    """Import all four installed plugins using Hermes' actual active PM runtime."""
    clone = _home_path(home)
    _plugin_selection(clone)
    _check_sources(clone)
    network_check()
    config = clone / "config.yaml"
    before, mode = config.read_bytes(), stat.S_IMODE(config.stat().st_mode)
    results = []
    for plugin in sorted(EXPECTED_VERSIONS):
        try:
            result = runner([hermes, "plugins", "doctor", plugin, "--ci"],
                            env=_env(clone), check=False, capture_output=True,
                            text=True, timeout=300, cwd="/opt/hermes")
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CloneHomeError(f"native doctor failed to start: {plugin}") from exc
        _verify_no_mutation(clone, before, mode)
        output = "\n".join(x for x in (result.stdout, result.stderr) if x)
        if result.returncode != 0:
            raise CloneHomeError(f"native plugin doctor failed: {plugin} (exit {result.returncode})")
        if "OK: runtime discovery, manifest parsing, import, and registration passed" not in output:
            raise CloneHomeError(f"native plugin doctor missing successful registration: {plugin}")
        if not re.search(r"manifest:\s+" + re.escape(plugin) + r"\s+" +
                         re.escape(EXPECTED_VERSIONS[plugin]) + r"\b", output):
            raise CloneHomeError(f"unexpected doctor manifest/version: {plugin}")
        if plugin == "opik" and not re.search(r"registrations:\s+\d+ tool\(s\),\s+12 hook\(s\)", output):
            raise CloneHomeError("Opik 12-hook runtime registration missing")
        results.append(f"{plugin} {EXPECTED_VERSIONS[plugin]}: PASS")
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--phase", required=True, choices=("sync", "doctor"))
    parser.add_argument("--hermes", default=shutil.which("hermes"))
    args = parser.parse_args()
    try:
        if args.phase == "sync":
            result = sync_plugin_home(args.home)
            if result:
                print(result, end="" if result.endswith("\n") else "\n")
        else:
            if not args.hermes:
                parser.error("Hermes executable not found")
            for result in doctor_plugin_home(args.home, hermes=args.hermes):
                print(result)
    except CloneHomeError as exc:
        print(f"plugin compatibility check failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
