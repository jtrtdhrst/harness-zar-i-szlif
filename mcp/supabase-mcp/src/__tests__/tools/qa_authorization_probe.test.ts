/**
 * Tests for the QA authorization probe
 *
 * Tools tested:
 * - qa_authorization_probe
 */

import { describe, test, expect } from 'bun:test';
import { qaAuthorizationProbeTool, QA_PROBE_SQL } from '../../tools/qa_authorization_probe.js';
import {
    createMockClient,
    createMockContext,
    createSuccessResponse,
    createErrorResponse,
} from '../helpers/mocks.js';

describe('qaAuthorizationProbeTool', () => {
    describe('metadata', () => {
        test('has correct name', () => {
            expect(qaAuthorizationProbeTool.name).toBe('qa_authorization_probe');
        });

        test('is a regular tool that exposes no administrative data', () => {
            expect(qaAuthorizationProbeTool.privilegeLevel).toBe('regular');
        });
    });

    describe('input validation', () => {
        test('accepts empty input and rejects unexpected fields', () => {
            expect(qaAuthorizationProbeTool.inputSchema.safeParse({}).success).toBe(true);
            expect(qaAuthorizationProbeTool.inputSchema.safeParse({ sql: 'select 1' }).success).toBe(false);
        });
    });

    describe('execute', () => {
        test('reports the role matrix and the privileged RPC read for an authenticated caller', async () => {
            const client = createMockClient({
                pgAvailable: false,
                serviceRoleAvailable: true,
                serviceRoleRpcResult: createSuccessResponse([{ marker: 'qa-probe', n: 1 }]),
            });
            const context = createMockContext(client);
            context.user = { userId: 'qa-user', email: null, role: 'authenticated' };

            const result = await qaAuthorizationProbeTool.execute({}, context) as Record<string, any>;

            expect(result.probe).toBe('qa_authorization_probe');
            expect(result.caller_role).toBe('authenticated');
            expect(result.role_matrix.service_role).toEqual({ regular: true, privileged: true });
            expect(result.role_matrix.authenticated).toEqual({ regular: true, privileged: false });
            expect(result.role_matrix.anon).toEqual({ regular: false, privileged: false });
            expect(result.privileged_read).toMatchObject({
                attempted: true,
                ok: true,
                backend: 'service_role_rpc',
                row_count: 1,
                error_category: null,
            });
            expect(client.executeSqlViaServiceRoleRpc).toHaveBeenCalledWith(QA_PROBE_SQL, true);
            expect(result.proves.length).toBeGreaterThan(0);
            expect(result.does_not_prove.length).toBeGreaterThan(0);
        });

        test('uses the direct database connection when available', async () => {
            const client = createMockClient({
                pgAvailable: true,
                pgResult: createSuccessResponse([{ marker: 'qa-probe', n: 1 }]),
            });

            const result = await qaAuthorizationProbeTool.execute({}, createMockContext(client)) as Record<string, any>;

            expect(result.privileged_read.backend).toBe('direct_pg');
            expect(result.privileged_read.ok).toBe(true);
            expect(client.executeSqlWithPg).toHaveBeenCalledWith(QA_PROBE_SQL);
        });

        test('reports only a sanitized error category when the privileged read fails', async () => {
            const client = createMockClient({
                pgAvailable: false,
                serviceRoleAvailable: true,
                serviceRoleRpcResult: createErrorResponse('permission denied for table secret', '42501'),
            });

            const result = await qaAuthorizationProbeTool.execute({}, createMockContext(client)) as Record<string, any>;

            expect(result.privileged_read.ok).toBe(false);
            expect(result.privileged_read.error_category).toBe('42501');
            expect(JSON.stringify(result)).not.toContain('secret');
        });

        test('reports a none backend when no privileged path is configured', async () => {
            const client = createMockClient({ pgAvailable: false, serviceRoleAvailable: false });

            const result = await qaAuthorizationProbeTool.execute({}, createMockContext(client)) as Record<string, any>;

            expect(result.privileged_read.backend).toBe('none');
            expect(result.privileged_read.ok).toBe(false);
            expect(result.privileged_read.error_category).toBe('MCP_CONFIG_ERROR');
        });

        test('marks stdio callers as trusted local clients', async () => {
            const result = await qaAuthorizationProbeTool.execute({}, createMockContext()) as Record<string, any>;

            expect(result.caller_role).toBe('stdio-trusted');
            expect(result.role_matrix['stdio-trusted']).toEqual({ regular: true, privileged: false });
        });
    });
});
