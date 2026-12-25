# Harness Engineer Ubuntu diagnostics policy (dormant contract)

This is a source-only contract for a future, distinct Harness Engineer diagnostics
instance of the existing Ubuntu MCP. It does **not** configure or contact the live
`ubuntu-mcp` service, create an SSH identity, project a token, execute host
commands, or grant a privileged maintenance operation. The Coolify UUID in the
policy is the repository's registered Ubuntu MCP target; it is not deployment
approval.

The allowed diagnostics are three exact argv strings (filesystem capacity,
memory summary and uptime). `policy_contract.py` is a fixture validator, not an
SSH proxy. The tests prove the policy data remains narrow and that audit fixture
redaction and size limits fail closed. They do not prove the running
`mcp-ssh-manager` enforces this JSON policy.

## Required integration before any live use

1. Provision a separate non-root SSH principal and isolated restricted SSH
   Manager instance for the Harness Engineer role. The account label in the
   JSON is a proposed identifier, not evidence that the account exists. Bind a
   dedicated role-local credential through the approved native projection; do
   not reuse the shared bridge token, operator key, or another role's identity.
2. Translate the exact commands and disabled-tool list into the pinned
   `mcp-ssh-manager` 3.8.6 restricted-mode configuration. Verify from the
   actual package/config schema that the pattern matching is fully anchored and
   that disabled tools cannot be called by name. Fail closed if the installed
   package version or configuration differs. Do not modify its upstream source.
3. Confirm task-to-role binding and a same-role tool call in an isolated fixture.
   Prove an unauthorized role, arbitrary command, shell metacharacter, sudo,
   transfer, tunnel, secret read and foreign task are denied. Check the actual
   audit sink for redaction, bounded records and rotation.
4. Keep all maintenance disabled. No current reviewed non-root operation
   provides the required safe drain, exact approved-source installation,
   service-specific recovery and rollback contract. Do not add sudo or a root
   SSH identity as a workaround. A later maintenance capability requires its
   own independently reviewed fixed-operation host boundary and exact
   source/target authorization.
5. If the isolated policy ever receives independent approval and provisioning,
   rollback may disable only this dedicated role instance after verifying the
   exact prior profile digest. It must not restart healthy shared services or
   alter any release HOLD.

## Offline verification

```sh
python3 -m unittest discover -s ops/harness/runtime/role-access -p 'test_*.py' -v
```

A passing offline suite is policy-fixture evidence only. Live role access,
maintenance, installation, rollback and production acceptance remain
`NOT_RUN` until independently provisioned and tested by the authorized owners.
