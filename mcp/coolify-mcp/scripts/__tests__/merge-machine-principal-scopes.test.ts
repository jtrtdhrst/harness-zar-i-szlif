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
  native_git_migrations: Array<{
    service: string;
    production_coolify_uuid: string;
    rollback_coolify_uuid: string;
  }>;
};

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
  it('pins the checked-in inventory to the reviewed coolify-mcp release lane', () => {
    const inventory = parseScopeInventory(INVENTORY);
    expect(inventory.service).toBe('coolify-mcp');
    const lane = RELEASE_LANES.native_git_migrations.find((row) => row.service === 'coolify-mcp');
    expect(lane).toBeDefined();
    const authorized = new Set([lane!.production_coolify_uuid, lane!.rollback_coolify_uuid]);
    const used = new Set<string>();
    for (const [, uuids] of inventory.principals) {
      expect(uuids.length).toBeGreaterThan(0);
      for (const uuid of uuids) {
        expect(authorized.has(uuid)).toBe(true);
        used.add(uuid);
      }
    }
    // No target beyond the reviewed production/rollback pair, and both are used.
    expect([...used].sort()).toEqual([...authorized].sort());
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
      ['gmhjl0et6iq9jqcwyatpmbbb', 'f7smgdueq8frlex9lfhp9iji'],
      ['gmhjl0et6iq9jqcwyatpmbbb', 'f7smgdueq8frlex9lfhp9iji'],
      ['gmhjl0et6iq9jqcwyatpmbbb', 'f7smgdueq8frlex9lfhp9iji'],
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
    expect(replaced[0].allowed_uuids).toEqual([
      'gmhjl0et6iq9jqcwyatpmbbb',
      'f7smgdueq8frlex9lfhp9iji',
    ]);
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
