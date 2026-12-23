/**
 * Opt-in, non-interactive MCP authentication for isolated agent identities.
 *
 * A machine principal uses its own random bearer (never a Coolify API token
 * or another principal's OAuth credential). Only SHA-256 fingerprints are
 * configured on the server. These principals are *always read-only*; they
 * cannot run release/deploy/write tools or authorize another client.
 *
 * The browser OAuth flow stays unchanged for human clients.
 */
import { createHash, timingSafeEqual } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { mergeMachinePrincipalScopes, parseScopeInventory } from './machine-scope-inventory.mjs';

export interface MachinePrincipal {
  id: string;
  fingerprint: Buffer;
  /** Exact Coolify resource UUIDs this identity may read; empty means no data tools. */
  allowedUuids: readonly string[];
}

const PRINCIPAL_ID = /^[a-z][a-z0-9_-]{2,63}$/;
const TOKEN_FINGERPRINT = /^[a-f0-9]{64}$/;
const RESOURCE_UUID = /^[a-z0-9-]{8,64}$/;
const MAX_PRINCIPALS = 32;
const MAX_ALLOWED_UUIDS = 128;

/** The deployed principal configuration: ids and SHA-256 fingerprints only. */
export const MACHINE_PRINCIPALS_ENV = 'MCP_MACHINE_PRINCIPALS_JSON';
/**
 * A separate protected configuration for additional principals. It is merged
 * with the deployed value at startup so adding one principal never requires
 * reading or rewriting the shown-once `MCP_MACHINE_PRINCIPALS_JSON` value.
 * Both sources are validated as one list: duplicate ids or fingerprints across
 * them fail startup closed.
 */
export const ADDITIONAL_MACHINE_PRINCIPALS_ENV = 'MCP_ADDITIONAL_MACHINE_PRINCIPALS_JSON';

/**
 * Fail-closed, strict config parsing. Never print a fingerprint or bearer in
 * thrown errors or logs. A missing variable intentionally disables the mode.
 */
export function parseMachinePrincipals(
  raw?: string,
  source: string = MACHINE_PRINCIPALS_ENV,
): MachinePrincipal[] {
  if (raw === undefined || raw === '') return [];
  let entries: unknown;
  try {
    entries = JSON.parse(raw);
  } catch {
    throw new Error(`${source} must be a JSON array`);
  }
  if (!Array.isArray(entries) || entries.length < 1 || entries.length > MAX_PRINCIPALS) {
    throw new Error(`${source} must contain 1–${MAX_PRINCIPALS} principals`);
  }
  const ids = new Set<string>();
  const fingerprints = new Set<string>();
  return entries.map((entry: unknown) => {
    if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) {
      throw new Error('Invalid machine principal entry');
    }
    const data = entry as Record<string, unknown>;
    const hasAllowedUuids = Object.prototype.hasOwnProperty.call(data, 'allowed_uuids');
    const allowedUuids = data.allowed_uuids;
    if (
      Object.keys(data).length !== (hasAllowedUuids ? 3 : 2) ||
      !Object.prototype.hasOwnProperty.call(data, 'id') ||
      !Object.prototype.hasOwnProperty.call(data, 'token_sha256') ||
      typeof data.id !== 'string' ||
      !PRINCIPAL_ID.test(data.id) ||
      typeof data.token_sha256 !== 'string' ||
      !TOKEN_FINGERPRINT.test(data.token_sha256) ||
      (hasAllowedUuids &&
        (!Array.isArray(allowedUuids) ||
          allowedUuids.length > MAX_ALLOWED_UUIDS ||
          allowedUuids.some((uuid) => typeof uuid !== 'string' || !RESOURCE_UUID.test(uuid)) ||
          new Set(allowedUuids).size !== allowedUuids.length))
    ) {
      throw new Error('Machine principal needs id, lowercase token_sha256 and valid allowed_uuids');
    }
    if (ids.has(data.id) || fingerprints.has(data.token_sha256)) {
      throw new Error('Duplicate machine principal identity or token fingerprint');
    }
    ids.add(data.id);
    fingerprints.add(data.token_sha256);
    return {
      id: data.id,
      fingerprint: Buffer.from(data.token_sha256, 'hex'),
      allowedUuids: hasAllowedUuids ? (allowedUuids as string[]) : [],
    };
  });
}

/**
 * Strictly validate one protected value, then return its raw entries so the
 * combined list keeps every field exactly as configured.
 */
function entriesOf(raw: string, source: string): unknown[] {
  parseMachinePrincipals(raw, source);
  return JSON.parse(raw) as unknown[];
}

/**
 * The effective raw principal configuration. The separate protected value is
 * appended to the existing one and the result is parsed once more, so a
 * duplicate id or fingerprint across the two lists fails exactly like a
 * duplicate inside one list. A malformed existing value is never masked by a
 * valid additional one, and neither value is rewritten.
 */
function machinePrincipalsConfigurationRaw(env: NodeJS.ProcessEnv): string | undefined {
  const existing = env[MACHINE_PRINCIPALS_ENV];
  const additional = env[ADDITIONAL_MACHINE_PRINCIPALS_ENV];
  const hasExisting = existing !== undefined && existing !== '';
  const hasAdditional = additional !== undefined && additional !== '';
  if (!hasAdditional) return hasExisting ? existing : undefined;
  const extra = entriesOf(additional, ADDITIONAL_MACHINE_PRINCIPALS_ENV);
  if (!hasExisting) return JSON.stringify(extra);
  const combined = JSON.stringify([...entriesOf(existing, MACHINE_PRINCIPALS_ENV), ...extra]);
  parseMachinePrincipals(combined);
  return combined;
}

/**
 * Startup diagnostics for machine mode. A principal without an exact UUID
 * scope is valid and fail-closed, but it silently exposes metadata tools only
 * (#357 regression: every deployed principal looked like a broken token).
 * Surface the reduced surface without printing a fingerprint or bearer.
 */
export function machinePrincipalWarnings(principals: readonly MachinePrincipal[]): string[] {
  return principals
    .filter((principal) => principal.allowedUuids.length === 0)
    .map(
      (principal) =>
        `machine principal "${principal.id}" has no allowed_uuids; only metadata tools are exposed`,
    );
}

/**
 * The reviewed, non-secret scope inventory bundled with the owned image. The
 * path is resolved from this module so it works from `src/lib` in development
 * and `dist/lib` in the image, where the Dockerfile places `config/` next to
 * `dist/`.
 */
export const MACHINE_SCOPE_INVENTORY_FILE = new URL(
  '../../config/machine-principal-scopes.json',
  import.meta.url,
);

/** Read the reviewed inventory; it contains no secret, only role -> UUID scope. */
export function readMachineScopeInventory(file: URL = MACHINE_SCOPE_INVENTORY_FILE): string {
  try {
    return readFileSync(file, 'utf8');
  } catch {
    throw new Error(`reviewed machine scope inventory is unavailable at ${fileURLToPath(file)}`);
  }
}

/**
 * Apply the reviewed scope inventory to the deployed principals in memory,
 * reusing the exact validation of the operator migration helper: every
 * existing principal id and fingerprint is preserved, an existing non-empty
 * scope must already equal the reviewed one, an unlisted principal is left
 * untouched, and a missing inventoried principal is refused.
 */
export function applyMachineScopeInventory(
  principalsRaw: string,
  inventoryRaw: string,
): MachinePrincipal[] {
  const inventory = parseScopeInventory(inventoryRaw);
  if (inventory.service !== 'coolify-mcp') {
    throw new Error(
      `machine scope inventory is for service "${inventory.service}", not coolify-mcp`,
    );
  }
  return parseMachinePrincipals(mergeMachinePrincipalScopes(principalsRaw, inventoryRaw));
}

/**
 * The startup path for machine mode. When both principal variables are absent
 * or empty the mode stays disabled exactly as before and the inventory is
 * never read; once either is set, the separate protected value is merged with
 * the existing one in memory, the bundled reviewed scope is applied, and any
 * conflict fails startup closed.
 */
export function machinePrincipalsFromEnv(
  env: NodeJS.ProcessEnv,
  inventoryRaw?: string,
): MachinePrincipal[] {
  const raw = machinePrincipalsConfigurationRaw(env);
  const principals = parseMachinePrincipals(raw);
  if (principals.length === 0 || raw === undefined) return principals;
  return applyMachineScopeInventory(raw, inventoryRaw ?? readMachineScopeInventory());
}

/** Constant-time digest comparison for every principal; never accepts raw API tokens. */
export function verifyMachinePrincipal(
  header: string | null,
  principals: readonly MachinePrincipal[],
): string | null {
  if (principals.length === 0 || header === null) return null;
  // Bearer must be a high-entropy, 32+ character URL-safe secret, not arbitrary text.
  const match = /^Bearer ([A-Za-z0-9_-]{43,128})$/.exec(header);
  if (!match) return null;
  const digest = createHash('sha256').update(match[1], 'utf8').digest();
  let id: string | null = null;
  for (const principal of principals) {
    if (timingSafeEqual(digest, principal.fingerprint)) id = principal.id;
  }
  return id;
}
