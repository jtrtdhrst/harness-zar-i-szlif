"""Contract regression for the native Git-backed Opik MCP Compose source.

Source-only: no Coolify call, no credential and no deployment. It validates the
Compose shape, the preserved Cloudflare Access/JWT origin boundary, candidate
network isolation, Python-only health checks, exact native workflow path
selection and the held image-based rollback identity.

Run from the repository root:

    python3 -m unittest discover -s mcp/opik-mcp/tests -p 'test_native_compose.py' -v

The Docker-backed proxy/auth integration also needs a Docker daemon:

    OPIK_MCP_DOCKER_TESTS=1 python3 -m unittest discover -s mcp/opik-mcp/tests -p 'test_native_compose.py' -v
"""
import difflib
import fnmatch
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import yaml

SERVICE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVICE_ROOT.parents[1]
COMPOSE = SERVICE_ROOT / "compose.native.yml"
PROXY_DOCKERFILE = SERVICE_ROOT / "proxy" / "Dockerfile"
PROXY_PRODUCTION = SERVICE_ROOT / "proxy" / "mcp-proxy.conf"
PROXY_CANDIDATE = SERVICE_ROOT / "proxy" / "mcp-proxy.candidate.conf"
BACKEND_DOCKERFILE = SERVICE_ROOT / "backend" / "Dockerfile"
GUARD_DOCKERFILE = SERVICE_ROOT / "access-guard" / "Dockerfile"
RELEASE_CONTRACT = SERVICE_ROOT / "release-contract.json"
MIGRATION_REGISTRY = REPO_ROOT / "ops" / "compose-migration-candidates.json"

PRODUCTION_UUID = "egasedqaofxnzcqppuxi805h"
# Live Compose service names of the held image-based definition. Docker Compose
# registers each of them as a network alias, so a candidate must never reuse one.
PRODUCTION_SERVICES = {"proxy", "opik-mcp", "access-guard", "mcp"}
CANDIDATE_SERVICES = {"proxy-candidate", "opik-mcp-candidate", "access-guard-candidate"}

SECRET = re.compile(
    r"ghp_|github_pat_|xox[baprs]-|-----BEGIN [A-Z ]*PRIVATE KEY"
    r"|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}")
HEX_AUDIENCE = re.compile(r"\b[0-9a-f]{64}\b")
VARIABLE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)(:?[?-][^}]*)?\}")
REQUIRED_VARIABLE = re.compile(r"\$\{([A-Z][A-Z0-9_]*):\?")


def read(path):
    return path.read_text(encoding="utf-8")


def compose_document(text=None):
    return yaml.safe_load(text if text is not None else read(COMPOSE))


def services(data):
    return data["services"]


def service_networks(service):
    """Normalize a Compose service network declaration to {name: aliases}."""
    networks = service.get("networks") or {}
    if isinstance(networks, list):
        return {name: [] for name in networks}
    result = {}
    for name, config in networks.items():
        aliases = (config or {}).get("aliases") or []
        result[name] = aliases
    return result


def validate_build_source(data):
    """Every component builds from this repository; no prebuilt image is used."""
    for name, service in services(data).items():
        assert "image" not in service, f"{name}: prebuilt image reintroduced"
        build = service.get("build")
        assert isinstance(build, dict), f"{name}: native build context missing"
        context = (SERVICE_ROOT / build["context"]).resolve()
        assert context.is_dir() and context.is_relative_to(SERVICE_ROOT.resolve()), \
            f"{name}: build context outside the service root"
        dockerfile = (context / build["dockerfile"]).resolve()
        assert dockerfile.is_file() and dockerfile.is_relative_to(context), \
            f"{name}: Dockerfile outside its build context"


def validate_isolation(text, data):
    """No production network identity is claimed by default."""
    for name, service in services(data).items():
        assert name not in PRODUCTION_SERVICES, \
            f"candidate reuses production service name {name}"
        assert "container_name" not in service, \
            f"{name}: fixed container name can claim a production identity"
        for port in service.get("ports") or []:
            assert str(port).startswith("127.0.0.1:"), \
                f"{name}: port is not loopback-only: {port}"
    seen_defaults = []
    for name, service in services(data).items():
        for network, aliases in service_networks(service).items():
            for alias in aliases:
                match = re.fullmatch(r"\$\{([A-Z][A-Z0-9_]*):-([a-z0-9-]+)\}", alias)
                assert match, f"{name}: alias is not configurable: {alias}"
                default = match.group(2)
                seen_defaults.append(default)
                assert default not in PRODUCTION_SERVICES, \
                    f"{name}: default alias reuses production name {default}"
                assert PRODUCTION_UUID not in default, \
                    f"{name}: default alias reuses the production identity"
    assert "opik-mcp-proxy-candidate" in seen_defaults, "candidate proxy alias missing"
    networks = data["networks"]
    assert networks["edge"]["name"].endswith("coolify}"), "edge must default to coolify"
    assert "coolify" not in networks["internal"]["name"], \
        "internal origin network must not reuse the shared edge network"


def validate_no_secrets(text):
    assert SECRET.search(text) is None, "credential literal in Compose"
    assert HEX_AUDIENCE.search(text) is None, "Access audience literal in Compose"
    for key in ("CF_ACCESS_ISSUER", "CF_ACCESS_AUD"):
        match = re.search(rf"{key}: '(\$\{{[A-Z_]+:\?[^}}]+\}})'", text)
        assert match, f"{key}: must be a required runtime reference"


def validate_healthchecks(data):
    checks = {name: " ".join(str(part) for part in service["healthcheck"]["test"])
              for name, service in services(data).items()}
    for name in ("opik-mcp-candidate", "access-guard-candidate"):
        check = checks[name]
        assert "python" in check, f"{name}: Python health check missing"
        assert "curl" not in check and "wget" not in check, \
            f"{name}: Python image health check depends on curl/wget"
    assert "/health'" in checks["opik-mcp-candidate"], "backend liveness endpoint missing"
    assert "/healthz" in checks["access-guard-candidate"], "guard health endpoint missing"
    assert "nc -z 127.0.0.1 8080" in checks["proxy-candidate"], "proxy port probe missing"


def validate_proxy_configuration(production, candidate):
    """The candidate may rename only the two in-stack upstreams."""
    diff = [line for line in difflib.unified_diff(
        production.splitlines(), candidate.splitlines(), lineterm="", n=0)
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))]
    assert diff == [
        "-    proxy_pass http://access-guard:8088/verify;",
        "+    proxy_pass http://access-guard-candidate:8088/verify;",
        "-    proxy_pass http://opik-mcp:8080;",
        "+    proxy_pass http://opik-mcp-candidate:8080;",
    ], f"proxy restrictions changed: {diff}"
    for required in (
        "internal;",
        "auth_request /__access_verify;",
        "allow 172.19.0.0/16;",
        "allow 127.0.0.1;",
        "deny all;",
        'proxy_set_header Authorization "Bearer local-public";',
        'proxy_set_header Cf-Access-Jwt-Assertion "";',
        'proxy_set_header Cf-Access-Authenticated-User-Email "";',
        'proxy_set_header Cookie "";',
    ):
        assert required in candidate, f"proxy restriction lost: {required}"
    assert candidate.count("auth_request") == 1
    assert "allow all" not in candidate and "auth_basic off" not in candidate
    assert "proxy_pass http://opik-mcp-candidate:8080;" in candidate


def validate_dockerfiles(backend, guard, proxy):
    for name, text in (("backend", backend), ("guard", guard), ("proxy", proxy)):
        assert not re.search(r"(?im)^\s*(?:ADD|COPY)\s+[^\n]*\.\./", text), \
            f"{name}: copy escapes the build context"
    assert "USER 10001" in backend, "backend must stay non-root"
    assert "USER 10001" in guard, "guard must stay non-root"
    assert "curl" not in guard and "wget" not in guard, "guard must not add curl/wget"
    assert "curl" not in backend and "wget" not in backend, "backend must not add curl/wget"
    assert PROXY_CANDIDATE.name in proxy, "proxy image must package the isolated config"


def required_environment(text):
    return sorted(set(REQUIRED_VARIABLE.findall(text)))


def synthetic_environment(text):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
           "HOME": os.environ.get("HOME", "/tmp")}
    for name, _operator in VARIABLE.findall(text):
        if name.endswith("_PORT"):
            value = "1234"
        elif name == "CF_ACCESS_ISSUER":
            value = "https://example.cloudflareaccess.com"
        elif name.endswith("_URL") or "URL" in name:
            value = "http://synthetic.invalid"
        else:
            value = "synthetic-ci-only"
        env.setdefault(name, value)
    return env


def docker_available():
    return shutil.which("docker") is not None


class NativeComposeContractTests(unittest.TestCase):
    """Static contract; no Docker daemon and no credential."""

    @classmethod
    def setUpClass(cls):
        cls.text = read(COMPOSE)
        cls.data = compose_document(cls.text)
        cls.production_proxy = read(PROXY_PRODUCTION)
        cls.candidate_proxy = read(PROXY_CANDIDATE)

    def test_exact_owned_components_only(self):
        self.assertEqual(set(services(self.data)), CANDIDATE_SERVICES)
        self.assertNotIn("mcp", services(self.data))

    def test_every_component_builds_from_this_repository(self):
        validate_build_source(self.data)

    def test_candidate_network_identity_is_isolated(self):
        validate_isolation(self.text, self.data)

    def test_no_secret_literals(self):
        validate_no_secrets(self.text)

    def test_python_health_checks_without_curl_or_wget(self):
        validate_healthchecks(self.data)

    def test_proxy_preserves_access_boundary_and_upstream(self):
        validate_proxy_configuration(self.production_proxy, self.candidate_proxy)

    def test_dockerfiles_keep_context_and_privilege_contract(self):
        validate_dockerfiles(read(BACKEND_DOCKERFILE), read(GUARD_DOCKERFILE),
                             read(PROXY_DOCKERFILE))

    def test_release_stays_blocked_and_rollback_identity_is_preserved(self):
        contract = json.loads(read(RELEASE_CONTRACT))
        self.assertEqual(contract["uuid"], PRODUCTION_UUID)
        self.assertEqual(contract["release_state"], "BLOCKED")
        self.assertEqual(contract["native_candidate"], "compose.native.yml")
        self.assertTrue((SERVICE_ROOT / contract["candidate"]).is_file())
        self.assertTrue(contract["required_digest_images"])
        registry = json.loads(read(MIGRATION_REGISTRY))
        row = next(r for r in registry["resources"] if r["id"] == "opik-mcp")
        self.assertEqual(row["uuid"], PRODUCTION_UUID)
        self.assertEqual(row["compose"], "mcp/opik-mcp/compose.candidate.yml")
        self.assertEqual(row["native_compose"], "mcp/opik-mcp/compose.native.yml")
        self.assertFalse(row["release_ready"])

    def test_changed_and_unrelated_path_selection(self):
        workflows = (
            REPO_ROOT / ".github" / "workflows" / "opik-mcp-access-guard.yml",
            REPO_ROOT / ".github" / "workflows" / "owned-compose-candidates.yml",
        )

        def native_paths(workflow):
            data = yaml.safe_load(workflow.read_text(encoding="utf-8"))
            on = data.get("on") or data.get(True) or {}
            patterns = []
            for event in ("pull_request", "push"):
                filters = (on.get(event) or {}).get("paths") or []
                patterns.extend(str(pattern) for pattern in filters)
            return patterns

        def selected(workflow, changed):
            return any(fnmatch.fnmatchcase(changed, pattern)
                       for pattern in native_paths(workflow))

        for workflow in workflows:
            for changed in ("mcp/opik-mcp/proxy/Dockerfile",
                            "mcp/opik-mcp/compose.native.yml",
                            "mcp/opik-mcp/tests/test_native_compose.py"):
                with self.subTest(workflow=workflow.name, changed=changed):
                    self.assertTrue(selected(workflow, changed))
            for unrelated in ("mcp/comfy-mcp/Dockerfile",
                              "docs/SOURCE-ONLY-AND-LOCAL-BUILDS.md",
                              "ops/repowise/README.md"):
                with self.subTest(workflow=workflow.name, unrelated=unrelated):
                    self.assertFalse(selected(workflow, unrelated))

    @unittest.skipUnless(docker_available(), "docker compose unavailable")
    def test_compose_config_positive_and_missing_input_negative(self):
        env = synthetic_environment(self.text)
        command = ["docker", "compose", "-f", str(COMPOSE), "config", "--quiet"]
        subprocess.run(command, env=env, check=True, timeout=60,
                       capture_output=True, text=True)
        subprocess.run(["docker", "compose", "-f", str(COMPOSE), "config",
                        "--no-interpolate", "--quiet"], check=True, timeout=60,
                       capture_output=True, text=True)
        required = required_environment(self.text)
        self.assertIn("CF_ACCESS_AUD", required)
        self.assertIn("OPIK_URL", required)
        broken = dict(env)
        del broken[required[0]]
        failed = subprocess.run(command, env=broken, timeout=60,
                                capture_output=True, text=True)
        self.assertNotEqual(failed.returncode, 0,
                            f"FAIL_OPEN: accepted missing required {required[0]}")

    def test_negative_controls_reject_unsafe_mutations(self):
        def mutate_isolation(old, new):
            data = compose_document(self.text.replace(old, new))
            validate_isolation(self.text.replace(old, new), data)

        with self.assertRaises(AssertionError):
            mutate_isolation("  proxy-candidate:\n", "  proxy:\n")
        with self.assertRaises(AssertionError):
            mutate_isolation("${OPIK_MCP_PROXY_ALIAS:-opik-mcp-proxy-candidate}",
                             "${OPIK_MCP_PROXY_ALIAS:-proxy}")
        with self.assertRaises(AssertionError):
            mutate_isolation("${OPIK_MCP_PROXY_ALIAS:-opik-mcp-proxy-candidate}",
                             "opik-mcp-proxy-candidate")
        with self.assertRaises(AssertionError):
            mutate_isolation(
                "- '127.0.0.1:${OPIK_MCP_PUBLISHED_PORT:-18083}:8080'",
                "- '0.0.0.0:18083:8080'")
        with self.assertRaises(AssertionError):
            validate_no_secrets(self.text.replace(
                "CF_ACCESS_AUD: '${CF_ACCESS_AUD:?CF_ACCESS_AUD is required}'",
                "CF_ACCESS_AUD: '" + "0" * 64 + "'"))
        with self.assertRaises(AssertionError):
            validate_proxy_configuration(
                self.production_proxy,
                self.candidate_proxy.replace("auth_request /__access_verify;", ""))
        with self.assertRaises(AssertionError):
            validate_proxy_configuration(
                self.production_proxy,
                self.candidate_proxy.replace("deny all;", "allow all;"))
        with self.assertRaises(AssertionError):
            validate_proxy_configuration(
                self.production_proxy,
                self.candidate_proxy.replace("Bearer local-public", "Bearer public"))
        with self.assertRaises(AssertionError):
            validate_healthchecks(compose_document(self.text.replace(
                "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${OPIK_MCP_PORT:-8080}/health', timeout=3)",
                "curl -fsS http://127.0.0.1:8080/health")))
        with self.assertRaises(AssertionError):
            validate_build_source(compose_document(self.text.replace(
                "      dockerfile: Dockerfile\n    restart: unless-stopped\n    depends_on:",
                "      dockerfile: Dockerfile\n    image: 'nginx:alpine'\n    restart: unless-stopped\n    depends_on:")))


@unittest.skipUnless(
    docker_available() and os.environ.get("OPIK_MCP_DOCKER_TESTS") == "1",
    "set OPIK_MCP_DOCKER_TESTS=1 with a Docker daemon for the proxy integration",
)
class ProxyAuthIntegrationTests(unittest.TestCase):
    """Real Nginx proxy image against stub origin/guard on an isolated network.

    The proxy's own allow-list trusts 172.19.0.0/16, so the fixture network uses
    that subnet and the requests arrive through the loopback published port.
    """

    @classmethod
    def setUpClass(cls):
        import socket
        cls.prefix = f"opik-mcp-contract-{os.getpid()}"
        cls.network = cls.prefix + "-edge"
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            cls.port = str(probe.getsockname()[1])
        try:
            subprocess.run(["docker", "network", "create", "--subnet",
                            "172.19.0.0/16", cls.network],
                           check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as error:
            raise unittest.SkipTest(f"cannot allocate 172.19.0.0/16: {error.stderr}")
        backend_conf = Path("/tmp") / f"{cls.prefix}-backend.conf"
        guard_conf = Path("/tmp") / f"{cls.prefix}-guard.conf"
        backend_conf.write_text(
            "map $http_cf_access_jwt_assertion $seen_cf_jwt {\n"
            '  default $http_cf_access_jwt_assertion;\n  "" "ABSENT";\n}\n'
            "map $http_cookie $seen_cookie {\n"
            '  default $http_cookie;\n  "" "ABSENT";\n}\n'
            "map $http_cf_access_authenticated_user_email $seen_email {\n"
            '  default $http_cf_access_authenticated_user_email;\n  "" "ABSENT";\n}\n'
            "server {\n  listen 8080;\n  location / {\n"
            '    add_header X-Seen-Authorization "$http_authorization" always;\n'
            "    add_header X-Seen-Cf-Jwt $seen_cf_jwt always;\n"
            "    add_header X-Seen-Cookie $seen_cookie always;\n"
            "    add_header X-Seen-Email $seen_email always;\n"
            '    return 200 "origin-ok";\n  }\n}\n', encoding="utf-8")
        guard_conf.write_text(
            "server {\n  listen 8088;\n"
            "  location /healthz { return 204; }\n"
            "  location /verify {\n"
            '    if ($http_cf_access_jwt_assertion = "valid-test-jwt") { return 204; }\n'
            "    return 403;\n  }\n}\n", encoding="utf-8")
        cls.backend_conf, cls.guard_conf = backend_conf, guard_conf
        cls.containers = []
        try:
            subprocess.run(["docker", "build", "--tag", cls.prefix + "-proxy",
                     str(SERVICE_ROOT / "proxy")], check=True,
                     capture_output=True, text=True)
            cls.start("origin", ["--network", cls.network,
                                 "--network-alias", "opik-mcp-candidate",
                                 "--volume", f"{backend_conf}:/etc/nginx/conf.d/default.conf:ro",
                                 "nginx:alpine"])
            cls.start("guard", ["--network", cls.network,
                                "--network-alias", "access-guard-candidate",
                                "--volume", f"{guard_conf}:/etc/nginx/conf.d/default.conf:ro",
                                "nginx:alpine"])
            cls.start("proxy", ["--network", cls.network,
                                 "--publish", f"127.0.0.1:{cls.port}:8080",
                                cls.prefix + "-proxy"])
            cls.wait_until_ready()
        except Exception:
            cls.tearDownClass()
            raise

    @classmethod
    def wait_until_ready(cls):
        """Poll the published port until Nginx answers; startup is async."""
        import time
        deadline = time.monotonic() + 60
        command = ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
                   f"http://127.0.0.1:{cls.port}/"]
        last = ""
        while time.monotonic() < deadline:
            result = subprocess.run(command, capture_output=True, text=True,
                                    timeout=15)
            last = result.stdout.strip() or result.stderr.strip()
            if result.returncode == 0 and last == "403":
                return
            time.sleep(1)
        raise AssertionError(f"proxy did not become ready: {last!r}")

    @classmethod
    def start(cls, role, arguments):
        name = f"{cls.prefix}-{role}"
        subprocess.run(["docker", "run", "-d", "--rm", "--name", name, *arguments],
                       check=True, capture_output=True, text=True)
        cls.containers.append(name)

    @classmethod
    def tearDownClass(cls):
        for name in reversed(getattr(cls, "containers", [])):
            subprocess.run(["docker", "rm", "-f", name],
                           capture_output=True, text=True)
        subprocess.run(["docker", "network", "rm", cls.network],
                       capture_output=True, text=True)
        subprocess.run(["docker", "image", "rm", "-f", cls.prefix + "-proxy"],
                       capture_output=True, text=True)
        for path in (getattr(cls, "backend_conf", None), getattr(cls, "guard_conf", None)):
            if path is not None:
                Path(path).unlink(missing_ok=True)

    def curl(self, *headers, dump_headers=False):
        # The proxy publishes on loopback; the fixture network gateway is
        # 172.19.0.1, which the proxy's own allow-list accepts.
        command = ["curl", "-s", "-o", "/dev/null"]
        command += ["-D", "-"] if dump_headers else ["-w", "%{http_code}"]
        command.append(f"http://127.0.0.1:{self.port}/")
        for header in headers:
            command.extend(["-H", header])
        return subprocess.run(command, capture_output=True, text=True,
                              timeout=30, check=True).stdout

    def request(self, *headers):
        return self.curl(*headers)

    def headers(self, *headers):
        return self.curl(*headers, dump_headers=True)

    def test_denied_without_access_assertion(self):
        self.assertEqual(self.request(), "403")

    def test_denied_with_invalid_access_assertion(self):
        self.assertEqual(self.request("Cf-Access-Jwt-Assertion: forged"), "403")

    def test_valid_access_assertion_reaches_origin_with_scrubbed_headers(self):
        response = self.headers(
            "Cf-Access-Jwt-Assertion: valid-test-jwt",
            "Cookie: session=secret",
            "Cf-Access-Authenticated-User-Email: user@example.test")
        self.assertIn("X-Seen-Authorization: Bearer local-public", response)
        self.assertIn("X-Seen-Cf-Jwt: ABSENT", response)
        self.assertIn("X-Seen-Cookie: ABSENT", response)
        self.assertIn("X-Seen-Email: ABSENT", response)
        self.assertNotIn("valid-test-jwt", response)
        self.assertNotIn("user@example.test", response)

    def test_internal_verify_location_is_not_public(self):
        status = subprocess.run(
            ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
             f"http://127.0.0.1:{self.port}/__access_verify"],
            capture_output=True, text=True, timeout=30, check=True).stdout
        self.assertEqual(status, "404")


if __name__ == "__main__":
    unittest.main()
