import { createHash, randomBytes } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from '@jest/globals';
import {
  isMigrationComplete,
  mergeMachinePrincipalScopes,
  parseScopeInventory,
} from '../merge-machine-principal-scopes.mjs';
import { parseMachinePrincipals } from '../../src/lib/machine-auth.js';

// `npm test` runs with mcp/coolify-mcp as the working directory.
const ROOT = process.cwd();
const INVENTORY = readFileSync(join(ROOT, 'config/machine-principal-scopes.json'), 'utf8');
const RELEASE_LANES = JSON.parse(
  readFileSync(join(ROOT, '../../ops/release-lanes.json'), 'utf8'),
) as {
  lanes: Array<{ id: string; coolify_uuid: string }>;
  native_git_migrations: Array<{
    service: string;
    production_coolify_uuid: string;
    rollback_coolify_uuid: string;
  }>;
  other_resources: Array<{ id: string; coolify_uuid: string }>;
};

// Approved production lanes named by ZARI-657/ZARI-662. Harness targets come
// from ops/release-lanes.json; the two Product UUIDs are from the Product
// delivery manifest in jtrtdhrst/zar-i-szlif
// (ops/coolify/product-service-delivery.json), which this repository's test
// run does not check out.
const APPROVED_HARNESS_LANES = [
  'github-ops-mcp',
  'multica-mcp',
  'emailens-mcp',
  'plasmic-mcp',
  'supabase-mcp',
  'ubuntu-mcp',
  'mantic-mcp',
  'playwright-mcp',
  'coolify-mcp',
] as const;
const PRODUCT_PRODUCTION_UUIDS = [
  'k0vwdsjazxguvgmh4qixjgxn', // product-web
  'xevk2uwgf7lgbnflyvwkaoqp', // product-mcp-host
];

function harnessProductionUuid(id: string): string {
  const migration = RELEASE_LANES.native_git_migrations.find((row) => row.service === id);
  if (migration) return migration.production_coolify_uuid;
  const other = RELEASE_LANES.other_resources.find((row) => row.id === id);
  if (other) return other.coolify_uuid;
  throw new Error(`approved release lane not found: ${id}`);
}

const COOLIFY_LANE = RELEASE_LANES.native_git_migrations.find(
  (row) => row.service === 'coolify-mcp',
);
if (!COOLIFY_LANE) throw new Error('coolify-mcp release lane missing');
const COOLIFY_SCOPE = [COOLIFY_LANE.production_coolify_uuid, COOLIFY_LANE.rollback_coolify_uuid];
const APPROVED_PRODUCTION_SCOPE = [
  ...COOLIFY_SCOPE,
  ...[...APPROVED_HARNESS_LANES.map(harnessProductionUuid), ...PRODUCT_PRODUCTION_UUIDS].filter(
    (uuid) => !COOLIFY_SCOPE.includes(uuid),
  ),
];
// Harness Engineer observes the Coolify pair plus the two Product delivery
// applications; the held Supabase service and other lanes stay out.
const HARNESS_SCOPE = [...COOLIFY_SCOPE, ...PRODUCT_PRODUCTION_UUIDS];

function token(): string {
  return randomBytes(32).toString('base64url');
}

function fingerprint(value: string): string {
  return createHash('sha256').update(value).digest('hex');
}

function legacy(ids: readonly string[]): Array<{ id: string; token_sha256: string }> {
  return ids.map((id) => ({ id, token_sha256: fingerprint(token()) }));
}

describe('machine principal scope inventory and migration', () => {
  it('pins the checked-in inventory to the approved production release targets', () => {
    const inventory = parseScopeInventory(INVENTORY);
    expect(inventory.service).toBe('coolify-mcp');
    // COO and UI QA read every approved production application plus the Coolify
    // pair; other lanes' rollback services and unrelated resources stay out.
    expect([...inventory.principals.get('coo')!].sort()).toEqual(
      [...APPROVED_PRODUCTION_SCOPE].sort(),
    );
    expect([...inventory.principals.get('ui-qa')!].sort()).toEqual(
      [...APPROVED_PRODUCTION_SCOPE].sort(),
    );
    // Harness Engineer keeps the Coolify pair and adds the Product delivery
    // applications it must observe for readiness.
    expect([...inventory.principals.get('harness-engineer')!].sort()).toEqual(
      [...HARNESS_SCOPE].sort(),
    );
    // The held Supabase service is readable by no machine principal.
    expect([...inventory.principals.values()].flat()).not.toContain(
      'r2gnunvpkqwmuew1tupbf7lx',
    );
    // The hard-coded Product Web UUID still matches its reviewed Harness lane.
    expect(RELEASE_LANES.lanes.find((row) => row.id === 'product-panel')?.coolify_uuid).toBe(
      PRODUCT_PRODUCTION_UUIDS[0],
    );
    // The inventory is non-secret: it never carries a fingerprint or bearer.
    expect(INVENTORY).not.toMatch(/token|bearer|secret/i);
  });

  it('rejects malformed or broadening scope inventories', () => {
    const base = { schema_version: 1, service: 'coolify-mcp' };
    const uuid = 'gmhjl0et6iq9jqcwyatpmbbb';
    const cases: unknown[] = [
      '{broken',
      '[]',
      JSON.stringify({ ...base, schema_version: 2, principals: { coo: [uuid] } }),
      JSON.stringify({ ...base, service: 'Coolify MCP', principals: { coo: [uuid] } }),
      JSON.stringify({ ...base, principals: [] }),
      JSON.stringify({ ...base, principals: {} }),
      JSON.stringify({ ...base, principals: { CoO: [uuid] } }),
      JSON.stringify({ ...base, principals: { coo: [] } }),
      JSON.stringify({ ...base, principals: { coo: [uuid, uuid] } }),
      JSON.stringify({ ...base, principals: { coo: ['*'] } }),
      JSON.stringify({ ...base, principals: { coo: [42] } }),
      JSON.stringify({ ...base, principals: { coo: [uuid] }, extra: true }),
      JSON.stringify({
        ...base,
        principals: {
          coo: Array.from({ length: 129 }, (_, i) => `app-${String(i).padStart(8, '0')}`),
        },
      }),
    ];
    for (const value of cases) {
      expect(() => parseScopeInventory(String(value))).toThrow();
    }
  });

  it('adds explicit scopes while preserving every fingerprint and unlisted principal', () => {
    const before = legacy(['coo', 'ui-qa', 'harness-engineer', 'cho']);
    const migratedRaw = mergeMachinePrincipalScopes(JSON.stringify(before), INVENTORY);
    const migrated = JSON.parse(migratedRaw) as Array<Record<string, unknown>>;

    expect(migrated.map((entry) => entry.id)).toEqual(['coo', 'ui-qa', 'harness-engineer', 'cho']);
    expect(migrated.map((entry) => entry.token_sha256)).toEqual(
      before.map((entry) => entry.token_sha256),
    );
    // An existing principal the reviewed inventory does not name stays untouched.
    expect(migrated[3]).toEqual(before[3]);

    const parsed = parseMachinePrincipals(migratedRaw);
    expect(parsed.map((principal) => principal.id)).toEqual([
      'coo',
      'ui-qa',
      'harness-engineer',
      'cho',
    ]);
    expect(parsed.map((principal) => [...principal.allowedUuids])).toEqual([
      APPROVED_PRODUCTION_SCOPE,
      APPROVED_PRODUCTION_SCOPE,
      HARNESS_SCOPE,
      [],
    ]);
  });

  it('is idempotent and reports migration completion', () => {
    const before = JSON.stringify(legacy(['coo', 'harness-engineer', 'ui-qa']));
    expect(isMigrationComplete(before, INVENTORY)).toBe(false);
    const once = mergeMachinePrincipalScopes(before, INVENTORY);
    const twice = mergeMachinePrincipalScopes(once, INVENTORY);
    expect(twice).toBe(once);
    expect(isMigrationComplete(once, INVENTORY)).toBe(true);
    expect(isMigrationComplete('{broken', INVENTORY)).toBe(false);
  });

  it('refuses to invent a principal or silently replace a different scope', () => {
    const roles = legacy(['coo', 'harness-engineer', 'ui-qa']);
    expect(() => mergeMachinePrincipalScopes(JSON.stringify(roles.slice(1)), INVENTORY)).toThrow(
      /absent from the server configuration/,
    );

    const scoped = [{ ...roles[0], allowed_uuids: ['some-other-owned-0001'] }, roles[1], roles[2]];
    expect(() => mergeMachinePrincipalScopes(JSON.stringify(scoped), INVENTORY)).toThrow(
      /different allowed_uuids scope/,
    );
    const replaced = JSON.parse(
      mergeMachinePrincipalScopes(JSON.stringify(scoped), INVENTORY, { replace: true }),
    ) as Array<Record<string, unknown>>;
    expect(replaced[0].token_sha256).toBe(roles[0].token_sha256);
    expect(replaced[0].allowed_uuids).toEqual(APPROVED_PRODUCTION_SCOPE);
  });

  it('rejects unsafe existing principal shapes instead of guessing', () => {
    const valid = { id: 'coo', token_sha256: fingerprint(token()) };
    const cases = [
      '{broken',
      JSON.stringify([]),
      JSON.stringify([{ ...valid, write: true }]),
      JSON.stringify([{ id: 'coo', token_sha256: 'A'.repeat(64) }]),
      JSON.stringify([{ id: 'coo', token_sha256: 'a'.repeat(63) }]),
      JSON.stringify([valid, valid]),
      JSON.stringify([{ ...valid, allowed_uuids: 'gmhjl0et6iq9jqcwyatpmbbb' }]),
      JSON.stringify([
        { ...valid, allowed_uuids: ['gmhjl0et6iq9jqcwyatpmbbb', 'gmhjl0et6iq9jqcwyatpmbbb'] },
      ]),
      JSON.stringify([{ ...valid, allowed_uuids: ['not a uuid'] }]),
    ];
    for (const value of cases) {
      expect(() => mergeMachinePrincipalScopes(value, INVENTORY)).toThrow();
    }
  });
});
