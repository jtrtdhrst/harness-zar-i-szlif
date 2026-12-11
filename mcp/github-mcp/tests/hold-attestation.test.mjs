import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { generateKeyPairSync, sign } from 'node:crypto';
import { HOLD_SERVICE_UUIDS, makeServer } from '../server.mjs';

const SERVICE_UUID = '2sganhxhhnioiqh4an9g2f4k';
const OTHER_UUID = 'k0vwdsjazxguvgmh4qixjgxn';
const MANIFEST_TARGETS = [
  '2sganhxhhnioiqh4an9g2f4k', '2omzqpy8dxgmhuwfbzo7bvvv',
  'gevr1m6rdj4t4fbhcjvqv8gg', 'kkhfw0napmeaqewgdirwhc1h',
];
const PROVIDER_URL = 'https://hold-attestor.example/v1/attestation';
const ROLE_TOKENS = { coo: 'coo-role-token-'.repeat(4), ui_qa: 'qa-role-token-'.repeat(4) };
const OWNER_TOKEN = 'github-owner-token-'.repeat(3);
const { privateKey, publicKey } = generateKeyPairSync('ed25519');
const TRUSTED_PUBLIC_KEY = publicKey.export({ type: 'spki', format: 'pem' }).toString();
const NOW = new Date();
const TOOL = 'harness_get_release_hold_attestation';

function payload(role = 'coo', serviceUuid = SERVICE_UUID, overrides = {}) {
  const issued = new Date(NOW.getTime() - 30_000);
  return {
    schema_version: 1,
    issuer: 'harness-hold-attestor',
    audience: `multica:release-hold:${role}`,
    service_uuid: serviceUuid,
    root_source: '/usr/local/libexec/security-hold.json',
    service_source: 'coolify:service.release_hold',
    root_hold: false,
    service_hold: false,
    issued_at: issued.toISOString().replace('.000Z', 'Z'),
    expires_at: new Date(issued.getTime() + 120_000).toISOString().replace('.000Z', 'Z'),
    ...overrides,
  };
}

function signedEnvelope(value, signingKey = privateKey) {
  const canonical = JSON.stringify(Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]])));
  return { payload: value, signature: sign(null, Buffer.from(canonical), signingKey).toString('base64') };
}

async function start({ response = signedEnvelope(payload()), status = 200, providerUrl = PROVIDER_URL,
  trustedPublicKey = TRUSTED_PUBLIC_KEY } = {}) {
  const calls = [];
  const server = makeServer({
    callerToken: OWNER_TOKEN,
    githubToken: 'unused-test-token',
    holdAttestationRoleTokens: ROLE_TOKENS,
    holdAttestationProviderUrl: providerUrl,
    holdAttestationTrustedPublicKey: trustedPublicKey,
    fetchImpl: async (url, options) => {
      calls.push({ url: String(url), options });
      return new Response(JSON.stringify(response), { status, headers: { 'content-type': 'application/json' } });
    },
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  const request = async (token, method, params = {}) => {
    const result = await fetch(`${base}/mcp`, {
      method: 'POST',
      headers: { authorization: `Bearer ${token}`, 'content-type': 'application/json' },
      body: JSON.stringify({ jsonrpc: '2.0', id: 1, method, params }),
    });
    return { status: result.status, body: await result.json() };
  };
  return { base, calls, request, close: () => new Promise(resolve => server.close(resolve)) };
}

test('role token exposes only the read-only tool and verifies the signed current observation', async () => {
  const currentPayload = payload();
  const currentEnvelope = signedEnvelope(currentPayload);
  const f = await start({ response: currentEnvelope });
  try {
    const listed = await f.request(ROLE_TOKENS.coo, 'tools/list');
    assert.deepEqual(listed.body.result.tools.map(tool => tool.name), [TOOL]);
    assert.deepEqual(listed.body.result.tools[0].inputSchema.properties.service_uuid.enum, HOLD_SERVICE_UUIDS);
    assert.deepEqual(listed.body.result.tools[0].securitySchemes, [{ type: 'oauth2', scopes: [] }]);
    const result = await f.request(ROLE_TOKENS.coo, 'tools/call', {
      name: TOOL, arguments: { service_uuid: SERVICE_UUID },
    });
    assert.deepEqual(result.body.result.structuredContent, {
      decision: 'CLEAR', issuer: 'harness-hold-attestor', audience: 'multica:release-hold:coo', role: 'coo', service_uuid: SERVICE_UUID,
      root_source: '/usr/local/libexec/security-hold.json', service_source: 'coolify:service.release_hold',
      root_hold: false, service_hold: false, issued_at: currentPayload.issued_at, expires_at: currentPayload.expires_at,
      schema_version: 1, signature: currentEnvelope.signature,
    });
    assert.equal(JSON.stringify(result.body.result.structuredContent).includes(ROLE_TOKENS.coo), false);
    assert.equal(f.calls.length, 1);
    assert.equal(f.calls[0].url, PROVIDER_URL);
    assert.equal(f.calls[0].options.method, 'POST');
    assert.equal(f.calls[0].options.redirect, 'error');
    assert.equal(f.calls[0].options.headers.Authorization, `Bearer ${ROLE_TOKENS.coo}`);
    assert.deepEqual(JSON.parse(f.calls[0].options.body), { service_uuid: SERVICE_UUID });
  } finally {
    await f.close();
  }
});

test('service scope is the complete Harness production set from the release-lane manifest', () => {
  const targets = [...HOLD_SERVICE_UUIDS].sort();
  let manifest;
  try {
    manifest = JSON.parse(readFileSync(new URL('../../../ops/release-lanes.json', import.meta.url), 'utf8'));
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    assert.deepEqual(targets, [...MANIFEST_TARGETS].sort());
    return;
  }
  const expected = manifest.lanes
    .filter(lane => lane.repository === 'jtrtdhrst/harness-zar-i-szlif' && lane.environment === 'production')
    .map(lane => lane.coolify_uuid)
    .sort();
  assert.deepEqual(targets, expected);
});

test('active root or service HOLD is a signed DENY, not a transport error', async () => {
  for (const changes of [{ root_hold: true }, { service_hold: true }]) {
    const f = await start({ response: signedEnvelope(payload('ui_qa', SERVICE_UUID, changes)) });
    try {
      const result = await f.request(ROLE_TOKENS.ui_qa, 'tools/call', {
        name: TOOL, arguments: { service_uuid: SERVICE_UUID },
      });
      assert.equal(result.body.result.structuredContent.decision, 'DENY');
      assert.equal(result.body.result.structuredContent.role, 'ui_qa');
    } finally {
      await f.close();
    }
  }
});

test('owner and wrong-role credentials cannot call the attestation or other tools', async () => {
  const f = await start();
  try {
    const owner = await f.request(OWNER_TOKEN, 'tools/call', {
      name: TOOL, arguments: { service_uuid: SERVICE_UUID },
    });
    assert.match(owner.body.result.content[0].text, /HOLD_CALLER_ROLE_REQUIRED/);
    const role = await f.request(ROLE_TOKENS.coo, 'tools/call', {
      name: 'github_repo_info', arguments: { repo: 'jtrtdhrst/harness-zar-i-szlif' },
    });
    assert.match(role.body.result.content[0].text, /ROLE_TOOL_DENIED/);
    const unknown = await f.request('unrecognized-role-token', 'tools/list');
    assert.equal(unknown.status, 401);
    assert.equal(f.calls.length, 0);
  } finally {
    await f.close();
  }
});

test('unknown service UUID is denied before the provider is contacted', async () => {
  const f = await start();
  try {
    const result = await f.request(ROLE_TOKENS.coo, 'tools/call', {
      name: TOOL, arguments: { service_uuid: OTHER_UUID },
    });
    assert.match(result.body.result.content[0].text, /SERVICE_UUID_DENIED/);
    assert.equal(f.calls.length, 0);
  } finally {
    await f.close();
  }
});

test('caller-supplied HOLD claims, roles, keys, and file paths are rejected', async () => {
  const f = await start();
  try {
    const result = await f.request(ROLE_TOKENS.coo, 'tools/call', {
      name: TOOL,
      arguments: {
        service_uuid: SERVICE_UUID, role: 'coo', root_hold: false, service_hold: false,
        root_source: '/etc/passwd', public_key: TRUSTED_PUBLIC_KEY, path: '/etc/passwd',
      },
    });
    assert.match(result.body.result.content[0].text, /HOLD_REQUEST_INVALID/);
    assert.equal(f.calls.length, 0);
  } finally {
    await f.close();
  }
});

test('provider errors, stale signatures, and mismatched service claims fail closed', async () => {
  const denied = await start({ status: 403 });
  try {
    const result = await denied.request(ROLE_TOKENS.coo, 'tools/call', {
      name: TOOL, arguments: { service_uuid: SERVICE_UUID },
    });
    assert.match(result.body.result.content[0].text, /HOLD_PROVIDER_DENIED/);
  } finally {
    await denied.close();
  }

  const mismatched = await start({ response: signedEnvelope(payload('coo', OTHER_UUID)) });
  try {
    const result = await mismatched.request(ROLE_TOKENS.coo, 'tools/call', {
      name: TOOL, arguments: { service_uuid: SERVICE_UUID },
    });
    assert.match(result.body.result.content[0].text, /HOLD_ATTESTATION_DENIED/);
  } finally {
    await mismatched.close();
  }

  const wrongAudience = await start({ response: signedEnvelope(payload('ui_qa')) });
  try {
    const result = await wrongAudience.request(ROLE_TOKENS.coo, 'tools/call', {
      name: TOOL, arguments: { service_uuid: SERVICE_UUID },
    });
    assert.match(result.body.result.content[0].text, /HOLD_ATTESTATION_DENIED/);
  } finally {
    await wrongAudience.close();
  }

  const staleIssued = new Date(Date.now() - 600_000);
  const stalePayload = payload('coo', SERVICE_UUID, {
    issued_at: staleIssued.toISOString().replace('.000Z', 'Z'),
    expires_at: new Date(staleIssued.getTime() + 60_000).toISOString().replace('.000Z', 'Z'),
  });
  const stale = await start({ response: signedEnvelope(stalePayload) });
  try {
    const result = await stale.request(ROLE_TOKENS.coo, 'tools/call', {
      name: TOOL, arguments: { service_uuid: SERVICE_UUID },
    });
    assert.match(result.body.result.content[0].text, /HOLD_ATTESTATION_DENIED/);
  } finally {
    await stale.close();
  }

  const tamperedEnvelope = signedEnvelope(payload());
  tamperedEnvelope.payload.service_hold = true;
  const tampered = await start({ response: tamperedEnvelope });
  try {
    const result = await tampered.request(ROLE_TOKENS.coo, 'tools/call', {
      name: TOOL, arguments: { service_uuid: SERVICE_UUID },
    });
    assert.match(result.body.result.content[0].text, /HOLD_ATTESTATION_DENIED/);
  } finally {
    await tampered.close();
  }

  const otherKey = generateKeyPairSync('ed25519').privateKey;
  const forged = await start({ response: signedEnvelope(payload(), otherKey) });
  try {
    const result = await forged.request(ROLE_TOKENS.coo, 'tools/call', {
      name: TOOL, arguments: { service_uuid: SERVICE_UUID },
    });
    assert.match(result.body.result.content[0].text, /HOLD_ATTESTATION_DENIED/);
  } finally {
    await forged.close();
  }
});

test('missing provider or trusted key never returns a clear observation', async () => {
  for (const configuration of [{ providerUrl: '' }, { trustedPublicKey: '' }]) {
    const f = await start(configuration);
    try {
      const result = await f.request(ROLE_TOKENS.coo, 'tools/call', {
        name: TOOL, arguments: { service_uuid: SERVICE_UUID },
      });
      assert.match(result.body.result.content[0].text, /HOLD_ATTESTATION_NOT_CONFIGURED/);
      assert.equal(f.calls.length, 0);
    } finally {
      await f.close();
    }
  }
});
