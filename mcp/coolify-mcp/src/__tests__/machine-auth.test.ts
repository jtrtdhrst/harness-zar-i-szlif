import { createHash, randomBytes } from 'node:crypto';
import { createHttpApp } from '../lib/http-server.js';
import { parseMachinePrincipals, verifyMachinePrincipal } from '../lib/machine-auth.js';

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

  it('routes an authenticated machine to read-only tools while rejecting writes and strangers', async () => {
    const coo = token();
    const app = createHttpApp({
      coolify: { baseUrl: 'http://127.0.0.1:1', accessToken: 'unusable-test-token' },
      publicUrl: 'https://mcp.example.com',
      accessTokenTtl: 3600,
      refreshTokenTtl: 28800,
      stateFile: '',
      readonly: false,
      machinePrincipals: parseMachinePrincipals(
        JSON.stringify([{ id: 'coo', token_sha256: fingerprint(coo) }]),
      ),
    });
    let id = 1;
    async function call(
      bearer: string | null,
      method: string,
      params: unknown,
    ): Promise<{
      status: number;
      json: { result?: { tools?: Array<{ name: string }>; isError?: boolean }; error?: unknown };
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
      const listed = await call(coo, 'tools/list', {});
      expect(listed.status).toBe(200);
      const names = (listed.json.result?.tools ?? []).map((x) => x.name);
      expect(names).toContain('get_version');
      expect(names).toContain('list_servers');
      expect(names).not.toContain('deploy_application');
      expect(names).not.toContain('delete_application');
      expect(names).not.toContain('application_logs');
      expect(names).not.toContain('get_database');
      expect(names).toHaveLength(6);

      const version = await call(coo, 'tools/call', { name: 'get_mcp_version', arguments: {} });
      expect(version.status).toBe(200);
      expect(version.json.result?.isError).not.toBe(true);
      expect(JSON.stringify(version.json.result)).toContain('3.10.1');

      const write = await call(coo, 'tools/call', {
        name: 'deploy_application',
        arguments: { uuid: 'aaaaaaaaaaaaaaaaaaaa' },
      });
      expect(write.json.error || write.json.result?.isError).toBeTruthy();

      const stranger = await call(token(), 'tools/list', {});
      expect(stranger.status).toBe(401);
      const missing = await call(null, 'tools/list', {});
      expect(missing.status).toBe(401);
    } finally {
      app.provider.flush();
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
