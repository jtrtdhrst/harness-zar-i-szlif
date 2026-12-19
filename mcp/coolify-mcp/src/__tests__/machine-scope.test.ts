import { createHash, randomBytes } from 'node:crypto';
import { afterEach, describe, expect, it } from '@jest/globals';
import { createHttpApp } from '../lib/http-server.js';
import { parseMachinePrincipals } from '../lib/machine-auth.js';

function token(): string {
  return randomBytes(32).toString('base64url');
}

function fingerprint(value: string): string {
  return createHash('sha256').update(value).digest('hex');
}

function rowsFromToolResult(text: string): Array<Record<string, unknown>> {
  const value = JSON.parse(text) as unknown;
  if (Array.isArray(value)) return value as Array<Record<string, unknown>>;
  if (
    typeof value === 'object' &&
    value !== null &&
    Array.isArray((value as { data?: unknown }).data)
  ) {
    return (value as { data: Array<Record<string, unknown>> }).data;
  }
  throw new Error('Expected a list-shaped MCP tool result');
}

describe('machine principal UUID scope and pagination', () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('isolates each principal and bounds list output even when Coolify ignores per_page', async () => {
    const uiQa = token();
    const harnessEngineer = token();
    const legacy = token();
    const qaApps = Array.from(
      { length: 12 },
      (_, index) => `app-qa-${String(index + 1).padStart(4, '0')}`,
    );
    const qaServices = Array.from(
      { length: 12 },
      (_, index) => `service-qa-${String(index + 1).padStart(4, '0')}`,
    );
    const qaServers = Array.from(
      { length: 12 },
      (_, index) => `server-qa-${String(index + 1).padStart(4, '0')}`,
    );
    const heApp = 'app-he-0001';
    const outsideApp = 'app-outside-0001';
    const heService = 'service-he-0001';
    const heServer = 'server-he-0001';
    const outsideService = 'service-outside-0001';
    const outsideServer = 'server-outside-0001';
    const qaAllowed = [...qaApps, ...qaServices, ...qaServers];
    const heAllowed = [heApp, heService, heServer];

    const applications = [
      ...qaApps.map((uuid) => ({
        uuid,
        name: uuid,
        status: 'running:healthy',
        git_repository: 'https://github.com/qa/private-app',
        manual_webhook_secret_github: 'must-not-leak',
      })),
      {
        uuid: heApp,
        name: heApp,
        status: 'running:healthy',
        git_repository: 'https://github.com/he/private-app',
      },
      {
        uuid: outsideApp,
        name: outsideApp,
        status: 'running:healthy',
        git_repository: 'https://github.com/other/private-app',
      },
    ];
    const services = [
      ...qaServices.map((uuid) => ({
        uuid,
        name: uuid,
        type: 'compose',
        status: 'running:healthy',
      })),
      { uuid: heService, name: heService, type: 'compose', status: 'running:healthy' },
      { uuid: outsideService, name: outsideService, type: 'compose', status: 'running:healthy' },
    ];
    const servers = [
      ...qaServers.map((uuid) => ({ uuid, name: uuid, ip: '192.0.2.1', status: 'running' })),
      { uuid: heServer, name: heServer, ip: '192.0.2.2', status: 'running' },
      { uuid: outsideServer, name: outsideServer, ip: '192.0.2.3', status: 'running' },
    ];
    const deployments = [
      ...qaApps.map((application_uuid, index) => ({
        id: index + 1,
        uuid: `deployment-qa-${String(index + 1).padStart(4, '0')}`,
        deployment_uuid: `deployment-qa-${String(index + 1).padStart(4, '0')}`,
        application_uuid,
        application_name: application_uuid,
        status: 'finished',
        commit: '1'.repeat(40),
        force_rebuild: false,
        is_webhook: true,
        is_api: false,
        restart_only: false,
        created_at: '2026-01-03T00:00:00Z',
      })),
      {
        id: 100,
        uuid: 'deployment-he-0001',
        deployment_uuid: 'deployment-he-0001',
        application_uuid: heApp,
        application_name: heApp,
        status: 'finished',
        commit: '2'.repeat(40),
        force_rebuild: false,
        is_webhook: true,
        is_api: false,
        restart_only: false,
        created_at: '2026-01-03T00:00:00Z',
        logs: 'must-not-leak',
      },
      {
        id: 101,
        uuid: 'deployment-outside-0001',
        deployment_uuid: 'deployment-outside-0001',
        application_uuid: outsideApp,
        application_name: outsideApp,
        status: 'finished',
        commit: '3'.repeat(40),
        force_rebuild: false,
        is_webhook: true,
        is_api: false,
        restart_only: false,
        created_at: '2026-01-03T00:00:00Z',
        logs: 'must-not-leak',
      },
    ];

    const app = createHttpApp({
      coolify: { baseUrl: 'http://127.0.0.1:1', accessToken: 'synthetic-upstream-token' },
      publicUrl: 'https://mcp.example.com',
      accessTokenTtl: 3600,
      refreshTokenTtl: 28800,
      stateFile: '',
      readonly: false,
      machinePrincipals: parseMachinePrincipals(
        JSON.stringify([
          { id: 'ui-qa', token_sha256: fingerprint(uiQa), allowed_uuids: qaAllowed },
          {
            id: 'harness-eng',
            token_sha256: fingerprint(harnessEngineer),
            allowed_uuids: heAllowed,
          },
          { id: 'legacy', token_sha256: fingerprint(legacy) },
        ]),
      ),
    });

    const methods: string[] = [];
    global.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(input instanceof Request ? input.url : String(input));
      methods.push(init?.method ?? (input instanceof Request ? input.method : 'GET'));
      const payload = url.pathname.endsWith('/applications')
        ? applications
        : url.pathname.endsWith('/services')
          ? services
          : url.pathname.endsWith('/servers')
            ? servers
            : url.pathname.endsWith('/deployments')
              ? deployments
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
          resources?: Array<unknown>;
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
      const qaTools = await call(uiQa, 'tools/list', {});
      expect(qaTools.status).toBe(200);
      expect(qaTools.json.result?.tools?.map((tool) => tool.name)).toContain('list_applications');
      expect(qaTools.json.result?.tools?.map((tool) => tool.name)).not.toContain('deploy');

      const qaApplications = await call(uiQa, 'tools/call', {
        name: 'list_applications',
        arguments: { page: 1, per_page: 3 },
      });
      const qaApplicationRows = rowsFromToolResult(
        qaApplications.json.result?.content?.[0]?.text ?? 'null',
      );
      expect(qaApplicationRows).toHaveLength(3);
      expect(qaApplicationRows.map((row) => row.uuid)).toEqual(qaApps.slice(0, 3));
      expect(JSON.stringify(qaApplicationRows)).not.toContain(heApp);
      expect(JSON.stringify(qaApplicationRows)).not.toContain(outsideApp);
      expect(JSON.stringify(qaApplicationRows)).not.toContain('must-not-leak');

      const heApplications = await call(harnessEngineer, 'tools/call', {
        name: 'list_applications',
        arguments: { page: 1, per_page: 3 },
      });
      const heApplicationRows = rowsFromToolResult(
        heApplications.json.result?.content?.[0]?.text ?? 'null',
      );
      expect(heApplicationRows.map((row) => row.uuid)).toEqual([heApp]);
      expect(JSON.stringify(heApplicationRows)).not.toContain(qaApps[0]);
      expect(JSON.stringify(heApplicationRows)).not.toContain(outsideApp);

      for (const [name, ids, forbidden] of [
        ['list_services', qaServices, [heService, outsideService]],
        ['list_servers', qaServers, [heServer, outsideServer]],
        ['list_deployments', qaApps, [heApp, outsideApp]],
      ] as const) {
        const result = await call(uiQa, 'tools/call', {
          name,
          arguments: { page: 1, per_page: 3 },
        });
        const rows = rowsFromToolResult(result.json.result?.content?.[0]?.text ?? 'null');
        expect(rows).toHaveLength(3);
        const key = name === 'list_deployments' ? 'application_uuid' : 'uuid';
        expect(rows.map((row) => row[key])).toEqual(ids.slice(0, 3));
        for (const uuid of forbidden) expect(JSON.stringify(rows)).not.toContain(uuid);
      }

      const beforeInvalidPage = methods.length;
      const invalidPage = await call(uiQa, 'tools/call', {
        name: 'list_applications',
        arguments: { page: 1, per_page: 11 },
      });
      expect(invalidPage.json.error || invalidPage.json.result?.isError).toBeTruthy();
      expect(methods).toHaveLength(beforeInvalidPage);

      const legacyTools = await call(legacy, 'tools/list', {});
      expect(legacyTools.status).toBe(200);
      expect(legacyTools.json.result?.tools?.map((tool) => tool.name).sort()).toEqual([
        'get_mcp_version',
        'get_version',
      ]);
      const beforeResources = methods.length;
      const resources = await call(uiQa, 'resources/list', {});
      expect(resources.status).toBe(200);
      expect(resources.json.result?.resources).toBeUndefined();
      expect(methods).toHaveLength(beforeResources);
      expect(methods.every((method) => method === 'GET')).toBe(true);
    } finally {
      app.provider.flush();
    }
  });
});
