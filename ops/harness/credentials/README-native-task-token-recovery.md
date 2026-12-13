# Native task-local GitHub token recovery

## Scope

Use this procedure only for a confirmed GitHub HTTP 401 from the current task's own, allowlisted repository. A running task receives a task-scoped installation token in its environment; rotating the role grant does not replace the inherited value in an already-running task. A new native task can receive the refreshed grant while reusing the issue-owned working directory. This procedure relies on those existing native behaviors; it does not add a credential broker, timer, controller, token endpoint, or credential-copy path.

A 403 for a foreign repository is an authorization denial, not token expiry. Do not retry it with another identity. A successful public-repository read does not establish write scope.

## On an own-repository 401

1. Stop the failed GitHub operation. Do not retry with the same task token, print or copy credentials, change Git identity, reset the checkout, or create a replacement branch.
2. Record only nonsecret recovery coordinates in the current issue: task/run ID, canonical repository, current branch, full local `HEAD`, whether the worktree is dirty, and the exact failed operation plus HTTP status. Do not include environment dumps or credential-bearing command output.
3. Read the issue's current stage/owner and active/sibling runs. Do not overlap another writer, and do not overwrite an already-effective recovery wakeup.
4. If no recovery run is active or queued, register exactly one issue-scoped native wakeup for the current stage owner, `kind=at`, `mode=once`, `after=16m`. Include the issue, branch, `HEAD`, repository, and task/run ID in the wakeup instruction. Read the created wakeup back and confirm it is enabled and targets the intended owner.
5. End the current run without changing the issue's stage or claiming completion. Do not create a periodic retry or a second wakeup.

Example command shape (set the issue and current stage owner's agent ID from live native metadata; the instruction file must contain only nonsecret recovery coordinates):

```sh
"$MULTICA_CLI_PATH" issue wakeup create "$ISSUE_ID" \
  --kind at --mode once --after 16m \
  --agent-id "$STAGE_OWNER_ID" \
  --instruction-file "$RECOVERY_INSTRUCTION_FILE" \
  --output json
```

Read back the returned wakeup ID before ending the task:

```sh
"$MULTICA_CLI_PATH" issue wakeup get "$ISSUE_ID" "$WAKEUP_ID" --output json
```

## On native continuation

1. Read the live issue and active/sibling runs first. Confirm this is the intended recovery task and no other writer owns the branch.
2. Use only the new task's injected credentials. Verify the authenticated installation repository allowlist contains the task's canonical repository and perform a bounded authenticated own-repository read. For an authorized scope-negative check, use only a non-mutating foreign-ref write dry-run; never perform a real foreign write. Do not treat a public GET as scope proof.
3. Compare native run receipts to confirm the continuation reused the original issue-owned working directory. In the current task's checkout, verify the original branch, recorded `HEAD`, and local change state before resuming. Never enter another task's work directory or restore state from a foreign checkout. If the checkout, branch, or changes are absent or the fresh grant is denied, stop and record the exact failure and responsible owner; do not retry or copy credentials.
4. Resume the original operation on the same branch. After an authorized push or PR operation, read back the remote branch SHA and issue-to-PR linkage. Judge CI only from the active protected required contexts, their pinned integration IDs, and the exact current PR head. Keep optional-check results separate. If required checks are pending, use one native checks-finished wakeup and re-read immediately; do not poll.
5. Hand off only at the issue's actual next stage. Independent review, protected merge, release, and live QA remain separate gates.

## Acceptance evidence

A successful run records the original own-repository 401; one native continuation with a fresh scoped grant; matching issue-owned work directory and branch continuity; the resumed same-issue commit/push/PR and exact remote head; required exact-head CI; and independent review. Synthetic expired-token fixtures, a scheduled run that did not follow a real 401, a public read, or a PR from a different issue are useful diagnostics but do not satisfy this end-to-end acceptance. No production grant should be revoked to manufacture the test.
