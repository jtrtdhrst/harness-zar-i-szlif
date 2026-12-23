import { createHash, randomBytes } from 'node:crypto';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createHttpApp } from '../lib/http-server.js';
import {
  parseMachinePrincipals,
  machinePrincipalWarnings,
  verifyMachinePrincipal,
} from '../lib/machine-auth.js';

function token(): string {
  return randomBytes(32).toString('base64url');
}
function fingerprint(value: string): string {
  return createHash('sha256').update(value).digest('hex');
}

describe('non-interactive machine principal isolation', () => {
  it('requires strict, unique, well-formed opt-in configuration', () => {
    expect(parseMachinePrincipals(undefined)).toEqual([]);
    expect(parseMachinePrincipals('')).toEqual([]);
    expect(() => parseMachinePrincipals('{broken')).toThrow('JSON array');
    expect(() => parseMachinePrincipals('[]')).toThrow('1–32');
    expect(() =>
      parseMachinePrincipals(JSON.stringify([{ id: 'coo', token_sha256: 'abc' }])),
    ).toThrow();
    expect(() =>
      parseMachinePrincipals(JSON.stringify([{ id: 'CoO', token_sha256: 'a'.repeat(64) }])),
    ).toThrow();
    expect(() =>
      parseMachinePrincipals(
        JSON.stringify([{ id: 'coo', token_sha256: 'a'.repeat(64), write: true }]),
      ),
    ).toThrow();
    expect(() =>
      parseMachinePrincipals(
        JSON.stringify([
          { id: 'coo', token_sha256: 'a'.repeat(64) },
          { id: 'coo', token_sha256: 'b'.repeat(64) },
        ]),
      ),
    ).toThrow('Duplicate');
    expect(() =>
      parseMachinePrincipals(
        JSON.stringify([
          { id: 'coo', token_sha256: 'a'.repeat(64) },
          { id: 'cho', token_sha256: 'a'.repeat(64) },
        ]),
      ),
    ).toThrow('Duplicate');
  });

  it('recognizes only each principal own high-entropy bearer', () => {
    const coo = token();
    const cho = token();
    const principals = parseMachinePrincipals(
      JSON.stringify([
        { id: 'coo', token_sha256: fingerprint(coo) },
        { id: 'cho', token_sha256: fingerprint(cho) },
      ]),
    );
    expect(verifyMachinePrincipal('Bearer ' + coo, principals)).toBe('coo');
    expect(verifyMachinePrincipal('Bearer ' + cho, principals)).toBe('cho');
    expect(verifyMachinePrincipal('Bearer ' + token(), principals)).toBeNull();
    expect(verifyMachinePrincipal(coo, principals)).toBeNull();
    expect(verifyMachinePrincipal('Bearer short', principals)).toBeNull();
    expect(verifyMachinePrincipal(null, principals)).toBeNull();
    expect(verifyMachinePrincipal('Bearer ' + coo, [])).toBeNull();
  });

  it('parses an explicit per-principal UUID read scope', () => {
    const secret = token();
    const tokenSha256 = fingerprint(secret);
    const principals = parseMachinePrincipals(
      JSON.stringify([
        {
          id: 'ui-qa',
          token_sha256: tokenSha256,
          allowed_uuids: ['app-own-12345678', 'service-own-12345678'],
        },
      ]),
    );

    expect(principals).toEqual([
      {
        id: 'ui-qa',
        fingerprint: Buffer.from(tokenSha256, 'hex'),
        allowedUuids: ['app-own-12345678', 'service-own-12345678'],
      },
    ]);
    expect(() =>
      parseMachinePrincipals(
        JSON.stringify([
          { id: 'ui-qa', token_sha256: tokenSha256, allowed_uuids: ['not a uuid'] },
        ]),
      ),
    ).toThrow('allowed_uuids');
  });

  it('warns about scope-less principals without leaking fingerprints', () => {
    const coo = token();
    const principals = parseMachinePrincipals(
      JSON.stringify([
        {
          id: 'coo',
          token_sha256: fingerprint(coo),
          allowed_uuids: ['gmhjl0et6iq9jqcwyatpmbbb'],
        },
        { id: 'ui-qa', token_sha256: fingerprint(token()) },
      ]),
    );
    const warnings = machinePrincipalWarnings(principals);
    expect(warnings).toHaveLength(1);
    expect(warnings[0]).toContain('ui-qa');
    expect(warnings.join('\n')).not.toMatch(/[a-f0-9]{64}/);
  });

  it('routes an authenticated machine to read-only tools while rejecting writes and strangers', async () => {
    const uiQa = token();
    const serviceUuid = 'f7smgdueq8frlex9lfhp9iji';
    const componentUuid = '4stkxzxvghaogtvnqpymacll';
    const approvedImage = 'ghcr.io/jtrtdhrst/coolify-mcp@sha256:' + 'c'.repeat(64);
    const catalogDir = mkdtempSync(join(tmpdir(), 'zis-machine-release-'));
    const catalogFile = join(catalogDir, 'catalog.json');
    const oldCatalogFile = process.env.COOLIFY_RELEASE_CATALOG_FILE;
    writeFileSync(catalogFile, JSON.stringify({
      schema_version: 1,
      targets: [{
        uuid: serviceUuid,
        kind: 'service',
        component_uuid: componentUuid,
        source_sha: 'a'.repeat(40),
        image: approvedImage,
        promotion: 'manual',
      }],
    }), { mode: 0o600 });
    process.env.COOLIFY_RELEASE_CATALOG_FILE = catalogFile;
    // No COOLIFY_ZIS_RELEASE_TOOLS: the scoped machine observer must register on its own.
    const app = createHttpApp({
      coolify: { baseUrl: 'http://127.0.0.1:1', accessToken: 'unusable-test-token' },
      publicUrl: 'https://mcp.example.com',
      accessTokenTtl: 3600,
      refreshTokenTtl: 28800,
      stateFile: '',
      readonly: false,
      machinePrincipals: parseMachinePrincipals(
        JSON.stringify([{
          id: 'ui-qa',
          token_sha256: fingerprint(uiQa),
          allowed_uuids: [serviceUuid, componentUuid],
        }]),
      ),
    });
    const originalFetch = global.fetch;
    let id = 1;
    async function call(
      bearer: string | null,
      method: string,
      params: unknown,
    ): Promise<{
      status: number;
      json: {
        result?: {
          tools?: Array<{ name: string }>;
          isError?: boolean;
          content?: Array<{ text?: string }>;
        };
        error?: unknown;
      };
    }> {
      const headers: Record<string, string> = {
        accept: 'application/json, text/event-stream',
        'content-type': 'application/json',
      };
      if (bearer !== null) headers.authorization = 'Bearer ' + bearer;
      const response = await app.fetch(
        new Request('https://mcp.example.com/mcp', {
          method: 'POST',
          headers,
          body: JSON.stringify({ jsonrpc: '2.0', id: id++, method, params }),
        }),
      );
      const body = await response.text();
      const data = body.match(/^data: (.*)$/m);
      return { status: response.status, json: data ? JSON.parse(data[1]) : JSON.parse(body) };
    }
    try {
      const listed = await call(uiQa, 'tools/list', {});
      expect(listed.status).toBe(200);
      const names = (listed.json.result?.tools ?? []).map((x) => x.name);
      expect(names).toContain('get_version');
      expect(names).toContain('list_servers');
      expect(names).toContain('observe_application_runtime');
      expect(names).not.toContain('deploy_application');
      expect(names).not.toContain('delete_application');
      expect(names).not.toContain('application_logs');
      expect(names).not.toContain('get_database');
      expect(names).not.toContain('release_catalog');
      expect(names).not.toContain('release_inventory');
      expect(names).not.toContain('release_status');
      expect(names).not.toContain('release_drift');
      expect(names).not.toContain('release_preflight');
      expect(names).toHaveLength(7);

      const version = await call(uiQa, 'tools/call', { name: 'get_mcp_version', arguments: {} });
      expect(version.status).toBe(200);
      expect(version.json.result?.isError).not.toBe(true);
      expect(JSON.stringify(version.json.result)).toContain('3.10.1');

      const upstreamResponses: unknown[] = [
        [],
        [],
        {
          uuid: serviceUuid,
          name: 'coolify-mcp',
          status: 'running:healthy',
          applications: [{ uuid: componentUuid, image: approvedImage, status: 'running:healthy' }],
        },
        {
          id: 1,
          uuid: componentUuid,
          name: 'harness-coolify-mcp',
          status: 'running:healthy',
          git_branch: 'main',
          git_commit_sha: 'a'.repeat(40),
          base_directory: '/mcp/coolify-mcp',
          watch_paths: 'mcp/coolify-mcp/**',
          build_pack: 'dockerfile',
          settings: {
            use_build_secrets: true,
            is_build_server_enabled: false,
            custom_internal_name: 'must-not-leak-setting',
          },
          manual_webhook_secret_github: 'must-not-leak',
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-02T00:00:00Z',
        },
        {
          count: 1,
          deployments: [
            {
              id: 2,
              uuid: 'deployment-row-1',
              deployment_uuid: 'deployment-1',
              application_uuid: componentUuid,
              status: 'finished',
              commit: 'a'.repeat(40),
              force_rebuild: false,
              is_webhook: true,
              is_api: false,
              restart_only: false,
              created_at: '2026-01-03T00:00:00Z',
              updated_at: '2026-01-03T00:05:00Z',
              logs: 'must-not-leak-either',
            },
          ],
        },
        { current: approvedImage, images: [] },
      ];
      const upstreamUrls: string[] = [];
      global.fetch = (async (input: RequestInfo | URL) => {
        const url = new URL(input instanceof Request ? input.url : String(input));
        upstreamUrls.push(url.pathname + url.search);
        const payload = upstreamResponses.shift();
        return new Response(JSON.stringify(payload), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }) as typeof fetch;
      const broadRead = await call(uiQa, 'tools/call', {
        name: 'release_inventory', arguments: {},
      });
      expect(broadRead.json.error || broadRead.json.result?.isError).toBeTruthy();
      expect(upstreamUrls).toEqual([]);
      const applications = await call(uiQa, 'tools/call', {
        name: 'list_applications', arguments: {},
      });
      const deployments = await call(uiQa, 'tools/call', {
        name: 'list_deployments', arguments: {},
      });
      expect(applications.status).toBe(200);
      expect(applications.json.result?.isError).not.toBe(true);
      expect(deployments.status).toBe(200);
      expect(deployments.json.result?.isError).not.toBe(true);
      const observation = await call(uiQa, 'tools/call', {
        name: 'observe_application_runtime',
        arguments: { uuid: serviceUuid },
      });
      expect(observation.status).toBe(200);
      expect(observation.json.result?.isError).not.toBe(true);
      const observationData = JSON.parse(
        observation.json.result?.content?.[0]?.text ?? 'null',
      ) as {
        provenance_status: string;
        provenance_verified: boolean;
        coolify_reported_rollback_image_reference: string | null;
        runtime_image_digest: string | null;
        runtime_source_sha: string | null;
        observation_gaps: string[];
        build_secrets: boolean | 'unknown';
        build_pack: string | null;
        build_server_enabled: boolean | null;
      };
      expect(observationData.provenance_status).toBe('NOT_VERIFIED');
      expect(observationData.provenance_verified).toBe(false);
      expect(observationData.build_secrets).toBe(true);
      expect(observationData.build_pack).toBe('dockerfile');
      expect(observationData.build_server_enabled).toBe(false);
      expect(observationData.coolify_reported_rollback_image_reference).toBe(approvedImage);
      expect(observationData.runtime_image_digest).toBeNull();
      expect(observationData.runtime_source_sha).toBeNull();
      expect(observationData.observation_gaps).toContain('actual_runtime_image_unavailable');
      expect(observationData.observation_gaps).toContain('runtime_source_sha_unavailable');
      expect(JSON.stringify(observationData)).toContain('mcp/coolify-mcp/**');
      expect(JSON.stringify(observationData)).not.toContain('must-not-leak');
      expect(JSON.stringify(observationData)).not.toContain('must-not-leak-either');
      expect(upstreamUrls).toEqual([
        // Scoped lists are filtered locally, so no upstream page is requested.
        '/api/v1/applications',
        '/api/v1/deployments',
        '/api/v1/services/' + serviceUuid,
        '/api/v1/applications/' + componentUuid,
        '/api/v1/deployments/applications/' + componentUuid + '?skip=0&take=5',
        '/api/v1/applications/' + componentUuid + '/rollback-images',
      ]);

      const foreign = await call(uiQa, 'tools/call', {
        name: 'observe_application_runtime',
        arguments: { uuid: 'z'.repeat(24) },
      });
      expect(foreign.status).toBe(200);
      expect(foreign.json.result?.content?.[0]?.text).toContain(
        'outside this machine principal UUID scope',
      );
      expect(upstreamUrls).toHaveLength(6);

      // No catalog configured: the scoped machine still gets only the
      // sanitized native observation, with every unproven field reported.
      delete process.env.COOLIFY_RELEASE_CATALOG_FILE;
      upstreamResponses.push(
        {
          id: 1,
          uuid: componentUuid,
          name: 'harness-coolify-mcp',
          status: 'running:healthy',
          git_branch: 'main',
          git_commit_sha: 'a'.repeat(40),
          base_directory: '/mcp/coolify-mcp',
          watch_paths: 'mcp/coolify-mcp/**',
          build_pack: 'dockerfile',
          settings: {
            use_build_secrets: true,
            is_build_server_enabled: false,
            custom_internal_name: 'must-not-leak-setting',
          },
          manual_webhook_secret_github: 'must-not-leak',
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-02T00:00:00Z',
        },
        {
          count: 1,
          deployments: [
            {
              id: 2,
              uuid: 'deployment-row-1',
              deployment_uuid: 'deployment-1',
              application_uuid: componentUuid,
              status: 'finished',
              commit: 'a'.repeat(40),
              force_rebuild: false,
              is_webhook: true,
              is_api: false,
              restart_only: false,
              created_at: '2026-01-03T00:00:00Z',
              updated_at: '2026-01-03T00:05:00Z',
              logs: 'must-not-leak-either',
            },
          ],
        },
        { current: approvedImage, images: [] },
      );
      const native = await call(uiQa, 'tools/call', {
        name: 'observe_application_runtime',
        arguments: { uuid: componentUuid },
      });
      expect(native.status).toBe(200);
      expect(native.json.result?.isError).not.toBe(true);
      const nativeData = JSON.parse(native.json.result?.content?.[0]?.text ?? 'null') as {
        provenance_status: string;
        provenance_verified: boolean;
        release_authorized: boolean;
        production_e2e_verified: boolean;
        coolify_reported_rollback_image_reference: string | null;
        runtime_image_digest: string | null;
        runtime_source_sha: string | null;
        observation_gaps: string[];
        application: { name: string };
        latest_deployments: unknown[];
        build_secrets: boolean | 'unknown';
        build_pack: string | null;
        build_server_enabled: boolean | null;
      };
      expect(nativeData.provenance_status).toBe('NOT_VERIFIED');
      expect(nativeData.provenance_verified).toBe(false);
      expect(nativeData.release_authorized).toBe(false);
      expect(nativeData.production_e2e_verified).toBe(false);
      expect(nativeData.build_secrets).toBe(true);
      expect(nativeData.build_pack).toBe('dockerfile');
      expect(nativeData.build_server_enabled).toBe(false);
      expect(nativeData.coolify_reported_rollback_image_reference).toBe(approvedImage);
      expect(nativeData.runtime_image_digest).toBeNull();
      expect(nativeData.runtime_source_sha).toBeNull();
      expect(nativeData.observation_gaps).toContain('release_catalog_not_mounted');
      expect(nativeData.observation_gaps).toContain('actual_runtime_image_unavailable');
      expect(nativeData.observation_gaps).toContain('runtime_source_sha_unavailable');
      expect(nativeData.application.name).toBe('harness-coolify-mcp');
      expect(nativeData.latest_deployments).toHaveLength(1);
      expect(JSON.stringify(nativeData)).not.toContain('must-not-leak');
      expect(upstreamUrls.slice(-3)).toEqual([
        '/api/v1/applications/' + componentUuid,
        '/api/v1/deployments/applications/' + componentUuid + '?skip=0&take=5',
        '/api/v1/applications/' + componentUuid + '/rollback-images',
      ]);
      expect(upstreamUrls).toHaveLength(9);

      // A foreign UUID stays denied before any upstream call without a catalog.
      const foreignWithoutCatalog = await call(uiQa, 'tools/call', {
        name: 'observe_application_runtime',
        arguments: { uuid: 'z'.repeat(24) },
      });
      expect(foreignWithoutCatalog.json.result?.content?.[0]?.text).toContain(
        'outside this machine principal UUID scope',
      );
      expect(upstreamUrls).toHaveLength(9);

      // A configured-but-missing catalog stays fail-closed: no native read.
      process.env.COOLIFY_RELEASE_CATALOG_FILE = join(catalogDir, 'missing.json');
      const invalidCatalog = await call(uiQa, 'tools/call', {
        name: 'observe_application_runtime',
        arguments: { uuid: componentUuid },
      });
      expect(invalidCatalog.json.result?.content?.[0]?.text).toContain(
        'release_catalog_missing',
      );
      expect(upstreamUrls).toHaveLength(9);

      const write = await call(uiQa, 'tools/call', {
        name: 'deploy_application',
        arguments: { uuid: 'aaaaaaaaaaaaaaaaaaaa' },
      });
      expect(write.json.error || write.json.result?.isError).toBeTruthy();

      const stranger = await call(token(), 'tools/list', {});
      expect(stranger.status).toBe(401);
      const missing = await call(null, 'tools/list', {});
      expect(missing.status).toBe(401);
    } finally {
      global.fetch = originalFetch;
      app.provider.flush();
      if (oldCatalogFile === undefined) delete process.env.COOLIFY_RELEASE_CATALOG_FILE;
      else process.env.COOLIFY_RELEASE_CATALOG_FILE = oldCatalogFile;
      rmSync(catalogDir, { recursive: true, force: true });
    }
  });

  it('does not turn off existing Cloudflare Access requirements', () => {
    expect(() =>
      createHttpApp({
        coolify: { baseUrl: 'https://coolify.example.com', accessToken: 'x' },
        publicUrl: 'https://mcp.example.com',
        accessTokenTtl: 3600,
        refreshTokenTtl: 28800,
        stateFile: '',
        readonly: true,
        machinePrincipals: parseMachinePrincipals(
          JSON.stringify([{ id: 'coo', token_sha256: 'a'.repeat(64) }]),
        ),
        cfAccess: { issuer: 'https://team.cloudflareaccess.com', audience: 'audience' },
      }),
    ).toThrow('Cloudflare Access');
  });
});
