# MCP pre-auth adoption and operator installation contract

This directory adopts the owner-supplied, first-party `/opt/mcp-activation/mcp-preauth.py` baseline (SHA-256 `e9377417feec1abbbe5b7a20e6d0465fb1e29225877c2bfcff389ca232557851`) into the canonical Harness repository. The change preserves its target container names, credential environment-key names, Host allowlists, Bearer validation path, SHA-256 digest storage, constant-time comparison, no-request-logging behavior, Docker inspect timeout, listener address/port, and no-Docker-mutation behavior. No real credential value is stored in this repository.

The failure was global startup gating: a missing stale Mantic container reduced the loaded target count and raised `SystemExit`, preventing Plasmic and Emailens from authenticating. The adopted service now starts independently of Docker credential availability and refreshes each target independently. Missing, invalid, or revoked target credentials are removed from the active digest map and that target continues to deny with 401; other loaded targets remain usable. Unknown routes return 404, unknown/mismatched hosts and missing or wrong Bearer tokens return 401. `/health` returns 200 when at least one configured target has a usable credential and 503 when none do; this aggregate readiness signal does not imply every target is available. No request is proxied by this pre-auth listener.

## Synthetic verification

Run from the repository root:

```sh
python3 -m unittest discover -s ops/mcp-activation -p 'test_*.py' -v
python3 -m py_compile ops/mcp-activation/mcp_preauth.py ops/mcp-activation/install_mcp_preauth.py
```

Tests use synthetic credential strings and a fake Docker-inspect function, plus ephemeral loopback HTTP listeners. They do not access Docker, `/opt`, Caddy, systemd, or production credentials. They cover the authorized Plasmic/Emailens hosts, absent and recovered Mantic, per-target revocation, all-credentials-missing denial, wrong token/host, unknown route, health readiness, and rollback integrity.

## Privileged operator-only install and rollback

The installer is a source-managed contract, not permission for an agent to modify the host. It is pinned to the reviewed `mcp_preauth.py` digest and the owner-provided pre-change source digest. Before use, an authorized operator must independently verify the accepted PR HEAD and current service-specific release HOLD/COO gate, compare the live files to this contract, and retain the external rollback plan. Never run it from an unreviewed checkout.

The installer writes only the existing Python source path `/opt/mcp-activation/mcp-preauth.py`. It requires the existing root-owned `mcp-preauth.service` to retain the exact `/usr/bin/python3 /opt/mcp-activation/mcp-preauth.py` `ExecStart` and supplied hardening directives, and requires the existing `20-docker-config.conf` drop-in to retain its `RuntimeDirectory` and `DOCKER_CONFIG` settings. It does not replace or delete either unit file or drop-in, does not run `systemctl`, and does not start/restart a service. On first install it saves the exact pre-change source bytes and mode/ownership metadata under `/var/lib/mcp-activation/backups/zari-446/`; it refuses symlinks, source drift, unreviewed digests, or unit/drop-in contract drift. An operator performs any later daemon reload/service action only through separately authorized release procedures.

```sh
sudo python3 ops/mcp-activation/install_mcp_preauth.py install --approved-sha256 <reviewed-mcp_preauth.py-sha256>
sudo python3 ops/mcp-activation/install_mcp_preauth.py rollback --approved-sha256 <reviewed-mcp_preauth.py-sha256>
```

Rollback restores the exact pre-change source bytes and original file mode/ownership, and refuses to overwrite a source that no longer matches the managed digest. Unit and Docker drop-in bytes remain untouched in both directions. The installer has only been exercised against temporary test paths; it has not been run on the host.

## Production acceptance remains separate

No production install, unit restart, Caddy request, or route change is part of this PR. After independent exact-HEAD review, formal GitHub approval, required trusted CI, and the applicable COO service-HOLD/release gate, an independent operator/QA must verify all six Host routes against Caddy: valid Plasmic and Emailens credentials reach their authorized upstream successfully; empty, wrong, and unknown-host credentials are denied without backend forwarding; Mantic remains denied while its configured target/credential is absent; aggregate health is 200 when any target is usable and 503 when none are; the listener is healthy without new restart growth; and rollback restores the exact prior source. The pre-change VPS observation of Caddy 502 for invalid credentials and an inactive pre-auth listener is a fail-closed baseline, not proof of functional authentication.
