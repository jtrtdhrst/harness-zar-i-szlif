#!/usr/bin/env python3
"""Read-only check that the previous multi-component rollback set still exists.

Coolify 4.7.5 retains images per component repository and its rollback-images
endpoint lists tags, so a tag or one surviving component is not proof of a
complete rollback set. This compares the exact component image IDs of the
previous native deployment with a Docker inventory readback. The expected IDs
come from rollback_artifact_contract.previous_release, never from the current
runtime identities, and every component must carry the native previous tag.
It never pulls, tags, deletes, deploys or mutates anything; a same-repository
image with another ID is a Git rebuild, not the recorded artifact.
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


def verify(row, images, active_deployments=(), native_rollback_tag=None):
    contract = row["rollback_artifact_contract"]
    application = row["production_coolify_uuid"]
    if application in active_deployments:
        # Coolify skips cleanup while a deployment is queued or running, and the
        # component set is transitional, so no retention claim is valid now.
        return {"verdict": "deferred_active_deployment", "components": {}}
    current = row.get("component_runtime_image_ids") or {}
    previous_release = contract.get("previous_release") or {}
    previous = previous_release.get("component_image_ids") or {}
    names = contract["complete_component_set"]
    listed = contract.get("native_rollback_list") or {}
    # The native previous tag is read from Coolify, not inferred from the
    # inventory: without it a current image cannot be told from its predecessor.
    if (not native_rollback_tag
            or listed.get("state") != "verified"
            or listed.get("observed_tag") != native_rollback_tag
            or previous_release.get("native_tag") != native_rollback_tag):
        return {"verdict": "missing_native_previous_tag", "components": {}}
    if (sorted(previous) != sorted(names) or sorted(current) != sorted(names)
            or any(previous[name] == current[name] for name in names)):
        return {"verdict": "wrong_ids", "components": {}}
    components = {}
    for name in names:
        service = contract["component_coolify_service_names"][name]
        repositories = component_repositories(application, service)
        matches = [image for image in images
                   if image["repository"] in repositories]
        repository = matches[0]["repository"] if matches else repositories[0]
        expected_previous = previous[name]
        expected_current = current[name]
        previous_exact = [image for image in matches
                          if image["id"] == expected_previous]
        current_exact = [image for image in matches
                         if image["id"] == expected_current]
        previous_tags = sorted({image["tag"] for image in previous_exact})
        tagged = [image for image in matches
                  if image["tag"] == native_rollback_tag]
        current_tagged = any(image["id"] == expected_current for image in tagged)
        if current_tagged and previous_exact:
            state = "mixed_tags"
        elif current_tagged:
            state = "current_only"
        elif previous_exact and native_rollback_tag in previous_tags:
            state = "present_previous_exact"
        elif previous_exact:
            state = "stale_evidence"
        elif tagged:
            state = "wrong_ids"
        elif current_exact:
            state = "current_only"
        elif matches:
            state = "git_rebuild"
        else:
            state = "missing"
        components[name] = {
            "state": state,
            "repository": repository,
            "expected_previous": expected_previous,
            "expected_current": expected_current,
            "tags": previous_tags if previous_exact
                    else sorted({image["tag"] for image in matches}),
        }
    states = {component["state"] for component in components.values()}
    if states == {"present_previous_exact"}:
        verdict = "complete_previous_exact"
    elif "stale_evidence" in states:
        verdict = "stale_evidence"
    elif "mixed_tags" in states or (
            "present_previous_exact" in states
            and states & {"current_only", "wrong_ids"}):
        verdict = "mixed_tags"
    elif states == {"current_only"}:
        verdict = "current_only"
    elif "wrong_ids" in states:
        verdict = "wrong_ids"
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
    parser.add_argument("--native-rollback-tag", required=True,
                        help="previous tag from "
                             "GET /api/v1/applications/{uuid}/rollback-images")
    parser.add_argument("--active-deployment", action="append", default=[],
                        help="Application UUID with a queued/running deployment")
    parser.add_argument("--manifest",
                        default=str(ROOT / "ops" / "release-lanes.json"))
    args = parser.parse_args()
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    images = parse_images(Path(args.inventory).read_text(encoding="utf-8"))
    result = verify(lane(manifest, args.service), images,
                    set(args.active_deployment), args.native_rollback_tag)
    print(json.dumps(result, sort_keys=True))
    return {"complete_previous_exact": 0,
            "deferred_active_deployment": 2}.get(result["verdict"], 1)


if __name__ == "__main__":
    sys.exit(main())
