#!/usr/bin/env python3
"""Apply the self-hosted GitHub App public identifiers to pinned upstream."""

from pathlib import Path
import sys

REPLACEMENTS = {
    'githubClientId: "Iv1.8a4a47b0b0d4bf88"': 'githubClientId: "Iv23liSTuaCYEcPYaUZ6"',
    'githubAppName: "plasmic-app"': 'githubAppName: "plasmic-zar-i-szlif"',
}


def apply(path: Path) -> None:
    source = path.read_text(encoding="utf-8")
    for upstream, _ in REPLACEMENTS.items():
        count = source.count(upstream)
        if count != 1:
            raise ValueError(f"expected one upstream anchor {upstream!r}; found {count}")
    for upstream, local in REPLACEMENTS.items():
        source = source.replace(upstream, local, 1)
    path.write_text(source, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(f"usage: {sys.argv[0]} DEVFLAGS_TS")
    try:
        apply(Path(sys.argv[1]))
    except (OSError, ValueError) as error:
        raise SystemExit(f"devflags overlay failed: {error}") from error
