/**
 * Reviewed, non-secret machine-principal scope inventory: strict parsing and
 * the merge that applies it to an existing `MCP_MACHINE_PRINCIPALS_JSON`
 * value without touching any existing principal fingerprint.
 *
 * Shared by the startup path (`machine-auth.ts`) and the one-shot operator
 * helper (`scripts/merge-machine-principal-scopes.mjs`) so both use exactly
 * the same validation. The inventory contains role -> exact Coolify resource
 * UUIDs only: no token fingerprints, no bearer values and no wildcard.
 */

const PRINCIPAL_ID = /^[a-z][a-z0-9_-]{2,63}$/;
const TOKEN_FINGERPRINT = /^[a-f0-9]{64}$/;
const RESOURCE_UUID = /^[a-z0-9-]{8,64}$/;
const SERVICE_NAME = /^[a-z0-9][a-z0-9-]{1,63}$/;
const MAX_PRINCIPALS = 32;
const MAX_ALLOWED_UUIDS = 128;
const ALLOWED_ENTRY_KEYS = new Set(['id', 'token_sha256', 'allowed_uuids']);
const ALLOWED_INVENTORY_KEYS = new Set(['schema_version', 'service', 'principals']);

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function validUuidList(value) {
  return (
    Array.isArray(value) &&
    value.length <= MAX_ALLOWED_UUIDS &&
    value.every((uuid) => typeof uuid === 'string' && RESOURCE_UUID.test(uuid)) &&
    new Set(value).size === value.length
  );
}

/**
 * Strict parser for the reviewed, non-secret scope inventory. Returns the
 * service name and a Map of principal id -> exact UUID list.
 */
export function parseScopeInventory(raw) {
  let document;
  try {
    document = JSON.parse(raw);
  } catch {
    throw new Error('scope inventory must be valid JSON');
  }
  if (!isRecord(document)) throw new Error('scope inventory must be a JSON object');
  for (const key of Object.keys(document)) {
    if (!ALLOWED_INVENTORY_KEYS.has(key)) {
      throw new Error(`unexpected scope inventory key: ${key}`);
    }
  }
  if (document.schema_version !== 1) {
    throw new Error('scope inventory schema_version must be 1');
  }
  if (typeof document.service !== 'string' || !SERVICE_NAME.test(document.service)) {
    throw new Error('scope inventory service must be a lowercase service name');
  }
  if (!isRecord(document.principals)) {
    throw new Error('scope inventory principals must be an object');
  }
  const ids = Object.keys(document.principals);
  if (ids.length < 1 || ids.length > MAX_PRINCIPALS) {
    throw new Error(`scope inventory must contain 1–${MAX_PRINCIPALS} principals`);
  }
  const principals = new Map();
  for (const id of ids) {
    if (!PRINCIPAL_ID.test(id)) {
      throw new Error(`invalid scope inventory principal id: ${id}`);
    }
    const uuids = document.principals[id];
    if (!Array.isArray(uuids) || uuids.length < 1 || uuids.length > MAX_ALLOWED_UUIDS) {
      throw new Error(
        `principal ${id}: allowed_uuids must be a non-empty array of at most ${MAX_ALLOWED_UUIDS}`,
      );
    }
    if (uuids.some((uuid) => typeof uuid !== 'string' || !RESOURCE_UUID.test(uuid))) {
      throw new Error(`principal ${id}: invalid resource UUID`);
    }
    if (new Set(uuids).size !== uuids.length) {
      throw new Error(`principal ${id}: duplicate resource UUID`);
    }
    principals.set(id, [...uuids]);
  }
  return { service: document.service, principals };
}

/**
 * Merge the reviewed scope inventory into an existing principals JSON value.
 * Returns the complete migrated JSON (pretty printed) without dropping or
 * rewriting any existing field.
 */
export function mergeMachinePrincipalScopes(principalsRaw, inventoryRaw, options = {}) {
  const replace = options.replace === true;
  let entries;
  try {
    entries = JSON.parse(principalsRaw);
  } catch {
    throw new Error('MCP_MACHINE_PRINCIPALS_JSON must be valid JSON');
  }
  if (!Array.isArray(entries) || entries.length < 1 || entries.length > MAX_PRINCIPALS) {
    throw new Error(`MCP_MACHINE_PRINCIPALS_JSON must contain 1–${MAX_PRINCIPALS} principals`);
  }
  const inventory = parseScopeInventory(inventoryRaw);
  const entriesById = new Map();
  for (const entry of entries) {
    if (!isRecord(entry)) throw new Error('Invalid machine principal entry');
    for (const key of Object.keys(entry)) {
      if (!ALLOWED_ENTRY_KEYS.has(key)) {
        throw new Error(
          'Machine principal entry may only contain id, token_sha256 and allowed_uuids',
        );
      }
    }
    if (typeof entry.id !== 'string' || !PRINCIPAL_ID.test(entry.id)) {
      throw new Error('Machine principal id is invalid');
    }
    if (typeof entry.token_sha256 !== 'string' || !TOKEN_FINGERPRINT.test(entry.token_sha256)) {
      throw new Error(`Machine principal ${entry.id} token_sha256 is invalid`);
    }
    if (entriesById.has(entry.id)) {
      throw new Error(`Duplicate machine principal id: ${entry.id}`);
    }
    if (
      Object.prototype.hasOwnProperty.call(entry, 'allowed_uuids') &&
      !validUuidList(entry.allowed_uuids)
    ) {
      throw new Error(`Machine principal ${entry.id} has invalid allowed_uuids`);
    }
    entriesById.set(entry.id, entry);
  }
  const absent = [...inventory.principals.keys()].filter((id) => !entriesById.has(id));
  if (absent.length > 0) {
    throw new Error(
      `Scope inventory names principals absent from the server configuration: ${absent.join(', ')}`,
    );
  }
  const migrated = entries.map((entry) => {
    const scope = inventory.principals.get(entry.id);
    if (!scope) return entry;
    const existing = entry.allowed_uuids;
    if (Array.isArray(existing) && existing.length > 0 && !replace) {
      const identical =
        existing.length === scope.length && existing.every((uuid, index) => uuid === scope[index]);
      if (!identical) {
        throw new Error(
          `Principal ${entry.id} already has a different allowed_uuids scope; review it and pass --replace`,
        );
      }
    }
    return { ...entry, allowed_uuids: [...scope] };
  });
  return JSON.stringify(migrated, null, 2);
}

/** True when every inventoried principal already carries exactly its scope. */
export function isMigrationComplete(principalsRaw, inventoryRaw) {
  try {
    const current = JSON.parse(principalsRaw);
    const inventory = parseScopeInventory(inventoryRaw);
    if (!Array.isArray(current)) return false;
    return [...inventory.principals.entries()].every(([id, scope]) => {
      const entry = current.find((value) => isRecord(value) && value.id === id);
      if (!entry || !Array.isArray(entry.allowed_uuids)) return false;
      return (
        entry.allowed_uuids.length === scope.length &&
        entry.allowed_uuids.every((uuid, index) => uuid === scope[index])
      );
    });
  } catch {
    return false;
  }
}
