/**
 * `get_instance_identity` - read-only proof of which Mautic instance and
 * credential actor this MCP talks to.
 *
 * Uses only the documented v1 endpoint `GET /users/self`. When the provider
 * denies the read, returns nothing identifying, or the host has no base-URL
 * accessor, the tool reports an explicit unverified result instead of claiming
 * an actor. It never returns tokens, headers or credential values.
 */
import type { MauticApiClient } from '../api/client.js';
import type { ToolDefinition, ToolHandler } from '../types/index.js';

function configuredBaseUrl(client: any): string | null {
  if (typeof client?.getBaseUrl === 'function') {
    const value = client.getBaseUrl();
    return typeof value === 'string' && value !== '' ? value : null;
  }
  if (typeof client?.baseUrl === 'string') return client.baseUrl;
  return null;
}

function hostOf(baseUrl: string | null): { host: string | null; scheme: string | null } {
  if (!baseUrl) return { host: null, scheme: null };
  try {
    const url = new URL(baseUrl);
    return { host: url.host, scheme: url.protocol.replace(':', '') };
  } catch {
    return { host: baseUrl, scheme: null };
  }
}

function statusOf(error: unknown): number | null {
  const status = (error as { response?: { status?: unknown } })?.response?.status;
  return typeof status === 'number' ? status : null;
}

/** Reduce `GET /users/self` to non-secret identity fields. */
function credentialIdentity(data: any): Record<string, unknown> {
  const user = data?.user ?? data ?? {};
  const identity: Record<string, unknown> = {};
  if (user.id !== undefined) identity.id = user.id;
  if (user.username !== undefined) identity.username = user.username;
  if (user.email !== undefined) identity.email = user.email;
  if (user.firstName !== undefined) identity.firstName = user.firstName;
  if (user.lastName !== undefined) identity.lastName = user.lastName;
  const role = user.role?.name ?? user.role;
  if (typeof role === 'string') identity.role = role;
  return identity;
}

export const toolDefinitions: ToolDefinition[] = [
  {
    name: 'get_instance_identity',
    description:
      'Read-only identity check for the Mautic instance behind this MCP: the configured base host and the ' +
      'credential identity returned by GET /users/self. Returns no tokens, headers or credential values; when the ' +
      'identity cannot be read it says so explicitly instead of claiming an actor.',
    inputSchema: { type: 'object', properties: {} },
  },
];

export const toolHandlers: Record<string, ToolHandler> = {
  async get_instance_identity(client: any, _args: any) {
    const { host, scheme } = hostOf(configuredBaseUrl(client));
    const identity: Record<string, unknown> = { baseHost: host, baseScheme: scheme };

    try {
      const response = await client.v1.get('/users/self');
      const credential = credentialIdentity(response?.data);
      identity.credential =
        Object.keys(credential).length > 0
          ? { available: true, ...credential }
          : {
              available: false,
              status: response?.status ?? 200,
              error: 'provider returned no identity fields',
            };
    } catch (error) {
      const status = statusOf(error);
      identity.credential = {
        available: false,
        status,
        error: status === null ? 'provider unreachable' : `provider answered HTTP ${status}`,
      };
    }

    if ((identity.credential as { available?: boolean }).available === false) {
      identity.unverified =
        'The credential actor could not be verified from GET /users/self; no actor is claimed.';
    }

    return {
      content: [{ type: 'text', text: `Mautic instance identity:\n${JSON.stringify(identity, null, 2)}` }],
    };
  },
};
