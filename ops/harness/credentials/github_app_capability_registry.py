#!/usr/bin/env python3
"""Validate the non-secret GitHub App capability inventory and readiness facts."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat

REGISTRY_PATH = Path(__file__).with_name("github-app-capability-registry.json")
REVIEWER_KEY_PATH = Path("/etc/multica-git-credential/reviewer-app-5774969.pem")
READBACK_MAX_AGE = timedelta(minutes=20)
REVIEWER_PERMISSIONS = {
    "contents": "read",
    "pull_requests": "write",
    "checks": "read",
    "metadata": "read",
}
REVIEWER_ROLES = {
    "github-ops-reviewer-harness": "jtrtdhrst/harness-zar-i-szlif",
    "github-ops-reviewer-product": "jtrtdhrst/zar-i-szlif",
}
SECRET_VALUE_KEYS = {
    "token", "access_token", "private_key", "privatekey", "secret_value",
    "pem", "jwt", "authorization",
}


def _contains_secret_value_key(value):
    if isinstance(value, dict):
        return any(key.lower() in SECRET_VALUE_KEYS or _contains_secret_value_key(child)
                   for key, child in value.items())
    if isinstance(value, list):
        return any(_contains_secret_value_key(child) for child in value)
    return False


def load_registry(path=REGISTRY_PATH):
    path = Path(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65536:
                raise RuntimeError("GitHub App capability registry file is untrusted")
            registry = json.loads(stream.read().decode("utf-8"))
    except (OSError, ValueError, TypeError):
        raise RuntimeError("GitHub App capability registry unavailable or invalid") from None
    if (not isinstance(registry, dict) or registry.get("schema_version") != 1 or
            registry.get("provider") != "github" or
            _contains_secret_value_key(registry)):
        raise RuntimeError("GitHub App capability registry schema rejected")
    applications = registry.get("applications")
    roles = registry.get("roles")
    if not isinstance(applications, dict) or not isinstance(roles, dict):
        raise RuntimeError("GitHub App capability registry schema rejected")
    app = applications.get("independent_reviewer")
    if (not isinstance(app, dict) or app.get("app_id") != 5774969 or
            app.get("slug") != "multica-zar-i-szlif" or
            app.get("owner") != "jtrtdhrst" or
            app.get("installation_id") != 182354529 or
            app.get("secret_reference") != "multica-backend:GITHUB_APP_PRIVATE_KEY" or
            app.get("consumer_binding") != str(REVIEWER_KEY_PATH) or
            app.get("expected_permissions") != REVIEWER_PERMISSIONS):
        raise RuntimeError("Reviewer App identity or capability inventory mismatch")
    if set(roles) != set(REVIEWER_ROLES):
        raise RuntimeError("Reviewer role inventory mismatch")
    for role, repository in REVIEWER_ROLES.items():
        record = roles[role]
        if (not isinstance(record, dict) or
                record.get("application") != "independent_reviewer" or
                record.get("repository") != repository or
                record.get("permissions") != REVIEWER_PERMISSIONS):
            raise RuntimeError("Reviewer role repository or permission inventory mismatch")
    return registry


def verify_rotator_contract(*, app_id, installation_id, owner, roles, permissions,
                            repositories, key_path, registry_path=REGISTRY_PATH):
    registry = load_registry(registry_path)
    app = registry["applications"]["independent_reviewer"]
    expected = {
        role: (repository, REVIEWER_PERMISSIONS)
        for role, repository in REVIEWER_ROLES.items()
    }
    actual = {
        role: (repositories[role][0], permissions[role])
        for role in REVIEWER_ROLES
        if role in repositories and role in permissions and len(repositories[role]) == 1
    }
    if (app_id != app["app_id"] or installation_id != app["installation_id"] or
            owner != app["owner"] or Path(key_path) != Path(app["consumer_binding"]) or
            actual != expected):
        raise RuntimeError("Reviewer rotator does not match capability registry")
    return registry


def inspect_key_binding(path=REVIEWER_KEY_PATH):
    """Inspect metadata only; never open or parse the private key."""
    try:
        parent = Path(path).parent.lstat()
        entry = Path(path).lstat()
    except FileNotFoundError:
        return "MISSING"
    except OSError:
        return "UNTRUSTED"
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0 or
            parent.st_gid != 0 or stat.S_IMODE(parent.st_mode) != 0o700 or
            not stat.S_ISREG(entry.st_mode) or entry.st_uid != 0 or
            entry.st_gid != 0 or entry.st_nlink != 1 or
            stat.S_IMODE(entry.st_mode) not in (0o400, 0o600)):
        return "UNTRUSTED"
    return "PRESENT"


def _parse_time(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError):
        return None


def classify_capability(provider_state, binding_state, provider_readback=None, now=None):
    """Classify only explicit sanitized evidence; unknown never means ready."""
    now = now or datetime.now(timezone.utc)
    if provider_state == "absent":
        return "ABSENT_PROVIDER_CREDENTIAL"
    if provider_state == "transient_failure":
        return "TRANSIENT_FAILURE"
    if provider_state != "configured":
        return "UNKNOWN"
    if isinstance(provider_readback, dict):
        if provider_readback.get("status") == "absent":
            return "ABSENT_PROVIDER_CREDENTIAL"
        if provider_readback.get("status") == "transient_failure":
            return "TRANSIENT_FAILURE"
    if binding_state == "MISSING":
        return "PRESENT_UNBOUND"
    if binding_state != "PRESENT":
        return "UNKNOWN"
    if not isinstance(provider_readback, dict):
        return "UNKNOWN"
    if provider_readback.get("status") in {"expired", "revoked"}:
        return "EXPIRED_OR_REVOKED"
    role = provider_readback.get("role")
    expected_repository = REVIEWER_ROLES.get(role)
    if (provider_readback.get("app_id") != 5774969 or
            provider_readback.get("app_slug") != "multica-zar-i-szlif" or
            provider_readback.get("installation_id") != 182354529 or
            provider_readback.get("installation_owner") != "jtrtdhrst" or
            provider_readback.get("permissions") != REVIEWER_PERMISSIONS or
            expected_repository is None or
            provider_readback.get("repositories") != [expected_repository]):
        return "WRONG_IDENTITY_OR_SCOPE"
    verified = _parse_time(provider_readback.get("last_verified_at"))
    expires = _parse_time(provider_readback.get("expires_at"))
    if verified is None or expires is None or verified > now + timedelta(minutes=1):
        return "UNKNOWN"
    if now - verified > READBACK_MAX_AGE:
        return "TRANSIENT_FAILURE"
    if expires <= now + timedelta(minutes=10):
        return "EXPIRED_OR_REVOKED"
    if provider_readback.get("status") != "verified":
        return "UNKNOWN"
    return "VERIFIED_READY"


def load_provider_readback(path):
    """Read only the sanitized provider metadata file; never read grant files."""
    path = Path(path)
    try:
        parent = path.parent.lstat()
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0 or
                parent.st_gid != 0 or stat.S_IMODE(parent.st_mode) != 0o700):
            return None
        raw_fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    except OSError:
        return None
    with os.fdopen(raw_fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or
                info.st_gid != 0 or info.st_nlink != 1 or
                stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 65536):
            return None
        try:
            data = json.loads(stream.read().decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None
    if (not isinstance(data, dict) or data.get("schema_version") != 1 or
            not isinstance(data.get("roles"), dict) or
            _contains_secret_value_key(data)):
        return None
    return data["roles"]


def capability_summary(registry_path=REGISTRY_PATH, key_path=REVIEWER_KEY_PATH,
                       provider_readback=None, now=None):
    registry = load_registry(registry_path)
    app = registry["applications"]["independent_reviewer"]
    binding = (inspect_key_binding(key_path)
               if Path(key_path) == Path(app["consumer_binding"])
               else "UNTRUSTED")
    # Owner reports are explicitly not substituted for a live provider readback.
    provider_state = "configured" if app["provider_credential_state"] == "configured_reported" else "unknown"
    readback = provider_readback
    classification = classify_capability(provider_state, binding, readback, now)
    return {
        "provider": registry["provider"],
        "app_id": app["app_id"],
        "slug": app["slug"],
        "installation_id": app["installation_id"],
        "installation_id_evidence": app["installation_id_evidence"],
        "consumer_binding": binding,
        "provider_readback": "VERIFIED" if classification == "VERIFIED_READY" else "NOT_VERIFIED",
        "classification": classification,
        "reviewer_fallback_compatible": registry["native_managed_bot"]["reviewer_fallback_compatible"],
    }
