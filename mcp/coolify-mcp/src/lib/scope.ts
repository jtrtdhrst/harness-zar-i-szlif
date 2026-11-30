/**
 * Optional resource-scope exclusion for deployments that share one Coolify
 * instance across trust domains.
 *
 * The filter is deliberately configuration-driven and empty by default: an
 * unset COOLIFY_SCOPE_EXCLUDE keeps every existing deployment byte-for-byte
 * unchanged. When set, matching resources are removed from JSON responses and
 * direct requests containing a hidden uuid are rejected before they reach the
 * Coolify API.
 */

export interface ScopeConfig {
  uuids: Set<string>;
  names: Set<string>;
  pathIds: Set<string>;
}

const EMPTY: ScopeConfig = {
  uuids: new Set(),
  names: new Set(),
  pathIds: new Set(),
};

function stringList(value: unknown, field: string): string[] {
  if (value === undefined) return [];
  if (!Array.isArray(value)) {
    throw new Error(`COOLIFY_SCOPE_EXCLUDE.${field} must be an array of strings`);
  }
  const out: string[] = [];
  for (const entry of value) {
    if (typeof entry !== 'string' || entry.trim() === '') {
      throw new Error(`COOLIFY_SCOPE_EXCLUDE.${field} must be an array of non-empty strings`);
    }
    out.push(entry.trim());
  }
  return out;
}

/** Parse the JSON exclusion set. Missing/empty means "no filtering". */
export function parseScope(raw: string | undefined): ScopeConfig {
  if (raw === undefined || raw.trim() === '') return EMPTY;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new Error('COOLIFY_SCOPE_EXCLUDE must be valid JSON');
  }
  if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
    throw new Error('COOLIFY_SCOPE_EXCLUDE must be a JSON object');
  }
  const record = parsed as Record<string, unknown>;
  return {
    uuids: new Set(stringList(record.uuids, 'uuids')),
    names: new Set(stringList(record.names, 'names')),
    pathIds: new Set(stringList(record.path_ids, 'path_ids')),
  };
}

function nestedNameMatches(value: unknown, names: Set<string>): boolean {
  if (typeof value === 'string') return names.has(value);
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  return typeof record.name === 'string' && names.has(record.name);
}

function isExcludedResource(value: unknown, scope: ScopeConfig): boolean {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  if (typeof record.uuid === 'string' && scope.uuids.has(record.uuid)) return true;
  if (typeof record.name === 'string' && scope.names.has(record.name)) return true;
  for (const key of ['project', 'environment']) {
    if (nestedNameMatches(record[key], scope.names)) return true;
    if (
      typeof record[key] === 'object' &&
      record[key] !== null &&
      typeof (record[key] as Record<string, unknown>).uuid === 'string' &&
      scope.uuids.has((record[key] as Record<string, unknown>).uuid as string)
    ) {
      return true;
    }
  }
  for (const key of ['project_name', 'environment_name']) {
    if (typeof record[key] === 'string' && scope.names.has(record[key] as string)) return true;
  }
  return false;
}

/** Remove excluded resources from any JSON-shaped API response. */
export function scrubScope(value: unknown, scope: ScopeConfig): unknown {
  if (scope.uuids.size === 0 && scope.names.size === 0 && scope.pathIds.size === 0) return value;
  if (Array.isArray(value)) {
    return value
      .filter((item) => !isExcludedResource(item, scope))
      .map((item) => scrubScope(item, scope));
  }
  if (typeof value === 'object' && value !== null) {
    const out: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      out[key] = scrubScope(item, scope);
    }
    return out;
  }
  return value;
}

/** True when a request path targets a hidden uuid or an explicit resource path. */
export function isPathExcluded(path: string, scope: ScopeConfig): boolean {
  if (scope.uuids.size === 0 && scope.pathIds.size === 0) return false;
  const segments = path.split('?')[0]?.split('/').filter(Boolean) ?? [];
  if (segments.some((segment) => scope.uuids.has(segment))) return true;
  for (const pathId of scope.pathIds) {
    const parts = pathId.split('/').filter(Boolean);
    if (parts.length === 0 || parts.length > segments.length) continue;
    for (let start = 0; start <= segments.length - parts.length; start += 1) {
      if (parts.every((part, offset) => segments[start + offset] === part)) return true;
    }
  }
  return false;
}
