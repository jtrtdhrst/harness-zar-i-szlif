from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
dockerfile = (ROOT / "Dockerfile.comfyui").read_text(encoding="utf-8")
compose = (ROOT / "compose.yml").read_text(encoding="utf-8")

expected_commit = "d17e3b67206f516a278a7b4b22bd312cdb0ec2ca"
assert f"git -C /app fetch --depth 1 origin {expected_commit}" in dockerfile
assert "git -C /app checkout --detach FETCH_HEAD" in dockerfile
assert "git clone --depth 1 --branch" not in dockerfile
assert "|| git clone" not in dockerfile
assert "--cpu" in dockerfile
assert 'image: "local/comfyui-cpu:0.48.2"' in compose

expected_volumes = {
    "comfy-custom:/app/custom_nodes",
    "comfy-input:/app/input",
    "comfy-models:/app/models",
    "comfy-output:/app/output",
    "comfy-user:/app/user",
}
actual_volumes = set(re.findall(r"^\s*- (comfy-[^\s]+)$", compose, re.MULTILINE))
assert actual_volumes == expected_volumes, (actual_volumes, expected_volumes)

# Sablier opt-in stays absent until the long-job-aware wake/idle gate passes.
assert "sablier.enable=true" not in compose
print("PASS: pinned CPU engine, immutable source commit, persistent volumes, no unverified Sablier opt-in")
