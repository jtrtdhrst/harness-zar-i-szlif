/**
 * Contact tag writes: the documented contact edit route with the merged tag
 * set, read-back confirmation, and no collateral change to DNC or consent.
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import { toolDefinitions, toolHandlers } from '../build/tools/business.js';
import { toolDefinitions as contactToolDefinitions } from '../build/tools/contacts.js';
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

test('add_contact_tags is a no-op when every requested tag is already present', async () => {
  const client = mockClient({
    routes: {
      'v1:GET:/contacts/2': { status: 200, data: { contact: { id: 2, tags: [TAG] } } },
    },
  });

  await toolHandlers.add_contact_tags(client, { contactId: 2, tags: [TAG] });

  assert.equal(client.calls.filter((call) => call.method === 'PATCH').length, 0);
  assert.equal(client.calls.filter((call) => call.method === 'GET').length, 2);
});

test('remove_contact_tags patches only the remaining tags and verifies the exact set', async () => {
  const client = mockClient({
    routes: {
      'v1:GET:/contacts/2': sequence([
        { status: 200, data: { contact: { id: 2, tags: ['keep-me', TAG] } } },
        { status: 200, data: { contact: { id: 2, tags: ['keep-me'] } } },
      ]),
      'v1:PATCH:/contacts/2/edit': { status: 200, data: { contact: { id: 2 } } },
    },
  });

  const result = await toolHandlers.remove_contact_tags(client, { contactId: 2, tags: [TAG] });

  const patched = client.calls.find((call) => call.method === 'PATCH');
  assert.deepEqual(patched.body, { tags: ['keep-me'] });
  assert.equal(client.calls.filter((call) => call.method === 'PATCH').length, 1);
  assert.match(result.content[0].text, /Tags read back from the provider: \["keep-me"\]/);
});

test('remove_contact_tags is idempotent when the requested tag is already absent', async () => {
  const client = mockClient({
    routes: {
      'v1:GET:/contacts/2': { status: 200, data: { contact: { id: 2, tags: ['keep-me'] } } },
    },
  });

  await toolHandlers.remove_contact_tags(client, { contactId: 2, tags: [TAG] });

  assert.equal(client.calls.filter((call) => call.method === 'PATCH').length, 0);
});

test('create_tag reuses an exact existing tag instead of creating a duplicate', async () => {
  const client = mockClient({
    routes: {
      'v1:GET:/tags': { status: 200, data: { tags: { 2: { id: 2, tag: 'product-registered' } } } },
    },
  });

  const result = await toolHandlers.create_tag(client, { tag: 'product-registered' });

  assert.equal(client.calls.filter((call) => call.method === 'POST').length, 0);
  assert.match(result.content[0].text, /already exists/);
});

test('create_tag reads a newly created tag back', async () => {
  const client = mockClient({
    routes: {
      'v1:GET:/tags': sequence([
        { status: 200, data: { tags: {} } },
        { status: 200, data: { tags: { 3: { id: 3, tag: 'new-tag' } } } },
      ]),
      'v1:POST:/tags/new': { status: 200, data: { tag: { id: 3, tag: 'new-tag' } } },
    },
  });

  const result = await toolHandlers.create_tag(client, { tag: 'new-tag' });

  assert.equal(client.calls.filter((call) => call.method === 'POST').length, 1);
  assert.match(result.content[0].text, /created and read back successfully/);
});

test('create_tag fails when the accepted write is absent from read-back', async () => {
  const client = mockClient({
    routes: {
      'v1:GET:/tags': sequence([
        { status: 200, data: { tags: {} } },
        { status: 200, data: { tags: {} } },
      ]),
      'v1:POST:/tags/new': { status: 200, data: { tag: { id: 3, tag: 'new-tag' } } },
    },
  });

  await assert.rejects(
    () => toolHandlers.create_tag(client, { tag: 'new-tag' }),
    /not present in read-back/,
  );
});

test('create_tag rejects an empty name without calling Mautic', async () => {
  const client = mockClient();

  await assert.rejects(() => toolHandlers.create_tag(client, { tag: '  ' }), /non-empty string/);
  assert.equal(client.calls.length, 0);
});

test('contact tag tools are present in the advertised MCP schemas', () => {
  const tools = Object.fromEntries(toolDefinitions.map((definition) => [definition.name, definition]));
  const contacts = Object.fromEntries(contactToolDefinitions.map((definition) => [definition.name, definition]));
  assert.ok('tags' in contacts.create_contact.inputSchema.properties);
  assert.ok('tags' in contacts.update_contact.inputSchema.properties);
  assert.ok(tools.remove_contact_tags);
});
