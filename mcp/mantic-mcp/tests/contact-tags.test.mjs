/**
 * Contact tag writes: the documented contact edit route with the merged tag
 * set, read-back confirmation, and no collateral change to DNC or consent.
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import { toolHandlers } from '../build/tools/business.js';
import { McpError } from '../build/errors.js';
import { axiosError, mockClient, sequence } from './helpers.mjs';

const TAG = 'TEST-ZARI-727-WELCOME';

test('add_contact_tags uses the contact edit route with the merged set, never the invented /contact/add path', async () => {
  const client = mockClient({
    routes: {
      'v1:GET:/contacts/2': sequence([
        { status: 200, data: { contact: { id: 2, tags: ['existing-tag'] } } },
        { status: 200, data: { contact: { id: 2, tags: ['existing-tag', TAG] } } },
      ]),
      'v1:PATCH:/contacts/2/edit': { status: 200, data: { contact: { id: 2 } } },
    },
  });

  const result = await toolHandlers.add_contact_tags(client, { contactId: 2, tags: [TAG] });

  const patched = client.calls.filter((call) => call.method === 'PATCH');
  assert.equal(patched.length, 1, 'exactly one tag write must be issued');
  assert.equal(patched[0].path, '/contacts/2/edit');
  assert.deepEqual(patched[0].body, { tags: ['existing-tag', TAG] });

  const invented = client.calls.filter((call) => /\/contact\/add$/.test(call.path));
  assert.equal(invented.length, 0, 'the non-existent /contacts/{id}/contact/add route must not be called');

  assert.equal(result.isError, undefined);
  assert.match(result.content[0].text, /Tags confirmed on contact 2/);
  assert.match(result.content[0].text, new RegExp(TAG));
});

test('the tag write carries only tags: DNC and consent state from the contact are not resent', async () => {
  const contact = {
    id: 2,
    tags: ['existing-tag'],
    doNotContact: [{ channel: 'email', reason: 2, comments: 'unsubscribed' }],
    consent: [{ purpose: 'marketing', status: 'granted' }],
  };
  const client = mockClient({
    routes: {
      'v1:GET:/contacts/2': sequence([
        { status: 200, data: { contact } },
        { status: 200, data: { contact: { ...contact, tags: ['existing-tag', TAG] } } },
      ]),
      'v1:PATCH:/contacts/2/edit': { status: 200, data: { contact: { id: 2 } } },
    },
  });

  await toolHandlers.add_contact_tags(client, { contactId: 2, tags: [TAG] });

  const [patched] = client.calls.filter((call) => call.method === 'PATCH');
  assert.deepEqual(Object.keys(patched.body), ['tags'], 'a tag write must not touch DNC or consent fields');
  assert.equal('doNotContact' in patched.body, false);
  assert.equal('consent' in patched.body, false);
});

test('add_contact_tags fails when the read-back lost a pre-existing tag', async () => {
  const client = mockClient({
    routes: {
      'v1:GET:/contacts/2': sequence([
        { status: 200, data: { contact: { id: 2, tags: ['keep-me'] } } },
        { status: 200, data: { contact: { id: 2, tags: [TAG] } } },
      ]),
      'v1:PATCH:/contacts/2/edit': { status: 200, data: { contact: { id: 2 } } },
    },
  });

  await assert.rejects(
    () => toolHandlers.add_contact_tags(client, { contactId: 2, tags: [TAG] }),
    (error) => {
      assert.ok(error instanceof McpError, 'an explicit MCP error must be raised');
      assert.match(error.message, /not confirmed/);
      assert.match(error.message, /keep-me/);
      return true;
    },
  );
});

test('add_contact_tags rejects an empty tag list instead of writing an empty set', async () => {
  const client = mockClient({ routes: {} });
  await assert.rejects(
    () => toolHandlers.add_contact_tags(client, { contactId: 2, tags: ['  ', ''] }),
    /at least one non-empty tag name/,
  );
  assert.equal(client.calls.length, 0, 'no provider call may happen for invalid input');
});

test('add_contact_tags propagates a provider write failure', async () => {
  const client = mockClient({
    routes: {
      'v1:GET:/contacts/2': { status: 200, data: { contact: { id: 2, tags: [] } } },
      'v1:PATCH:/contacts/2/edit': () => {
        throw axiosError(500, { errors: [{ message: 'boom' }] });
      },
    },
  });

  await assert.rejects(
    () => toolHandlers.add_contact_tags(client, { contactId: 2, tags: [TAG] }),
    /Request failed with status code 500/,
  );
});
