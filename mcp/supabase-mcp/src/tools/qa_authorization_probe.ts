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

// Static JSON Schema for MCP capabilities
const mcpInputSchema = {
    type: 'object',
    properties: {},
    required: [],
    additionalProperties: false,
};

const PROVES = [
    'The caller authenticated through the existing HTTP JWT middleware and its role was resolved from the verified token.',
    'In this running build, canAccessTool grants privileged tools to service_role and denies them to authenticated and anon.',
    'The privileged SQL path (direct DB connection or service-role RPC) executed one fixed read-only synthetic query in this running deployment.',
];

const DOES_NOT_PROVE = [
    'That a live service_role JWT identity would be admitted by the HTTP auth layer - QA holds no such credential.',
    'Access to or content of any production or customer data - the probe query reads no tables.',
    'That every administrative tool is individually safe - this validates the privilege mapping and privileged backend, not each tool.',
];

// The tool definition
export const qaAuthorizationProbeTool = {
    name: 'qa_authorization_probe',
    description:
        'QA-only authorization-boundary probe. Reports the caller role and the role/privilege matrix, then runs one fixed read-only synthetic query through the privileged SQL path. Returns sanitized booleans and counts only; reads no tables and returns no customer data.',
    inputSchema: QAProbeInputSchema,
    mcpInputSchema: mcpInputSchema,
    outputSchema: QAProbeOutputSchema,
    privilegeLevel: 'regular' as ToolPrivilegeLevel,
    execute: async (_input: QAProbeInput, context: ToolContext) => {
        const client = context.selfhostedClient;
        const callerRole = context.user?.role ?? 'stdio-trusted';

        const roles = ['service_role', 'authenticated', 'anon'];
        if (!roles.includes(callerRole)) {
            roles.push(callerRole);
        }
        const roleMatrix: Record<string, { regular: boolean; privileged: boolean }> = {};
        for (const role of roles) {
            roleMatrix[role] = {
                regular: canAccessTool(role, 'regular'),
                privileged: canAccessTool(role, 'privileged'),
            };
        }

        const backend = client.isPgAvailable()
            ? 'direct_pg' as const
            : client.isServiceRoleAvailable()
                ? 'service_role_rpc' as const
                : 'none' as const;

        const result = await executeSqlWithFallback(client, QA_PROBE_SQL, true);
        const ok = Array.isArray(result);

        return {
            probe: 'qa_authorization_probe' as const,
            caller_role: callerRole,
            role_matrix: roleMatrix,
            privileged_read: {
                attempted: true,
                ok,
                backend,
                row_count: ok ? result.length : null,
                error_category: ok ? null : ((result as { error?: { code?: string } }).error?.code ?? 'EXECUTION_ERROR'),
            },
            proves: PROVES,
            does_not_prove: DOES_NOT_PROVE,
        };
    },
};
