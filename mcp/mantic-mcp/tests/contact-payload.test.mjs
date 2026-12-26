/**
 * Contact payload translation: MCP arguments are mapped to the flat Mautic
 * v1 contact body (aliases + customFields), collisions are deterministic and
 * tag writes are confirmed by read-back instead of assumed.
 */
import assert from 'node:assert/strict';
import test from 'node:test';

import { toolDefinitions, toolHandlers } from '../build/tools/contacts.js';
import { mockClient } from './helpers.mjs';

const TAG = 'TEST-ZARI-727-WELCOME';

test('create_contact flattens customFields and maps MCP aliases to Mautic aliases', async () => {
  const client = mockClient({
    routes: {
      'v1:POST:/contacts/new': {
        status: 200,
        data: { contact: { id: 7, email: 'fixture@example.invalid' } },
      },
      'v1:GET:/contacts/7': { status: 200, data: { contact: { id: 7, tags: [TAG] } } },
    },
  });

  await toolHandlers.create_contact(client, {
    email: 'fixture@example.invalid',
    firstName: 'Fixture',
    lastName: 'Person',
    customFields: { tags: [TAG], company_size: '3' },
  });

  const [created] = client.calls.filter((call) => call.method === 'POST');
  assert.equal(created.path, '/contacts/new');
  assert.equal('customFields' in created.body, false, 'the nested customFields object must never be sent');
  assert.equal('firstName' in created.body, false, 'the MCP camelCase alias must not reach the provider');
  assert.equal(created.body.firstname, 'Fixture');
  assert.equal(created.body.lastname, 'Person');
  assert.deepEqual(created.body.tags, [TAG]);
  assert.equal(created.body.company_size, '3', 'custom field aliases belong at the top level');
});

test('explicit top-level arguments win over customFields for the same Mautic field', async () => {
  const client = mockClient({
    routes: {
      'v1:POST:/contacts/new': { status: 200, data: { contact: { id: 8 } } },
    },
  });

  await toolHandlers.create_contact(client, {
    email: 'fixture@example.invalid',
    firstName: 'Top',
    customFields: { firstname: 'Nested', company_size: '3' },
  });

  const [created] = client.calls;
  assert.equal(created.body.firstname, 'Top');
  assert.equal(created.body.company_size, '3');
});

test('conflicting alias and canonical values in the same layer are rejected, not silently dropped', async () => {
  const client = mockClient({ routes: {} });
  await assert.rejects(
    () =>
      toolHandlers.create_contact(client, {
        email: 'fixture@example.invalid',
        firstName: 'One',
        firstname: 'Two',
      }),
    /Conflicting values for Mautic contact field 'firstname'/,
  );
  assert.equal(client.calls.length, 0, 'invalid input must not reach the provider');
});

test('customFields must be an object', async () => {
  const client = mockClient({ routes: {} });
  await assert.rejects(
    () => toolHandlers.create_contact(client, { email: 'a@example.invalid', customFields: ['tags'] }),
    /customFields must be an object/,
  );
  assert.equal(client.calls.length, 0);
});

test('update_contact sends one edit request with the flattened body and confirms tags', async () => {
  const client = mockClient({
    routes: {
      'v1:PATCH:/contacts/2/edit': { status: 200, data: { contact: { id: 2 } } },
      'v1:GET:/contacts/2': { status: 200, data: { contact: { id: 2, tags: [TAG] } } },
    },
  });

  const result = await toolHandlers.update_contact(client, {
    id: 2,
    lastName: 'Renamed',
    customFields: { tags: [TAG] },
  });

  const patches = client.calls.filter((call) => call.method === 'PATCH');
  assert.equal(patches.length, 1);
  assert.equal(patches[0].path, '/contacts/2/edit');
  assert.equal('id' in patches[0].body, false, 'id belongs in the path, not the body');
  assert.equal(patches[0].body.lastname, 'Renamed');
  assert.deepEqual(patches[0].body.tags, [TAG]);
  assert.match(result.content[0].text, /Confirmed tags \(read back\)/);
});

test('update_contact tags replace the set instead of merging it', async () => {
  const client = mockClient({
    routes: {
      'v1:PATCH:/contacts/2/edit': { status: 200, data: { contact: { id: 2 } } },
      'v1:GET:/contacts/2': { status: 200, data: { contact: { id: 2, tags: [TAG] } } },
    },
  });

  // The pre-existing tag is not read at all: a replacement never needs it.
  await toolHandlers.update_contact(client, { id: 2, tags: [TAG] });

  const gets = client.calls.filter((call) => call.method === 'GET');
  assert.equal(gets.length, 1, 'only the read-back after the write');
  assert.deepEqual(client.calls[0].body.tags, [TAG]);
});

test('update_contact verifies an explicitly empty tag set', async () => {
  const client = mockClient({
    routes: {
      'v1:PATCH:/contacts/2/edit': { status: 200, data: { contact: { id: 2 } } },
      'v1:GET:/contacts/2': { status: 200, data: { contact: { id: 2, tags: [] } } },
    },
  });

  const result = await toolHandlers.update_contact(client, { id: 2, tags: [] });

  assert.match(result.content[0].text, /Confirmed tags \(read back\): \[\]/);
  assert.equal(client.calls.filter((call) => call.method === 'GET').length, 1);
});

test('update_contact with a stale read reports an explicit error, not success', async () => {
  const client = mockClient({
    routes: {
      'v1:PATCH:/contacts/2/edit': { status: 200, data: { contact: { id: 2 } } },
      'v1:GET:/contacts/2': { status: 200, data: { contact: { id: 2, tags: [] } } },
    },
  });

  await assert.rejects(
    () => toolHandlers.update_contact(client, { id: 2, customFields: { tags: [TAG] } }),
    (error) => {
      assert.match(error.message, /not confirmed/);
      assert.doesNotMatch(error.message, /updated successfully/i);
      return true;
    },
  );
});

test('tag replacement fails when the provider reads back an unexpected tag', async () => {
  const client = mockClient({
    routes: {
      'v1:PATCH:/contacts/2/edit': { status: 200, data: { contact: { id: 2 } } },
      'v1:GET:/contacts/2': { status: 200, data: { contact: { id: 2, tags: [TAG, 'unexpected'] } } },
    },
  });

  await assert.rejects(
    () => toolHandlers.update_contact(client, { id: 2, tags: [TAG] }),
    /unexpected: unexpected/,
  );
});

test('every tool that advertises customFields documents its translation', () => {
  const carriers = toolDefinitions
    .filter((definition) => 'customFields' in (definition.inputSchema.properties ?? {}))
    .map((definition) => definition.name);

  assert.deepEqual(carriers.sort(), ['create_contact', 'update_contact']);
  for (const definition of toolDefinitions.filter((d) => carriers.includes(d.name))) {
    assert.match(definition.inputSchema.properties.customFields.description, /flattened into the top-level/);
  }
});
