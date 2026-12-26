/**
 * Fixed-target operator principals: opt-in, non-interactive identities whose
 * Coolify surface is exactly one service and an explicit operation allowlist.
 *
 * These are separate from {@link ./machine-auth.ts} machine principals, which
 * are always read-only. An operator principal exists for a reviewed live
 * change on one named resource (for example the Mautic service behind
 * ZARI-721): it is still a bearer identity with a hashed token, never a
 * Coolify API token or another principal's OAuth credential, and it has no
 * wildcard, no estate-wide read and no arbitrary tool.
 *
 * The target and operations are configuration, not caller input. A caller
 * cannot widen them, and an entry is refused at startup unless it names a
 * valid target and at least one known operation. `restart_web` additionally
 * names the exact sub-application UUID, so a restart can never be aimed at a
 * database or worker container.
 */
import { createHash, timingSafeEqual } from 'node:crypto';

/** The deployed operator configuration: ids, fingerprints, target and scope. */
export const OPERATOR_PRINCIPALS_ENV = 'MCP_OPERATOR_PRINCIPALS_JSON';

/** Every operation an operator principal may be granted. */
export const OPERATOR_OPERATIONS = [
  /** Read the target service through `get_service` (credentials stay masked). */
  'get_service',
  /** Replace the target service's `docker_compose_raw` and nothing else. */
  'service.update',
  /** List the target service's sub-applications and databases. */
  'service.list_containers',
  /** Restart exactly the configured `web` sub-application. */
  'service.restart_web',
  /** Provision the fixed Product Host runtime secret to the target application. */
  'provision_secret',
  'application.provision_secret',
  'application.env_vars',
  'env_vars.provision',
  'env_vars.provision_secret',
  'application.update_env',
  'secret.provision',
  'application.set_secret',
  'env_vars',
] as const;
export type OperatorOperation = (typeof OPERATOR_OPERATIONS)[number];

export interface OperatorPrincipal {
  id: string;
  fingerprint: Buffer;
  /** The one Coolify service UUID this identity may act on. */
  targetUuid: string;
  operations: ReadonlySet<OperatorOperation>;
  /** Exact sub-application UUID `service.restart_web` may restart. */
  webApplicationUuid?: string;
}

const PRINCIPAL_ID = /^[a-z][a-z0-9_-]{2,63}$/;
const TOKEN_FINGERPRINT = /^[a-f0-9]{64}$/;
const RESOURCE_UUID = /^[a-z0-9-]{8,64}$/;
const MAX_PRINCIPALS = 16;
const ENTRY_KEYS = new Set([
  'id',
  'token_sha256',
  'target_uuid',
  'operations',
  'web_application_uuid',
]);

/**
 * Fail-closed, strict config parsing. Never print a fingerprint or bearer in
 * thrown errors. A missing variable intentionally disables the mode.
 */
export function parseOperatorPrincipals(raw?: string): OperatorPrincipal[] {
  if (raw === undefined || raw === '') return [];
  let entries: unknown;
  try {
    entries = JSON.parse(raw);
  } catch {
    throw new Error(`${OPERATOR_PRINCIPALS_ENV} must be a JSON array`);
  }
  if (!Array.isArray(entries) || entries.length < 1 || entries.length > MAX_PRINCIPALS) {
    throw new Error(`${OPERATOR_PRINCIPALS_ENV} must contain 1–${MAX_PRINCIPALS} principals`);
  }
  const ids = new Set<string>();
  const fingerprints = new Set<string>();
  return entries.map((entry: unknown) => {
    if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) {
      throw new Error('Invalid operator principal entry');
    }
    const data = entry as Record<string, unknown>;
    if (Object.keys(data).some((key) => !ENTRY_KEYS.has(key))) {
      throw new Error(
        'Operator principal may only contain id, token_sha256, target_uuid, operations and web_application_uuid',
      );
    }
    const { id, token_sha256, target_uuid, operations, web_application_uuid } = data;
    if (typeof id !== 'string' || !PRINCIPAL_ID.test(id)) {
      throw new Error('Operator principal id is invalid');
    }
    if (typeof token_sha256 !== 'string' || !TOKEN_FINGERPRINT.test(token_sha256)) {
      throw new Error(`Operator principal ${id} token_sha256 is invalid`);
    }
    if (typeof target_uuid !== 'string' || !RESOURCE_UUID.test(target_uuid)) {
      throw new Error(`Operator principal ${id} target_uuid is invalid`);
    }
    if (
      !Array.isArray(operations) ||
      operations.length < 1 ||
      operations.length > OPERATOR_OPERATIONS.length
    ) {
      throw new Error(`Operator principal ${id} operations must be a non-empty array`);
    }
    const granted = new Set<OperatorOperation>();
    for (const operation of operations) {
      if (
        typeof operation !== 'string' ||
        !(OPERATOR_OPERATIONS as readonly string[]).includes(operation)
      ) {
        throw new Error(`Operator principal ${id} has an unknown operation`);
      }
      if (granted.has(operation as OperatorOperation)) {
        throw new Error(`Operator principal ${id} has a duplicate operation`);
      }
      granted.add(operation as OperatorOperation);
    }
    if (granted.has('service.restart_web')) {
      if (typeof web_application_uuid !== 'string' || !RESOURCE_UUID.test(web_application_uuid)) {
        throw new Error(`Operator principal ${id} needs a valid web_application_uuid`);
      }
    } else if (web_application_uuid !== undefined) {
      throw new Error(`Operator principal ${id} web_application_uuid requires service.restart_web`);
    }
    if (ids.has(id) || fingerprints.has(token_sha256)) {
      throw new Error('Duplicate operator principal identity or token fingerprint');
    }
    ids.add(id);
    fingerprints.add(token_sha256);
    return {
      id,
      fingerprint: Buffer.from(token_sha256, 'hex'),
      targetUuid: target_uuid,
      operations: granted,
      ...(web_application_uuid === undefined
        ? {}
        : { webApplicationUuid: web_application_uuid as string }),
    };
  });
}

/** Constant-time digest comparison for every principal; never accepts raw API tokens. */
export function verifyOperatorPrincipal(
  header: string | null,
  principals: readonly OperatorPrincipal[],
): string | null {
  if (principals.length === 0 || header === null) return null;
  const match = /^Bearer ([A-Za-z0-9_-]{43,128})$/.exec(header);
  if (!match) return null;
  const digest = createHash('sha256').update(match[1], 'utf8').digest();
  let id: string | null = null;
  for (const principal of principals) {
    if (timingSafeEqual(digest, principal.fingerprint)) id = principal.id;
  }
  return id;
}
