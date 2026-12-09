# Paperclip OAuth consent compatibility Worker

The existing ChatGPT client requests only the three Paperclip operation scopes, so Paperclip cannot issue a refresh token. The production endpoint already advertises offline_access. This Worker is an isolated browser opt-in for the known ChatGPT public client, not a token broker. It never reads, stores, forwards to another host, or creates authorization codes, access tokens or refresh tokens. It preserves the original resource, callback, state, PKCE challenge and native Paperclip permission consent.

## Test and release

- `node --test workers/paperclip-oauth-consent/worker.test.mjs` (Node 22+).
- Preview binding: PREVIEW_MODE=1, PREVIEW_ORIGIN=<dedicated workers.dev origin>, OAUTH_CLIENT_ID_SHA256=<synthetic client id hash>. Preview never contacts Paperclip.
- Production binding: OAUTH_CLIENT_ID_SHA256=<SHA-256 of verified public OAuth client id from production registry>. Do not set PREVIEW_MODE in production. Disable Worker observability/request logs containing OAuth query strings. No secrets or persistent state needed.
- Deploy the reviewed immutable revision through Cloudflare Workers. Attach only route `paperclip.zariszlif.pl/mcp/oauth/authorize*` after independent review and release authorization. No DNS, tunnel or token endpoint changes. Same-zone route fetch must pass through to the existing origin; verify before acceptance.
- Rollback: remove only the new Worker route (retain existing tunnel and Nginx metadata compatibility). No credential/database changes to roll back.
- E2E: user explicitly opts in on the Worker page, then approves native Paperclip consent; verify DB grant scope and refresh row (metadata only), successful real ChatGPT MCP call after access expiry, rotation, unchanged grant ID, and no reauthorization prompt. Rejection, invalid PKCE, and revocation must still fail closed. Do not mark done until real-client refresh succeeds; ChatGPT may reject unsolicited scope or fail to retain the refresh token. In that case remove the route and fix client configuration.

Production release is not authorized by this README. Preserve repository review, HOLD and release controls.
