"""Contracts for the shared Supabase Auth / Envoy OAuth configuration.

Static contract tests always run. The end-to-end fixture tests run the exact
committed files against the installed GoTrue v2.189.0, Envoy v1.39.0 and
PostgREST v14.12 images; they need Docker and are opt-in:

    ZARI667_DOCKER_FIXTURE=1 python3 -m unittest discover -s ops/supabase-auth-gateway -p 'test_*.py' -v
"""

import base64
import copy
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid

import yaml

OPS_DIR = os.path.dirname(os.path.abspath(__file__))
README = os.path.join(OPS_DIR, "README.md")
FIXTURE_DIR = os.path.join(OPS_DIR, "fixtures")
AUTH_ENV = os.path.join(OPS_DIR, "auth.env")
ENVOY_ROUTES = os.path.join(OPS_DIR, "envoy-routes.yaml")
COMPOSE_AUTH = os.path.join(OPS_DIR, "compose-auth.yaml")
GOOGLE_PROVIDER = os.path.join(OPS_DIR, "google-provider.yaml")
MCP_OAUTH = os.path.join(OPS_DIR, "MCP-OAUTH.md")

PANEL = "https://panel.zariszlif.pl"
ISSUER = "https://supabase-staging.51.89.174.58.sslip.io/auth/v1"
GOOGLE_CALLBACK = "https://panel.zariszlif.pl/auth/v1/callback"
REDIRECT = "http://127.0.0.1:8765/callback"

EXPECTED_AUTH_ENV = {
    "GOTRUE_SITE_URL": PANEL,
    "GOTRUE_JWT_ISSUER": ISSUER,
    "GOTRUE_OAUTH_SERVER_ENABLED": "true",
    "GOTRUE_OAUTH_SERVER_AUTHORIZATION_PATH": "/oauth/consent/",
    "GOTRUE_OAUTH_SERVER_ALLOW_DYNAMIC_REGISTRATION": "false",
}

EXPECTED_ROUTES = [
    ("/.well-known/oauth-authorization-server/auth/v1", "/.well-known/oauth-authorization-server"),
    ("/.well-known/openid-configuration/auth/v1", "/.well-known/openid-configuration"),
    ("/auth/v1/oauth/authorize", "/oauth/authorize"),
    ("/auth/v1/oauth/token", "/oauth/token"),
    ("/auth/v1/oauth/userinfo", "/oauth/userinfo"),
]


def read_env(path):
    values = {}
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, _, value = line.partition("=")
            values[key] = value
    return values


def load_yaml(path):
    with open(path, encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def readme_text():
    with open(README, encoding="utf-8") as handle:
        return handle.read()


def read_text(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def readme_env_readback_filter():
    match = re.search(
        r"docker inspect <auth-container> --format '\{\{json \.Config\.Env\}\}' \\\n\s*\| jq -r '([^']+)'",
        readme_text(),
    )
    if not match:
        raise AssertionError("README must pipe the container env through the whitelist jq filter")
    return match.group(1)


def jwt_claims(token):
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def http_request(method, base, path, body=None, headers=None):
    headers = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(NoRedirect)
    try:
        response = opener.open(request)
        return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, {k.lower(): v for k, v in error.headers.items()}, error.read().decode()


class StaticContracts(unittest.TestCase):
    def test_auth_env_contract(self):
        self.assertEqual(read_env(AUTH_ENV), EXPECTED_AUTH_ENV)
        self.assertFalse(EXPECTED_AUTH_ENV["GOTRUE_JWT_ISSUER"].endswith("/"))
        self.assertTrue(EXPECTED_AUTH_ENV["GOTRUE_OAUTH_SERVER_AUTHORIZATION_PATH"].endswith("/"))
        self.assertEqual(EXPECTED_AUTH_ENV["GOTRUE_OAUTH_SERVER_ALLOW_DYNAMIC_REGISTRATION"], "false")

    def test_compose_mapping_preserves_api_external_url(self):
        mapping = load_yaml(COMPOSE_AUTH)
        self.assertEqual(mapping["GOTRUE_JWT_ISSUER"], "${GOTRUE_JWT_ISSUER}")
        self.assertNotIn("API_EXTERNAL_URL", mapping)
        self.assertNotIn("GOTRUE_API_EXTERNAL_URL", mapping)
        for key in ("GOTRUE_OAUTH_SERVER_ENABLED", "GOTRUE_OAUTH_SERVER_AUTHORIZATION_PATH", "GOTRUE_OAUTH_SERVER_ALLOW_DYNAMIC_REGISTRATION"):
            self.assertIn(key, mapping)

    def test_envoy_contract_is_minimal_and_exact(self):
        contract = load_yaml(ENVOY_ROUTES)
        routes = contract["routes"]
        self.assertEqual([(r["match"]["path"], r["route"]["prefix_rewrite"]) for r in routes], EXPECTED_ROUTES)
        for route in routes:
            self.assertEqual(route["route"]["cluster"], "__AUTH_CLUSTER__")
            self.assertNotIn("prefix", route["match"])
        opened = " ".join(route["match"]["path"] for route in routes)
        self.assertNotIn("clients/register", opened)
        self.assertNotIn("authorizations", opened)
        cors = contract["cors_policy"]
        self.assertEqual(cors["allow_origin_string_match"], [{"exact": PANEL}])
        self.assertTrue(cors["allow_credentials"])
        self.assertNotIn("*", json.dumps(cors))

    @unittest.skipUnless(shutil.which("jq"), "jq is required to execute the documented filter")
    def test_readme_auth_env_readback_prints_only_whitelisted_names(self):
        whitelisted = [
            "SITE_URL=https://panel.zariszlif.pl",
            "API_EXTERNAL_URL=http://supabase.internal",
            "GOTRUE_API_EXTERNAL_URL=http://supabase.internal",
            "GOTRUE_SITE_URL=https://panel.zariszlif.pl",
            "GOTRUE_JWT_ISSUER=https://issuer.example/auth/v1",
            "GOTRUE_OAUTH_SERVER_ENABLED=true",
            "GOTRUE_OAUTH_SERVER_AUTHORIZATION_PATH=/oauth/consent/",
            "GOTRUE_OAUTH_SERVER_ALLOW_DYNAMIC_REGISTRATION=false",
        ]
        not_whitelisted = [
            "GOTRUE_JWT_SECRET=do-not-print",
            "GOTRUE_SMTP_PASS=do-not-print",
            "DATABASE_URL=postgres://user:do-not-print@db/postgres",
            "GOTRUE_OAUTH_SERVER_ENABLED_EXTRA=do-not-print",
            "GOTRUE_JWT_ISSUER_EXTRA=do-not-print",
            "INJECTED=first\nSITE_URL=do-not-print",
        ]
        result = subprocess.run(
            ["jq", "-r", readme_env_readback_filter()],
            input=json.dumps(whitelisted + not_whitelisted),
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.stdout.splitlines(), whitelisted)
        self.assertNotIn("do-not-print", result.stdout)

    def test_readme_runbook_prints_no_secrets_and_deletes_no_oauth_data(self):
        text = readme_text()
        self.assertEqual(text.count("{{json .Config.Env}}"), 1)
        self.assertIn("restricted storage", text)
        self.assertIn("Verify the restore into a disposable database", text)
        self.assertNotIn("delete rows from", text)
        self.assertNotIn("optionally delete", text)


class GoogleProviderContracts(unittest.TestCase):
    def contract(self):
        return load_yaml(GOOGLE_PROVIDER)

    def test_google_env_is_minimal_and_symbolic(self):
        env = self.contract()["auth_env"]
        self.assertEqual(set(env), {
            "GOTRUE_EXTERNAL_GOOGLE_ENABLED",
            "GOTRUE_EXTERNAL_GOOGLE_CLIENT_ID",
            "GOTRUE_EXTERNAL_GOOGLE_SECRET",
            "GOTRUE_EXTERNAL_GOOGLE_REDIRECT_URI",
        })
        self.assertEqual(env["GOTRUE_EXTERNAL_GOOGLE_ENABLED"], "true")
        self.assertEqual(env["GOTRUE_EXTERNAL_GOOGLE_CLIENT_ID"], "${GOTRUE_EXTERNAL_GOOGLE_CLIENT_ID}")
        self.assertEqual(env["GOTRUE_EXTERNAL_GOOGLE_SECRET"], "${GOTRUE_EXTERNAL_GOOGLE_SECRET}")
        text = json.dumps(self.contract())
        for preserved in ("API_EXTERNAL_URL", "SITE_URL", "GOTRUE_JWT_ISSUER", "GOTRUE_JWT_SECRET", "PGRST_JWT_SECRET"):
            self.assertNotIn(preserved, text)

    def test_google_callback_is_exact_https_and_matches_site_host(self):
        contract = self.contract()
        callback = contract["auth_env"]["GOTRUE_EXTERNAL_GOOGLE_REDIRECT_URI"]
        self.assertEqual(callback, GOOGLE_CALLBACK)
        parsed = urllib.parse.urlparse(callback)
        self.assertEqual(parsed.scheme, "https")
        self.assertEqual(parsed.netloc, urllib.parse.urlparse(PANEL).netloc)
        self.assertEqual(parsed.path, "/auth/v1/callback")
        self.assertEqual((parsed.query, parsed.fragment), ("", ""))
        self.assertFalse(callback.endswith("/"))
        self.assertEqual(contract["google_console_authorized_redirect_uri"], callback)
        upstream = urllib.parse.urlparse(contract["gotrue_callback_upstream"])
        self.assertEqual(upstream.scheme, "https")
        self.assertEqual(upstream.netloc, urllib.parse.urlparse(ISSUER).netloc)
        self.assertEqual(upstream.path, "/auth/v1/callback")

    def test_google_compose_mapping_mirrors_auth_env(self):
        contract = self.contract()
        self.assertEqual(
            {key: "${%s}" % key for key in contract["auth_env"]},
            contract["compose_mapping"],
        )

    def test_google_product_return_urls_are_panel_https(self):
        urls = self.contract()["product_return_urls"]
        self.assertTrue(urls)
        for url in urls:
            parsed = urllib.parse.urlparse(url)
            self.assertEqual(parsed.scheme, "https")
            self.assertEqual(parsed.netloc, "panel.zariszlif.pl")
            self.assertNotIn("*", url)

    def test_google_callback_route_is_exact(self):
        route = self.contract()["envoy_callback_route"]
        self.assertEqual(route["match"], {"path": "/auth/v1/callback"})
        self.assertEqual(route["route"]["prefix_rewrite"], "/callback")
        self.assertNotIn("prefix", route["match"])

    def test_google_source_carries_no_secret_material(self):
        patterns = [
            "GOCSPX" + "-",
            "AIza" + "[0-9A-Za-z_-]{35}",
            "ya29" + r"\.",
            "-[a-z0-9]{32}\.apps\.googleusercontent\.com",
            "BEGIN " + "PRIVATE KEY",
        ]
        for name in sorted(os.listdir(OPS_DIR)):
            path = os.path.join(OPS_DIR, name)
            if not os.path.isfile(path) or not name.endswith((".env", ".yaml", ".yml", ".md", ".sql")):
                continue
            text = read_text(path)
            for pattern in patterns:
                self.assertIsNone(re.search(pattern, text), "%s matches %s" % (name, pattern))

    def test_google_readme_documents_owner_actions_hold_and_rollback(self):
        text = readme_text()
        self.assertIn("Google sign-in (prepared, not applied)", text)
        self.assertIn(GOOGLE_CALLBACK, text)
        self.assertIn("Google Cloud Console", text)
        self.assertIn("Coolify **secret** variable", text)
        self.assertIn("Product Worker", text)
        self.assertIn("ZARI-736", text)
        self.assertIn("must not appear in logs", text)
        self.assertIn("HOLD", text)
        self.assertIn("Rollback:", text)
        self.assertIn("recreate only Auth", text)
        self.assertIn("MCP-OAUTH.md", text)

    def test_mcp_oauth_doc_covers_issuer_consent_registration_resource_and_rollback(self):
        text = read_text(MCP_OAUTH)
        self.assertIn(ISSUER, text)
        self.assertIn("GOTRUE_SITE_URL=https://panel.zariszlif.pl", text)
        self.assertIn("/oauth/consent/", text)
        self.assertIn("MCP_OAUTH_CLIENT_IDS", text)
        self.assertIn("https://mcp.zariszlif.pl/mcp", text)
        self.assertIn(GOOGLE_CALLBACK, text)
        self.assertIn("custom access-token hook", text)
        self.assertIn("asymmetric signing", text)
        self.assertIn("## Rollback", text)
        self.assertIn("HOLD", text)
        self.assertIn("No live activation", text)



def build_envoy_config():
    contract = load_yaml(ENVOY_ROUTES)

    def routes(with_contract):
        result = []
        if with_contract:
            for route in contract["routes"]:
                route = copy.deepcopy(route)
                route["route"]["cluster"] = "auth"
                result.append(route)
        broad = {"name": "auth-api-broad", "match": {"prefix": "/auth/v1/"}, "route": {"cluster": "auth", "prefix_rewrite": "/"}}
        if with_contract:
            broad["typed_per_filter_config"] = {"envoy.filters.http.cors": {"@type": "type.googleapis.com/envoy.extensions.filters.http.cors.v3.CorsPolicy", **contract["cors_policy"]}}
        result.append(broad)
        result.append({"name": "well-known-prefix", "match": {"prefix": "/.well-known/"}, "route": {"cluster": "auth"}})
        return result

    def listener(name, port, with_contract):
        filters = []
        if with_contract:
            filters.append({"name": "envoy.filters.http.cors", "typed_config": {"@type": "type.googleapis.com/envoy.extensions.filters.http.cors.v3.Cors"}})
        filters.append({"name": "envoy.filters.http.router", "typed_config": {"@type": "type.googleapis.com/envoy.extensions.filters.http.router.v3.Router"}})
        return {
            "name": name,
            "address": {"socket_address": {"address": "0.0.0.0", "port_value": port}},
            "filter_chains": [{"filters": [{
                "name": "envoy.filters.network.http_connection_manager",
                "typed_config": {
                    "@type": "type.googleapis.com/envoy.extensions.filters.network.http_connection_manager.v3.HttpConnectionManager",
                    "stat_prefix": name,
                    "route_config": {"name": name, "virtual_hosts": [{"name": "supabase", "domains": ["*"], "routes": routes(with_contract)}]},
                    "http_filters": filters,
                },
            }]}],
        }

    return {
        "static_resources": {
            "listeners": [listener("proposed", 10000, True), listener("baseline", 10001, False)],
            "clusters": [{
                "name": "auth",
                "type": "STRICT_DNS",
                "connect_timeout": "1s",
                "load_assignment": {"cluster_name": "auth", "endpoints": [{"lb_endpoints": [{"endpoint": {"address": {"socket_address": {"address": "auth", "port_value": 9999}}}}]}]},
            }],
        }
    }


@unittest.skipUnless(os.environ.get("ZARI667_DOCKER_FIXTURE") == "1", "set ZARI667_DOCKER_FIXTURE=1 to run the Docker fixture")
class FixtureE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = "zari667-fixture-" + uuid.uuid4().hex[:8]
        cls.tmp = tempfile.mkdtemp(prefix="zari667-")
        envoy_config = os.path.join(cls.tmp, "envoy.json")
        with open(envoy_config, "w", encoding="utf-8") as handle:
            json.dump(build_envoy_config(), handle)
        cls.env = dict(os.environ, AUTH_ENV_FILE=AUTH_ENV, ENVOY_CONFIG=envoy_config)
        cls.compose(["up", "-d"])
        cls.addClassCleanup(cls.teardown)
        cls.proposed = "http://127.0.0.1:%d" % cls.published_port("envoy", 10000)
        cls.baseline = "http://127.0.0.1:%d" % cls.published_port("envoy", 10001)
        cls.rest = "http://127.0.0.1:%d" % cls.published_port("postgrest", 3000)
        cls.wait_ready()

    @classmethod
    def teardown(cls):
        cls.compose(["down", "-v", "--remove-orphans"], check=False)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def compose(cls, args, env=None, check=True):
        return subprocess.run(
            ["docker", "compose", "-p", cls.project, "-f", os.path.join(FIXTURE_DIR, "docker-compose.yml"), "--project-directory", FIXTURE_DIR, *args],
            env=env or cls.env, check=check, capture_output=True, text=True,
        )

    @classmethod
    def published_port(cls, service, container_port):
        output = cls.compose(["port", service, str(container_port)]).stdout.strip()
        return int(output.rsplit(":", 1)[1])

    @classmethod
    def wait_ready(cls, timeout=180):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                status, _, _ = http_request("GET", cls.proposed, "/auth/v1/health")
                if status == 200:
                    return
                last = status
            except Exception as error:  # connection refused while starting
                last = error
            time.sleep(1)
        raise AssertionError("fixture did not become ready: %r" % (last,))

    def check(self, condition, detail=""):
        self.assertTrue(condition, detail)

    def add_client(self):
        client_id = str(uuid.uuid4())
        sql = (
            "insert into auth.oauth_clients (id, client_secret_hash, registration_type, redirect_uris, "
            "grant_types, client_type, token_endpoint_auth_method, client_name) values "
            "('%s', '', 'manual', '%s', 'authorization_code,refresh_token', 'public', 'none', 'fixture');"
            % (client_id, REDIRECT)
        )
        self.compose(["exec", "-T", "db", "psql", "-U", "postgres", "-d", "postgres", "-c", sql])
        return client_id

    def signup(self):
        email = "qa-%s@example.test" % uuid.uuid4().hex[:10]
        status, _, body = http_request("POST", self.proposed, "/auth/v1/signup", {"email": email, "password": "fixture-password-123"})
        self.assertEqual(status, 200, body)
        return email, json.loads(body)["access_token"]

    def authorize(self, client_id):
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        query = {"client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code", "code_challenge": challenge,
                 "code_challenge_method": "S256", "state": "fixture-state"}
        status, headers, body = http_request("GET", self.proposed, "/auth/v1/oauth/authorize?" + urllib.parse.urlencode(query))
        self.assertEqual(status, 302, body)
        location = headers["location"]
        self.assertTrue(location.startswith(PANEL + "/oauth/consent/?authorization_id="), location)
        return verifier, urllib.parse.parse_qs(urllib.parse.urlparse(location).query)["authorization_id"][0]

    def get_authorization(self, authorization_id, token, origin=PANEL):
        headers = {"Origin": origin} if origin else {}
        if token:
            headers["Authorization"] = "Bearer " + token
        return http_request("GET", self.proposed, "/auth/v1/oauth/authorizations/" + authorization_id, headers=headers)

    def consent(self, authorization_id, action, token, origin=PANEL):
        headers = {"Origin": origin} if origin else {}
        if token:
            headers["Authorization"] = "Bearer " + token
        return http_request("POST", self.proposed, "/auth/v1/oauth/authorizations/%s/consent" % authorization_id, {"action": action}, headers=headers)

    def approved_code(self, client_id, token):
        verifier, authorization_id = self.authorize(client_id)
        status, _, body = self.get_authorization(authorization_id, token)
        self.assertEqual(status, 200, body)
        status, _, body = self.consent(authorization_id, "approve", token)
        self.assertEqual(status, 200, body)
        return urllib.parse.parse_qs(urllib.parse.urlparse(json.loads(body)["redirect_url"]).query)["code"][0], verifier

    def test_01_discovery_metadata(self):
        status, _, body = http_request("GET", self.proposed, "/.well-known/oauth-authorization-server/auth/v1")
        self.assertEqual(status, 200, body)
        metadata = json.loads(body)
        self.assertEqual(metadata["issuer"], ISSUER)
        for key, suffix in (("authorization_endpoint", "/oauth/authorize"), ("token_endpoint", "/oauth/token"),
                            ("userinfo_endpoint", "/oauth/userinfo"), ("jwks_uri", "/.well-known/jwks.json")):
            self.assertEqual(metadata[key], ISSUER + suffix)
        self.assertNotIn("registration_endpoint", metadata)
        status, _, body = http_request("GET", self.proposed, "/.well-known/openid-configuration/auth/v1")
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["issuer"], ISSUER)
        # The documented live defect: path-inserted discovery prefix without rewrite.
        status, _, _ = http_request("GET", self.baseline, "/.well-known/oauth-authorization-server/auth/v1")
        self.assertEqual(status, 404)

    def test_02_oauth_pkce_consent_flow(self):
        _, token = self.signup()
        client_id = self.add_client()
        verifier, authorization_id = self.authorize(client_id)
        status, _, body = self.get_authorization(authorization_id, token)
        self.assertEqual(status, 200, body)
        status, _, body = self.consent(authorization_id, "approve", token)
        self.assertEqual(status, 200, body)
        redirect_url = json.loads(body)["redirect_url"]
        query = urllib.parse.parse_qs(urllib.parse.urlparse(redirect_url).query)
        self.assertEqual(query["state"], ["fixture-state"])
        status, _, body = http_request("POST", self.proposed, "/auth/v1/oauth/token", {"grant_type": "authorization_code", "code": query["code"][0], "code_verifier": verifier, "client_id": client_id})
        tokens = json.loads(body)
        self.assertEqual(status, 200, body)
        self.assertTrue(tokens["access_token"] and tokens["refresh_token"])
        status, _, body = http_request("GET", self.proposed, "/auth/v1/oauth/userinfo", headers={"Authorization": "Bearer " + tokens["access_token"]})
        self.assertEqual(status, 200, body)
        self.assertIn("sub", json.loads(body))

    def test_03_oauth_denials(self):
        _, token = self.signup()
        client_id = self.add_client()
        _, authorization_id = self.authorize(client_id)
        status, _, _ = self.get_authorization(authorization_id, None)
        self.assertIn(status, (401, 403))
        status, _, _ = self.get_authorization(authorization_id, "not-a-jwt")
        self.assertIn(status, (401, 403))
        status, _, body = self.get_authorization(authorization_id, token, origin="https://evil.example")
        self.assertEqual(status, 400, body)
        status, _, _ = self.consent(authorization_id, "approve", None)
        self.assertIn(status, (401, 403))
        query = {"client_id": client_id, "redirect_uri": "https://evil.example/cb", "response_type": "code",
                 "code_challenge": "x" * 43, "code_challenge_method": "S256"}
        status, _, body = http_request("GET", self.proposed, "/auth/v1/oauth/authorize?" + urllib.parse.urlencode(query))
        self.assertEqual(status, 400, body)

    def test_04_pkce_client_and_resource_binding(self):
        _, token = self.signup()
        first, second, third = self.add_client(), self.add_client(), self.add_client()
        # Wrong PKCE verifier.
        code, verifier = self.approved_code(first, token)
        status, _, body = http_request("POST", self.proposed, "/auth/v1/oauth/token", {"grant_type": "authorization_code", "code": code, "code_verifier": "wrong", "client_id": first})
        self.assertEqual(status, 400, body)
        self.assertIn("invalid_grant", body)
        # Code exchanged by a different client.
        code, verifier = self.approved_code(second, token)
        status, _, body = http_request("POST", self.proposed, "/auth/v1/oauth/token", {"grant_type": "authorization_code", "code": code, "code_verifier": verifier, "client_id": third})
        self.assertEqual(status, 400, body)
        self.assertIn("invalid_grant", body)
        # Resource not requested at authorize time.
        code, verifier = self.approved_code(third, token)
        status, _, body = http_request("POST", self.proposed, "/auth/v1/oauth/token", {"grant_type": "authorization_code", "code": code, "code_verifier": verifier, "client_id": third, "resource": "https://evil.example"})
        self.assertEqual(status, 400, body)
        self.assertIn("invalid_grant", body)

    def test_05_consent_deny(self):
        _, token = self.signup()
        _, authorization_id = self.authorize(self.add_client())
        status, _, body = self.get_authorization(authorization_id, token)
        self.assertEqual(status, 200, body)
        status, _, body = self.consent(authorization_id, "deny", token)
        self.assertEqual(status, 200, body)
        self.assertIn("error=access_denied", json.loads(body)["redirect_url"])

    def test_06_existing_login_refresh(self):
        email, token = self.signup()
        claims = jwt_claims(token)
        self.assertEqual(claims["iss"], ISSUER)
        self.assertEqual(claims["aud"], "authenticated")
        self.assertEqual(claims["role"], "authenticated")
        status, _, body = http_request("POST", self.proposed, "/auth/v1/token?grant_type=password", {"email": email, "password": "fixture-password-123"})
        login = json.loads(body)
        self.assertEqual(status, 200, body)
        status, _, body = http_request("POST", self.proposed, "/auth/v1/token?grant_type=refresh_token", {"refresh_token": login["refresh_token"]})
        self.assertEqual(status, 200, body)
        self.assertEqual(jwt_claims(json.loads(body)["access_token"])["iss"], ISSUER)

    def test_07_postgrest_compatibility(self):
        _, token = self.signup()
        status, _, body = http_request("GET", self.rest, "/items", headers={"Authorization": "Bearer " + token})
        self.assertEqual(status, 200, body)
        self.assertEqual([item["name"] for item in json.loads(body)], ["fixture-item-1", "fixture-item-2"])
        status, _, _ = http_request("GET", self.rest, "/items")
        self.assertIn(status, (401, 403))
        status, _, _ = http_request("POST", self.rest, "/items", {"name": "denied"}, headers={"Authorization": "Bearer " + token})
        self.assertEqual(status, 403)
        status, _, _ = http_request("GET", self.rest, "/items", headers={"Authorization": "Bearer invalid"})
        self.assertEqual(status, 401)

    def test_08_unrelated_routes_and_registration_closed(self):
        for base in (self.proposed, self.baseline):
            status, _, _ = http_request("GET", base, "/auth/v1/health")
            self.assertEqual(status, 200)
        status, _, _ = http_request("GET", self.proposed, "/auth/v1/.well-known/openid-configuration")
        self.assertEqual(status, 200)
        status, _, body = http_request("POST", self.proposed, "/auth/v1/oauth/clients/register", {"client_name": "x", "redirect_uris": [REDIRECT]})
        self.assertNotIn(status, (200, 201), body)
        status, _, _ = http_request("GET", self.proposed, "/auth/v1/oauth/authorizations/unknown")
        self.assertIn(status, (401, 403))

    def test_09_cors_preflight_for_panel(self):
        headers = {"Origin": PANEL, "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}
        status, response, _ = http_request("OPTIONS", self.proposed, "/auth/v1/oauth/authorizations/probe", headers=headers)
        self.assertIn(status, (200, 204))
        self.assertEqual(response.get("access-control-allow-origin"), PANEL)
        self.assertEqual(response.get("access-control-allow-credentials"), "true")
        # Without the allow-listed origin the browser would refuse the consent page fetch.
        _, response, _ = http_request("OPTIONS", self.baseline, "/auth/v1/oauth/authorizations/probe", headers=headers)
        self.assertNotEqual(response.get("access-control-allow-origin"), PANEL)

    def test_10_google_provider_enable_and_rollback(self):
        contract = load_yaml(GOOGLE_PROVIDER)
        fixture_values = {
            "GOTRUE_EXTERNAL_GOOGLE_CLIENT_ID": "fixture-google-client.apps.googleusercontent.com",
            "GOTRUE_EXTERNAL_GOOGLE_SECRET": "fixture-google-secret",
        }
        lines = []
        for key, value in contract["auth_env"].items():
            symbol = re.fullmatch(r"\$\{(\w+)\}", value)
            lines.append("%s=%s" % (key, fixture_values[symbol.group(1)] if symbol else value))
        merged = os.path.join(self.tmp, "auth-google.env")
        with open(merged, "w", encoding="utf-8") as handle:
            handle.write(read_text(AUTH_ENV) + "\n" + "\n".join(lines) + "\n")

        status, _, body = http_request("GET", self.proposed, "/auth/v1/authorize?provider=google")
        self.assertEqual(status, 400, body)

        self.compose(["up", "-d", "--no-deps", "--force-recreate", "auth"], env=dict(self.env, AUTH_ENV_FILE=merged))
        self.wait_ready()
        status, _, body = http_request("GET", self.proposed, "/auth/v1/settings")
        self.assertEqual(status, 200, body)
        self.assertTrue(json.loads(body)["external"]["google"], body)

        self.compose(["up", "-d", "--no-deps", "--force-recreate", "auth"], env=self.env)
        self.wait_ready()
        status, _, body = http_request("GET", self.proposed, "/auth/v1/settings")
        self.assertEqual(status, 200, body)
        self.assertFalse(json.loads(body)["external"]["google"], body)
        status, _, body = http_request("GET", self.proposed, "/auth/v1/authorize?provider=google")
        self.assertEqual(status, 400, body)
        email, _ = self.signup()
        status, _, body = http_request("POST", self.proposed, "/auth/v1/token?grant_type=password", {"email": email, "password": "fixture-password-123"})
        self.assertEqual(status, 200, body)

    def test_zz_rollback(self):
        rollback_env = os.path.join(self.tmp, "rollback.env")
        with open(rollback_env, "w", encoding="utf-8") as handle:
            handle.write("GOTRUE_SITE_URL=http://localhost:9999\nGOTRUE_JWT_ISSUER=http://localhost:9999\n")
        self.compose(["up", "-d", "--no-deps", "--force-recreate", "auth"], env=dict(self.env, AUTH_ENV_FILE=rollback_env))
        self.wait_ready()
        query = {"client_id": str(uuid.uuid4()), "redirect_uri": REDIRECT, "response_type": "code",
                 "code_challenge": "x" * 43, "code_challenge_method": "S256"}
        status, _, body = http_request("GET", self.proposed, "/auth/v1/oauth/authorize?" + urllib.parse.urlencode(query))
        self.assertEqual(status, 404, body)
        email, _ = self.signup()
        status, _, body = http_request("POST", self.proposed, "/auth/v1/token?grant_type=password", {"email": email, "password": "fixture-password-123"})
        self.assertEqual(status, 200, body)


if __name__ == "__main__":
    unittest.main()
