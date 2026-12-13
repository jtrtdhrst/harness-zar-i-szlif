#!/usr/bin/env python3
"""Report file-level differences between corresponding Docker image layers."""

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
        first_layers = image_manifest(first)["Layers"]
        second_layers = image_manifest(second)["Layers"]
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
