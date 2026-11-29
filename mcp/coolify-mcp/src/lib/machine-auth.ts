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

export interface MachinePrincipal {
  id: string;
  fingerprint: Buffer;
}

const PRINCIPAL_ID = /^[a-z][a-z0-9_-]{2,63}$/;
const TOKEN_FINGERPRINT = /^[a-f0-9]{64}$/;
const MAX_PRINCIPALS = 32;

/**
 * Fail-closed, strict config parsing. Never print a fingerprint or bearer in
 * thrown errors or logs. A missing variable intentionally disables the mode.
 */
export function parseMachinePrincipals(raw?: string): MachinePrincipal[] {
  if (raw === undefined || raw === '') return [];
  let entries: unknown;
  try {
    entries = JSON.parse(raw);
  } catch {
    throw new Error('MCP_MACHINE_PRINCIPALS_JSON must be a JSON array');
  }
  if (!Array.isArray(entries) || entries.length < 1 || entries.length > MAX_PRINCIPALS) {
    throw new Error('MCP_MACHINE_PRINCIPALS_JSON must contain 1–32 principals');
  }
  const ids = new Set<string>();
  const fingerprints = new Set<string>();
  return entries.map((entry: unknown) => {
    if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) {
      throw new Error('Invalid machine principal entry');
    }
    const data = entry as Record<string, unknown>;
    if (
      Object.keys(data).length !== 2 ||
      !Object.prototype.hasOwnProperty.call(data, 'id') ||
      !Object.prototype.hasOwnProperty.call(data, 'token_sha256') ||
      typeof data.id !== 'string' ||
      !PRINCIPAL_ID.test(data.id) ||
      typeof data.token_sha256 !== 'string' ||
      !TOKEN_FINGERPRINT.test(data.token_sha256)
    ) {
      throw new Error('Machine principal needs id and lowercase token_sha256');
    }
    if (ids.has(data.id) || fingerprints.has(data.token_sha256)) {
      throw new Error('Duplicate machine principal identity or token fingerprint');
    }
    ids.add(data.id);
    fingerprints.add(data.token_sha256);
    return { id: data.id, fingerprint: Buffer.from(data.token_sha256, 'hex') };
  });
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
