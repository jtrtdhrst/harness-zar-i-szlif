#!/usr/bin/env python3
"""Mint role-scoped GitHub App tokens and project them through native agents.

The writer App key stays in Coolify. The independent reviewer App uses a
separate root-only key file, never forwarded to an agent. Tokens are written
root-only under roles/ and served by the credential broker.
"""
import base64
import datetime
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import urllib.request
from github_app_capability_registry import verify_rotator_contract
from github_app_capability_registry import classify_capability

APP_ID = 5398752
INSTALLATION_ID = 173456397
REVIEWER_APP_ID = 5774969
REVIEWER_INSTALLATION_ID = 182354529
REVIEWER_APP_OWNER = "jtrtdhrst"
# Owner-provisioned root-only consumer binding; never copy or disclose key bytes.
REVIEWER_APP_PRIVATE_KEY = Path(
    "/etc/multica-git-credential/reviewer-app-5774969.pem")
OPENSSL = "/usr/bin/openssl"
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
COO_RELEASE_APPROVAL_ROLES = {
    "coo-release-approval-harness": (REPOS[0], REPO_NAMES[0]),
    "coo-release-approval-product": (REPOS[1], REPO_NAMES[1]),
}
COO_RELEASE_APPROVAL_PERMISSIONS = {
    "statuses": "write", "contents": "read", "metadata": "read",
}
for _role, (_repo, _name) in INDEPENDENT_REVIEWER_ROLES.items():
    ROLE_PERMISSIONS[_role] = {
        "contents": "read", "pull_requests": "write",
        "checks": "read", "metadata": "read",
    }
    ROLE_REPOS[_role] = (_repo,)
    ROLE_REPO_NAMES[_role] = (_name,)
for _role, (_repo, _name) in COO_RELEASE_APPROVAL_ROLES.items():
    ROLE_PERMISSIONS[_role] = dict(COO_RELEASE_APPROVAL_PERMISSIONS)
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
# Separate repository-scoped Harness writer for the same MCP Engineer.
ROLE_PERMISSIONS["implementer-mcp-harness"] = {
    "contents": "write", "pull_requests": "write",
    "checks": "read", "metadata": "read",
}
ROLE_REPOS["implementer-mcp-harness"] = (REPOS[0],)
ROLE_REPO_NAMES["implementer-mcp-harness"] = (REPO_NAMES[0],)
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
COO_RELEASE_APPROVAL_OPT_IN = "COO_RELEASE_APPROVAL_MINT_ENABLED"
COO_RELEASE_APPROVAL_AGENT_ID = "774ab8a9-4e60-42a1-af03-c1c09860c15f"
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
# Prevent reviewer tasks from consulting inherited Git helpers or SSH.
# GH_TOKEN is the intended separately checked, role-scoped API credential.
REVIEWER_GIT_ISOLATION_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_COUNT": "3",
    "GIT_CONFIG_KEY_0": "credential.helper",
    "GIT_CONFIG_VALUE_0": "",
    "GIT_CONFIG_KEY_1": "core.askPass",
    "GIT_CONFIG_VALUE_1": "/usr/bin/false",
    "GIT_CONFIG_KEY_2": "credential.interactive",
    "GIT_CONFIG_VALUE_2": "false",
    "GIT_CONFIG_PARAMETERS": "",
    "GIT_ASKPASS": "/usr/bin/false",
    "SSH_ASKPASS": "/usr/bin/false",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ALLOW_PROTOCOL": "https",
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
    coo_approval_enabled = _coo_release_approval_rotation_enabled()
    if reviewer_enabled:
        _verify_reviewer_workspace_git_identity()
    return [role for role in ROLE_PERMISSIONS
            if (role != WRITER_ROLE or enabled == "true")
            and (role != CHECK_PUBLISHER_ROLE or publisher_enabled == "true")
            and (role not in INDEPENDENT_REVIEWER_ROLES or reviewer_enabled)
            and (role not in COO_RELEASE_APPROVAL_ROLES or coo_approval_enabled)]


def _reviewer_rotation_enabled():
    enabled = os.environ.get(REVIEWER_OPT_IN, "false")
    if enabled not in ("true", "false"):
        raise RuntimeError("Invalid independent reviewer mint gate")
    return enabled == "true"


def _coo_release_approval_rotation_enabled():
    enabled = os.environ.get(COO_RELEASE_APPROVAL_OPT_IN, "false")
    if enabled not in ("true", "false"):
        raise RuntimeError("Invalid COO release approval mint gate")
    return enabled == "true"


def _verify_reviewer_identity_mode():
    if _reviewer_rotation_enabled() and (
            REVIEWER_APP_ID == APP_ID or
            REVIEWER_INSTALLATION_ID == INSTALLATION_ID or
            os.environ.get(REVIEWER_IDENTITY_MODE) != "runtime"):
        raise RuntimeError("Independent reviewer issuer or isolated runtime identity not verified")
    return True


def _verify_reviewer_workspace_git_identity():
    """Require the configured Managed Bot mode; validate task isolation below."""
    workspace = _native_agent_cli("workspace", "get", AGENT_WORKSPACE_ID)
    settings = workspace.get("settings") if isinstance(workspace, dict) else None
    if (not isinstance(workspace, dict) or workspace.get("id") != AGENT_WORKSPACE_ID or
            not isinstance(settings, dict) or
            settings.get("agent_git_identity_mode") != "bot"):
        raise RuntimeError("Reviewer workspace Git identity mode is not Managed Bot")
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
    with _github_api_opener().open(request, timeout=10) as response:
        if response.status != 204:
            raise RuntimeError("Writer provider revocation unconfirmed")
    return True


def _issuer_for_role(role):
    if role in INDEPENDENT_REVIEWER_ROLES:
        verify_rotator_contract(
            app_id=REVIEWER_APP_ID,
            installation_id=REVIEWER_INSTALLATION_ID,
            owner=REVIEWER_APP_OWNER,
            roles=INDEPENDENT_REVIEWER_ROLES,
            permissions=ROLE_PERMISSIONS,
            repositories=ROLE_REPOS,
            key_path=REVIEWER_APP_PRIVATE_KEY,
        )
        return REVIEWER_APP_ID, REVIEWER_INSTALLATION_ID
    if role in COO_RELEASE_APPROVAL_ROLES:
        # Keep the independent reviewer registry contract unchanged while
        # binding this separate role family to the same verified App/key.
        verify_rotator_contract(
            app_id=REVIEWER_APP_ID,
            installation_id=REVIEWER_INSTALLATION_ID,
            owner=REVIEWER_APP_OWNER,
            roles=INDEPENDENT_REVIEWER_ROLES,
            permissions=ROLE_PERMISSIONS,
            repositories=ROLE_REPOS,
            key_path=REVIEWER_APP_PRIVATE_KEY,
        )
        return REVIEWER_APP_ID, REVIEWER_INSTALLATION_ID
    return APP_ID, INSTALLATION_ID


def _open_reviewer_app_private_key():
    """Open only the separately provisioned root-owned reviewer App key."""
    if os.geteuid() != 0:
        raise RuntimeError("Independent reviewer App private key requires root")
    path = REVIEWER_APP_PRIVATE_KEY
    try:
        parent = os.lstat(path.parent)
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0 or
                parent.st_gid != 0 or parent.st_mode & 0o022):
            raise RuntimeError("Independent reviewer App private key directory is unsafe")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        raise RuntimeError("Independent reviewer App private key unavailable or unsafe") from None
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or
                info.st_gid != 0 or info.st_nlink != 1 or
                stat.S_IMODE(info.st_mode) not in (0o400, 0o600)):
            raise RuntimeError("Independent reviewer App private key is unsafe")
        return fd
    except Exception:
        os.close(fd)
        raise


def _b64url(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _github_app_jwt(now=None):
    """Sign a short-lived App JWT without exposing key bytes in argv or logs."""
    now = int(datetime.datetime.now(datetime.timezone.utc).timestamp()) if now is None else int(now)
    header = _b64url(json.dumps(
        {"alg": "RS256", "typ": "JWT"}, separators=(",", ":"), sort_keys=True
    ).encode())
    payload = _b64url(json.dumps(
        {"exp": now + 480, "iat": now - 30, "iss": str(REVIEWER_APP_ID)},
        separators=(",", ":"), sort_keys=True
    ).encode())
    signing_input = f"{header}.{payload}".encode("ascii")
    fd = _open_reviewer_app_private_key()
    try:
        try:
            result = subprocess.run(
                [OPENSSL, "dgst", "-sha256", "-sign", f"/proc/self/fd/{fd}"],
                input=signing_input, capture_output=True, timeout=10, check=False,
                pass_fds=(fd,),
            )
        except Exception:
            raise RuntimeError("Independent reviewer App JWT signing failed") from None
    finally:
        os.close(fd)
    if result.returncode != 0 or not result.stdout:
        raise RuntimeError("Independent reviewer App JWT signing failed")
    return f"{header}.{payload}.{_b64url(result.stdout)}"


class _RejectGitHubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def _github_api_opener():
    """Use direct TLS to GitHub and reject all credential-bearing redirects."""
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _RejectGitHubRedirect())


def _github_app_request(method, path, jwt, body=None):
    """Call the fixed GitHub API host without following credential redirects."""
    from urllib import error as urlerror
    from urllib import request as urlrequest

    if not path.startswith("/app") or method not in ("GET", "POST"):
        raise RuntimeError("Invalid independent reviewer provider request")
    data = None if body is None else json.dumps(body, separators=(",", ":")).encode()
    request = urlrequest.Request(
        "https://api.github.com" + path, data=data,
        headers={"Authorization": "Bearer " + jwt,
                 "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "multica-independent-reviewer-issuer",
                 **({"Content-Type": "application/json"} if data is not None else {})},
        method=method,
    )
    opener = _github_api_opener()
    try:
        try:
            with opener.open(request, timeout=15) as response:
                status, raw = response.status, response.read(1_048_577)
        except urlerror.HTTPError as error:
            status, raw = error.code, error.read(1_048_577)
    except Exception:
        raise RuntimeError("Independent reviewer provider request failed") from None
    if len(raw) > 1_048_576:
        raise RuntimeError("Independent reviewer provider response too large")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError("Independent reviewer provider response invalid") from None
    if not isinstance(payload, dict):
        raise RuntimeError("Independent reviewer provider response invalid")
    return status, payload


def _mint_reviewer_grant(role):
    """Mint the exact single-repository reviewer grant with the separate App."""
    app_id, installation_id = _issuer_for_role(role)
    jwt = _github_app_jwt()
    status, app = _github_app_request("GET", "/app", jwt)
    if (status != 200 or app.get("id") != app_id or
            app.get("slug") != "multica-zar-i-szlif"):
        raise RuntimeError("Independent reviewer App identity verification failed")
    path = f"/app/installations/{installation_id}"
    status, installation = _github_app_request("GET", path, jwt)
    if (status != 200 or installation.get("id") != installation_id or
            installation.get("app_id") != app_id or
            not isinstance(installation.get("account"), dict) or
            installation["account"].get("login") != REVIEWER_APP_OWNER):
        raise RuntimeError("Independent reviewer installation identity verification failed")
    installed_permissions = installation.get("permissions")
    requested_permissions = ROLE_PERMISSIONS[role]
    if not isinstance(installed_permissions, dict) or any(
            (installed_permissions.get(name) != "write" if level == "write"
             else installed_permissions.get(name) not in ("read", "write"))
            for name, level in requested_permissions.items()):
        raise RuntimeError("Independent reviewer installation permissions are insufficient")
    repo_names = ROLE_REPO_NAMES[role]
    body = {"repositories": list(repo_names), "permissions": requested_permissions}
    try:
        status, grant = _github_app_request(
            "POST", path + "/access_tokens", jwt, body=body)
    except Exception as error:
        raise WriterGrantPostIssueError(
            "Independent reviewer token issuance status unknown") from error
    if status != 201:
        raise WriterGrantPostIssueError(
            "Independent reviewer token issuance not confirmed")
    repositories = grant.get("repositories")
    if isinstance(repositories, list):
        repositories = [repo.get("full_name") if isinstance(repo, dict) else None
                        for repo in repositories]
    else:
        repositories = None
    return {
        "status": status,
        "app_id": app_id,
        "installation_id": installation_id,
        "token": grant.get("token"),
        "expires_at": grant.get("expires_at"),
        "permissions": grant.get("permissions"),
        "repositories": repositories,
        "provider_readback": {
            "status": "verified",
            "role": role,
            "provider": "github",
            "app_id": app_id,
            "app_slug": app.get("slug"),
            "installation_id": installation_id,
            "installation_owner": installation["account"]["login"],
            "repositories": repositories,
            "permissions": grant.get("permissions"),
            "last_verified_at": datetime.datetime.now(
                datetime.timezone.utc).isoformat(),
            "expires_at": grant.get("expires_at"),
        },
    }


def mint(role):
    if role in INDEPENDENT_REVIEWER_ROLES:
        if not _reviewer_rotation_enabled():
            raise RuntimeError("Independent reviewer mint gate is disabled")
        _verify_reviewer_identity_mode()
        _verify_reviewer_workspace_git_identity()
    if role in COO_RELEASE_APPROVAL_ROLES and not _coo_release_approval_rotation_enabled():
        raise RuntimeError("COO release approval mint gate is disabled")
    if role in COO_RELEASE_APPROVAL_ROLES:
        _verify_reviewer_workspace_git_identity()
    app_id, installation_id = _issuer_for_role(role)
    critical = role in (WRITER_ROLE, CHECK_PUBLISHER_ROLE,
                        *INDEPENDENT_REVIEWER_ROLES, *COO_RELEASE_APPROVAL_ROLES)
    permissions = ROLE_PERMISSIONS[role]
    expected_repos = ROLE_REPOS.get(role, REPOS)
    if role in (*INDEPENDENT_REVIEWER_ROLES, *COO_RELEASE_APPROVAL_ROLES):
        grant = _mint_reviewer_grant(role)
    else:
        names = ROLE_REPO_NAMES.get(role, REPO_NAMES)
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
        **({"provider_readback": grant["provider_readback"]}
           if role in (*INDEPENDENT_REVIEWER_ROLES, *COO_RELEASE_APPROVAL_ROLES) else {}),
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


def _load_capability_readback():
    path = DEST / "capability-readback.json"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return {"schema_version": 1, "roles": {}}
    with os.fdopen(fd, "r", encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or
                info.st_gid != 0 or info.st_nlink != 1 or
                stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 65536):
            raise RuntimeError("Untrusted capability readback file")
        try:
            data = json.load(stream)
        except (ValueError, TypeError):
            raise RuntimeError("Invalid capability readback file") from None
    if (not isinstance(data, dict) or data.get("schema_version") != 1 or
            not isinstance(data.get("roles"), dict) or
            any(role not in INDEPENDENT_REVIEWER_ROLES
                for role in data["roles"])):
        raise RuntimeError("Invalid capability readback schema")
    return data


def _write_capability_readback(data):
    path = DEST / "capability-readback.json"
    out_fd, tempname = tempfile.mkstemp(prefix=".capability-readback-", dir=DEST)
    try:
        os.fchown(out_fd, 0, 0)
        os.fchmod(out_fd, 0o600)
        with os.fdopen(out_fd, "w", encoding="utf-8") as out:
            json.dump(data, out, separators=(",", ":"))
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(tempname, path)
    finally:
        if os.path.exists(tempname):
            os.unlink(tempname)


def write_capability_readback(role, evidence):
    """Persist sanitized provider scope/expiry only; never copy the token."""
    if (role not in INDEPENDENT_REVIEWER_ROLES or
            classify_capability("configured", "PRESENT", evidence) != "VERIFIED_READY"):
        raise RuntimeError("Reviewer provider readback does not match registered scope")
    data = _load_capability_readback()
    data["roles"][role] = evidence
    _write_capability_readback(data)


def mark_capability_readback(role, status):
    if role not in INDEPENDENT_REVIEWER_ROLES or status not in ("expired", "revoked"):
        raise RuntimeError("Invalid reviewer capability retirement state")
    data = _load_capability_readback()
    evidence = data["roles"].get(role)
    if evidence is None:
        return False
    if not isinstance(evidence, dict):
        raise RuntimeError("Invalid reviewer capability readback role")
    evidence = dict(evidence)
    evidence.update({"status": status, "updated_at":
                     datetime.datetime.now(datetime.timezone.utc).isoformat()})
    data["roles"][role] = evidence
    _write_capability_readback(data)
    return True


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
        mark_capability_readback(role, "revoked" if expiry > now else "expired")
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


def retire_coo_release_approval_grants():
    """Revoke and remove only the two exact-repository COO status grants."""
    import stat
    retired = 0
    now = datetime.datetime.now(datetime.timezone.utc)
    for role in COO_RELEASE_APPROVAL_ROLES:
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
                raise RuntimeError("Untrusted COO release approval grant file")
            try:
                grant = json.load(stream)
            except (TypeError, ValueError):
                raise RuntimeError("COO release approval grant file invalid") from None
        app_id, installation_id = _issuer_for_role(role)
        if (grant.get("role") != role or grant.get("app_id") != app_id or
                grant.get("installation_id") != installation_id or
                grant.get("repositories") != sorted(ROLE_REPOS[role]) or
                grant.get("permissions") != ROLE_PERMISSIONS[role]):
            raise RuntimeError("COO release approval grant scope mismatch during retirement")
        try:
            expiry = datetime.datetime.fromisoformat(
                grant["expires_at"].replace("Z", "+00:00"))
        except (KeyError, AttributeError, TypeError, ValueError):
            raise RuntimeError("COO release approval grant expiry invalid during retirement") from None
        if expiry > now:
            revoke_new_writer_token(grant.get("token"))
        os.unlink(target)
        retired += 1
    return retired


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
AGENT_BINDINGS = {
    "c1c8b457-e602-4eda-8ac7-67b994348878": {"GH_TOKEN": "implementer-harness"},
    "3ae3fe95-5120-4053-8ab5-345f94b3a6e1": {"GH_TOKEN": "implementer-product"},
    "25699638-4a0f-4a0d-acdb-01aad0a27ba6": {
        "GH_TOKEN": "implementer-mcp-product",
        "GH_TOKEN_HARNESS": "implementer-mcp-harness",
    },
    "774ab8a9-4e60-42a1-af03-c1c09860c15f": {"GH_TOKEN": "release"},
}
COO_RELEASE_APPROVAL_BINDINGS = {
    COO_RELEASE_APPROVAL_AGENT_ID: {
        "COO_RELEASE_APPROVAL_TOKEN_HARNESS": "coo-release-approval-harness",
        "COO_RELEASE_APPROVAL_TOKEN_PRODUCT": "coo-release-approval-product",
    },
}
def _selected_agent_bindings():
    # No role escalation by environment variable or operator misconfiguration.
    bindings = dict(AGENT_BINDINGS)
    _verify_reviewer_identity_mode()
    if _coo_release_approval_rotation_enabled():
        _verify_reviewer_workspace_git_identity()
        for agent_id, targets in COO_RELEASE_APPROVAL_BINDINGS.items():
            bindings[agent_id] = {**bindings.get(agent_id, {}), **targets}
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


def _expected_agent_runtime_id():
    """Resolve the shared selected-agent runtime from native workspace state."""
    runtime_ids = set()
    for agent_id in _selected_agent_bindings():
        agent = _native_agent_cli("agent", "get", agent_id)
        if not isinstance(agent, dict):
            raise RuntimeError("Agent identity/workspace/runtime mismatch")
        runtime_id = agent.get("runtime_id")
        if (agent.get("id") != agent_id or
                agent.get("workspace_id") != AGENT_WORKSPACE_ID or
                agent.get("owner_id") != AGENT_OWNER_ID or
                agent.get("runtime_bound") is not True or
                agent.get("runtime_mode") != "local" or
                agent.get("runtime_config") != {} or
                agent.get("permission_mode") != "private" or
                not isinstance(runtime_id, str) or not runtime_id):
            raise RuntimeError("Agent identity/workspace/runtime mismatch")
        runtime_ids.add(runtime_id)
    if len(runtime_ids) != 1:
        raise RuntimeError("Selected agents disagree on native runtime identity")
    expected_runtime_id = next(iter(runtime_ids))
    answer = _native_agent_cli("runtime", "list")
    records = answer if isinstance(answer, list) else answer.get("runtimes")
    if not isinstance(records, list):
        raise RuntimeError("Native runtime inventory invalid")
    matches = [runtime for runtime in records
               if isinstance(runtime, dict) and runtime.get("id") == expected_runtime_id and
               runtime.get("workspace_id") == AGENT_WORKSPACE_ID and
               runtime.get("owner_id") == AGENT_OWNER_ID and
               runtime.get("provider") in ("codex", "opencode") and
               runtime.get("runtime_mode") == "local" and
               runtime.get("status") == "online"]
    if len(matches) != 1:
        raise RuntimeError("Selected native runtime is absent or untrusted")
    return expected_runtime_id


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


def _checked_agent_environment(agent_id, expected_runtime_id=None):
    if agent_id not in _selected_agent_bindings():
        raise RuntimeError("Unbound agent")
    if expected_runtime_id is None:
        expected_runtime_id = _expected_agent_runtime_id()
    agent = _native_agent_cli("agent", "get", agent_id)
    if (agent.get("id") != agent_id or agent.get("workspace_id") != AGENT_WORKSPACE_ID or
            agent.get("owner_id") != AGENT_OWNER_ID or
            agent.get("runtime_id") != expected_runtime_id or
            agent.get("runtime_bound") is not True or
            agent.get("runtime_mode") != "local" or
            agent.get("runtime_config") != {} or
            agent.get("permission_mode") != "private"):
        raise RuntimeError("Agent identity/workspace/runtime mismatch")
    answer = _native_agent_cli("agent", "env", "get", agent_id, "--show-values")
    values = answer.get("custom_env")
    if not isinstance(values, dict) or any(
            not isinstance(k, str) or not isinstance(v, str) or v == "****"
            for k, v in values.items()):
        raise RuntimeError("Agent env readback invalid/redacted")
    # Codex receives custom_env directly. Reject alternate credentials even
    # when no legacy terminal forwarding list exists. Rotate existing slots only.
    expected = {
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
    }
    if agent_id in REVIEWER_AGENT_BINDINGS:
        _verify_reviewer_identity_mode()
        expected.update(REVIEWER_GIT_ISOLATION_ENV)
        expected[REVIEWER_IDENTITY_MODE] = "runtime"
    # Only the explicitly bound MCP Engineer may hold a second GitHub slot.
    allowed_github_tokens = {"GH_TOKEN"}
    if AGENT_BINDINGS.get(agent_id, {}).get("GH_TOKEN_HARNESS") == "implementer-mcp-harness":
        allowed_github_tokens.add("GH_TOKEN_HARNESS")
    if (not values.get("GH_TOKEN") or
            values.get("GH_CONFIG_DIR") not in (".gh", f"/tmp/multica-gh-{agent_id}") or
            any(values.get(k) != v for k, v in expected.items()) or
            any(v and k not in allowed_github_tokens and "TOKEN" in k and
                ("GITHUB" in k or "GH_" in k) for k, v in values.items())):
        raise RuntimeError("Agent token precedence/isolation not proven")
    return values


def _write_agent_environment(agent_id, values):
    _native_agent_cli("agent", "env", "set", agent_id, "--custom-env-stdin",
                      stdin_json=values)


def project_scoped_agent_grants(grants):
    """Native secret-stdin rotation under existing root lock; rollback on failure."""
    if os.geteuid() != 0:
        raise RuntimeError("Agent projection requires root service")
    if _reviewer_rotation_enabled():
        _verify_reviewer_workspace_git_identity()
    expected_runtime_id = _expected_agent_runtime_id()
    prepared = {}
    for agent_id, targets in _selected_agent_bindings().items():
        original = _checked_agent_environment(agent_id, expected_runtime_id)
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
            actual = _checked_agent_environment(agent_id, expected_runtime_id)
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
                if _checked_agent_environment(agent_id, expected_runtime_id) != original:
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
        coo_approval_cleanup_attempted = False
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
            coo_approval_enabled = _coo_release_approval_rotation_enabled()
            if not coo_approval_enabled:
                coo_approval_cleanup_attempted = True
                retire_coo_release_approval_grants()
            roles = selected_roles()
            summary = {}
            writer_blocked = False
            publisher_blocked = False
            coo_approval_blocked = False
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
                    if role in COO_RELEASE_APPROVAL_ROLES:
                        coo_approval_blocked = True
                        coo_approval_cleanup_attempted = True
                        retire_coo_release_approval_grants()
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
                persisted = False
                try:
                    write_token(role, payload)
                    persisted = True
                    if role in INDEPENDENT_REVIEWER_ROLES:
                        write_capability_readback(role, payload["provider_readback"])
                except Exception as write_error:
                    if role in INDEPENDENT_REVIEWER_ROLES:
                        reviewer_failure = True
                    if role in COO_RELEASE_APPROVAL_ROLES:
                        coo_approval_cleanup_attempted = True
                    if role == CHECK_PUBLISHER_ROLE:
                        try:
                            revoke_new_writer_token(payload["token"])
                        except Exception as revoke_error:
                            raise RuntimeError(
                                "Check publisher persistence failed; token revocation unconfirmed") from revoke_error
                        raise RuntimeError(
                            "Check publisher persistence failed; new token revoked") from write_error
                    if role in (WRITER_ROLE, CHECK_PUBLISHER_ROLE,
                                *INDEPENDENT_REVIEWER_ROLES, *COO_RELEASE_APPROVAL_ROLES):
                        if role in (*INDEPENDENT_REVIEWER_ROLES,
                                    *COO_RELEASE_APPROVAL_ROLES) and persisted:
                            raise WriterGrantPostIssueError(
                                "Reviewer grant persisted; cleanup will revoke it") from write_error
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
                              "coo_release_approval_enabled": coo_approval_enabled,
                              "coo_release_approval_ready": any(
                                  role in summary for role in COO_RELEASE_APPROVAL_ROLES),
                              "coo_release_approval_grant_blocked": coo_approval_blocked,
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
            if not coo_approval_cleanup_attempted:
                coo_approval_cleanup_attempted = True
                try:
                    retire_coo_release_approval_grants()
                except Exception:
                    cleanup_errors.append("COO release approval")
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

