#!/usr/bin/env python3
"""Mint role-scoped Multica GitHub App installation tokens via Coolify.

The App private key never leaves the Coolify container. Tokens are written
root-only under roles/ and are served to agents by the credential broker,
never by a file the agent account can read.
"""
import datetime
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

APP_ID = 5398752
INSTALLATION_ID = 173456397
REVIEWER_APP_ID = 5774969
REVIEWER_INSTALLATION_ID = 182354529
REPOS = ("jtrtdhrst/harness-zar-i-szlif", "jtrtdhrst/zar-i-szlif")
REPO_NAMES = ("harness-zar-i-szlif", "zar-i-szlif")
DEST = Path("/etc/multica-git-credential/roles")
ROLE_PERMISSIONS = {
    "implementer": {"contents": "write", "pull_requests": "write", "checks": "read", "metadata": "read"},
    "reviewer": {"contents": "read", "pull_requests": "write", "checks": "read", "metadata": "read"},
    "release": {"contents": "write", "pull_requests": "write", "checks": "read", "metadata": "read", "administration": "read"},
    "runner": {"actions": "write", "administration": "write", "contents": "read", "metadata": "read"},
    "harness-reader": {"contents": "read", "metadata": "read"},
    "cache-reader": {"contents": "read", "metadata": "read"},
    "github-ops-reader": {"actions": "read", "administration": "read", "contents": "read", "deployments": "read", "pull_requests": "read", "metadata": "read"},
    # Dedicated, non-brokered credential for a digest-pinned GitHub Ops MCP image.
    "github-ops-reader-harness": {"contents": "read", "metadata": "read"},
    "github-ops-reader-image": {"actions": "read", "administration": "read", "contents": "read", "deployments": "read", "pull_requests": "read", "metadata": "read"},
    "github-ops-writer": {"actions": "write", "contents": "write", "pull_requests": "write", "metadata": "read"},
    "coo-check-publisher": {"checks": "write", "pull_requests": "read", "contents": "read", "metadata": "read"},
}
ROLE_REPO_NAMES = {"harness-reader": ("harness-zar-i-szlif",), "github-ops-reader-harness": ("harness-zar-i-szlif",)}
ROLE_REPOS = {"harness-reader": (REPOS[0],), "github-ops-reader-harness": (REPOS[0],)}
INDEPENDENT_REVIEWER_ROLES = {
    "github-ops-reviewer-harness": (REPOS[0], "harness-zar-i-szlif"),
    "github-ops-reviewer-product": (REPOS[1], "zar-i-szlif"),
}
for _role, (_repo, _name) in INDEPENDENT_REVIEWER_ROLES.items():
    ROLE_PERMISSIONS[_role] = {
        "contents": "read", "pull_requests": "write",
        "checks": "read", "metadata": "read",
    }
    ROLE_REPOS[_role] = (_repo,)
    ROLE_REPO_NAMES[_role] = (_name,)
# Scoped agent grants are consumed by the broker; runner is a separate privileged role.
# Independent reviewer grants use their own app and stay dormant until an
# owner-authorized, isolated runtime identity is explicitly enabled.
# Only project-specific implementer/release roles may update repository workflows.
for _base in ("implementer", "reviewer", "release"):
    _scoped_permissions = dict(ROLE_PERMISSIONS[_base])
    if _base in {"implementer", "release"}:
        _scoped_permissions["workflows"] = "write"
    for _suffix, _repo, _name in (("harness", REPOS[0], REPO_NAMES[0]),
                                  ("product", REPOS[1], REPO_NAMES[1])):
        ROLE_PERMISSIONS[f"{_base}-{_suffix}"] = dict(_scoped_permissions)
        ROLE_REPOS[f"{_base}-{_suffix}"] = (_repo,)
        ROLE_REPO_NAMES[f"{_base}-{_suffix}"] = (_name,)
# The COO uses the already-minted base release grant, scoped to both approved
# repositories. Keep its exact existing permission set; do not mint admin or
# add reviewer credentials.
ROLE_REPOS["release"] = REPOS
ROLE_REPO_NAMES["release"] = REPO_NAMES
ROLE_REPOS["coo-check-publisher"] = REPOS
ROLE_REPO_NAMES["coo-check-publisher"] = REPO_NAMES
# Distinct Product writer credential for MCP Engineer. The same app permissions
# and repo boundary as Engineer, but an independently minted/revocable token.
ROLE_PERMISSIONS["implementer-mcp-product"] = {
    key: value for key, value in ROLE_PERMISSIONS["implementer-product"].items()
    if key != "workflows"
}
ROLE_REPOS["implementer-mcp-product"] = (REPOS[1],)
ROLE_REPO_NAMES["implementer-mcp-product"] = (REPO_NAMES[1],)
RUNTIME_GID = 981
# The writer role is not automatically activated by a source deployment.
# Until independent release authorization is present, the root-owned systemd
# environment must explicitly opt in. The reader and existing agent roles
# continue refreshing without requesting new GitHub App write scopes.
WRITER_ROLE = "github-ops-writer"
WRITER_OPT_IN = "GITHUB_OPS_WRITER_MINT_ENABLED"
REVIEWER_OPT_IN = "GITHUB_OPS_REVIEWER_MINT_ENABLED"
REVIEWER_IDENTITY_MODE = "GITHUB_OPS_REVIEWER_IDENTITY_MODE"
CHECK_PUBLISHER_ROLE = "coo-check-publisher"
CHECK_PUBLISHER_OPT_IN = "COO_CHECK_PUBLISHER_MINT_ENABLED"
IMAGE_READER_APP_UUID = "sf67p2qio3qf31dwvkp5gcfw"
IMAGE_READER_VOLUME = (
    "sf67p2qio3qf31dwvkp5gcfw-"
    "sf67p2qio3qf31dwvkp5gcfw-github-ops-image-reader"
)
IMAGE_READER_ROLE = "github-ops-reader-image"
REVIEWER_AGENT_BINDINGS = {
    "19eb944f-ff52-4fbd-ba67-56924764591b": {
        "GH_TOKEN": "github-ops-reviewer-harness"},
    "3a54e0b4-6526-4de5-a1fd-e66e205cb3b4": {
        "GH_TOKEN": "github-ops-reviewer-product"},
}


def selected_roles():
    enabled = os.environ.get(WRITER_OPT_IN, "false")
    if enabled not in ("true", "false"):
        raise RuntimeError("Invalid writer mint gate")
    publisher_enabled = os.environ.get(CHECK_PUBLISHER_OPT_IN, "false")
    if publisher_enabled not in ("true", "false"):
        raise RuntimeError("Invalid COO check publisher mint gate")
    reviewer_enabled = _reviewer_rotation_enabled()
    _verify_reviewer_identity_mode()
    return [role for role in ROLE_PERMISSIONS
            if (role != WRITER_ROLE or enabled == "true")
            and (role != CHECK_PUBLISHER_ROLE or publisher_enabled == "true")
            and (role not in INDEPENDENT_REVIEWER_ROLES or reviewer_enabled)]


def _reviewer_rotation_enabled():
    enabled = os.environ.get(REVIEWER_OPT_IN, "false")
    if enabled not in ("true", "false"):
        raise RuntimeError("Invalid independent reviewer mint gate")
    return enabled == "true"


def _verify_reviewer_identity_mode():
    if _reviewer_rotation_enabled() and (
            REVIEWER_APP_ID == APP_ID or
            REVIEWER_INSTALLATION_ID == INSTALLATION_ID or
            os.environ.get(REVIEWER_IDENTITY_MODE) != "runtime"):
        raise RuntimeError("Independent reviewer issuer or isolated runtime identity not verified")
    return True


PHP_TEMPLATE = r'''
$a=App\Models\GithubApp::query()->where("app_id",{app_id})->where("installation_id",{installation_id})->firstOrFail();
if((int)$a->app_id!=={app_id}||(int)$a->installation_id!=={installation_id}||!$a->privateKey){throw new \RuntimeException("Wrong GitHub App or missing key");}
$j=generateGithubJwt($a);
$r=Illuminate\Support\Facades\Http::GitSource($a->api_url)->withHeaders([
 "Authorization"=>"Bearer ".$j,
 "Accept"=>"application/vnd.github+json",
 "X-GitHub-Api-Version"=>"2022-11-28"
])->post($a->api_url."/app/installations/{installation_id}/access_tokens",[
 "repositories"=>{repos},
 "permissions"=>{perms}
]);
if($r->status()!==201){echo json_encode(["status"=>$r->status(),"app_id"=>(int)$a->app_id,
 "installation_id"=>(int)$a->installation_id,"token"=>null,
 "expires_at"=>null,"permissions"=>$r->json("permissions"),
 "repositories"=>array_map(fn($v)=>data_get($v,"full_name"),$r->json("repositories")??[])
],JSON_UNESCAPED_SLASHES); return;}
echo json_encode(["status"=>$r->status(),"app_id"=>(int)$a->app_id,
 "installation_id"=>(int)$a->installation_id,"token"=>$r->json("token"),
 "expires_at"=>$r->json("expires_at"),"permissions"=>$r->json("permissions"),
 "repositories"=>array_map(fn($v)=>data_get($v,"full_name"),$r->json("repositories")??[])
],JSON_UNESCAPED_SLASHES);
'''


def php_list(values):
    return "[" + ",".join(json.dumps(value) for value in values) + "]"


def php_map(values):
    return "[" + ",".join(json.dumps(key) + "=>" + json.dumps(value) for key, value in values.items()) + "]"


class WriterGrantPostIssueError(RuntimeError):
    """A provider may already have issued a writer token: never continue."""


def revoke_new_writer_token(token):
    """Revoke a just-issued grant directly, even if it never reached disk.

    The token exists only in process memory and a request header, not argv,
    stdout, log records, filesystem names or exception messages.
    """
    import urllib.request
    if (not isinstance(token, str) or len(token) < 40 or
            any(ch.isspace() for ch in token)):
        raise RuntimeError("Writer token unavailable for provider revocation")
    request = urllib.request.Request(
        "https://api.github.com/installation/token",
        headers={"Authorization": "Bearer " + token,
                 "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "zari-github-ops-fail-closed"},
        method="DELETE",
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        if response.status != 204:
            raise RuntimeError("Writer provider revocation unconfirmed")
    return True


def _issuer_for_role(role):
    if role in INDEPENDENT_REVIEWER_ROLES:
        return REVIEWER_APP_ID, REVIEWER_INSTALLATION_ID
    return APP_ID, INSTALLATION_ID


def mint(role):
    if role in INDEPENDENT_REVIEWER_ROLES:
        if not _reviewer_rotation_enabled():
            raise RuntimeError("Independent reviewer mint gate is disabled")
        _verify_reviewer_identity_mode()
    app_id, installation_id = _issuer_for_role(role)
    critical = role in (WRITER_ROLE, CHECK_PUBLISHER_ROLE, *INDEPENDENT_REVIEWER_ROLES)
    permissions = ROLE_PERMISSIONS[role]
    names = ROLE_REPO_NAMES.get(role, REPO_NAMES)
    expected_repos = ROLE_REPOS.get(role, REPOS)
    php = (PHP_TEMPLATE.replace("{app_id}", str(app_id))
           .replace("{installation_id}", str(installation_id))
           .replace("{repos}", php_list(names))
           .replace("{perms}", php_map(permissions)))
    try:
        result = subprocess.run(
            ["docker", "exec", "coolify", "php", "artisan", "tinker", "--execute=" + php],
            capture_output=True, text=True, timeout=70, check=False,
        )
    except Exception as error:
        if critical:
            raise WriterGrantPostIssueError(
                "Scoped grant command outcome unknown; provider issuance cannot be excluded") from error
        raise
    if result.returncode != 0:
        if critical:
            try:
                failed_response = json.loads(result.stdout.strip())
            except (json.JSONDecodeError, ValueError):
                failed_response = None
            issued = (failed_response.get("token") if isinstance(failed_response, dict)
                      else None)
            if issued:
                try:
                    revoke_new_writer_token(issued)
                except Exception as error:
                    raise WriterGrantPostIssueError(
                        "Scoped grant command failed; returned token revocation unconfirmed") from error
                raise WriterGrantPostIssueError(
                    "Scoped grant command failed; returned token revoked")
            raise WriterGrantPostIssueError(
                "Scoped grant command failed; provider issuance cannot be excluded")
        raise RuntimeError(f"{role}: Coolify internal installation grant failed")
    try:
        grant = json.loads(result.stdout.strip())
    except (json.JSONDecodeError, ValueError) as error:
        if critical:
            raise WriterGrantPostIssueError(
                "Scoped grant response unreadable; issuance status unknown") from error
        raise RuntimeError(f"{role}: grant returned no valid JSON") from error
    if not isinstance(grant, dict):
        if critical:
            raise WriterGrantPostIssueError(
                "Scoped grant response not a mapping; issuance status unknown")
        raise RuntimeError(f"{role}: grant returned no valid mapping")

    issued_token = grant.get("token")
    issuance_possible = grant.get("status") == 201 or isinstance(issued_token, str) and bool(issued_token)
    try:
        if (grant.get("status") != 201 or grant.get("app_id") != app_id
                or grant.get("installation_id") != installation_id):
            raise RuntimeError(f"{role}: installation identity / token grant mismatch")
        if set(grant.get("repositories", [])) != set(expected_repos):
            raise RuntimeError(f"{role}: unexpected repository scope")
        if grant.get("permissions") != permissions:
            raise RuntimeError(f"{role}: unexpected permission scope")
        token = issued_token
        if not isinstance(token, str) or len(token) < 40 or any(c.isspace() for c in token):
            raise RuntimeError(f"{role}: token missing or malformed")
        expires_at = grant.get("expires_at")
        if not isinstance(expires_at, str):
            raise RuntimeError(f"{role}: expiry missing")
        expiry = datetime.datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        if expiry <= datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=10):
            raise RuntimeError(f"{role}: token expiry too short")
    except Exception as error:
        if critical and issuance_possible:
            try:
                revoke_new_writer_token(issued_token)
            except Exception as revoke_error:
                raise WriterGrantPostIssueError(
                    "New scoped grant rejected; provider revocation unconfirmed") from revoke_error
            raise WriterGrantPostIssueError(
                "New scoped grant rejected and provider-revoked") from error
        raise
    return {
        "token": token,
        "expires_at": expires_at,
        "app_id": app_id,
        "installation_id": installation_id,
        "repositories": sorted(expected_repos),
        "permissions": permissions,
        "role": role,
    }


def write_token(role, payload):
    target = DEST / f"{role}.json"
    tempname = None
    try:
        out_fd, tempname = tempfile.mkstemp(prefix=f".{role}-", dir=DEST)
        os.fchown(out_fd, 0, 0)
        os.fchmod(out_fd, 0o600)
        with os.fdopen(out_fd, "w") as out:
            json.dump(payload, out, separators=(",", ":"))
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(tempname, target)
        tempname = None
    finally:
        if tempname is not None:
            os.unlink(tempname)


def retire_independent_reviewer_grants():
    """Revoke and remove only the two dedicated grants when their gate is off."""
    import stat
    retired = 0
    now = datetime.datetime.now(datetime.timezone.utc)
    for role in INDEPENDENT_REVIEWER_ROLES:
        target = DEST / f"{role}.json"
        try:
            fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except FileNotFoundError:
            continue
        with os.fdopen(fd, "r", encoding="utf-8") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or
                    info.st_gid != 0 or info.st_nlink != 1 or
                    stat.S_IMODE(info.st_mode) != 0o600):
                raise RuntimeError("Untrusted independent reviewer grant file")
            try:
                grant = json.load(stream)
            except (TypeError, ValueError):
                raise RuntimeError("Independent reviewer grant file invalid") from None
        app_id, installation_id = _issuer_for_role(role)
        if (grant.get("role") != role or grant.get("app_id") != app_id or
                grant.get("installation_id") != installation_id or
                grant.get("repositories") != sorted(ROLE_REPOS[role]) or
                grant.get("permissions") != ROLE_PERMISSIONS[role]):
            raise RuntimeError("Independent reviewer grant scope mismatch during retirement")
        try:
            expiry = datetime.datetime.fromisoformat(grant["expires_at"].replace("Z", "+00:00"))
        except (KeyError, AttributeError, TypeError, ValueError):
            raise RuntimeError("Independent reviewer grant expiry invalid during retirement") from None
        if expiry > now:
            revoke_new_writer_token(grant.get("token"))
        os.unlink(target)
        retired += 1
    return retired


def retire_writer_grant():
    """Fail closed on writer deactivation or a failed grant; never follow links."""
    import stat
    target = DEST / f"{WRITER_ROLE}.json"
    try:
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return False
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or
                info.st_gid != 0 or info.st_nlink != 1 or
                stat.S_IMODE(info.st_mode) != 0o600):
            raise RuntimeError("Untrusted writer grant file")
    finally:
        os.close(fd)
    os.unlink(target)
    return True


def retire_check_publisher_grant():
    """Revoke and remove only the dedicated check-publisher grant."""
    import stat
    target = DEST / f"{CHECK_PUBLISHER_ROLE}.json"
    try:
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return False
    with os.fdopen(fd, "r", encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or
                info.st_gid != 0 or info.st_nlink != 1 or
                stat.S_IMODE(info.st_mode) != 0o600):
            raise RuntimeError("Untrusted COO check publisher grant file")
        grant = json.load(stream)
    if (grant.get("role") != CHECK_PUBLISHER_ROLE or
            grant.get("app_id") != APP_ID or
            grant.get("installation_id") != INSTALLATION_ID or
            set(grant.get("repositories", [])) != set(REPOS) or
            grant.get("permissions") != ROLE_PERMISSIONS[CHECK_PUBLISHER_ROLE]):
        raise RuntimeError("COO check publisher grant scope mismatch")
    revoke_new_writer_token(grant.get("token"))
    os.unlink(target)
    return True


def refresh_bgh_reader():
    """Renew both read-only GitHub Ops readers and their verified volumes.

    Never mint an agent, runner, release or writer grant in this mode.
    The caller holds the same root-owned refresh lock as the legacy entrypoint.
    """
    import runpy
    here = Path(__file__).resolve().parent
    volume = runpy.run_path(str(here / "github-ops-image-reader-project.py"))
    projector = runpy.run_path(str(here / "github-ops-token-project.py"))
    image_app_uuid = os.environ.get("GITHUB_OPS_IMAGE_APP_UUID", "")
    image_volume_name = os.environ.get("GITHUB_OPS_IMAGE_READER_VOLUME", "")
    if (image_app_uuid != IMAGE_READER_APP_UUID or
            image_volume_name != IMAGE_READER_VOLUME):
        raise RuntimeError("Dedicated image-reader mapping mismatch")
    image_directory = volume["validated_volume"](image_app_uuid, image_volume_name)

    app_uuid = "t09dqe2eppn2eiqmhzlf8xzp"
    name = app_uuid + "-bgh-github-app-reader"
    directory = volume["validated_volume"](app_uuid, name)
    projector["check_dir"](directory, projector["NODE_GID"], 0o750)
    role = "github-ops-reader"
    grant = mint(role)
    if (grant["role"] != role or grant["permissions"] != projector["PERMISSIONS"]
            or set(grant["repositories"]) != projector["REPOS"]):
        raise RuntimeError("Reader grant scope mismatch")
    write_token(role, grant)
    projector["project"](projector["SOURCE"], projector["TARGET"], role,
                         projector["PERMISSIONS"])
    volume["project"](grant, directory)

    image_role = IMAGE_READER_ROLE
    image_grant = mint(image_role)
    if (image_grant["role"] != image_role or
            image_grant["permissions"] != volume["PERMISSIONS"] or
            set(image_grant["repositories"]) != set(volume["REPOS"])):
        raise RuntimeError("Image-reader grant scope mismatch")
    write_token(image_role, image_grant)
    volume["project"](image_grant, image_directory)
    # Reader rotation MUST complete before any agent env update: a projection
    # failure never prevents refreshing the production GitHub Ops readers.
    agent_count = 0
    gate = os.environ.get(AGENT_ENV_SYNC_OPT_IN, "false")
    if gate not in ("true", "false"):
        raise RuntimeError("Invalid native agent rotation gate")
    if gate == "true":
        agent_count = project_scoped_agent_grants(_load_scoped_agent_grants())
    print(json.dumps({"reader_refreshed": True,
                      "roles": [role, image_role],
                      "agents_projected": agent_count,
                      "expires_at": {role: grant["expires_at"],
                                     image_role: image_grant["expires_at"]}}))
    return 0



# An opt-in phase of the EXISTING 15-minute native role rotator.
# Implementer/COO grants retain their existing mappings. Reviewer GH_TOKENs
# are separately gated and require per-task Git/gh configuration isolation.
AGENT_ENV_SYNC_OPT_IN = "MULTICA_AGENT_GH_ROTATION_ENABLED"
AGENT_WORKSPACE_ID = "28378cc8-2c3a-4f8e-af1c-63e308407b17"
AGENT_OWNER_ID = "1f18ef41-ce12-4074-984f-6cb12e971040"
AGENT_RUNTIME_ID = "2c84d3ef-7bf7-4e1c-b81a-3078d9e5512c"
AGENT_BINDINGS = {
    "c1c8b457-e602-4eda-8ac7-67b994348878": {"GH_TOKEN": "implementer-harness"},
    "3ae3fe95-5120-4053-8ab5-345f94b3a6e1": {"GH_TOKEN": "implementer-product"},
    "25699638-4a0f-4a0d-acdb-01aad0a27ba6": {"GH_TOKEN": "implementer-mcp-product"},
    "774ab8a9-4e60-42a1-af03-c1c09860c15f": {"GH_TOKEN": "release"},
}
def _selected_agent_bindings():
    # No role escalation by environment variable or operator misconfiguration.
    bindings = dict(AGENT_BINDINGS)
    _verify_reviewer_identity_mode()
    if _reviewer_rotation_enabled():
        bindings.update(REVIEWER_AGENT_BINDINGS)
    return bindings


def _native_agent_cli(*parts, stdin_json=None):
    """Use supported Multica CLI as its unprivileged owner; never log secrets."""
    command = ["/usr/local/bin/multica", "--profile", "zar-prod",
               *parts, "--output", "json"]
    env = {"HOME": "/srv/multica-zar", "USER": "multica-zar",
           "LOGNAME": "multica-zar", "PATH": "/usr/local/bin:/usr/bin:/bin"}
    try:
        result = subprocess.run(
            command, input=json.dumps(stdin_json) if stdin_json is not None else None,
            capture_output=True, text=True, timeout=15, check=False,
            user=997, group=981, cwd="/srv/multica-zar", env=env)
    except Exception:
        raise RuntimeError("Native agent CLI transport failed") from None
    if result.returncode:
        raise RuntimeError("Native agent CLI request denied") from None
    try:
        return json.loads(result.stdout)
    except (ValueError, TypeError):
        raise RuntimeError("Native agent CLI response invalid") from None


def _verified_agent_grant(role, grant):
    app_id, installation_id = _issuer_for_role(role)
    if (role not in ROLE_REPOS or role not in ROLE_PERMISSIONS or
            grant.get("role") != role or grant.get("app_id") != app_id or
            grant.get("installation_id") != installation_id or
            grant.get("repositories") != sorted(ROLE_REPOS[role]) or
            grant.get("permissions") != ROLE_PERMISSIONS[role]):
        raise RuntimeError("Agent GitHub grant scope mismatch")
    token = grant.get("token")
    if not isinstance(token, str) or len(token) < 40 or any(c.isspace() for c in token):
        raise RuntimeError("Agent GitHub grant invalid")
    try:
        expiry = datetime.datetime.fromisoformat(grant["expires_at"].replace("Z", "+00:00"))
    except (KeyError, AttributeError, TypeError, ValueError):
        raise RuntimeError("Agent GitHub grant expiry invalid") from None
    if expiry <= datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=20):
        raise RuntimeError("Agent GitHub grant expires too soon")
    return token


def _checked_agent_environment(agent_id):
    agent = _native_agent_cli("agent", "get", agent_id)
    if (agent.get("id") != agent_id or agent.get("workspace_id") != AGENT_WORKSPACE_ID or
            agent.get("owner_id") != AGENT_OWNER_ID or
            agent.get("runtime_id") != AGENT_RUNTIME_ID or
            agent.get("permission_mode") != "private"):
        raise RuntimeError("Agent identity/workspace/runtime mismatch")
    answer = _native_agent_cli("agent", "env", "get", agent_id, "--show-values")
    values = answer.get("custom_env")
    if not isinstance(values, dict) or any(
            not isinstance(k, str) or not isinstance(v, str) or v == "****"
            for k, v in values.items()):
        raise RuntimeError("Agent env readback invalid/redacted")
    if agent_id in REVIEWER_AGENT_BINDINGS and _reviewer_rotation_enabled():
        _verify_reviewer_identity_mode()
        if (values.get(REVIEWER_IDENTITY_MODE) != "runtime" or
                values.get("GIT_CONFIG_GLOBAL") != "/dev/null" or
                values.get("GH_CONFIG_DIR") != f"/tmp/multica-gh-{agent_id}" or
                values.get("GIT_TERMINAL_PROMPT") != "0" or
                values.get("GITHUB_TOKEN") not in (None, "")):
            raise RuntimeError("Reviewer token precedence/isolation not proven")
    # Secret material is permitted only in the user's isolated per-task Docker
    # terminal. Default/local terminal profiles may not receive write grants.
    if (values.get("TERMINAL_ENV") != "docker" or
            values.get("DOCKER_HOST") != "unix:///run/user/997/docker.sock" or
            values.get("TERMINAL_DOCKER_VOLUMES") != "[]" or
            values.get("TERMINAL_DOCKER_PERSIST_ACROSS_PROCESSES") != "false" or
            values.get("TERMINAL_DOCKER_IMAGE_PINNED") != "1" or
            values.get("TERMINAL_DOCKER_MOUNT_CWD_TO_WORKSPACE") != "true"):
        raise RuntimeError("Agent task Docker isolation not proven")
    return values


def _write_agent_environment(agent_id, values):
    _native_agent_cli("agent", "env", "set", agent_id, "--custom-env-stdin",
                      stdin_json=values)


def project_scoped_agent_grants(grants):
    """Native secret-stdin rotation under existing root lock; rollback on failure."""
    if os.geteuid() != 0:
        raise RuntimeError("Agent projection requires root service")
    prepared = {}
    for agent_id, targets in _selected_agent_bindings().items():
        original = _checked_agent_environment(agent_id)
        try:
            forwarded = json.loads(original.get("TERMINAL_DOCKER_FORWARD_ENV", "null"))
        except (TypeError, ValueError):
            raise RuntimeError("Agent task Docker environment allowlist invalid") from None
        required_forwarded = set(targets)
        if agent_id in REVIEWER_AGENT_BINDINGS and _reviewer_rotation_enabled():
            _verify_reviewer_identity_mode()
            required_forwarded.update({REVIEWER_IDENTITY_MODE, "GIT_CONFIG_GLOBAL",
                                       "GH_CONFIG_DIR", "GIT_TERMINAL_PROMPT"})
        forbidden_reviewer_forwarding = {
            "GITHUB_TOKEN", "GH_TOKEN_HARNESS", "GH_TOKEN_PRODUCT",
            "GH_TOKEN_WRITER", "COO_GITHUB_TOKEN",
        }
        if (not isinstance(forwarded, list) or len(forwarded) != len(set(forwarded)) or
                not all(isinstance(v, str) for v in forwarded) or
                not required_forwarded.issubset(forwarded) or
                (agent_id in REVIEWER_AGENT_BINDINGS and
                 set(forwarded) & forbidden_reviewer_forwarding)):
            raise RuntimeError("Agent role token not forwarded exclusively to own task")
        patch = {key: "****" for key in original}
        for variable, role in targets.items():
            if role == WRITER_ROLE or role not in grants:
                raise RuntimeError("Missing or prohibited agent grant")
            patch[variable] = _verified_agent_grant(role, grants[role])
        prepared[agent_id] = (original, patch, targets)
    touched = []
    try:
        for agent_id, (original, patch, targets) in prepared.items():
            touched.append(agent_id)  # Include uncertain/timed-out writes in rollback.
            _write_agent_environment(agent_id, patch)
            actual = _checked_agent_environment(agent_id)
            if any(actual.get(var) != grants[role]["token"]
                   for var, role in targets.items()):
                raise RuntimeError("Agent token readback mismatch")
            if any(actual.get(key) != value
                   for key, value in original.items() if key not in targets):
                raise RuntimeError("Unrelated agent env field changed")
    except Exception:
        incomplete = False
        for agent_id in reversed(touched):
            try:
                original = prepared[agent_id][0]
                _write_agent_environment(agent_id, original)
                if _checked_agent_environment(agent_id) != original:
                    incomplete = True
            except Exception:
                incomplete = True
        if incomplete:
            raise RuntimeError("Agent token rollback incomplete; stop admissions") from None
        raise RuntimeError("Agent token projection failed; original env restored") from None
    return len(prepared)



def _load_scoped_agent_grants():
    """Read root-owned single-repo role grants under the existing refresh lock."""
    import stat
    result = {}
    roles = {role for targets in _selected_agent_bindings().values() for role in targets.values()}
    for role in sorted(roles):
        fd = os.open(DEST / (role + ".json"), os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
        with os.fdopen(fd, "r", encoding="utf-8") as stream:
            st = os.fstat(stream.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or
                    st.st_gid != 0 or st.st_nlink != 1 or
                    stat.S_IMODE(st.st_mode) != 0o600):
                raise RuntimeError("Untrusted scoped agent grant file")
            try:
                grant = json.load(stream)
            except (TypeError, ValueError):
                raise RuntimeError("Scoped agent grant file invalid") from None
        _verified_agent_grant(role, grant)
        result[role] = grant
    return result



def _refresh_core(*, reader_only=False):
    if os.geteuid() != 0:
        raise RuntimeError("Root service account required")
    # Reject any untrusted directory or lock file before touching credentials.
    import stat
    def checked_directory(path):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or
                info.st_gid != 0 or stat.S_IMODE(info.st_mode) != 0o700):
                raise RuntimeError("Untrusted root-only token directory")
        finally:
            os.close(fd)

    checked_directory(DEST.parent)
    DEST.mkdir(mode=0o700, exist_ok=True)
    checked_directory(DEST)
    fd = os.open(DEST / ".refresh.lock",
                 os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or
        info.st_gid != 0 or info.st_nlink != 1 or
        stat.S_IMODE(info.st_mode) != 0o600):
        os.close(fd)
        raise RuntimeError("Untrusted refresh lock file")
    with os.fdopen(fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if reader_only:
            return refresh_bgh_reader()
        # The same refresh lock MUST cover mint, remote revoke, all local
        # projections, image-reader projection and every failure cleanup.
        # The independent writer projector obtains this same lock.
        writer_cleanup_attempted = False
        publisher_cleanup_attempted = False
        reviewer_cleanup_attempted = False
        reviewer_failure = False
        try:
            try:
                reviewer_enabled = _reviewer_rotation_enabled()
            except Exception:
                reviewer_failure = True
                reviewer_cleanup_attempted = True
                retire_independent_reviewer_grants()
                raise
            if not reviewer_enabled:
                reviewer_cleanup_attempted = True
                try:
                    retire_independent_reviewer_grants()
                except Exception:
                    reviewer_failure = True
                    raise
            else:
                try:
                    _verify_reviewer_identity_mode()
                except Exception:
                    reviewer_failure = True
                    reviewer_cleanup_attempted = True
                    retire_independent_reviewer_grants()
                    raise
            roles = selected_roles()
            summary = {}
            writer_blocked = False
            publisher_blocked = False
            if CHECK_PUBLISHER_ROLE not in roles:
                publisher_cleanup_attempted = True
                retire_check_publisher_grant()
            if WRITER_ROLE not in roles:
                # A failed revocation blocks all subsequent mints even if
                # the local copies were removed. Do not silently continue.
                writer_cleanup_attempted = True
                cleanup_failed_writer()
            for role in roles:
                try:
                    payload = mint(role)
                except Exception as error:
                    if role in INDEPENDENT_REVIEWER_ROLES:
                        reviewer_failure = True
                        raise
                    if role == CHECK_PUBLISHER_ROLE:
                        if isinstance(error, WriterGrantPostIssueError):
                            raise
                        # A missing App maximum permission is optional for
                        # ordinary rotation; retire only this publisher grant.
                        publisher_cleanup_attempted = True
                        retire_check_publisher_grant()
                        publisher_blocked = True
                        continue
                    # A provider-issued token whose identity or response could
                    # not be verified is NEVER an optional grant refusal.
                    if role != WRITER_ROLE or isinstance(error, WriterGrantPostIssueError):
                        raise
                    writer_cleanup_attempted = True
                    cleanup_failed_writer()
                    writer_blocked = True
                    continue
                try:
                    write_token(role, payload)
                except Exception as write_error:
                    if role in INDEPENDENT_REVIEWER_ROLES:
                        reviewer_failure = True
                    if role == CHECK_PUBLISHER_ROLE:
                        try:
                            revoke_new_writer_token(payload["token"])
                        except Exception as revoke_error:
                            raise RuntimeError(
                                "Check publisher persistence failed; token revocation unconfirmed") from revoke_error
                        raise RuntimeError(
                            "Check publisher persistence failed; new token revoked") from write_error
                    if role in (WRITER_ROLE, CHECK_PUBLISHER_ROLE, *INDEPENDENT_REVIEWER_ROLES):
                        # The new token may exist only in memory; revoking
                        # the prior on-disk role is not sufficient.
                        try:
                            revoke_new_writer_token(payload["token"])
                        except Exception as revoke_error:
                            raise WriterGrantPostIssueError(
                                "Scoped grant persistence failed; new token revocation unconfirmed") from revoke_error
                        raise WriterGrantPostIssueError(
                            "Scoped grant persistence failed; new token revoked") from write_error
                    raise
                summary[role] = payload["expires_at"]
            # Optional image-only application rotation shares this root lock.
            app_uuid = os.environ.get("GITHUB_OPS_IMAGE_APP_UUID", "")
            volume = os.environ.get("GITHUB_OPS_IMAGE_READER_VOLUME", "")
            if bool(app_uuid) != bool(volume):
                raise RuntimeError("Incomplete image-reader rotation configuration")
            if app_uuid:
                projection = subprocess.run(
                    [sys.executable, "/usr/local/libexec/github-ops-image-reader-project.py"],
                    capture_output=True, text=True, timeout=25, check=False)
                if projection.returncode != 0:
                    raise RuntimeError("Dedicated GitHub Ops image-reader projection failed")
            print(json.dumps({"refreshed": True, "roles": sorted(summary),
                              "writer_mint_enabled": WRITER_ROLE in roles,
                              "writer_ready": WRITER_ROLE in summary,
                              "writer_grant_blocked": writer_blocked,
                              "check_publisher_enabled": CHECK_PUBLISHER_ROLE in roles,
                              "check_publisher_ready": CHECK_PUBLISHER_ROLE in summary,
                              "check_publisher_grant_blocked": publisher_blocked,
                              "expiry": min(summary.values())}))
            return 0
        except Exception as refresh_error:
            cleanup_errors = []
            if not reviewer_cleanup_attempted:
                reviewer_cleanup_attempted = True
                try:
                    retire_independent_reviewer_grants()
                except Exception:
                    cleanup_errors.append("independent reviewers")
            if not reviewer_failure and not writer_cleanup_attempted:
                writer_cleanup_attempted = True
                try:
                    cleanup_failed_writer()
                except Exception:
                    cleanup_errors.append("writer")
            if not reviewer_failure and not publisher_cleanup_attempted:
                publisher_cleanup_attempted = True
                try:
                    retire_check_publisher_grant()
                except Exception:
                    cleanup_errors.append("check publisher")
            if cleanup_errors:
                raise RuntimeError(
                    "Credential cleanup incomplete after failed refresh: " +
                    ", ".join(cleanup_errors)) from refresh_error
            raise


def revoke_existing_writer_at_github():
    """Revoke the current installation writer grant before removing its files.

    Use an O_NOFOLLOW root-only reader; never send the token to logs or argv.
    """
    import stat
    import urllib.request
    path = DEST / f"{WRITER_ROLE}.json"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return False
    with os.fdopen(fd, "r", encoding="utf-8") as reader:
        st = os.fstat(reader.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_gid != 0
                or st.st_nlink != 1 or stat.S_IMODE(st.st_mode) != 0o600):
            raise RuntimeError("Untrusted writer grant for provider revocation")
        grant = json.load(reader)
    if (grant.get("role") != WRITER_ROLE or grant.get("app_id") != APP_ID
            or grant.get("installation_id") != INSTALLATION_ID
            or set(grant.get("repositories", [])) != set(REPOS)
            or grant.get("permissions") != ROLE_PERMISSIONS[WRITER_ROLE]):
        raise RuntimeError("Writer grant scope mismatch for provider revocation")
    token = grant.get("token")
    if not isinstance(token, str) or len(token) < 40 or any(ch.isspace() for ch in token):
        raise RuntimeError("Invalid writer grant token for provider revocation")
    return revoke_new_writer_token(token)


def cleanup_failed_writer():
    """On ANY full refresh error, retire the root role and both live copies.

    Each location is attempted even if provider revocation or another location fails.
    Never follow symlinks or suppress a failed cleanup as a successful refresh.
    """
    import runpy
    errors = []
    try:
        revoke_existing_writer_at_github()
    except Exception:
        errors.append("github")
    try:
        retire_writer_grant()
    except Exception:
        errors.append("role")
    try:
        projector = runpy.run_path(str(Path(__file__).resolve().parent /
                                       "github-ops-token-project.py"))
        for key in ("WRITER_TARGET", "WRITER_RUNTIME"):
            try:
                projector["retire_writer_target"](projector[key])
            except Exception:
                errors.append(key)
    except Exception:
        errors.append("projector")
    if errors:
        raise RuntimeError("Writer cleanup incomplete after failed refresh")


def main(*, reader_only=False):
    # The core owns the entire lifecycle lock, including error cleanup.
    # Never clean up after it releases that lock.
    return _refresh_core(reader_only=reader_only)


def run_cli(args):
    if args not in ([], ["--github-ops-reader-only"]):
        raise RuntimeError("Unknown refresh mode")
    return main(reader_only=bool(args))


if __name__ == "__main__":
    try:
        sys.exit(run_cli(sys.argv[1:]))
    except Exception as error:
        print(json.dumps({"refreshed": False, "error": str(error)[:160]}), file=sys.stderr)
        sys.exit(1)

