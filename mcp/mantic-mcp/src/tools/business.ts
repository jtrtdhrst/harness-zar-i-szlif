import type { MauticApiClient } from '../api/client.js';
import { ErrorCode, McpError } from '../errors.js';
import type { ToolDefinition, ToolHandler } from '../types/index.js';
import {
  mergeTagLists,
  normalizeTagList,
  readContactTags,
  verifyContactTags,
} from '../lib/contact-payload.js';

export const toolDefinitions: ToolDefinition[] = [
  {
    name: 'list_companies',
    description: 'Get all companies',
    inputSchema: {
      type: 'object',
      properties: {
        search: { type: 'string', description: 'Search term' },
        limit: { type: 'number', description: 'Number of results', maximum: 200 },
        start: { type: 'number', description: 'Starting offset' },
      },
    },
  },
  {
    name: 'create_company',
    description: 'Create new company',
    inputSchema: {
      type: 'object',
      properties: {
        companyname: { type: 'string', description: 'Company name' },
        companyemail: { type: 'string', description: 'Company email' },
        companyphone: { type: 'string', description: 'Company phone' },
        companyaddress1: { type: 'string', description: 'Address line 1' },
        companyaddress2: { type: 'string', description: 'Address line 2' },
        companycity: { type: 'string', description: 'City' },
        companystate: { type: 'string', description: 'State' },
        companyzipcode: { type: 'string', description: 'Zip code' },
        companycountry: { type: 'string', description: 'Country' },
        companywebsite: { type: 'string', description: 'Website URL' },
      },
      required: ['companyname'],
    },
  },
  {
    name: 'add_contact_to_company',
    description: 'Associate contact with company',
    inputSchema: {
      type: 'object',
      properties: {
        contactId: { type: 'number', description: 'Contact ID' },
        companyId: { type: 'number', description: 'Company ID' },
      },
      required: ['contactId', 'companyId'],
    },
  },
  {
    name: 'create_note',
    description: 'Add note to contact or company',
    inputSchema: {
      type: 'object',
      properties: {
        text: { type: 'string', description: 'Note text' },
        type: { type: 'string', enum: ['general', 'email', 'call', 'meeting'], description: 'Note type' },
        contactId: { type: 'number', description: 'Contact ID (if adding to contact)' },
        companyId: { type: 'number', description: 'Company ID (if adding to company)' },
      },
      required: ['text', 'type'],
    },
  },
  {
    name: 'get_contact_notes',
    description: 'Get all notes for a contact',
    inputSchema: {
      type: 'object',
      properties: {
        contactId: { type: 'number', description: 'Contact ID' },
        limit: { type: 'number', description: 'Number of results', maximum: 200 },
      },
      required: ['contactId'],
    },
  },
  {
    name: 'list_tags',
    description: 'Get all available tags',
    inputSchema: {
      type: 'object',
      properties: {
        search: { type: 'string', description: 'Search term' },
        limit: { type: 'number', description: 'Number of results', maximum: 200 },
      },
    },
  },
  {
    name: 'create_tag',
    description: 'Create a tag only if an exact-name lookup does not find it, then verify it by read-back',
    inputSchema: {
      type: 'object',
      properties: {
        tag: { type: 'string', description: 'Tag name' },
      },
      required: ['tag'],
    },
  },
  {
    name: 'add_contact_tags',
    description:
      'Add tags to a contact. Uses the contact edit route with the merged tag set (existing tags are preserved) and ' +
      'fails unless the provider reads the full merged set back. Concurrent contact edits can race.',
    inputSchema: {
      type: 'object',
      properties: {
        contactId: { type: 'number', description: 'Contact ID' },
        tags: { type: 'array', items: { type: 'string' }, description: 'Array of tag names' },
      },
      required: ['contactId', 'tags'],
    },
  },
  {
    name: 'remove_contact_tags',
    description:
      'Remove tags from a contact. Preserves other tags and verifies the remaining set; concurrent contact edits can race.',
    inputSchema: {
      type: 'object',
      properties: {
        contactId: { type: 'number', description: 'Contact ID' },
        tags: { type: 'array', items: { type: 'string' }, description: 'Array of tag names to remove' },
      },
      required: ['contactId', 'tags'],
    },
  },
  {
    name: 'list_categories',
    description: 'Get all categories',
    inputSchema: {
      type: 'object',
      properties: {
        bundle: { type: 'string', description: 'Category type (asset, email, etc.)' },
        limit: { type: 'number', description: 'Number of results', maximum: 200 },
      },
    },
  },
  {
    name: 'create_category',
    description: 'Create new category',
    inputSchema: {
      type: 'object',
      properties: {
        title: { type: 'string', description: 'Category title' },
        alias: { type: 'string', description: 'Category alias' },
        description: { type: 'string', description: 'Category description' },
        bundle: { type: 'string', description: 'Category type' },
        color: { type: 'string', description: 'Hex color code' },
      },
      required: ['title', 'bundle'],
    },
  },
];

export const toolHandlers: Record<string, ToolHandler> = {
  async list_companies(client: MauticApiClient, args: any) {
    const params: any = {};
    if (args?.search) params.search = args.search;
    if (args?.limit) params.limit = Math.min(args.limit, 200);
    if (args?.start) params.start = args.start;

    const response = await client.v1.get('/companies', { params });
    return {
      content: [{ type: 'text', text: `Found ${response.data.total || 0} companies:\n${JSON.stringify(response.data.companies || response.data, null, 2)}` }],
    };
  },

  async create_company(client: MauticApiClient, args: any) {
    const response = await client.v1.post('/companies/new', args);
    return {
      content: [{ type: 'text', text: `Company created successfully:\n${JSON.stringify(response.data.company, null, 2)}` }],
    };
  },

  async add_contact_to_company(client: MauticApiClient, args: any) {
    const { contactId, companyId } = args;
    await client.v1.post(`/companies/${companyId}/contact/${contactId}/add`);
    return {
      content: [{ type: 'text', text: `Contact ${contactId} added to company ${companyId} successfully` }],
    };
  },

  async create_note(client: MauticApiClient, args: any) {
    const payload: any = { text: args.text, type: args.type || 'general' };
    if (args.contactId) payload.contact = args.contactId;
    if (args.companyId) payload.company = args.companyId;

    const response = await client.v1.post('/notes/new', payload);
    return {
      content: [{ type: 'text', text: `Note created successfully:\n${JSON.stringify(response.data.note, null, 2)}` }],
    };
  },

  async get_contact_notes(client: MauticApiClient, args: any) {
    const { contactId, limit } = args;
    const params: any = {};
    if (limit) params.limit = Math.min(limit, 200);

    const response = await client.v1.get(`/contacts/${contactId}/notes`, { params });
    return {
      content: [{ type: 'text', text: `Contact ${contactId} notes:\n${JSON.stringify(response.data.notes || response.data, null, 2)}` }],
    };
  },

  async list_tags(client: MauticApiClient, args: any) {
    const params: any = {};
    if (args?.search) params.search = args.search;
    if (args?.limit) params.limit = Math.min(args.limit, 200);

    const response = await client.v1.get('/tags', { params });
    return {
      content: [{ type: 'text', text: `Found ${response.data.total || 0} tags:\n${JSON.stringify(response.data.tags || response.data, null, 2)}` }],
    };
  },

  async create_tag(client: MauticApiClient, args: any) {
    const tag = typeof args?.tag === 'string' ? args.tag.trim() : '';
    if (!tag) {
      throw new McpError(ErrorCode.InvalidParams, 'create_tag: tag must be a non-empty string');
    }

    // shortcut: concurrent creators can race unless Mautic enforces unique tag names.
    const readTag = async () => {
      const response = await client.v1.get('/tags', { params: { search: tag, limit: 200 } });
      return normalizeTagList(response?.data?.tags).includes(tag);
    };
    if (await readTag()) {
      return { content: [{ type: 'text', text: `Tag already exists (read back): ${tag}` }] };
    }

    await client.v1.post('/tags/new', { tag });
    if (!(await readTag())) {
      throw new McpError(
        ErrorCode.InternalError,
        `create_tag: provider accepted tag '${tag}' but it was not present in read-back; do not treat this as success.`,
      );
    }
    return {
      content: [{ type: 'text', text: `Tag created and read back successfully: ${tag}` }],
    };
  },

  async add_contact_tags(client: MauticApiClient, args: any) {
    const contactId = args?.contactId;
    if (contactId === undefined || contactId === null) {
      throw new McpError(ErrorCode.InvalidParams, 'add_contact_tags: contactId is required');
    }
    const requested = normalizeTagList(args?.tags);
    if (requested.length === 0) {
      throw new McpError(
        ErrorCode.InvalidParams,
        'add_contact_tags: tags must contain at least one non-empty tag name',
      );
    }

    // Mautic has no "add one tag" endpoint: the supported write is the contact
    // edit route with the full tag set, so merge with what the contact already
    // carries and never drop existing tags in sequential use.
    const existing = await readContactTags(client, contactId);
    const merged = mergeTagLists(existing, requested);

    if (merged.length !== existing.length || merged.some((tag, index) => tag !== existing[index])) {
      await client.v1.patch(`/contacts/${contactId}/edit`, { tags: merged });
    }

    const confirmed = await verifyContactTags(client, contactId, merged, 'add_contact_tags');

    return {
      content: [
        {
          type: 'text',
          text:
            `Tags confirmed on contact ${contactId} (added: ${JSON.stringify(requested)}).\n` +
            `Tags read back from the provider: ${JSON.stringify(confirmed)}`,
        },
      ],
    };
  },

  async remove_contact_tags(client: MauticApiClient, args: any) {
    const contactId = args?.contactId;
    if (contactId === undefined || contactId === null) {
      throw new McpError(ErrorCode.InvalidParams, 'remove_contact_tags: contactId is required');
    }
    const requested = normalizeTagList(args?.tags);
    if (requested.length === 0) {
      throw new McpError(
        ErrorCode.InvalidParams,
        'remove_contact_tags: tags must contain at least one non-empty tag name',
      );
    }

    const existing = await readContactTags(client, contactId);
    const removed = new Set(requested);
    const remaining = existing.filter((tag) => !removed.has(tag));

    if (remaining.length !== existing.length) {
      await client.v1.patch(`/contacts/${contactId}/edit`, { tags: remaining });
    }
    const confirmed = await verifyContactTags(client, contactId, remaining, 'remove_contact_tags');

    return {
      content: [
        {
          type: 'text',
          text:
            `Tags confirmed on contact ${contactId} (removed: ${JSON.stringify(requested)}).\n` +
            `Tags read back from the provider: ${JSON.stringify(confirmed)}`,
        },
      ],
    };
  },

  async list_categories(client: MauticApiClient, args: any) {
    const params: any = {};
    if (args?.bundle) params.bundle = args.bundle;
    if (args?.limit) params.limit = Math.min(args.limit, 200);

    const response = await client.v1.get('/categories', { params });
    return {
      content: [{ type: 'text', text: `Found ${response.data.total || 0} categories:\n${JSON.stringify(response.data.categories || response.data, null, 2)}` }],
    };
  },

  async create_category(client: MauticApiClient, args: any) {
    const response = await client.v1.post('/categories/new', args);
    return {
      content: [{ type: 'text', text: `Category created successfully:\n${JSON.stringify(response.data.category, null, 2)}` }],
    };
  },
};
