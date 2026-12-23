/**
 * Tests for the QA authorization probe
 *
 * Tools tested:
 * - qa_authorization_probe
 */

import { describe, test, expect, beforeEach, afterEach } from 'bun:test';
import {
    qaAuthorizationProbeTool,
    parseQaProbeSubjects,
    QA_PROBE_SQL,
    QA_PROBE_SUBJECTS_ENV,
} from '../../tools/qa_authorization_probe.js';
import {
    createMockClient,
    createMockContext,
    createSuccessResponse,
    createErrorResponse,
} from '../helpers/mocks.js';

const originalSubjects = process.env[QA_PROBE_SUBJECTS_ENV];

beforeEach(() => {
    delete process.env[QA_PROBE_SUBJECTS_ENV];
});

afterEach(() => {
    if (originalSubjects === undefined) {
        delete process.env[QA_PROBE_SUBJECTS_ENV];
    } else {
        process.env[QA_PROBE_SUBJECTS_ENV] = originalSubjects;
    }
});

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

    describe('allowlist parsing', () => {
        test('trims entries and ignores empty values, failing closed when unset', () => {
            expect(parseQaProbeSubjects(undefined).size).toBe(0);
            expect(parseQaProbeSubjects('').size).toBe(0);
            expect([...parseQaProbeSubjects(' a, b ,, ')]).toEqual(['a', 'b']);
        });
    });

    describe('execute', () => {
        test('authorized QA subject gets the role matrix and the privileged RPC read', async () => {
            process.env[QA_PROBE_SUBJECTS_ENV] = 'qa-user';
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
            expect(result.authorized).toBe(true);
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

        test('ordinary authenticated user is denied without executing anything', async () => {
            process.env[QA_PROBE_SUBJECTS_ENV] = 'qa-user';
            const client = createMockClient();
            const context = createMockContext(client);
            context.user = { userId: 'ordinary-user', email: null, role: 'authenticated' };

            const result = await qaAuthorizationProbeTool.execute({}, context) as Record<string, any>;

            expect(result.authorized).toBe(false);
            expect(result.privileged_read).toMatchObject({ attempted: false, error_category: 'QA_NOT_ALLOWLISTED' });
            expect(client.executeSqlViaServiceRoleRpc).not.toHaveBeenCalled();
            expect(client.executeSqlWithPg).not.toHaveBeenCalled();
        });

        test('missing allowlist configuration fails closed', async () => {
            const client = createMockClient();
            const context = createMockContext(client);
            context.user = { userId: 'qa-user', email: null, role: 'authenticated' };

            const result = await qaAuthorizationProbeTool.execute({}, context) as Record<string, any>;

            expect(result.authorized).toBe(false);
            expect(result.privileged_read).toMatchObject({ attempted: false, error_category: 'QA_NOT_ALLOWLISTED' });
            expect(client.executeSqlViaServiceRoleRpc).not.toHaveBeenCalled();
        });

        test('caller without a resolved identity (stdio) is denied', async () => {
            process.env[QA_PROBE_SUBJECTS_ENV] = 'qa-user';
            const client = createMockClient();

            const result = await qaAuthorizationProbeTool.execute({}, createMockContext(client)) as Record<string, any>;

            expect(result.caller_role).toBe('stdio-trusted');
            expect(result.authorized).toBe(false);
            expect(result.privileged_read).toMatchObject({ attempted: false, error_category: 'QA_IDENTITY_REQUIRED' });
            expect(client.executeSqlViaServiceRoleRpc).not.toHaveBeenCalled();
        });

        test('authorized QA subject uses the direct database connection when available', async () => {
            process.env[QA_PROBE_SUBJECTS_ENV] = 'qa-user';
            const client = createMockClient({
                pgAvailable: true,
                pgResult: createSuccessResponse([{ marker: 'qa-probe', n: 1 }]),
            });
            const context = createMockContext(client);
            context.user = { userId: 'qa-user', email: null, role: 'authenticated' };

            const result = await qaAuthorizationProbeTool.execute({}, context) as Record<string, any>;

            expect(result.privileged_read.backend).toBe('direct_pg');
            expect(result.privileged_read.ok).toBe(true);
            expect(client.executeSqlWithPg).toHaveBeenCalledWith(QA_PROBE_SQL);
        });

        test('reports only a sanitized error category when the privileged read fails', async () => {
            process.env[QA_PROBE_SUBJECTS_ENV] = 'qa-user';
            const client = createMockClient({
                pgAvailable: false,
                serviceRoleAvailable: true,
                serviceRoleRpcResult: createErrorResponse('permission denied for table secret', '42501'),
            });
            const context = createMockContext(client);
            context.user = { userId: 'qa-user', email: null, role: 'authenticated' };

            const result = await qaAuthorizationProbeTool.execute({}, context) as Record<string, any>;

            expect(result.privileged_read.ok).toBe(false);
            expect(result.privileged_read.error_category).toBe('42501');
            expect(JSON.stringify(result)).not.toContain('secret');
        });
    });
});
