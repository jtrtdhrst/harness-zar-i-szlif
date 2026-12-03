#!/usr/bin/env python3
"""Fail-closed Bearer pre-auth for the existing HTTP MCP scale-to-zero routes."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

TARGETS = {
    "plasmic": (
        "plasmic-mcp-a6ci2beifbinzckfnneiqnjd",
        "MCP_AUTH_TOKEN",
        frozenset({"plasmic-mcp.zariszlif.pl", "plasmic-engine.zariszlif.pl"}),
    ),
    "emailens": (
        "emailens-mcp-16qnapdkj0qqqmeokepdechk",
        "EMAILENS_BRIDGE_TOKEN",
        frozenset(
            {
                "emailens-mcp.zariszlif.pl",
                "emailens-engine.zariszlif.pl",
                "rp5v32evy6y2kvlv2jfgrqxl.51.89.174.58.sslip.io",
            }
        ),
    ),
    "mantic": (
        "mantic-mcp-bioufw4uxwuhmr51ueyahf0u",
        "BRIDGE_TOKEN",
        frozenset({"mantic-mcp.zariszlif.pl"}),
    ),
}
BIND_IP = os.environ.get("BIND_IP", "172.17.0.1")
PORT = 18181
DOCKER_TIMEOUT_SECONDS = 12
REFRESH_INTERVAL_SECONDS = 300
MAX_AUTHORIZATION_HEADER_LENGTH = 4096
MIN_TOKEN_LENGTH = 12

TOKENS: dict[str, bytes] = {}
LOCK = threading.Lock()


def refresh(check_output=None) -> int:
    """Refresh usable per-target token digests; failures revoke that target."""
    runner = check_output or subprocess.check_output
    new_tokens: dict[str, bytes] = {}
    for slug, (container_name, env_key, _hosts) in TARGETS.items():
        try:
            raw = runner(
                ["/usr/bin/docker", "inspect", container_name],
                timeout=DOCKER_TIMEOUT_SECONDS,
            )
            inspected = json.loads(raw)
            if not isinstance(inspected, list) or len(inspected) != 1:
                continue
            config = inspected[0].get("Config", {})
            environment = config.get("Env", [])
            if not isinstance(environment, list):
                continue
            values = {
                entry.split("=", 1)[0]: entry.split("=", 1)[1]
                for entry in environment
                if isinstance(entry, str) and "=" in entry
            }
            token = values.get(env_key, "")
            if not isinstance(token, str) or len(token) < MIN_TOKEN_LENGTH:
                continue
            new_tokens[slug] = hashlib.sha256(token.encode("utf-8")).digest()
        except Exception:
            # Docker state is optional per target; never log its environment.
            continue

    with LOCK:
        TOKENS.clear()
        TOKENS.update(new_tokens)
    return len(new_tokens)


def _request_host(raw_host: str) -> str:
    try:
        return (urlsplit(f"//{raw_host}").hostname or "").lower()
    except ValueError:
        return ""


class Auth(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, _format, *_args):
        # Requests may contain bearer credentials; never emit access logs.
        pass

    def _respond(self, status: int) -> None:
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.path == "/health":
            with LOCK:
                complete_inventory = len(TOKENS) == len(TARGETS)
            self._respond(200 if complete_inventory else 503)
            return

        slug = self.path[len("/validate/") :] if self.path.startswith("/validate/") else ""
        target = TARGETS.get(slug)
        if target is None:
            self._respond(404)
            return

        host = _request_host(self.headers.get("Host", ""))
        authorization = self.headers.get("Authorization", "")
        with LOCK:
            digest = TOKENS.get(slug)

        status = 401
        if (
            host in target[2]
            and digest is not None
            and authorization.startswith("Bearer ")
            and 0 < len(authorization) < MAX_AUTHORIZATION_HEADER_LENGTH
        ):
            supplied = authorization[len("Bearer ") :]
            if supplied:
                candidate = hashlib.sha256(supplied.encode("utf-8")).digest()
                if hmac.compare_digest(candidate, digest):
                    status = 204
        self._respond(status)

    def do_POST(self):
        self.close_connection = True
        self._respond(405)


class PreauthHTTPServer(ThreadingHTTPServer):
    daemon_threads = True


def make_server(bind_ip: str = BIND_IP, port: int = PORT) -> PreauthHTTPServer:
    return PreauthHTTPServer((bind_ip, port), Auth)


def reloader() -> None:
    """Refresh at a bounded interval; a failed cycle cannot kill the server."""
    while True:
        try:
            refresh()
        except Exception:
            # Keep the listener available for fail-closed 401/503 responses.
            pass
        time.sleep(REFRESH_INTERVAL_SECONDS)


def main() -> None:
    # Listen immediately, even with zero credentials; absent targets remain denied.
    server = make_server()
    threading.Thread(target=reloader, name="mcp-preauth-refresh", daemon=True).start()
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
