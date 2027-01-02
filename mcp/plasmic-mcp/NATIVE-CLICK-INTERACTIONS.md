# Native click interactions in one WAB revision (ZARI-1014)

`plasmic_append_ui_tree` now accepts a typed native `onClick` interaction in the same revision-safe operation. It still appends a UI tree when `nodes` is provided; it can also bind an interaction to existing `TplTag` elements with `nodes: []` and `interactions`.

## Tool input contract

Common fields: `projectId`, optional `branchId`, optional `pageId` (when set, every parent/target must belong to that Page), `dryRun` (defaults to true), and `idempotencyKey` (required for a live write).

### New nodes

`nodes` contains semantic `TplTag` nodes as before. A node may include:

```json
{
  "tag": "button",
  "name": "Action",
  "text": "Run",
  "interaction": {
    "event": "onClick",
    "actionName": "customFunction",
    "template": "product-contact-action",
    "tags": ["VIP"],
    "points": 25
  }
}
```

`parentElementId` is required when `nodes` is non-empty.

### Existing targets

`interactions` binds the same interaction object to an existing native `TplTag`:

```json
{
  "elementId": "exact TplTag iid",
  "event": "onClick",
  "actionName": "customFunction",
  "template": "product-contact-action",
  "tags": ["VIP"],
  "points": 25
}
```

`tags` is optional, 1 to 20 unique case-insensitive names of at most 100 characters without control characters. `points` is optional, an integer from 1 to 1000. At least one is required. Raw `code`, external URLs, credentials and unknown fields are rejected by the strict schema and runtime validation.

## Emitted WAB graph

One patch creates all connected entries in a single full-bundle WAB save:

- `VariantSetting.attrs.onClick` references `EventHandler` while preserving existing `attrs`.
- `EventHandler`: `{ __type, uuid, interactions: [{ __ref: interactionId }] }`.
- `Interaction`: `{ __type: "Interaction", uuid, interactionName: "onClick", actionName: "customFunction", condExpr: null, conditionalMode: "always", args: [{ name: "customFunction", expr: { __ref: functionExprId } }], parent: { __ref: eventHandlerId } }`.
- `FunctionExpr`: `{ __type: "FunctionExpr", uuid, params: [], body: { __ref: customCodeId } }`.
- `CustomCode`: `{ __type: "CustomCode", code, fallback: null }`.

The `CustomCode` body is a fixed validated template, not caller-supplied code. It sends a same-origin `POST /api/integrations/mautic/contact-action` with the validated JSON payload and uses the existing browser Supabase session access token from an `sb-*-auth-token` localStorage entry. Missing user auth fails in the browser; no provider or MCP credential is embedded and no arbitrary external URL is accepted.

## Safety and verification

- The existing `PlasmicClient.mutate(..., { saveMode: "full" })` path sends the complete bundle at the next revision, then reads it back and fails closed on `WRITE_READBACK_UNVERIFIED`.
- WAB revision conflicts and authorization failures surface as errors; there is no blind retry. Completed input replays with the same idempotency key return `deduped: true`; the same key with different input is rejected before WAB.
- Rejected before mutation: missing or non-`TplTag` targets, wrong Page ancestry, shared `VariantSetting`, missing or malformed target `VariantSetting`/`attrs`, an existing `onClick` binding, dangling references, invalid payloads and unsupported actions/templates/pages.
- Existing parent fields, unrelated model entries, shared components and project/role WAB authorization remain untouched; the adapter never bypasses WAB permissions.

## Limits and handoff

- This minimal extension exposes only `onClick` and the native `customFunction` action with the `product-contact-action` template. Other native action names (`updateVariable`, `updateVariant`), responsive overrides and slot changes are not exposed.
- This source PR does not write to any live WAB project. After review, protected merge and authorized MCP deployment, Designer must run against the explicitly authorized disposable draft with the verified ZARI-1007 contact-action contract. Roll back to the recorded previous MCP image if live health, auth or discovery differs.
