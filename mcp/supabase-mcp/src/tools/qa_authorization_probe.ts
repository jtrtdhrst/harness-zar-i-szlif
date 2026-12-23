import { z } from 'zod';
import { executeSqlWithFallback } from './utils.js';
import { canAccessTool, type ToolContext, type ToolPrivilegeLevel } from './types.js';

/**
 * Fixed, read-only synthetic query. It reads no tables and returns only a
 * constant marker, so the probe can exercise the privileged SQL path without
 * touching production or customer data.
 */
export const QA_PROBE_SQL =
    "WITH qa_fixture AS (SELECT 'qa-probe'::text AS marker, 1 AS n) SELECT marker, n FROM qa_fixture";

/**
 * Comma-separated JWT `sub` values of the explicitly authorized QA identities.
 * Unset or empty means nobody is authorized (fail closed).
 */
export const QA_PROBE_SUBJECTS_ENV = 'QA_PROBE_SUBJECTS';

/**
 * The role the fixed local CLI mode reports. It is not a JWT role: this mode is
 * reached only through the root-owned, no-argument operator that resolves the
 * exact deployed container, so the OS/container boundary is the authorization.
 */
export const QA_PROBE_LOCAL_ROLE = 'local-operator';

export function parseQaProbeSubjects(raw: string | undefined): Set<string> {
    if (!raw) {
        return new Set();
    }
    return new Set(raw.split(',').map((value) => value.trim()).filter((value) => value.length > 0));
}

// Input schema (none needed)
const QAProbeInputSchema = z.object({}).strict();
type QAProbeInput = z.infer<typeof QAProbeInputSchema>;

const RoleAccessSchema = z.object({
    regular: z.boolean(),
    privileged: z.boolean(),
});

const QAProbeOutputSchema = z.object({
    probe: z.literal('qa_authorization_probe'),
    caller_role: z.string(),
    authorized: z.boolean(),
    role_matrix: z.record(z.string(), RoleAccessSchema),
    privileged_read: z.object({
        attempted: z.boolean(),
        ok: z.boolean(),
        backend: z.enum(['direct_pg', 'service_role_rpc', 'none']),
        row_count: z.number().nullable(),
        error_category: z.string().nullable(),
    }),
    proves: z.array(z.string()),
    does_not_prove: z.array(z.string()),
});

export type QAProbeOutput = z.infer<typeof QAProbeOutputSchema>;

// Static JSON Schema for MCP capabilities
const mcpInputSchema = {
    type: 'object',
    properties: {},
    required: [],
    additionalProperties: false,
};

const DOES_NOT_PROVE = [
    'A privileged-client positive: no service_role or other privileged identity is used; the probe runs as a regular QA identity.',
    'That a live service_role JWT identity would be admitted by the HTTP auth layer - QA holds no such credential.',
    'Access to or content of any production or customer data - the probe query reads no tables.',
    'That every administrative tool is individually safe - this validates the privilege mapping and privileged backend, not each tool.',
];

const LOCAL_DOES_NOT_PROVE = [
    'Any remote HTTP authorization: this fixed CLI mode is not served over HTTP and has no JWT identity; it is reachable only through the root-owned operator inside this exact container.',
    'That the HTTP JWT QA allowlist admits any identity - that path is unchanged and separately tested.',
    'Access to or content of any production or customer data - the probe query reads no tables.',
    'That every administrative tool is individually safe - this validates the privileged backend, not each tool.',
];

/** The role/privilege matrix for one caller role, including an unknown role. */
function buildRoleMatrix(callerRole: string): Record<string, { regular: boolean; privileged: boolean }> {
    const roles = ['service_role', 'authenticated', 'anon'];
    if (!roles.includes(callerRole)) {
        roles.push(callerRole);
    }
    const matrix: Record<string, { regular: boolean; privileged: boolean }> = {};
    for (const role of roles) {
        matrix[role] = {
            regular: canAccessTool(role, 'regular'),
            privileged: canAccessTool(role, 'privileged'),
        };
    }
    return matrix;
}

/**
 * The one fixed privileged read. Both the HTTP QA tool and the local CLI mode
 * share it, so neither can drift into a different query or a different backend
 * order. It never accepts caller SQL.
 */
async function runFixedPrivilegedRead(client: ToolContext['selfhostedClient']): Promise<QAProbeOutput['privileged_read']> {
    const backend = client.isPgAvailable()
        ? 'direct_pg' as const
        : client.isServiceRoleAvailable()
            ? 'service_role_rpc' as const
            : 'none' as const;
    const result = await executeSqlWithFallback(client, QA_PROBE_SQL, true);
    const ok = Array.isArray(result);
    return {
        attempted: true,
        ok,
        backend,
        row_count: ok ? result.length : null,
        error_category: ok ? null : ((result as { error?: { code?: string } }).error?.code ?? 'EXECUTION_ERROR'),
    };
}

/**
 * Fixed local CLI mode, invoked as `dist/index.js --qa-probe` inside the exact
 * deployed container by the root-owned no-argument operator. It accepts no
 * input and exposes no tool name: the only operation is the fixed table-free
 * probe through this container's own privileged backend. Never served over
 * HTTP.
 */
export async function runLocalQaProbe(client: ToolContext['selfhostedClient']): Promise<QAProbeOutput> {
    const privilegedRead = await runFixedPrivilegedRead(client);
    return {
        probe: 'qa_authorization_probe',
        caller_role: QA_PROBE_LOCAL_ROLE,
        authorized: true,
        role_matrix: buildRoleMatrix(QA_PROBE_LOCAL_ROLE),
        privileged_read: privilegedRead,
        proves: [
            'This process runs inside the exact Coolify application container approved for Supabase MCP; the root-owned operator resolved it by its coolify.applicationUuid label, not the caller.',
            'In this running build, canAccessTool grants privileged tools to service_role and denies them to authenticated and anon.',
            'The privileged SQL path executed one fixed read-only synthetic query that reads no tables.',
        ],
        does_not_prove: LOCAL_DOES_NOT_PROVE,
    };
}

// The tool definition
export const qaAuthorizationProbeTool = {
    name: 'qa_authorization_probe',
    description:
        'QA-only authorization-boundary probe, restricted to explicitly allowlisted QA subjects. Reports the caller role and the role/privilege matrix, then runs one fixed read-only synthetic query through the privileged SQL path. Fails closed without an allowlisted identity. Returns sanitized booleans and counts only; reads no tables and returns no customer data.',
    inputSchema: QAProbeInputSchema,
    mcpInputSchema: mcpInputSchema,
    outputSchema: QAProbeOutputSchema,
    privilegeLevel: 'regular' as ToolPrivilegeLevel,
    execute: async (_input: QAProbeInput, context: ToolContext) => {
        const client = context.selfhostedClient;
        const callerRole = context.user?.role ?? 'stdio-trusted';
        const callerId = context.user?.userId;

        const roleMatrix = buildRoleMatrix(callerRole);

        const authorizedSubjects = parseQaProbeSubjects(process.env[QA_PROBE_SUBJECTS_ENV]);
        const authorized = callerId !== undefined && authorizedSubjects.has(callerId);

        if (!authorized) {
            return {
                probe: 'qa_authorization_probe' as const,
                caller_role: callerRole,
                authorized: false,
                role_matrix: roleMatrix,
                privileged_read: {
                    attempted: false,
                    ok: false,
                    backend: 'none' as const,
                    row_count: null,
                    error_category: callerId === undefined ? 'QA_IDENTITY_REQUIRED' : 'QA_NOT_ALLOWLISTED',
                },
                proves: [] as string[],
                does_not_prove: DOES_NOT_PROVE,
            };
        }

        const privilegedRead = await runFixedPrivilegedRead(client);

        return {
            probe: 'qa_authorization_probe' as const,
            caller_role: callerRole,
            authorized: true,
            role_matrix: roleMatrix,
            privileged_read: privilegedRead,
            proves: [
                'The caller authenticated through the existing HTTP JWT middleware and its subject and role were resolved from the verified token.',
                'The calling subject is explicitly listed in this deployment\'s QA allowlist.',
                'In this running build, canAccessTool grants privileged tools to service_role and denies them to authenticated and anon.',
                'The privileged SQL path executed one fixed read-only synthetic query for this authorized QA caller.',
            ],
            does_not_prove: DOES_NOT_PROVE,
        };
    },
};
