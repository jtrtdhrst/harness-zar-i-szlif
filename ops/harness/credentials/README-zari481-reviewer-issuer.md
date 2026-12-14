# ZARI-481 reviewer credential capability inventory

This registry is a non-secret source contract consumed by the existing
`multica-zar-github-app-refresh.py` rotator and
`github-ops-runtime-preflight.py`. It is not a new controller or credential
store. Keep App/installation identifiers, owner, purpose, exact repository and
permission scopes, non-secret secret-reference class, consumer binding,
rotation/readback state and evidence pointers here; never store key bytes,
JWTs or installation tokens.

## Current issuer map

- App `5398752` (`coolify-zar-i-szlif`) remains the existing implementer and
  release issuer.
- App `5774969` (`multica-zar-i-szlif`) is the separate reviewer issuer. The
  owner reports its backend configuration and root-owned key-file binding as
  present. The registry preserves that provenance without claiming that the
  installation ID or a current provider grant was verified by this source run.
- `github-ops-reviewer-harness` is restricted to
  `jtrtdhrst/harness-zar-i-szlif`; `github-ops-reviewer-product` is restricted
  to `jtrtdhrst/zar-i-szlif`. Both request `contents:read`,
  `pull_requests:write`, `checks:read`, and `metadata:read`.
- The native Managed Bot repo-token endpoint includes `contents:write`; it is
  never an acceptable reviewer fallback.

The rotator checks registry/source parity before a reviewer issuer is selected,
then verifies the App slug, installation identity, owner, token permissions,
repository set and expiry against GitHub before persisting a grant. The
root-owned `roles/capability-readback.json` contains only sanitized provider
identity/scope/timestamp/expiry and role state, never grant tokens. The existing
15-minute rotator is the only refresh service.

## Preflight classifications

`github-ops-runtime-preflight.py` performs stat-only key-binding inspection and
reads only the root-owned sanitized provider readback; it never opens the PEM or
role token files. It distinguishes:

- `ABSENT_PROVIDER_CREDENTIAL`: only from explicit current provider evidence;
- `PRESENT_UNBOUND`: provider configuration is reported present, but the
  root-owned consumer binding is absent;
- `WRONG_IDENTITY_OR_SCOPE`: provider App, installation, role, repository, or
  permissions differ from the registered contract;
- `EXPIRED_OR_REVOKED`: the provider readback says revoked/expired or expiry is
  within the safe refresh window;
- `TRANSIENT_FAILURE`: a transient provider result or stale readback;
- `UNKNOWN`: missing, malformed, or insufficient evidence; never treated as
  ready;
- `VERIFIED_READY`: fresh provider readback matches the exact role contract and
  the consumer binding has safe root ownership and mode.

A static inventory or operator report is not live provider proof. The
`--require-reviewers` option exits nonzero unless both role readbacks are fresh
and exact. Do not ask for a new key based only on a missing standalone consumer
file, and do not treat the preflight result as formal PR approval or release
authorization.

## Safe verification

Run the focused suites from the repository root:

```sh
python3 ops/harness/credentials/test_zari481_independent_reviewer_issuer.py -q
python3 ops/harness/credentials/test_zari263_runtime_preflight.py -q
```

A real reviewer grant is accepted only after an authorized role-local session
proves its positive read/review operations and provider-enforced write, merge,
checks-write, foreign-repository and cross-role denials. Source fixtures and CI
do not substitute for that live role test. Do not copy or display signing keys
or installation tokens to run this verification.
