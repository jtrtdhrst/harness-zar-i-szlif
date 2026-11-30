# ZARI-321 — Hindsight backend egress boundary

Scope: root-owned OS firewall mitigation for the existing Hindsight API/MCP deployment. This is **not** full agent sandbox isolation, a Multica source patch, an alternative MCP controller, or permission to clear the ZARI-213 security HOLD.

## Reproduced threat, 2026-11-28

Multica agent processes run as Linux UID 997 (`multica-zar`). Before the mitigation, an unauthenticated POST from that UID to the internal Hindsight backend on TCP/8888 returned HTTP 200 for a role-scoped memory bank, bypassing the role-specific bearer guard on the existing Caddy MCP gateway. The backend/control-plane also exposed TCP/9999 to the host network. Protected proxy anonymous recall was denied (HTTP 404). Distinct agent-session HOME directories, 0700 ownership under the same UID, and native MCP assignment names do not establish OS-level isolation.

## Deployment

Source: `ops/systemd/zari-agent-hindsight-egress.service`. Installed production location: `/etc/systemd/system/zari-agent-hindsight-egress.service`. Install only on an explicitly authorized Hindsight host after reviewing the exact approved SHA, confirming that the live Multica user is UID 997 and that Hindsight backend/control plane still use ports 8888/9999. The unit installs idempotent `iptables -m owner --uid-owner 997` OUTPUT denies for destination ports 8888 and 9999. It does not change Docker, Multica, secrets or Caddy MCP authorization. Do not restart production Hindsight merely to install this unit.

Owner-authorized deployment commands, after checking installed code and reviewing change scope:

```bash
sudo install -o root -g root -m 0644 ops/systemd/zari-agent-hindsight-egress.service /etc/systemd/system/zari-agent-hindsight-egress.service
sudo systemctl daemon-reload
sudo systemctl enable --now zari-agent-hindsight-egress.service
sudo systemd-analyze verify /etc/systemd/system/zari-agent-hindsight-egress.service
sudo systemctl is-active zari-agent-hindsight-egress.service
```

## Runtime acceptance

The following checks must be run by the authorized operator after identifying the **current** backend/admin Docker network addresses. Do not hardcode historical IPs in CI or route through another role's bank. Never inspect, print or reuse bearer tokens for the negative test.

- As `multica-zar` (UID 997), direct requests to both backend and admin IPs at TCP/8888 and TCP/9999 must fail to connect (curl status `000`, nonzero exit). This protects all known Docker network interfaces at the target ports. It is a host-user network negative test, not a task sandbox test.
- The Hindsight MCP proxy `/healthz` must stay HTTP 200. This confirms proxy reachability, not authenticated recall or retention.
- The backend itself must remain healthy from its authorized operator/network context.
- After restarting the unit, `iptables -S OUTPUT` must contain one matching UID 997 deny for each port. Verify idempotence.
- Native Multica role bindings and sandbox negative canaries remain independently required. The parent ZARI-213 HOLD must remain in place.

## Emergency rollback

If authorized after incident analysis, first disable the unit to prevent re-addition, then remove only the two exact rules. This reopens the bypass and must never be performed as an ordinary post-test cleanup.

```bash
sudo systemctl disable --now zari-agent-hindsight-egress.service
sudo iptables -D OUTPUT -m owner --uid-owner 997 -p tcp --dport 9999 -j REJECT
sudo iptables -D OUTPUT -m owner --uid-owner 997 -p tcp --dport 8888 -j REJECT
```

Do not flush firewall tables. If the UID, ports or host network change, test again and implement a reviewed revision before assuming this mitigation remains effective.
