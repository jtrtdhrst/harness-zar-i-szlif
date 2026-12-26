/**
 * Translate MCP tool arguments into the flat contact body Mautic v1
 * (FOSRestBundle) actually accepts.
 *
 * Mautic addresses contact fields by its own aliases (`firstname`,
 * `lastname`, `company_size`, ...). The MCP surface advertises some camelCase
 * names and a nested `customFields` object; Mautic ignores unknown and nested
 * keys while still answering 200, so an untranslated write looks successful
 * and changes nothing.
 */
import type { MauticApiClient } from '../api/client.js';
import { ErrorCode, McpError } from '../errors.js';

/** MCP argument name -> Mautic contact field alias. */
export const CONTACT_FIELD_ALIASES: Record<string, string> = {
  firstName: 'firstname',
  lastName: 'lastname',
};

const CUSTOM_FIELDS_KEY = 'customFields';

export function canonicalContactField(key: string): string {
  return CONTACT_FIELD_ALIASES[key] ?? key;
}

/**
 * Normalise any Mautic tag representation into a de-duplicated, trimmed list.
 * Accepts `string[]`, `{ tag: string }[]`, a comma-separated string, or the
 * object map some Mautic versions return.
 */
export function normalizeTagList(value: unknown): string[] {
  const collected: string[] = [];

  const pushName = (candidate: unknown) => {
    if (typeof candidate === 'string') {
      collected.push(candidate);
      return;
    }
    if (candidate && typeof candidate === 'object') {
      const tag = (candidate as { tag?: unknown }).tag;
      if (typeof tag === 'string') collected.push(tag);
    }
  };

  if (Array.isArray(value)) {
    value.forEach(pushName);
  } else if (typeof value === 'string') {
    collected.push(...value.split(','));
  } else if (value && typeof value === 'object') {
    Object.values(value as Record<string, unknown>).forEach(pushName);
  }

  const seen = new Set<string>();
  const tags: string[] = [];
  for (const raw of collected) {
    const tag = raw.trim();
    if (!tag || seen.has(tag)) continue;
    seen.add(tag);
    tags.push(tag);
  }
  return tags;
}

/** Union of tag lists, preserving first-seen order. */
export function mergeTagLists(...lists: unknown[]): string[] {
  const seen = new Set<string>();
  const tags: string[] = [];
  for (const list of lists) {
    for (const tag of normalizeTagList(list)) {
      if (seen.has(tag)) continue;
      seen.add(tag);
      tags.push(tag);
    }
  }
  return tags;
}

function sameValue(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) return false;
  return JSON.stringify(a) === JSON.stringify(b);
}

function assignFields(
  body: Record<string, unknown>,
  source: Record<string, unknown>,
  origin: string,
  omit: Set<string>,
): void {
  const providedInSource = new Map<string, string>();
  for (const [rawKey, value] of Object.entries(source)) {
    if (rawKey === CUSTOM_FIELDS_KEY || value === undefined) continue;
    const key = canonicalContactField(rawKey);
    if (omit.has(rawKey) || omit.has(key)) continue;
    const previous = providedInSource.get(key);
    if (previous !== undefined && !sameValue(body[key], value)) {
      throw new McpError(
        ErrorCode.InvalidParams,
        `Conflicting values for Mautic contact field '${key}': '${previous}' and '${rawKey}' were both ` +
          `provided in ${origin}. Send the field once.`,
      );
    }
    providedInSource.set(key, previous ?? rawKey);
    body[key] = value;
  }
}

/**
 * Flatten tool arguments into a Mautic v1 contact body.
 *
 * `customFields` entries are merged at the top level because Mautic field
 * aliases are top-level contact properties. Precedence is deterministic and
 * backward compatible:
 *  - explicit top-level arguments win over `customFields` entries;
 *  - within one source, camelCase MCP names (`firstName`) are mapped to the
 *    Mautic alias (`firstname`), and providing both with different values is
 *    rejected instead of silently dropping one.
 * `tags` is always normalised to a de-duplicated string array.
 */
export function flattenContactPayload(
  args: Record<string, unknown> | undefined | null,
  options: { omit?: string[] } = {},
): Record<string, unknown> {
  const omit = new Set(options.omit ?? []);
  const body: Record<string, unknown> = {};

  const customFields = args?.[CUSTOM_FIELDS_KEY];
  if (
    customFields !== undefined &&
    customFields !== null &&
    (typeof customFields !== 'object' || Array.isArray(customFields))
  ) {
    throw new McpError(ErrorCode.InvalidParams, 'customFields must be an object keyed by Mautic field alias');
  }
  if (customFields) {
    assignFields(body, customFields as Record<string, unknown>, 'customFields', omit);
  }
  assignFields(body, args ?? {}, 'tool arguments', omit);

  if (Object.prototype.hasOwnProperty.call(body, 'tags')) {
    body.tags = normalizeTagList(body.tags);
  }
  return body;
}

/** Read the tag list a contact currently has, straight from the provider. */
export async function readContactTags(
  client: MauticApiClient,
  contactId: number | string,
): Promise<string[]> {
  const response = await client.v1.get(`/contacts/${contactId}`);
  return normalizeTagList(response?.data?.contact?.tags);
}

/**
 * Confirm a tag write by reading the contact back.
 * Throws instead of reporting success when an expected tag did not persist.
 */
export async function verifyContactTags(
  client: MauticApiClient,
  contactId: number | string,
  expected: string[],
  toolName: string,
): Promise<string[]> {
  const confirmed = await readContactTags(client, contactId);
  const expectedSet = new Set(normalizeTagList(expected));
  const confirmedSet = new Set(confirmed);
  const missing = [...expectedSet].filter((tag) => !confirmedSet.has(tag));
  const unexpected = [...confirmedSet].filter((tag) => !expectedSet.has(tag));
  if (missing.length > 0 || unexpected.length > 0) {
    throw new McpError(
      ErrorCode.InternalError,
      `${toolName}: tag write not confirmed for contact ${contactId}. Missing: ${missing.join(', ') || 'none'}; ` +
        `unexpected: ${unexpected.join(', ') || 'none'}. ` +
        'The provider accepted the request but did not persist the exact requested tag set; do not treat this as success.',
    );
  }
  return confirmed;
}
