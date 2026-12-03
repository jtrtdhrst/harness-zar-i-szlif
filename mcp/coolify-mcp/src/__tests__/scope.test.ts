import { jest, describe, it, expect, afterEach } from '@jest/globals';
import { CoolifyClient } from '../lib/coolify-client.js';
import { isPathExcluded, parseScope, scrubScope } from '../lib/scope.js';

const hidden = {
  uuids: ['hidden-project', 'hidden-service'],
  names: ['Hidden Lab', 'hidden-service'],
  path_ids: ['services/53'],
};

const scope = parseScope(JSON.stringify(hidden));

describe('scope parsing', () => {
  it('is a no-op when unset', () => {
    const empty = parseScope(undefined);
    expect(empty.uuids.size).toBe(0);
    expect(scrubScope([{ uuid: 'x' }], empty)).toEqual([{ uuid: 'x' }]);
  });

  it('rejects malformed configuration instead of silently broadening access', () => {
    expect(() => parseScope('{')).toThrow('valid JSON');
    expect(() => parseScope('{"uuids":"x"}')).toThrow('array of strings');
  });
});

describe('scope scrubbing', () => {
  it('removes matching resources and keeps the rest', () => {
    const input = [
      { uuid: 'hidden-project', name: 'Visible name' },
      { uuid: 'visible', name: 'hidden-service' },
      { uuid: 'visible-2', name: 'Visible' },
    ];
    expect(scrubScope(input, scope)).toEqual([{ uuid: 'visible-2', name: 'Visible' }]);
  });

  it('removes children whose nested project is hidden', () => {
    const input = [
      { uuid: 'child', project: { uuid: 'hidden-project', name: 'Hidden Lab' } },
      { uuid: 'child-2', project: { uuid: 'visible', name: 'Visible' } },
    ];
    expect(scrubScope(input, scope)).toEqual([
      { uuid: 'child-2', project: { uuid: 'visible', name: 'Visible' } },
    ]);
  });
});

describe('scope path blocking', () => {
  it('blocks hidden uuid segments and explicit resource paths', () => {
    expect(isPathExcluded('/services/hidden-service', scope)).toBe(true);
    expect(isPathExcluded('/projects/hidden-project/environments', scope)).toBe(true);
    expect(isPathExcluded('/services/53', scope)).toBe(true);
    expect(isPathExcluded('/services/visible', scope)).toBe(false);
  });
});

describe('CoolifyClient scope enforcement', () => {
  const original = process.env.COOLIFY_SCOPE_EXCLUDE;
  afterEach(() => {
    if (original === undefined) delete process.env.COOLIFY_SCOPE_EXCLUDE;
    else process.env.COOLIFY_SCOPE_EXCLUDE = original;
  });

  it('filters list responses and never calls the API for a hidden path', async () => {
    process.env.COOLIFY_SCOPE_EXCLUDE = JSON.stringify(hidden);
    const mockFetch = jest.fn(
      async () =>
        new Response(
          JSON.stringify([
            { uuid: 'hidden-service', name: 'hidden-service' },
            { uuid: 'visible-service', name: 'visible-service' },
          ]),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
    );
    global.fetch = mockFetch as unknown as typeof fetch;
    const client = new CoolifyClient({
      baseUrl: 'https://coolify.example.com',
      accessToken: 'test-token',
    });

    const services = (await client.listServices()) as Array<{ name: string }>;
    expect(services.map((service) => service.name)).toEqual(['visible-service']);

    await expect(client.getService('hidden-service')).rejects.toThrow('Resource not found');
    expect(mockFetch).toHaveBeenCalledTimes(1);
  });
});
