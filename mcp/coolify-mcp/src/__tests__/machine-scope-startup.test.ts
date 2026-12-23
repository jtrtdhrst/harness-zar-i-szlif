import { createHash, randomBytes } from 'node:crypto';
import { describe, expect, it } from '@jest/globals';
import { createHttpApp } from '../lib/http-server.js';
import {
  applyMachineScopeInventory,
  machinePrincipalWarnings,
  machinePrincipalsFromEnv,
  readMachineScopeInventory,
  verifyMachinePrincipal,
} from '../lib/machine-auth.js';
import { parseScopeInventory } from '../lib/machine-scope-inventory.mjs';

// `npm test` runs with mcp/coolify-mcp as the working directory.
const INVENTORY = readMachineScopeInventory();
const INVENTORY_DOCUMENT = parseScopeInventory(INVENTORY);
const SCOPES = INVENTORY_DOCUMENT.principals;
const COOLIFY_UUIDS = ['gmhjl0et6iq9jqcwyatpmbbb', 'f7smgdueq8frlex9lfhp9iji'];
const PRODUCT_UUIDS = ['k0vwdsjazxguvgmh4qixjgxn', 'xevk2uwgf7lgbnflyvwkaoqp'];
const HARNESS_UUIDS = [...COOLIFY_UUIDS, ...PRODUCT_UUIDS];
const APPROVED_UUIDS = SCOPES.get('coo')!;

function token(): string {
  return randomBytes(32).toString('base64url');
}

function fingerprint(value: string): string {
  return createHash('sha256').update(value).digest('hex');
}

function legacy(ids: readonly string[]): Array<{ id: string; token_sha256: string }> {
  return ids.map((id) => ({ id, token_sha256: fingerprint(token()) }));
}

describe('startup application of the reviewed machine scope inventory', () => {
  it('applies the bundled reviewed inventory while preserving ids, fingerprints and unlisted entries', () => {
    expect(INVENTORY_DOCUMENT.service).toBe('coolify-mcp');
    expect(SCOPES.get('coo')).toEqual(APPROVED_UUIDS);
    expect(SCOPES.get('harness-engineer')).toEqual(HARNESS_UUIDS);
    // COO and UI QA keep the Coolify pair and add the approved production targets.
    expect(SCOPES.get('ui-qa')).toEqual(APPROVED_UUIDS);
    expect(APPROVED_UUIDS.slice(0, COOLIFY_UUIDS.length)).toEqual(COOLIFY_UUIDS);
    expect(APPROVED_UUIDS.length).toBeGreaterThan(COOLIFY_UUIDS.length);
    expect(new Set(APPROVED_UUIDS).size).toBe(APPROVED_UUIDS.length);

    const before = legacy(['coo', 'ui-qa', 'harness-engineer', 'cho']);
    const principals = machinePrincipalsFromEnv(
      { MCP_MACHINE_PRINCIPALS_JSON: JSON.stringify(before) },
      INVENTORY,
    );

    expect(principals.map((principal) => principal.id)).toEqual([
      'coo',
      'ui-qa',
      'harness-engineer',
      'cho',
    ]);
    expect(principals.map((principal) => principal.fingerprint.toString('hex'))).toEqual(
      before.map((entry) => entry.token_sha256),
    );
    expect(principals.map((principal) => [...principal.allowedUuids])).toEqual([
      APPROVED_UUIDS,
      APPROVED_UUIDS,
      HARNESS_UUIDS,
      [],
    ]);
    // The one unlisted principal stays fail-closed and is surfaced, not guessed.
    expect(machinePrincipalWarnings(principals)).toEqual([
      'machine principal "cho" has no allowed_uuids; only metadata tools are exposed',
    ]);
  });

  it('keeps machine mode disabled for an absent or empty variable without reading the inventory', () => {
    expect(machinePrincipalsFromEnv({}, '{not an inventory')).toEqual([]);
    expect(
      machinePrincipalsFromEnv({ MCP_MACHINE_PRINCIPALS_JSON: '' }, '{not an inventory'),
    ).toEqual([]);
    expect(
      machinePrincipalsFromEnv(
        { MCP_MACHINE_PRINCIPALS_JSON: '', MCP_ADDITIONAL_MACHINE_PRINCIPALS_JSON: '' },
        '{not an inventory',
      ),
    ).toEqual([]);
  });

  it('merges a separate protected additional-principals configuration without rewriting the existing one', () => {
    const existing = legacy(['coo', 'ui-qa', 'harness-engineer']);
    const existingRaw = JSON.stringify(existing);
    const productSecret = token();
    const productToken = fingerprint(productSecret);
    const additionalRaw = JSON.stringify([
      { id: 'harness-product', token_sha256: productToken, allowed_uuids: PRODUCT_UUIDS },
    ]);
    const env = {
      MCP_MACHINE_PRINCIPALS_JSON: existingRaw,
      MCP_ADDITIONAL_MACHINE_PRINCIPALS_JSON: additionalRaw,
    };
    const principals = machinePrincipalsFromEnv(env, INVENTORY);

    expect(principals.map((principal) => principal.id)).toEqual([
      'coo',
      'ui-qa',
      'harness-engineer',
      'harness-product',
    ]);
    expect(principals.map((principal) => principal.fingerprint.toString('hex'))).toEqual([
      ...existing.map((entry) => entry.token_sha256),
      productToken,
    ]);
    expect(principals.map((principal) => [...principal.allowedUuids])).toEqual([
      APPROVED_UUIDS,
      APPROVED_UUIDS,
      HARNESS_UUIDS,
      PRODUCT_UUIDS,
    ]);
    // The additional principal authenticates with its own bearer only.
    expect(verifyMachinePrincipal('Bearer ' + productSecret, principals)).toBe('harness-product');
    expect(verifyMachinePrincipal('Bearer ' + token(), principals)).toBeNull();
    // Both protected values are read, never rewritten.
    expect(env.MCP_MACHINE_PRINCIPALS_JSON).toBe(existingRaw);
    expect(env.MCP_ADDITIONAL_MACHINE_PRINCIPALS_JSON).toBe(additionalRaw);
  });

  it('rejects an additional configuration that collides with the existing identities', () => {
    const existing = legacy(['coo', 'ui-qa', 'harness-engineer']);
    const base = JSON.stringify(existing);
    const duplicateId = JSON.stringify([{ id: 'coo', token_sha256: fingerprint(token()) }]);
    const duplicateFingerprint = JSON.stringify([
      { id: 'harness-product', token_sha256: existing[0].token_sha256 },
    ]);
    expect(() =>
      machinePrincipalsFromEnv(
        { MCP_MACHINE_PRINCIPALS_JSON: base, MCP_ADDITIONAL_MACHINE_PRINCIPALS_JSON: duplicateId },
        INVENTORY,
      ),
    ).toThrow(/Duplicate/);
    expect(() =>
      machinePrincipalsFromEnv(
        {
          MCP_MACHINE_PRINCIPALS_JSON: base,
          MCP_ADDITIONAL_MACHINE_PRINCIPALS_JSON: duplicateFingerprint,
        },
        INVENTORY,
      ),
    ).toThrow(/Duplicate/);
    // A valid additional value never masks a malformed existing one.
    expect(() =>
      machinePrincipalsFromEnv(
        {
          MCP_MACHINE_PRINCIPALS_JSON: '{broken',
          MCP_ADDITIONAL_MACHINE_PRINCIPALS_JSON: duplicateId,
        },
        INVENTORY,
      ),
    ).toThrow(/MCP_MACHINE_PRINCIPALS_JSON/);
    expect(() =>
      machinePrincipalsFromEnv(
        { MCP_MACHINE_PRINCIPALS_JSON: base, MCP_ADDITIONAL_MACHINE_PRINCIPALS_JSON: '{broken' },
        INVENTORY,
      ),
    ).toThrow(/MCP_ADDITIONAL_MACHINE_PRINCIPALS_JSON must be a JSON array/);
  });

  it('still fails closed for an additional-only configuration', () => {
    const product = JSON.stringify([
      { id: 'harness-product', token_sha256: fingerprint(token()), allowed_uuids: PRODUCT_UUIDS },
    ]);
    expect(() =>
      machinePrincipalsFromEnv({ MCP_ADDITIONAL_MACHINE_PRINCIPALS_JSON: product }, INVENTORY),
    ).toThrow(/absent from the server configuration/);
  });

  it('fails closed when the bundled inventory cannot be read', () => {
    expect(() =>
      readMachineScopeInventory(new URL('file:///nonexistent/machine-principal-scopes.json')),
    ).toThrow(/reviewed machine scope inventory is unavailable/);
  });

  it('accepts an already-identical scope and never silently replaces a different one', () => {
    const [coo, ...rest] = legacy(['coo', 'ui-qa', 'harness-engineer']);
    const identical = machinePrincipalsFromEnv(
      {
        MCP_MACHINE_PRINCIPALS_JSON: JSON.stringify([
          { ...coo, allowed_uuids: [...APPROVED_UUIDS] },
          ...rest,
        ]),
      },
      INVENTORY,
    );
    expect([...identical[0].allowedUuids]).toEqual(APPROVED_UUIDS);
    expect(() =>
      machinePrincipalsFromEnv(
        {
          MCP_MACHINE_PRINCIPALS_JSON: JSON.stringify([
            { ...coo, allowed_uuids: ['some-other-owned-0001'] },
            ...rest,
          ]),
        },
        INVENTORY,
      ),
    ).toThrow(/different allowed_uuids scope/);
  });

  it('refuses an inventory that names a principal the deployment does not configure', () => {
    const roles = legacy(['coo', 'ui-qa']);
    expect(() =>
      machinePrincipalsFromEnv({ MCP_MACHINE_PRINCIPALS_JSON: JSON.stringify(roles) }, INVENTORY),
    ).toThrow(/absent from the server configuration: harness-engineer/);
  });

  it('rejects a malformed, broadening or unapproved inventory', () => {
    const uuid = COOLIFY_UUIDS[0];
    const base = { schema_version: 1, service: 'coolify-mcp' };
    const principals = JSON.stringify(legacy(['coo', 'ui-qa', 'harness-engineer']));
    const cases = [
      '{broken',
      '[]',
      JSON.stringify({ ...base, service: 'other-mcp', principals: { coo: [uuid] } }),
      JSON.stringify({ ...base, schema_version: 2, principals: { coo: [uuid] } }),
      JSON.stringify({ ...base, principals: {} }),
      JSON.stringify({ ...base, principals: { coo: [] } }),
      JSON.stringify({ ...base, principals: { coo: ['*'] } }),
      JSON.stringify({ ...base, principals: { coo: [uuid, uuid] } }),
      JSON.stringify({ ...base, principals: { coo: [uuid] }, extra: true }),
      JSON.stringify({ ...base, principals: { 'coo!': [uuid] } }),
    ];
    for (const inventory of cases) {
      expect(() => applyMachineScopeInventory(principals, inventory)).toThrow();
    }
  });

  it('rejects malformed or duplicate principal identities before applying scope', () => {
    const valid = { id: 'coo', token_sha256: fingerprint(token()) };
    const cases = [
      '{broken',
      '[]',
      JSON.stringify([{ ...valid, write: true }]),
      JSON.stringify([{ id: 'coo', token_sha256: 'A'.repeat(64) }]),
      JSON.stringify([valid, valid]),
      JSON.stringify([valid, { id: 'ui-qa', token_sha256: valid.token_sha256 }]),
      JSON.stringify([{ ...valid, allowed_uuids: ['not a uuid'] }]),
      JSON.stringify([{ ...valid, allowed_uuids: [COOLIFY_UUIDS[0], COOLIFY_UUIDS[0]] }]),
    ];
    for (const principals of cases) {
      expect(() => applyMachineScopeInventory(principals, INVENTORY)).toThrow();
    }
  });

  it('routes the startup-derived scope to own-target reads only, with no write tools', async () => {
    const originalFetch = global.fetch;
    const coo = token();
    const uiQa = token();
    const harness = token();
    const cho = token();
    const rawPrincipals = JSON.stringify([
      { id: 'coo', token_sha256: fingerprint(coo) },
      { id: 'ui-qa', token_sha256: fingerprint(uiQa) },
      { id: 'harness-engineer', token_sha256: fingerprint(harness) },
      { id: 'cho', token_sha256: fingerprint(cho) },
    ]);
    const machinePrincipals = machinePrincipalsFromEnv(
      { MCP_MACHINE_PRINCIPALS_JSON: rawPrincipals },
      INVENTORY,
    );
    // No COOLIFY_ZIS_RELEASE_TOOLS: the scoped machine observer must register on its own.
    const app = createHttpApp({
      coolify: { baseUrl: 'http://127.0.0.1:1', accessToken: 'unusable-test-token' },
      publicUrl: 'https://mcp.example.com',
      accessTokenTtl: 3600,
      refreshTokenTtl: 28800,
      stateFile: '',
      readonly: false,
      machinePrincipals,
    });
    const methods: string[] = [];
    // A Product delivery target from the Harness scope must be readable too.
    const productionTarget = PRODUCT_UUIDS[0];
    global.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(input instanceof Request ? input.url : String(input));
      methods.push(init?.method ?? (input instanceof Request ? input.method : 'GET'));
      const payload = url.pathname.endsWith('/applications')
        ? [
            { uuid: COOLIFY_UUIDS[0], name: 'own-app', status: 'running:healthy' },
            { uuid: productionTarget, name: 'own-production-app', status: 'running:healthy' },
            { uuid: PRODUCT_UUIDS[1], name: 'own-product-mcp-host', status: 'running:healthy' },
            { uuid: 'foreign-owned-0001', name: 'foreign', status: 'running:healthy' },
          ]
        : { message: 'unexpected fixture endpoint' };
      return new Response(JSON.stringify(payload), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      });
    }) as typeof fetch;

    let requestId = 1;
    async function call(
      bearer: string,
      method: string,
      params: unknown,
    ): Promise<{
      status: number;
      json: {
        result?: {
          tools?: Array<{ name: string }>;
          content?: Array<{ text?: string }>;
          isError?: boolean;
        };
        error?: unknown;
      };
    }> {
      const response = await app.fetch(
        new Request('https://mcp.example.com/mcp', {
          method: 'POST',
          headers: {
            accept: 'application/json, text/event-stream',
            'content-type': 'application/json',
            authorization: `Bearer ${bearer}`,
          },
          body: JSON.stringify({ jsonrpc: '2.0', id: requestId++, method, params }),
        }),
      );
      const body = await response.text();
      const data = body.match(/^data: (.*)$/m);
      return { status: response.status, json: data ? JSON.parse(data[1]) : JSON.parse(body) };
    }

    try {
      const listed = await call(harness, 'tools/list', {});
      const names = (listed.json.result?.tools ?? []).map((tool) => tool.name);
      expect(names).toContain('list_applications');
      expect(names).not.toContain('deploy_application');
      expect(names).not.toContain('delete_application');

      const ownRead = await call(harness, 'tools/call', {
        name: 'list_applications',
        arguments: {},
      });
      const ownText = ownRead.json.result?.content?.[0]?.text ?? '';
      expect(ownRead.json.result?.isError).not.toBe(true);
      expect(ownText).toContain(COOLIFY_UUIDS[0]);
      expect(ownText).toContain(productionTarget);
      expect(ownText).toContain(PRODUCT_UUIDS[1]);
      expect(ownText).not.toContain('foreign-owned-0001');

      const beforeForeign = methods.length;
      // Both widened principals and Harness Engineer deny a foreign UUID before any upstream call.
      for (const bearer of [coo, uiQa, harness]) {
        const foreign = await call(bearer, 'tools/call', {
          name: 'observe_application_runtime',
          arguments: { uuid: 'foreign-owned-0001' },
        });
        expect(JSON.stringify(foreign.json)).toContain('outside this machine principal UUID scope');
      }
      expect(methods).toHaveLength(beforeForeign);

      const write = await call(uiQa, 'tools/call', {
        name: 'deploy_application',
        arguments: { uuid: COOLIFY_UUIDS[0] },
      });
      expect(write.json.error || write.json.result?.isError).toBeTruthy();

      // An unlisted principal keeps the metadata-only default from the startup path.
      const unlisted = await call(cho, 'tools/list', {});
      expect((unlisted.json.result?.tools ?? []).map((tool) => tool.name).sort()).toEqual([
        'get_mcp_version',
        'get_version',
      ]);
      expect(methods.every((method) => method === 'GET')).toBe(true);
    } finally {
      global.fetch = originalFetch;
      app.provider.flush();
    }
  });
});
