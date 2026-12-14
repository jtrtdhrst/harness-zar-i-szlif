"""Create credential-free synthetic plugin fixtures for the pinned image CI.

The fixture mirrors only reviewed plugin versions, enabled state, and dependency
contracts. It never imports or copies any private installed plugin source/config.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

PLUGINS = {
    "hindsight": ("1.2.3", ["hindsight-client>=0.10.1,<1", "hindsight-embed>=0.10.1,<1"], ["hindsight-client", "hindsight-embed"]),
    "opik": ("0.1.0", ["opik>=2.0.0"], ["opik"]),
    "tokenwatch": ("0.1.0", ["PyYAML>=6.0"], ["PyYAML"]),
    "ponytail": ("5.3.3", [], []),
}


def create_home(home: Path, *, missing_dependency: bool = False) -> None:
    home.mkdir(parents=True, exist_ok=False)
    (home / "plugins").mkdir()
    (home / ".zari506-plugin-home-clone").write_text(
        "credential-free-clone-v1\n", encoding="utf-8"
    )
    (home / "config.yaml").write_text(
        "plugins:\n  enabled: [hindsight, opik, tokenwatch]\n  disabled: [ponytail]\n",
        encoding="utf-8",
    )
    for name, (version, requirements, distributions) in PLUGINS.items():
        if missing_dependency and name == "opik":
            requirements = ["zari506-intentionally-missing-package==0.0.0"]
        plugin = home / "plugins" / name
        plugin.mkdir()
        (plugin / "plugin.yaml").write_text(
            f"name: {name}\nversion: {version}\ndescription: synthetic CI contract fixture\n",
            encoding="utf-8",
        )
        project_dependencies = json.dumps(requirements)
        (plugin / "pyproject.toml").write_text(
            "[project]\n"
            f'name = "zari506-fixture-{name}"\nversion = "{version}"\n'
            f"dependencies = {project_dependencies}\n",
            encoding="utf-8",
        )
        distribution_checks = "\n".join(
            f"    metadata.version({distribution!r})" for distribution in distributions
        )
        if name == "opik":
            registration = (
                "    def callback(**kwargs):\n"
                "        return None\n"
                "    for _ in range(12):\n"
                '        ctx.register_hook("pre_tool_call", callback)\n'
            )
        else:
            registration = "    return None\n"
        source = "from importlib import metadata\n\n"
        source += "def register(ctx):\n"
        if distribution_checks:
            source += f"{distribution_checks}\n"
        source += registration
        (plugin / "__init__.py").write_text(source, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--missing-dependency", action="store_true")
    args = parser.parse_args()
    create_home(args.home, missing_dependency=args.missing_dependency)


if __name__ == "__main__":
    main()
