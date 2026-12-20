#!/usr/bin/env python3
"""Read-only check that a recorded multi-component rollback set still exists.

Coolify 4.7.5 retains images per component repository and its rollback-images
endpoint lists tags, so a tag or one surviving component is not proof of a
complete rollback set. This compares the exact component image IDs recorded in
ops/release-lanes.json with a Docker inventory readback. It never pulls, tags,
deletes, deploys or mutates anything; a same-repository image with another ID is
a Git rebuild, not the recorded artifact.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def lane(manifest, service):
    for row in manifest.get("native_git_migrations", []):
        if row.get("service") == service:
            return row
    raise KeyError("unknown service: " + service)


def parse_images(text):
    """Parse `docker images --no-trunc --format '{{.Repository}}#{{.Tag}}#{{.Digest}}#{{.ID}}'`."""
    images = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        parts = line.strip().split("#")
        if len(parts) != 4 or not all(parts):
            raise ValueError(f"line {number}: expected repository#tag#digest#id")
        repository, tag, digest, image_id = parts
        images.append({"repository": repository, "tag": tag,
                       "digest": digest, "id": image_id})
    return images


def component_repositories(application, service):
    """Actual Compose v2 repository first, Coolify endpoint form second.

    Compose names built images `{project}-{service}` (hyphen) with the project
    name equal to the application UUID. Coolify's rollback-images endpoint
    queries `{uuid}_{service}` (underscore); that is a Coolify-side assumption,
    not the Docker repository name, so both forms are accepted here.
    """
    return (f"{application}-{service}", f"{application}_{service}")


def verify(row, images, active_deployments=()):
    contract = row["rollback_artifact_contract"]
    application = row["production_coolify_uuid"]
    if application in active_deployments:
        # Coolify skips cleanup while a deployment is queued or running, and the
        # component set is transitional, so no retention claim is valid now.
        return {"verdict": "deferred_active_deployment", "components": {}}
    expected = row["component_runtime_image_ids"]
    components = {}
    for name in contract["complete_component_set"]:
        service = contract["component_coolify_service_names"][name]
        repositories = component_repositories(application, service)
        matches = [image for image in images
                   if image["repository"] in repositories]
        repository = matches[0]["repository"] if matches else repositories[0]
        exact = [image for image in matches if image["id"] == expected[name]]
        if exact:
            components[name] = {"state": "present_exact", "repository": repository,
                                "image_id": expected[name],
                                "tags": sorted({image["tag"] for image in exact})}
        elif matches:
            components[name] = {"state": "git_rebuild", "repository": repository,
                                "expected": expected[name],
                                "observed": sorted({image["id"] for image in matches})}
        else:
            components[name] = {"state": "missing", "repository": repository,
                                "expected": expected[name]}
    states = {component["state"] for component in components.values()}
    if states == {"present_exact"}:
        verdict = "complete_exact"
    elif "missing" in states:
        verdict = "incomplete"
    elif "git_rebuild" in states:
        verdict = "git_rebuild"
    else:
        verdict = "incomplete"
    return {"verdict": verdict, "components": components}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--service", default="opik-mcp")
    parser.add_argument("--inventory", required=True,
                        help="docker images --no-trunc --format "
                             "'{{.Repository}}#{{.Tag}}#{{.Digest}}#{{.ID}}'")
    parser.add_argument("--active-deployment", action="append", default=[],
                        help="Application UUID with a queued/running deployment")
    parser.add_argument("--manifest",
                        default=str(ROOT / "ops" / "release-lanes.json"))
    args = parser.parse_args()
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    images = parse_images(Path(args.inventory).read_text(encoding="utf-8"))
    result = verify(lane(manifest, args.service), images,
                    set(args.active_deployment))
    print(json.dumps(result, sort_keys=True))
    return {"complete_exact": 0, "deferred_active_deployment": 2}.get(
        result["verdict"], 1)


if __name__ == "__main__":
    sys.exit(main())
