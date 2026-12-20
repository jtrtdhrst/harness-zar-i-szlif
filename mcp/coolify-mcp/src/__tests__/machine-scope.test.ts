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

  it('paginates the UUID-filtered result instead of repeating the first scoped rows', async () => {
    const pager = token();
    const allowedApps = ['app-allowed-0001', 'app-allowed-0002', 'app-allowed-0003'];
    const foreignApps = ['app-foreign-0001', 'app-foreign-0002', 'app-foreign-0003'];
    const allowedServices = ['service-allowed-0001', 'service-allowed-0002'];
    const foreignServices = ['service-foreign-0001'];

    const applications = [
      foreignApps[0],
      allowedApps[0],
      foreignApps[1],
      allowedApps[1],
      foreignApps[2],
      allowedApps[2],
    ].map((uuid) => ({ uuid, name: uuid, status: 'running:healthy' }));
    const services = [foreignServices[0], allowedServices[0], allowedServices[1]].map((uuid) => ({
      uuid,
      name: uuid,
      type: 'compose',
      status: 'running:healthy',
    }));

    const app = createHttpApp({
      coolify: { baseUrl: 'http://127.0.0.1:1', accessToken: 'synthetic-upstream-token' },
      publicUrl: 'https://mcp.example.com',
      accessTokenTtl: 3600,
      refreshTokenTtl: 28800,
      stateFile: '',
      readonly: false,
      machinePrincipals: parseMachinePrincipals(
        JSON.stringify([
          {
            id: 'pager',
            token_sha256: fingerprint(pager),
            allowed_uuids: [...allowedApps, ...allowedServices],
          },
        ]),
      ),
    });

    const upstreamUrls: URL[] = [];
    global.fetch = (async (input: RequestInfo | URL) => {
      const url = new URL(input instanceof Request ? input.url : String(input));
      upstreamUrls.push(url);
      const payload = url.pathname.endsWith('/applications')
        ? applications
        : url.pathname.endsWith('/services')
          ? services
          : [];
      return new Response(JSON.stringify(payload), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      });
    }) as typeof fetch;

    let requestId = 1;
    async function call(
      method: string,
      params: unknown,
    ): Promise<{
      json: {
        result?: { content?: Array<{ text?: string }>; isError?: boolean };
        error?: unknown;
      };
    }> {
      const response = await app.fetch(
        new Request('https://mcp.example.com/mcp', {
          method: 'POST',
          headers: {
            accept: 'application/json, text/event-stream',
            'content-type': 'application/json',
            authorization: `Bearer ${pager}`,
          },
          body: JSON.stringify({ jsonrpc: '2.0', id: requestId++, method, params }),
        }),
      );
      const body = await response.text();
      const data = body.match(/^data: (.*)$/m);
      return { json: data ? JSON.parse(data[1]) : JSON.parse(body) };
    }

    async function list(
      name: string,
      args: Record<string, unknown>,
    ): Promise<{
      rows: Array<Record<string, unknown>>;
      pagination?: { next?: unknown; prev?: unknown };
    }> {
      const result = await call('tools/call', { name, arguments: args });
      const text = result.json.result?.content?.[0]?.text ?? 'null';
      const value = JSON.parse(text) as unknown;
      if (Array.isArray(value)) return { rows: value as Array<Record<string, unknown>> };
      const envelope = value as {
        data: Array<Record<string, unknown>>;
        _pagination?: { next?: unknown; prev?: unknown };
      };
      return { rows: envelope.data, pagination: envelope._pagination };
    }

    try {
      // One allowed row per page: page 1, page 2, then the exact end.
      const page1 = await list('list_applications', { page: 1, per_page: 1 });
      expect(page1.rows.map((row) => row.uuid)).toEqual([allowedApps[0]]);
      expect(page1.pagination?.next).toEqual({
        tool: 'list_applications',
        args: { page: 2, per_page: 1 },
      });

      const page2 = await list('list_applications', { page: 2, per_page: 1 });
      expect(page2.rows.map((row) => row.uuid)).toEqual([allowedApps[1]]);
      expect(page2.pagination?.prev).toEqual({
        tool: 'list_applications',
        args: { page: 1, per_page: 1 },
      });

      const page3 = await list('list_applications', { page: 3, per_page: 1 });
      expect(page3.rows.map((row) => row.uuid)).toEqual([allowedApps[2]]);
      // The last scoped row is on this page, so there is no next page.
      expect(page3.pagination?.next).toBeUndefined();

      // Beyond the end: empty, with only a prev link.
      const beyond = await list('list_applications', { page: 4, per_page: 1 });
      expect(beyond.rows).toEqual([]);
      expect(beyond.pagination?.next).toBeUndefined();
      expect(beyond.pagination?.prev).toBeTruthy();

      // Several allowed rows per page.
      const twoPerPage1 = await list('list_applications', { page: 1, per_page: 2 });
      expect(twoPerPage1.rows.map((row) => row.uuid)).toEqual(allowedApps.slice(0, 2));
      expect(twoPerPage1.pagination?.next).toBeTruthy();
      const twoPerPage2 = await list('list_applications', { page: 2, per_page: 2 });
      expect(twoPerPage2.rows.map((row) => row.uuid)).toEqual(allowedApps.slice(2));
      expect(twoPerPage2.pagination?.next).toBeUndefined();
      const twoPerPage3 = await list('list_applications', { page: 3, per_page: 2 });
      expect(twoPerPage3.rows).toEqual([]);

      // Services share the same scoped paging path.
      const servicePage1 = await list('list_services', { page: 1, per_page: 1 });
      expect(servicePage1.rows.map((row) => row.uuid)).toEqual([allowedServices[0]]);
      const servicePage2 = await list('list_services', { page: 2, per_page: 1 });
      expect(servicePage2.rows.map((row) => row.uuid)).toEqual([allowedServices[1]]);
      const serviceBeyond = await list('list_services', { page: 3, per_page: 1 });
      expect(serviceBeyond.rows).toEqual([]);

      // No page ever leaks a foreign row.
      for (const rows of [
        page1.rows,
        page2.rows,
        page3.rows,
        beyond.rows,
        twoPerPage1.rows,
        twoPerPage2.rows,
        servicePage1.rows,
        servicePage2.rows,
      ]) {
        for (const row of rows) {
          expect([...allowedApps, ...allowedServices]).toContain(row.uuid);
          expect([...foreignApps, ...foreignServices]).not.toContain(row.uuid);
        }
      }

      // Scoped pagination is local: upstream must not receive a page it
      // would apply before the UUID filter.
      for (const url of upstreamUrls) {
        expect(url.searchParams.get('page')).toBeNull();
        expect(url.searchParams.get('per_page')).toBeNull();
      }

      // Max page size is preserved.
      const tooLarge = await call('tools/call', {
        name: 'list_applications',
        arguments: { page: 1, per_page: 11 },
      });
      expect(tooLarge.json.error || tooLarge.json.result?.isError).toBeTruthy();
    } finally {
      app.provider.flush();
    }
  });
});
