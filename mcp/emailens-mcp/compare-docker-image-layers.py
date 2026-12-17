#!/usr/bin/env python3
"""Report image config and file-level layer differences."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path


def image_manifest(archive: tarfile.TarFile) -> dict[str, object]:
    member = archive.extractfile("manifest.json")
    if member is None:
        raise ValueError("Docker image archive has no manifest.json")
    manifests = json.load(member)
    if len(manifests) != 1:
        raise ValueError(f"expected one image in archive, found {len(manifests)}")
    return manifests[0]


def image_config(
    archive: tarfile.TarFile, manifest: dict[str, object]
) -> tuple[bytes, dict[str, object]]:
    member = archive.extractfile(manifest["Config"])
    if member is None:
        raise ValueError("Docker image archive has no image config")
    data = member.read()
    config = json.loads(data)
    if not isinstance(config, dict):
        raise ValueError("Docker image config is not an object")
    return data, config


_MISSING = object()


def config_field_differences(
    first: object, second: object, path: str = "$"
) -> list[tuple[str, object, object]]:
    if isinstance(first, dict) and isinstance(second, dict):
        differences = []
        for key in sorted(first.keys() | second.keys()):
            left = first.get(key, _MISSING)
            right = second.get(key, _MISSING)
            differences.extend(config_field_differences(left, right, f"{path}.{key}"))
        return differences
    if isinstance(first, list) and isinstance(second, list):
        differences = []
        for index in range(max(len(first), len(second))):
            left = first[index] if index < len(first) else _MISSING
            right = second[index] if index < len(second) else _MISSING
            differences.extend(config_field_differences(left, right, f"{path}[{index}]"))
        return differences
    if first != second:
        return [(path, first, second)]
    return []


def format_config_value(path: str, value: object) -> str:
    if value is _MISSING:
        return "<missing>"
    if path in {"$.created", "$.architecture", "$.os", "$.variant", "$.author"} or (
        path.startswith("$.history[") and path.endswith(".created")
    ):
        return repr(value)
    return "<redacted>"


def layer_members(data: bytes) -> tuple[list[str], dict[str, dict[str, object]]]:
    order: list[str] = []
    entries: dict[str, dict[str, object]] = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as layer:
        for member in layer.getmembers():
            fields: dict[str, object] = {
                "type": member.type,
                "mode": member.mode,
                "uid": member.uid,
                "gid": member.gid,
                "mtime": member.mtime,
                "size": member.size,
                "linkname": member.linkname,
                "pax_headers": tuple(sorted(member.pax_headers.items())),
            }
            if member.isfile():
                stream = layer.extractfile(member)
                if stream is None:
                    raise ValueError(f"cannot read layer file {member.name}")
                digest = hashlib.sha256()
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
                fields["content_sha256"] = digest.hexdigest()
            order.append(member.name)
            entries[member.name] = fields
    return order, entries


def compare(first_path: Path, second_path: Path) -> int:
    differences = 0
    with tarfile.open(first_path, "r:*") as first, tarfile.open(second_path, "r:*") as second:
        first_manifest = image_manifest(first)
        second_manifest = image_manifest(second)
        first_config_bytes, first_config = image_config(first, first_manifest)
        second_config_bytes, second_config = image_config(second, second_manifest)
        config_differences = config_field_differences(first_config, second_config)
        if first_config_bytes != second_config_bytes:
            first_offset = next(
                (
                    index
                    for index, (left, right) in enumerate(
                        zip(first_config_bytes, second_config_bytes)
                    )
                    if left != right
                ),
                min(len(first_config_bytes), len(second_config_bytes)),
            )
            print(
                "Image config raw bytes differ: "
                f"first={first_manifest['Config']} "
                f"sha256:{hashlib.sha256(first_config_bytes).hexdigest()} "
                f"({len(first_config_bytes)} bytes); "
                f"second={second_manifest['Config']} "
                f"sha256:{hashlib.sha256(second_config_bytes).hexdigest()} "
                f"({len(second_config_bytes)} bytes)"
            )
            print(f"  first differing byte offset: {first_offset}")
            if not config_differences:
                print("  parsed fields are identical")
        if config_differences:
            print(f"Image config differs in {len(config_differences)} field(s):")
            for path, left, right in config_differences:
                print(
                    f"  {path}: {format_config_value(path, left)} -> "
                    f"{format_config_value(path, right)}"
                )
            differences += len(config_differences)

        first_layers = first_manifest["Layers"]
        second_layers = second_manifest["Layers"]
        if len(first_layers) != len(second_layers):
            print(f"Layer count differs: {len(first_layers)} vs {len(second_layers)}")
        for index in range(max(len(first_layers), len(second_layers))):
            number = index + 1
            if index >= len(first_layers) or index >= len(second_layers):
                print(f"Layer {number}: present in only one image")
                differences += 1
                continue
            first_data = first.extractfile(first_layers[index]).read()
            second_data = second.extractfile(second_layers[index]).read()
            if first_data == second_data:
                continue
            differences += 1
            first_order, first_entries = layer_members(first_data)
            second_order, second_entries = layer_members(second_data)
            changed = [
                name
                for name in sorted(first_entries.keys() | second_entries.keys())
                if first_entries.get(name) != second_entries.get(name)
            ]
            print(f"Layer {number}: {len(changed)} changed/added/removed entries")
            for name in changed[:30]:
                left = first_entries.get(name)
                right = second_entries.get(name)
                if left is None:
                    print(f"  + {name}: {right}")
                elif right is None:
                    print(f"  - {name}: {left}")
                else:
                    fields = [key for key in left.keys() | right.keys() if left.get(key) != right.get(key)]
                    print(f"  * {name}: changed {', '.join(sorted(fields))}")
                    for key in sorted(fields):
                        print(f"      {key}: {left.get(key)!r} -> {right.get(key)!r}")
            if len(changed) > 30:
                print(f"  ... {len(changed) - 30} more entries")
            if not changed and first_order != second_order:
                print("  member ordering differs")
            elif not changed:
                print("  tar bytes differ but entry metadata/content match")
    return differences


def main() -> int:
    if len(sys.argv) != 3:
        print(f"usage: {Path(sys.argv[0]).name} FIRST.docker.tar SECOND.docker.tar", file=sys.stderr)
        return 2
    try:
        compare(Path(sys.argv[1]), Path(sys.argv[2]))
        return 0
    except (OSError, tarfile.TarError, ValueError, KeyError, TypeError) as exc:
        print(f"layer comparison error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
