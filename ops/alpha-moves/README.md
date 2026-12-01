# Alpha Moves — OpenShorts editorial and safety contract

Status: **VERSIONED_POLICY_AND_OFFLINE_TESTS_ONLY — NOT A LIVE n8n DEPLOYMENT**.

This directory contains a source-controlled policy for Alpha Moves short-form production. It is not a second workflow engine. n8n remains the only business workflow orchestrator, OpenShorts performs clipping, Cloudflare R2 stores video bytes, Cloudflare D1 stores metadata and immutable review history, Discord handles private review, and OpenPost handles **drafts** and final human-operated publishing.

## Verified baseline (2026-12-01)
- Source channel ID in the existing signed R2 upload Worker: `UCtfOnblWpo8hh0nlAZkZucg` (`@MarcinAlphaMoves`).
- Existing R2 bucket `alpha-moves-openpost-media` contains two original MP4 objects; there are no generated clip objects established by this change.
- Existing D1 `alpha-moves-core` has review and example tables with provenance, immutability and delivery triggers (migrations `001_init`–`004_review_delete_guard`).
- OpenShorts MCP `process_video` supports the documented generation parameters. Its anonymous tool surface also exposes `publish_clip`. Never grant an anonymous surface permission to publish.
- n8n API/MCP currently returns **HTTP 401 OAuth challenge**. OpenPost API schema responds, but publication account authorizations are not verified.
- Existing signed R2 upload Worker GET /health returned HTTP 200; unsigned object GET and multipart POST both returned HTTP 401.

## Policy and sequence
1. n8n polls the verified YouTube channel ID, ignores generated/unlisted outputs, reserves a unique `event_receipts` key using a narrow authenticated D1 Worker endpoint. Never take channel ID from an unverified webhook body.
2. Prior to OpenShorts processing, verify the video is genuinely owner-authorized and consented; only then set `confirm_rights:true`. A target of five 20–60s vertical clips is editorial intent, not a guarantee or obligation to output filler.
3. On OpenShorts callback, verify raw HMAC-SHA256 with a secret and idempotent job receipt before trusting any status. Fetch result URLs from a trusted backend, validate file size/hash/MIME, store MP4 in private R2 under `youtube/shorts/<channel>/<video>/<candidate>-<hash>.mp4`; use D1 only for metadata, IDs, checksum and status.
4. Re-style each completed clip via the supported OpenShorts \`add_subtitles\` MCP operation with \`clean\` preset, 44px Montserrat ExtraBold, soft shadow, sentence case and bottom placement; then editorial QA checks source context, title, frame-safe legibility, cadence, branding and claims. Do not stack subtitles: this operation re-styles existing captions. Do not invent returns, financial advice or prices.
5. Present a **private** Discord message with original title/source URL, preview, description and reviewer controls APPROVE / REJECT / REWORK. The Discord signature (Ed25519), actor/role, timestamp, replay and revision must be verified by a trusted adapter **before** the `reviewedDecision` contract is called. No anonymous or automatic acceptance.
6. Append all decisions in D1, preserve rejected and approved redacted lessons. Retrieve up to 3+3 contrasts only with independent `rights_verified` AND `ai_reference_approved`; sensitive content is excluded.
7. APPROVE: upload only to own YouTube as **unlisted** with videos.list readback, create unpublished OpenPost draft, show an OpenPost link. Public publish requires a separate explicit human action in the approved account. REJECT: no public or member delivery. REWORK: a new candidate revision, never overwrite a signed decision.

The helper `policy.cjs` enforces local fail-closed *application-level* conditions but **does not** cryptographically authenticate upstream event sources, Discord, or D1: those are external trust boundaries. The test suite is synthetic and cannot establish provider E2E by itself.

## Acceptance and outstanding gates
- Verify live n8n OAuth identity, scoped write credential, workflow backups and task-runner execution before importing/activating anything.
- Prove OpenShorts process-only access fails closed for `publish_clip` in the effective n8n/Hermes identity; do not edit upstream OpenShorts source.
- Establish signed OpenShorts callback, service-authenticated D1 Worker binding and signed Discord interactions; test replay/role/stale button failures.
- Verify OpenPost account permissions, preview media access, native draft readback, YouTube unlisted upload/readback and publication gate.
- Show a real execution ID, job ID, R2 object checksum, D1 decision ID, Discord message ID and OpenPost draft ID **before** calling this live.

Offline test: `node --test ops/alpha-moves/policy.test.cjs`.

This directory adds no cron, service, webhook endpoint, secret, public post or production mutation. The current connected Coolify MCP is unavailable; any later deploy requires a verified source SHA-to-running-artifact trail and scoped release approval. No release HOLD is overridden.
