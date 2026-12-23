/**
 * Instance/credential identity: read-only, sanitized, and explicit when the
 * provider denies or cannot identify the credential.
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import { toolDefinitions, toolHandlers } from '../build/tools/instance.js';
import { axiosError, mockClient } from './helpers.mjs';

const IDENTITY_KEY = 'get_instance_identity';

function payloadOf(result) {
  const text = result.content[0].text;
  return JSON.parse(text.slice(text.indexOf('{')));
}

test('the identity tool is read-only: no arguments, no writes', () => {
  const definition = toolDefinitions.find((item) => item.name === IDENTITY_KEY);
  assert.ok(definition, 'get_instance_identity must be advertised');
  assert.deepEqual(Object.keys(definition.inputSchema.properties ?? {}), []);
});

test('identity reports base host and sanitized credential identity', async () => {
  const client = mockClient({
    routes: {
      'v1:GET:/users/self': {
        status: 200,
        data: {
          user: {
            id: 3,
            username: 'lifecycle-ops',
            email: 'ops@example.invalid',
            firstName: 'Lifecycle',
            lastName: 'Ops',
            role: { id: 1, name: 'admin' },
            signature: 'SHOULD NOT BE RETURNED',
          },
        },
      },
    },
  });

  const result = await toolHandlers[IDENTITY_KEY](client, {});
  const payload = payloadOf(result);

  assert.equal(payload.baseHost, 'mautic.example.pl');
  assert.equal(payload.baseScheme, 'https');
  assert.equal(payload.credential.available, true);
  assert.equal(payload.credential.username, 'lifecycle-ops');
  assert.equal(payload.credential.role, 'admin');
  assert.equal(payload.credential.signature, undefined);

  const text = result.content[0].text;
  assert.doesNotMatch(text, new RegExp(client.accessToken));
  assert.doesNotMatch(text, new RegExp(client.clientSecret));
  assert.doesNotMatch(text, /Bearer/i);
  assert.doesNotMatch(text, /authorization/i);
  assert.doesNotMatch(text, /"headers"/i);

  assert.deepEqual([...new Set(client.calls.map((call) => call.method))], ['GET']);
  assert.deepEqual([...new Set(client.calls.map((call) => call.path))], ['/users/self']);
});

test('a denied identity read reports unverified instead of claiming an actor', async () => {
  const client = mockClient({
    routes: {
      'v1:GET:/users/self': () => {
        throw axiosError(401, {});
      },
    },
  });

  const result = await toolHandlers[IDENTITY_KEY](client, {});
  const payload = payloadOf(result);

  assert.equal(payload.baseHost, 'mautic.example.pl');
  assert.equal(payload.credential.available, false);
  assert.equal(payload.credential.status, 401);
  assert.equal(payload.credential.username, undefined);
  assert.match(payload.unverified, /no actor is claimed/);
  assert.doesNotMatch(result.content[0].text, new RegExp(client.accessToken));
});

test('an empty identity response is reported as absent, not as a verified actor', async () => {
  const client = mockClient({
    routes: {
      'v1:GET:/users/self': { status: 200, data: { user: {} } },
    },
  });

  const result = await toolHandlers[IDENTITY_KEY](client, {});
  const payload = payloadOf(result);

  assert.equal(payload.credential.available, false);
  assert.equal(payload.credential.status, 200);
  assert.match(payload.credential.error, /no identity fields/);
});

test('identity still works when the host exposes no base URL accessor', async () => {
  const client = mockClient({
    exposeBaseUrl: false,
    routes: {
      'v1:GET:/users/self': { status: 200, data: { user: { username: 'worker-user' } } },
    },
  });

  const payload = payloadOf(await toolHandlers[IDENTITY_KEY](client, {}));

  assert.equal(payload.baseHost, null);
  assert.equal(payload.credential.username, 'worker-user');
});
