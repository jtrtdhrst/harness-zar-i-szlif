# Native Multica / Hermes production runtime - operational decision and evidence

Date: 2026-11-27. Scope: Żar i Szlif native agent runtime and integration acceptance, not production release approval.

## Decision

Use upstream Multica v0.13.0 and upstream Hermes v0.23.4 (commit 8fc0374447313e276f6b9a2764bfc750190c966a). All 12 active Multica agents use `openai-codex/gpt-6-luna`, native profile `default`, and the root Codex OAuth store. No custom ACP bridge, role broker or promotion controller is required for this runtime. Preserve the existing security, independent-review, trusted CI, immutable-digest, release HOLD and rollback gates. The old custom Paperclip/Hermes gateway PR #225 is not evidence for the new runtime.

## Production configuration

- Native source checkout: `/srv/multica-zar/hermes-clean-20261127/data/hermes-agent`.
- Persistent Hermes data root: `/srv/multica-zar/hermes-clean-20261127/data`.
- Native `HERMES_RUNTIME_DIR`: the persistent data root `tools` directory; both the Multica daemon and Hermes Gateway use it. Do not publish a launcher bound to a disposable task home.
- Services: `multica-daemon-zar-prod.service` and `hermes-gateway-daf685c6.service` active and enabled; user linger enabled. Pre-switch service backup retained in operator-only archive `20261127T182331Z`.
- Agent instructions and bound skills are provided by Multica. Effective Hermes memories are agent-scoped; conversation SQLite databases are task-local. Shared base SOUL.md and OAuth are intentional. This is logical separation, not an OS sandbox.
- Separate Hindsight MCP bindings per agent remain authoritative. The historical role-specific RepoWise gateway bindings were retired and are not active runtime policy. External memory provider is disabled in the native task overlay to avoid a shared external bank.
- Native `skills.create_dir` is `/srv/multica-zar/hermes-learned-skills/${MULTICA_AGENT_ID}`; `skills.write_approval: true`. Automatic review is enabled; memory and skill nudge intervals set to 1 for bounded validation. Reassess cadence/cost before sustained production workloads.

## Acceptance evidence (dated 2026-11-27, historical)

Native issue ZARI-306: https://multica.zariszlif.pl/zar-i-szlif/issues/01a20e4c-cfa8-718f-9a3d-d3f73f359cbe

| Test | Evidence | Result |
|---|---|---|
| UI QA inference | run 01a21e1d-91bb-7886-ba44-5814905f55ef | PASS |
| Native memory add and removal | runs 01a21e23-bd30-7ecb-b72a-88c49b70e052 and 01a21e24-956d-71dc-8dab-c8c5bd312ca7 | PASS |
| COO context and release gate recognition | run 01a21e27-3e0b-70bf-96d8-8f8d6f071b94 | PASS |
| Skill approval staging | run 01a21e2d-a97d-7ad6-aa48-2a11c536e0b9 | PASS |
| Post-migration skill retrieval | run 01a21e3f-d258-7899-8008-15237b927b68 | PASS |
| Hindsight unauthenticated and invalid synthetic credential requests | 84/84 rejected with HTTP 404 | PASS for unauthenticated/invalid credentials only |
| Automatic Hermes Background Review / Curator | zero observed completions | NOT VERIFIED |
| GitHub Ops agent credential | AUTH_FILE_EXPIRED | FAIL |
| Coolify MCP read | connector list_applications failed internally | FAIL / not verified |
| Product release | panel commit diverged | FAIL |
| Queue | native execution watchdog paused | NOT READY |

Historical RepoWise canary runs and role scopes documented on 2026-11-27 are superseded by the RepoWise retirement and are not active policy, required grants or current acceptance evidence.

## Remaining admission criteria

1. Restore supported scoped GitHub credential lifecycle without reinstating retired custom refresh automation or weakening authorization.
2. Verify actual automatic review execution, role-specific skill discovery across independent tasks, and authorized memory separation using scoped synthetic data.
3. Reconcile existing ZARI-263 / ZARI-298 / ZARI-307 and existing PRs #204 / #246 / #225 where applicable. No duplicate implementation branches.
4. Verify trusted CI, canonical source/build root, native automatic delivery, immutable image/source parity, positive/negative production acceptance and rollback.

Current verdict: native runtime restored and tested; full production delivery and automatic learning acceptance remain incomplete. No custom upstream code modifications, no release-gate bypass.

## Follow-up operational receipt - native role alignment

- Native Multica instructions for CHO, COO, CTO and Harness Engineer treat the retired custom delivery controller as historical evidence only; existing independent review, trusted CI, release authorization and rollback gates are unchanged. ZARI-242 targets native Product GitHub Actions/Coolify source parity and release E2E.
- ZARI-306 current acceptance receipt supersedes the historical OpenCode/rate-limit root cause for tested roles.
- Hindsight identities and other unrelated grants remain unchanged by the historical RepoWise role correction.
- CHO independently completed code-only review of PR #204 at c1ac1641306dd6ace1f1b4516fb978d68767b3b3 and the native handoff to COO ran. Separate formal approval and release admission remain absent.
- The full delivery verdict remains incomplete. Do not restore retired wrappers, alter scope or bypass formal approval/HOLD to satisfy a green CI check.
