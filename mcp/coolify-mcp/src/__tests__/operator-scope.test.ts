import { createHash, randomBytes } from 'node:crypto';
import { afterEach, describe, expect, it } from '@jest/globals';
import { createHttpApp } from '../lib/http-server.js';
import { parseMachinePrincipals } from '../lib/machine-auth.js';
import { parseOperatorPrincipals } from '../lib/operator-auth.js';

function token(): string {
  return randomBytes(32).toString('base64url');
}

function fingerprint(value: string): string {
  return createHash('sha256').update(value).digest('hex');
}

const TARGET = '8byf8qjxdixpwp7lsnr8zpto';
const FOREIGN = 'foreign-service-9999';
const WEB_APP = 'web-app-12345678';
const DB_APP = 'db-app-12345678';
const COMPOSE = 'services:\n  web:\n    image: mautic\n';

interface UpstreamCall {
  method: string;
  path: string;
  body?: unknown;
}

describe('fixed-target operator principal scope', () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('exposes only the target service and the allowlisted operations', async () => {
    const operator = token();
    const calls: UpstreamCall[] = [];

    const app = createHttpApp({
      coolify: { baseUrl: 'http://127.0.0.1:1', accessToken: 'synthetic-upstream-token' },
      publicUrl: 'https://mcp.example.com',
      accessTokenTtl: 3600,
      refreshTokenTtl: 28800,
      stateFile: '',
      readonly: false,
      operatorPrincipals: parseOperatorPrincipals(
        JSON.stringify([
          {
            id: 'mautic-operator',
            token_sha256: fingerprint(operator),
            target_uuid: TARGET,
            operations: [
              'get_service',
              'service.update',
              'service.list_containers',
              'service.restart_web',
            ],
            web_application_uuid: WEB_APP,
          },
        ]),
      ),
    });

    const service = {
      uuid: TARGET,
      name: 'mautic',
      type: 'compose',
      docker_compose_raw: COMPOSE,
    };
    global.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const request = input instanceof Request ? input : new Request(String(input), init);
      const url = new URL(request.url);
      const method = request.method;
      let body: unknown;
      if (method !== 'GET') {
        try {
          body = await request.clone().json();
        } catch {
          body = undefined;
        }
      }
      calls.push({ method, path: url.pathname, body });
      const json = (payload: unknown, status = 200) =>
        new Response(JSON.stringify(payload), {
          status,
          headers: { 'content-type': 'application/json' },
        });
      if (method === 'GET' && url.pathname.endsWith(`/services/${TARGET}`)) return json(service);
      if (method === 'PATCH' && url.pathname.endsWith(`/services/${TARGET}`)) return json(service);
      if (method === 'GET' && url.pathname.endsWith(`/services/${TARGET}/applications`)) {
        return json([
          { uuid: WEB_APP, name: 'web' },
          { uuid: DB_APP, name: 'db' },
        ]);
      }
      if (method === 'GET' && url.pathname.endsWith(`/services/${TARGET}/databases`)) {
        return json([{ uuid: DB_APP, name: 'db' }]);
      }
      if (
        method === 'POST' &&
        url.pathname.endsWith(`/services/${TARGET}/applications/${WEB_APP}/restart`)
      ) {
        return json({ message: 'Service application restarted.' });
      }
      return json({ message: 'unexpected fixture endpoint' }, 404);
    }) as typeof fetch;

    let requestId = 1;
    async function call(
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
            authorization: `Bearer ${operator}`,
          },
          body: JSON.stringify({ jsonrpc: '2.0', id: requestId++, method, params }),
        }),
      );
      const text = await response.text();
      const data = text.match(/^data: (.*)$/m);
      return { status: response.status, json: data ? JSON.parse(data[1]) : JSON.parse(text) };
    }
    const text = (result: { content?: Array<{ text?: string }> } | undefined) =>
      result?.content?.[0]?.text ?? '';
    const tool = (name: string, args: Record<string, unknown>) =>
      call('tools/call', { name, arguments: args });

    try {
      const listed = await call('tools/list', {});
      expect(listed.status).toBe(200);
      expect(listed.json.result?.tools?.map((entry) => entry.name).sort()).toEqual([
        'env_vars',
        'get_service',
        'service',
      ]);

      const own = await tool('get_service', { uuid: TARGET });
      expect(text(own.json.result)).toContain('mautic');
      expect(calls.some((entry) => entry.method === 'GET' && entry.path.endsWith(TARGET))).toBe(
        true,
      );

      const beforeForeign = calls.length;
      const foreign = await tool('get_service', { uuid: FOREIGN });
      expect(text(foreign.json.result)).toContain('outside this operator principal target scope');
      expect(calls).toHaveLength(beforeForeign);

      const reveal = await tool('get_service', { uuid: TARGET, reveal: true });
      expect(text(reveal.json.result)).toContain('Secret reveal is not permitted');
      expect(calls).toHaveLength(beforeForeign);

      const update = await tool('service', {
        action: 'update',
        uuid: TARGET,
        docker_compose_raw: COMPOSE,
      });
      expect(text(update.json.result)).toContain('mautic');
      const write = calls.find((entry) => entry.method === 'PATCH');
      expect(write).toBeDefined();
      expect(Object.keys(write?.body as Record<string, unknown>)).toEqual(['docker_compose_raw']);
      expect(
        Buffer.from((write?.body as Record<string, string>).docker_compose_raw, 'base64').toString(
          'utf8',
        ),
      ).toBe(COMPOSE);

      const beforeExtraField = calls.length;
      const extraField = await tool('service', {
        action: 'update',
        uuid: TARGET,
        docker_compose_raw: COMPOSE,
        name: 'renamed',
      });
      expect(text(extraField.json.result)).toContain('Only docker_compose_raw may be updated');
      expect(calls).toHaveLength(beforeExtraField);

      const beforeForeignWrite = calls.length;
      const foreignWrite = await tool('service', {
        action: 'update',
        uuid: FOREIGN,
        docker_compose_raw: COMPOSE,
      });
      expect(text(foreignWrite.json.result)).toContain(
        'outside this operator principal target scope',
      );
      expect(calls).toHaveLength(beforeForeignWrite);

      const containers = await tool('service', { action: 'list_containers', uuid: TARGET });
      expect(text(containers.json.result)).toContain(WEB_APP);
      expect(text(containers.json.result)).toContain(DB_APP);

      const restart = await tool('service', {
        action: 'restart_application',
        uuid: TARGET,
        app_uuid: WEB_APP,
      });
      expect(text(restart.json.result)).toContain('restarted');
      expect(
        calls.some(
          (entry) =>
            entry.method === 'POST' && entry.path.endsWith(`/applications/${WEB_APP}/restart`),
        ),
      ).toBe(true);

      const beforeWrongRestart = calls.length;
      const wrongRestart = await tool('service', {
        action: 'restart_application',
        uuid: TARGET,
        app_uuid: DB_APP,
      });
      expect(text(wrongRestart.json.result)).toContain(
        'Only the configured web sub-application may be restarted',
      );
      expect(calls).toHaveLength(beforeWrongRestart);

      const beforeDelete = calls.length;
      const denied = await tool('service', { action: 'delete', uuid: TARGET });
      expect(text(denied.json.result)).toContain('Action "delete" is not permitted');
      expect(calls).toHaveLength(beforeDelete);
    } finally {
      app.provider.flush();
    }
  });

  it('refuses operator principals while the server is read-only', () => {
    expect(() =>
      createHttpApp({
        coolify: { baseUrl: 'http://127.0.0.1:1', accessToken: 'synthetic-upstream-token' },
        publicUrl: 'https://mcp.example.com',
        accessTokenTtl: 3600,
        refreshTokenTtl: 28800,
        stateFile: '',
        readonly: true,
        operatorPrincipals: parseOperatorPrincipals(
          JSON.stringify([
            {
              id: 'mautic-operator',
              token_sha256: fingerprint(token()),
              target_uuid: TARGET,
              operations: ['get_service'],
            },
          ]),
        ),
      }),
    ).toThrow('cannot be enabled while the server is read-only');
  });

  it('refuses one bearer configured as both a machine and an operator principal', () => {
    const shared = token();
    expect(() =>
      createHttpApp({
        coolify: { baseUrl: 'http://127.0.0.1:1', accessToken: 'synthetic-upstream-token' },
        publicUrl: 'https://mcp.example.com',
        accessTokenTtl: 3600,
        refreshTokenTtl: 28800,
        stateFile: '',
        readonly: false,
        machinePrincipals: parseMachinePrincipals(
          JSON.stringify([{ id: 'reader', token_sha256: fingerprint(shared) }]),
        ),
        operatorPrincipals: parseOperatorPrincipals(
          JSON.stringify([
            {
              id: 'writer',
              token_sha256: fingerprint(shared),
              target_uuid: TARGET,
              operations: ['get_service'],
            },
          ]),
        ),
      }),
    ).toThrow('must not share an id or token fingerprint');
  });
});
