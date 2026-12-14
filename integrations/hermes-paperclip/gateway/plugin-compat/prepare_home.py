"""Prepare a credential-free Hermes home clone with native plugin dependencies."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from typing import Callable

CLONE_MARKER = ".zari506-plugin-home-clone"
CLONE_MARKER_VALUE = "credential-free-clone-v1"
ENVIRONMENT = "zari506-plugin-compat"
ENVIRONMENT_RECEIPT = ".zari506-plugin-compat.json"
REQUIRED_ENABLED = frozenset({"hindsight", "opik", "tokenwatch"})
REQUIRED_DISABLED = frozenset({"ponytail"})
EXPECTED_VERSIONS = {
    "hindsight": "1.2.3",
    "opik": "0.1.0",
    "tokenwatch": "0.1.0",
    "ponytail": "5.3.3",
}



class CloneHomeError(RuntimeError):
    """The isolated compatibility check could not safely complete."""


def _home_path(home: Path) -> Path:
    requested = Path(home).expanduser()
    if not requested.is_absolute() or requested.is_symlink():
        raise CloneHomeError("home must be an absolute, non-symlink clone directory")
    resolved = requested.resolve(strict=True)
    if resolved == Path("/opt/data") or Path("/opt/data") in resolved.parents:
        raise CloneHomeError("refusing the gateway's live /opt/data home")
    if not resolved.is_dir():
        raise CloneHomeError("clone home is not a directory")
    marker = resolved / CLONE_MARKER
    if marker.is_symlink():
        raise CloneHomeError("credential-free clone marker must not be a symlink")
    try:
        marker_value = marker.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise CloneHomeError("credential-free clone marker is missing") from exc
    if marker_value != CLONE_MARKER_VALUE:
        raise CloneHomeError("credential-free clone marker is invalid")
    config = resolved / "config.yaml"
    plugins = resolved / "plugins"
    if config.is_symlink() or not config.is_file():
        raise CloneHomeError("clone has no regular config.yaml")
    if plugins.is_symlink() or not plugins.is_dir():
        raise CloneHomeError("clone has no regular plugins directory")
    if not (resolved.stat().st_mode & stat.S_IWUSR) or not os.access(resolved, os.W_OK | os.X_OK):
        raise CloneHomeError("clone home is not writable by the current user")
    if not (config.stat().st_mode & stat.S_IWUSR) or not os.access(config, os.W_OK):
        raise CloneHomeError("clone config.yaml is not writable by the current user")
    return resolved


def _plugin_selection(home: Path) -> tuple[frozenset[str], frozenset[str]]:
    import hermes_yaml as yaml

    try:
        config = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
    except Exception as exc:
        raise CloneHomeError("clone config.yaml could not be parsed") from exc
    plugins = config.get("plugins") if isinstance(config, dict) else None
    if not isinstance(plugins, dict):
        raise CloneHomeError("clone plugin selection is missing or invalid")
    enabled, disabled = plugins.get("enabled"), plugins.get("disabled")
    if not isinstance(enabled, list) or not all(isinstance(item, str) for item in enabled):
        raise CloneHomeError("clone enabled plugin selection is missing or invalid")
    if not isinstance(disabled, list) or not all(isinstance(item, str) for item in disabled):
        raise CloneHomeError("clone disabled plugin selection is missing or invalid")
    enabled_set, disabled_set = frozenset(enabled), frozenset(disabled)
    if not REQUIRED_ENABLED.issubset(enabled_set):
        raise CloneHomeError("clone must retain enabled Hindsight, Opik, and Tokenwatch")
    if enabled_set - REQUIRED_ENABLED:
        raise CloneHomeError("clone has an enabled plugin outside the reviewed compatibility set")
    if not REQUIRED_DISABLED.issubset(disabled_set) or REQUIRED_DISABLED & enabled_set:
        raise CloneHomeError("clone must keep Ponytail disabled")
    return enabled_set, disabled_set


def _plugin_candidates(home: Path, enabled: frozenset[str]) -> list[Path]:
    result = []
    for plugin in sorted(REQUIRED_ENABLED & enabled):
        directory = home / "plugins" / plugin
        if directory.is_symlink() or not directory.is_dir():
            raise CloneHomeError(f"clone is missing enabled plugin source: {plugin}")
        if not any((directory / name).is_file() and not (directory / name).is_symlink()
                   for name in ("plugin.yaml", "plugin.yml", "plugin.json")):
            raise CloneHomeError(f"clone is missing enabled plugin manifest: {plugin}")
        result.append(directory)
    return result


def _assert_config_unchanged(home: Path, original: bytes, mode: int) -> None:
    config = home / "config.yaml"
    try:
        info = config.lstat()
        current = config.read_bytes() if stat.S_ISREG(info.st_mode) else None
        current_mode = stat.S_IMODE(info.st_mode)
    except OSError as exc:
        raise CloneHomeError("clone config.yaml became unreadable") from exc
    if current == original and current_mode == mode:
        return
    restore_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=home, prefix=".zari506-config-restore-", delete=False) as staged:
            restore_path = Path(staged.name)
            staged.write(original)
        restore_path.chmod(mode)
        os.replace(restore_path, config)
    except OSError as exc:
        raise CloneHomeError("plugin selection changed and config restore failed") from exc
    finally:
        if restore_path is not None:
            restore_path.unlink(missing_ok=True)
    raise CloneHomeError("Hermes changed plugin selection; original config was restored")


def _hermes_env(home: Path) -> dict[str, str]:
    allowed = ("PATH", "HOME", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env["HERMES_HOME"] = str(home)
    return env


def _pm_source() -> str:
    return "\n".join((
        "import json, os, subprocess, sys, tempfile",
        "from pathlib import Path",
        "import pm",
        "from pm.operations import environment_python",
        "from hermes_cli.plugins_manifest import parse_manifest_file",
        "from utils import fast_safe_load",
        "home = Path(os.environ['HERMES_HOME']).resolve()",
        "allowed = {'hindsight': {'hindsight-client', 'hindsight-embed'}, 'opik': {'opik'}, 'tokenwatch': {'pyyaml'}}",
        "expected_versions = " + repr(EXPECTED_VERSIONS),
        "requirements = []",
        "for name in ('hindsight', 'opik', 'tokenwatch'):",
        "    plugin = home / 'plugins' / name",
        "    manifest_path = next((plugin / n for n in ('plugin.yaml', 'plugin.yml', 'plugin.json') if (plugin / n).is_file()), None)",
        "    if manifest_path is None:",
        "        raise RuntimeError(f'missing manifest for {name}')",
        "    parsed = parse_manifest_file(manifest_path, plugin, source='user', prefix='')",
        "    if parsed is None:",
        "        raise RuntimeError(f'Hermes could not parse manifest for {name}')",
        "    requirements.extend(parsed.python_dependencies)",
        "    raw = fast_safe_load(manifest_path.read_text(encoding='utf-8-sig')) or {}",
        "    if not isinstance(raw, dict) or raw.get('version') != expected_versions[name]:",
        "        raise RuntimeError(f'unexpected installed plugin version for {name}')",
        "    legacy = raw.get('pip_dependencies', []) if isinstance(raw, dict) else []",
        "    if legacy:",
        "        if not isinstance(legacy, list) or not all(isinstance(item, str) and item.strip() for item in legacy):",
        "            raise RuntimeError(f'invalid pip_dependencies in {name} manifest')",
        "        requirements.extend(item.strip() for item in legacy)",
        "    declared = list(parsed.python_dependencies) + list(legacy)",
        "    found = set()",
        "    for item in declared:",
        "        match = __import__('re').fullmatch(r'([A-Za-z0-9][A-Za-z0-9._-]*)\\s*(?:===|==|~=|!=|<=|>=|<|>)\\s*[A-Za-z0-9.*+!_-]+(?:\\s*,\\s*(?:===|==|~=|!=|<=|>=|<|>)\\s*[A-Za-z0-9.*+!_-]+)*', item.strip())",
        "        if match is None:",
        "            raise RuntimeError(f'unsafe or unpinned dependency in {name} manifest')",
        "        package = __import__('re').sub(r'[-_.]+', '-', match.group(1)).lower()",
        "        if package not in allowed[name]:",
        "            raise RuntimeError(f'unreviewed dependency {package} in {name} manifest')",
        "        found.add(package)",
        "    if found != allowed[name]:",
        "        raise RuntimeError(f'incomplete dependency set in {name} manifest')",
        "requirements = list(dict.fromkeys(requirements))",
        "if not requirements:",
        "    raise RuntimeError('enabled plugin manifests declare no Python dependencies')",
        "environment_root = home / 'plugin-compat' / 'environment'",
        "pm.ensure_environment('zari506-plugin-compat', requirements, root=environment_root, explicit=True, timeout=1800)",
        "python = environment_python('zari506-plugin-compat', root=environment_root)",
        "if python is None:",
        "    raise RuntimeError('Hermes PM did not select the dependency environment')",
        "python = Path(python).resolve()",
        "if not python.is_relative_to(home):",
        "    raise RuntimeError('PM environment escaped the credential-free clone')",
        "probe = subprocess.run([str(python), '-c', 'import json, site; print(json.dumps(site.getsitepackages()))'], check=True, capture_output=True, text=True)",
        "site_packages = json.loads(probe.stdout)",
        "if not site_packages or any(not Path(path).resolve().is_relative_to(home) for path in site_packages):",
        "    raise RuntimeError('PM site-packages escaped the credential-free clone')",
        "receipt = {'python': str(python), 'site_packages': site_packages, 'requirements': requirements}",
        "receipt_path = home / '.zari506-plugin-compat.json'",
        "with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=home, prefix='.zari506-pm-', delete=False) as staged:",
        "    json.dump(receipt, staged, sort_keys=True)",
        "    staged.write('\\n')",
        "os.replace(staged.name, receipt_path)",
        "print(json.dumps({'environment': str(python), 'requirements': requirements}, sort_keys=True))",
    ))


def sync_plugin_home(home: Path, *, runner: Callable = subprocess.run) -> str:
    """Provision manifest-declared dependencies in Hermes PM's clone-local environment."""
    import sys

    clone = _home_path(home)
    enabled, _ = _plugin_selection(clone)
    _plugin_candidates(clone, enabled)
    config = clone / "config.yaml"
    original, mode = config.read_bytes(), stat.S_IMODE(config.stat().st_mode)
    env = _hermes_env(clone)
    env["PYTHONPATH"] = "/opt/hermes"
    try:
        result = runner([sys.executable, "-c", _pm_source()], env=env, check=False,
                        capture_output=True, text=True, timeout=1800, cwd="/opt/hermes")
    except (OSError, subprocess.TimeoutExpired) as exc:
        _assert_config_unchanged(clone, original, mode)
        raise CloneHomeError("Hermes PM dependency sync failed to start or timed out") from exc
    _assert_config_unchanged(clone, original, mode)
    if result.returncode != 0:
        raise CloneHomeError(f"Hermes PM dependency sync failed with exit {result.returncode}")
    _plugin_selection(clone)
    receipt = clone / ENVIRONMENT_RECEIPT
    if receipt.is_symlink() or not receipt.is_file():
        raise CloneHomeError("Hermes PM did not write its clone-local environment receipt")
    data = json.loads(receipt.read_text(encoding="utf-8"))
    if not isinstance(data.get("site_packages"), list) or not data["site_packages"]:
        raise CloneHomeError("Hermes PM environment receipt has no site-packages")
    if any(not Path(path).resolve().is_relative_to(clone) for path in data["site_packages"]):
        raise CloneHomeError("Hermes PM environment receipt escaped the clone")
    return result.stdout or ""


def _require_network_disabled(network_interfaces: Path = Path("/sys/class/net")) -> None:
    try:
        interfaces = {entry.name for entry in network_interfaces.iterdir()}
    except OSError as exc:
        raise CloneHomeError("cannot verify network isolation for plugin doctor") from exc
    if interfaces != {"lo"}:
        raise CloneHomeError("plugin doctor must run in a network-disabled container")


def _environment_receipt(home: Path) -> dict:
    receipt = home / ENVIRONMENT_RECEIPT
    if receipt.is_symlink() or not receipt.is_file():
        raise CloneHomeError("clone-local PM dependency environment is missing; run sync first")
    try:
        data = json.loads(receipt.read_text(encoding="utf-8"))
        packages = data["site_packages"]
        if not isinstance(packages, list) or not packages:
            raise ValueError("empty package path")
        if any(not Path(path).resolve().is_relative_to(home) for path in packages):
            raise ValueError("package path outside clone")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CloneHomeError("clone-local PM dependency receipt is invalid") from exc
    return data


def _manifest_version(home: Path, plugin: str) -> str:
    import hermes_yaml as yaml

    manifest = home / "plugins" / plugin / "plugin.yaml"
    if manifest.is_symlink() or not manifest.is_file():
        raise CloneHomeError(f"Hermes plugin manifest is missing for {plugin}")
    try:
        data = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    except Exception as exc:
        raise CloneHomeError(f"Hermes plugin manifest is invalid for {plugin}") from exc
    version = data.get("version") if isinstance(data, dict) else None
    if not isinstance(version, str):
        raise CloneHomeError(f"Hermes plugin manifest has no version for {plugin}")
    if version != EXPECTED_VERSIONS[plugin]:
        raise CloneHomeError(f"unexpected {plugin} manifest version {version}")
    return version


def _doctor_report(plugin: str, version: str, output: str, returncode: int) -> str:
    if "Plugin Doctor:" not in output:
        raise CloneHomeError(f"Hermes plugin doctor produced no report for {plugin}")
    if returncode != 0:
        raise CloneHomeError(f"Hermes plugin doctor failed for {plugin} with exit {returncode}")
    warning_lines = [line for line in output.splitlines()
                     if "hook" in line.lower() and "provides_hooks" in line.lower()]
    if plugin == "opik" and len(warning_lines) != 12:
        raise CloneHomeError("Opik doctor did not report all 12 undeclared runtime hooks")
    return f"Plugin Doctor: {plugin} {version}; declared-hook warnings={len(warning_lines)}"


def doctor_plugin_home(home: Path, *, hermes: str, runner: Callable = subprocess.run,
                       network_check: Callable = _require_network_disabled) -> list[str]:
    """Load enabled plugins and the disabled Ponytail through native doctor offline."""
    clone = _home_path(home)
    enabled, _ = _plugin_selection(clone)
    _plugin_candidates(clone, enabled)
    receipt = _environment_receipt(clone)
    config = clone / "config.yaml"
    original, mode = config.read_bytes(), stat.S_IMODE(config.stat().st_mode)
    network_check()
    env = _hermes_env(clone)
    env["PYTHONPATH"] = os.pathsep.join(["/opt/hermes", *receipt["site_packages"]])
    results = []
    for plugin in sorted(REQUIRED_ENABLED | REQUIRED_DISABLED):
        version = _manifest_version(clone, plugin)
        try:
            result = runner([hermes, "plugins", "doctor", plugin, "--ci"], env=env,
                            check=False, capture_output=True, text=True, timeout=300,
                            cwd="/opt/hermes")
        except (OSError, subprocess.TimeoutExpired) as exc:
            _assert_config_unchanged(clone, original, mode)
            raise CloneHomeError(f"Hermes plugin doctor failed to start or timed out: {plugin}") from exc
        _assert_config_unchanged(clone, original, mode)
        output = "\n".join(part for part in (result.stdout, result.stderr) if part)
        results.append(_doctor_report(plugin, version, output, result.returncode))
    _plugin_selection(clone)
    return results


def main() -> int:
    import argparse
    import shutil
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", required=True, type=Path, help="credential-free cloned Hermes home")
    parser.add_argument("--phase", required=True, choices=("sync", "doctor"))
    parser.add_argument("--hermes", default=shutil.which("hermes"), help="Hermes executable for doctor phase")
    args = parser.parse_args()
    if args.phase == "doctor" and not args.hermes:
        parser.error("Hermes executable was not found")
    try:
        outputs = [sync_plugin_home(args.home)] if args.phase == "sync" else doctor_plugin_home(
            args.home, hermes=args.hermes)
    except CloneHomeError as exc:
        print(f"plugin compatibility check failed: {exc}", file=sys.stderr)
        return 1
    for output in outputs:
        if output:
            print(output, end="" if output.endswith("\n") else "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
