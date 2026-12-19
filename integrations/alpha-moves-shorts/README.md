# Alpha Moves Shorts: native YouTube intake and delivery evidence

This directory versions the owned Alpha Moves integration invoked by n8n. It is not a new scheduler, MCP server, vendor fork, or social-media publisher.

## Production interfaces

- **Intake workflow:** `AMYouTubeR2Channel1201` (existing n8n five-minute RSS schedule).
- **Editorial and private HITL workflow:** `AMOpenShortsDiscordHITL1202`.
- **Runtime script:** `/home/n8n-dl/bin/owner_video_job.py`, executed with the existing restricted `n8n-dl` identity.
- **Source preflight:** `/srv/alpha-moves-render/v1/releases/20261210-source-intake-v73/source_preflight_v73.py`.
- **Immutable media:** signed owner-verified R2, transferred to private OpenShorts.
- **Delivery evidence:** read-only `/home/n8n-dl/state/shorts_delivery_v61.sqlite`.

## Safety and acceptance

1. A verified owner video of **at least 420 seconds** qualifies for intake; historical 7–10 minute exclusion receipts remain available for provenance rather than being deleted.
2. YouTube login challenges produce a durable `source_access_blocked` receipt and a bounded retry delay. Do **not** bypass YouTube authentication; an authenticated or creator-approved original is required.
3. An expired OpenShorts status endpoint (HTTP 404) permits only one quality retry, only when the original immutable job was acknowledged; the original R2 bytes must match its stored SHA and length.
4. `already_dispatched` is never treated as proof of completed Shorts. The native SQLite receipts independently verify 3–5 delivered items.
5. The editorial pipeline must maintain human review for private OpenPost/Discord drafts; social publication remains disabled.
6. No content should be claimed delivered until its independently read-back OpenPost draft and Discord message IDs are recorded for 3–5 distinct source intervals.

## Test and release gates

Run `python3 integrations/alpha-moves-shorts/test_owner_video_job.py` in CI. Tests are fully offline and inject fakes for owner metadata, media transfer, OpenShorts status, and SQLite delivery receipts.

The production workflow is not sourced directly from this Git branch. Before release, independently approve the exact commit, verify the live checksum, snapshot both the script and receipt database, copy the approved script and source-preflight to their respective destinations **atomically**, preserve the `n8n-dl` owner and executable permissions, and rerun the tests plus the real 5-minute intake and private HITL cycle. Never update live n8n SQLite workflow definitions directly. Review active HOLD and workflow ownership before promotion.

The rollback is to restore the immediately previous versioned script and source-preflight backups and verify the checksum and a read-only `--scan-pending` output. Do not roll back or delete durable source receipts, Discord messages, or OpenPost drafts to simulate a successful test.

## Operational record: December 10, 2026

An authenticated signed-R2 reupload was issued for owned YouTube source `QA9MRGM7R10` with OpenShorts job `2674fc57-78b1-4fe8-830d-35b81128308c`. This job receipt means accepted for processing, **not** that any Shorts were rendered or delivered. The December 10 video `-0lYpETo4AI` was 580 seconds but blocked by the old 600-second threshold and by YouTube's login challenge. These blockers must be evaluated separately.
