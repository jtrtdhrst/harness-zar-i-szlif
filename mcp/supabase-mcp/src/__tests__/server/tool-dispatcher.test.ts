/**
 * Dispatcher-level privilege tests.
 *
 * These tests drive the real MCP request handlers through an in-memory
 * transport with fixture tools and a stub Supabase client: no network, no
 * production data.
 */
import { describe, test, expect } from 'bun:test';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { InMemoryTransport } from '@modelcontextprotocol/sdk/inMemory.js';
import { z } from 'zod';
import { createMcpServer, type AppTool } from '../../server/tool-dispatcher.js';
import type { ToolContext, ToolPrivilegeLevel, UserContext } from '../../tools/types.js';

// Real tools used to prove the classification of administrative data tools.
import { getDatabaseConnectionsTool } from '../../tools/get_database_connections.js';
import { getLogsTool } from '../../tools/get_logs.js';
import { getAuthUserTool } from '../../tools/get_auth_user.js';
import { listAuthUsersTool } from '../../tools/list_auth_users.js';
import { listStorageObjectsTool } from '../../tools/list_storage_objects.js';
import { listCronJobsTool } from '../../tools/list_cron_jobs.js';
// Real tools that must stay regular.
import { listTablesTool } from '../../tools/list_tables.js';
import { getProjectUrlTool } from '../../tools/get_project_url.js';
import { listStorageBucketsTool } from '../../tools/list_storage_buckets.js';
import { verifyJwtSecretTool } from '../../tools/verify_jwt_secret.js';

const stubClient = {
    isPgAvailable: () => false,
    isServiceRoleAvailable: () => true,
    executeSqlViaServiceRoleRpc: async () => {
        throw new Error('stub client: tool must not execute');
    },
} as unknown as ToolContext['selfhostedClient'];

const authenticatedUser: UserContext = { userId: 'user-1', email: 'user@example.com', role: 'authenticated' };
const serviceRoleUser: UserContext = { userId: 'service-1', email: null, role: 'service_role' };
const anonUser: UserContext = { userId: 'anon-1', email: null, role: 'anon' };
const unknownRoleUser: UserContext = { userId: 'user-2', email: null, role: 'custom_role' };

function fixtureTool(
    name: string,
    privilegeLevel?: ToolPrivilegeLevel,
    executed: string[] = [],
    seenContexts: ToolContext[] = [],
): AppTool {
    return {
        name,
        description: `${name} fixture`,
        inputSchema: z.object({}),
        mcpInputSchema: { type: 'object', properties: {} },
        outputSchema: z.any(),
        privilegeLevel,
        execute: async (_input, context) => {
            executed.push(name);
            seenContexts.push(context);
            return { ok: name };
        },
    };
}

async function connectDispatcher(tools: AppTool[], userContext?: UserContext) {
    const toolMap = new Map(tools.map((tool) => [tool.name, tool]));
    const server = createMcpServer(
        { registeredTools: toolMap, availableTools: new Map(toolMap), selfhostedClient: stubClient },
        userContext,
    );
    const client = new Client({ name: 'dispatcher-test-client', version: '0.0.0' });
    const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
    await Promise.all([server.connect(serverTransport), client.connect(clientTransport)]);
    return client;
}

async function listToolNames(client: Client): Promise<string[]> {
    const result = await client.listTools();
    return result.tools.map((tool) => tool.name).sort();
}

describe('dispatcher privilege enforcement', () => {
    test('authenticated users only discover regular tools', async () => {
        const client = await connectDispatcher(
            [fixtureTool('regular_tool', 'regular'), fixtureTool('privileged_tool', 'privileged'), fixtureTool('unclassified_tool')],
            authenticatedUser,
        );

        expect(await listToolNames(client)).toEqual(['regular_tool', 'unclassified_tool']);
    });

    test('authenticated users cannot invoke privileged tools', async () => {
        const executed: string[] = [];
        const client = await connectDispatcher([fixtureTool('privileged_tool', 'privileged', executed)], authenticatedUser);

        await expect(client.callTool({ name: 'privileged_tool', arguments: {} })).rejects.toThrow(/Access denied/);
        expect(executed).toEqual([]);
    });

    test('authenticated users can invoke regular tools with their context', async () => {
        const executed: string[] = [];
        const seenContexts: ToolContext[] = [];
        const client = await connectDispatcher([fixtureTool('regular_tool', 'regular', executed, seenContexts)], authenticatedUser);

        const result = await client.callTool({ name: 'regular_tool', arguments: {} });

        expect(result.isError).toBeFalsy();
        expect(executed).toEqual(['regular_tool']);
        expect(seenContexts[0]?.user?.role).toBe('authenticated');
    });

    test('service_role discovers and invokes privileged tools', async () => {
        const executed: string[] = [];
        const client = await connectDispatcher(
            [fixtureTool('regular_tool', 'regular'), fixtureTool('privileged_tool', 'privileged', executed)],
            serviceRoleUser,
        );

        expect(await listToolNames(client)).toEqual(['privileged_tool', 'regular_tool']);
        const result = await client.callTool({ name: 'privileged_tool', arguments: {} });

        expect(result.isError).toBeFalsy();
        expect(executed).toEqual(['privileged_tool']);
    });

    test('anon discovers nothing and cannot invoke regular tools', async () => {
        const client = await connectDispatcher([fixtureTool('regular_tool', 'regular')], anonUser);

        expect(await listToolNames(client)).toEqual([]);
        await expect(client.callTool({ name: 'regular_tool', arguments: {} })).rejects.toThrow(/Access denied/);
    });

    test('unknown roles fall back to regular privileges only', async () => {
        const client = await connectDispatcher(
            [fixtureTool('regular_tool', 'regular'), fixtureTool('privileged_tool', 'privileged')],
            unknownRoleUser,
        );

        expect(await listToolNames(client)).toEqual(['regular_tool']);
        await expect(client.callTool({ name: 'privileged_tool', arguments: {} })).rejects.toThrow(/Access denied/);
    });

    test('stdio mode (no user context) keeps every tool available', async () => {
        const executed: string[] = [];
        const client = await connectDispatcher([fixtureTool('privileged_tool', 'privileged', executed)]);

        expect(await listToolNames(client)).toEqual(['privileged_tool']);
        const result = await client.callTool({ name: 'privileged_tool', arguments: {} });

        expect(result.isError).toBeFalsy();
        expect(executed).toEqual(['privileged_tool']);
    });
});

describe('administrative data tools are classified as privileged', () => {
    const administrativeTools = [
        getDatabaseConnectionsTool,
        getLogsTool,
        getAuthUserTool,
        listAuthUsersTool,
        listStorageObjectsTool,
        listCronJobsTool,
    ];
    for (const tool of administrativeTools) {
        test(`${tool.name} requires privileged`, () => {
            expect((tool as AppTool).privilegeLevel).toBe('privileged');
        });
    }

    const safeTools = [listTablesTool, getProjectUrlTool, listStorageBucketsTool, verifyJwtSecretTool];
    for (const tool of safeTools) {
        test(`${tool.name} stays regular`, () => {
            expect((tool as AppTool).privilegeLevel ?? 'regular').toBe('regular');
        });
    }

    test('authenticated discovery hides get_database_connections', async () => {
        const client = await connectDispatcher([getDatabaseConnectionsTool as AppTool, listTablesTool as AppTool], authenticatedUser);

        expect(await listToolNames(client)).toEqual(['list_tables']);
    });

    test('authenticated users cannot invoke get_database_connections', async () => {
        const client = await connectDispatcher([getDatabaseConnectionsTool as AppTool], authenticatedUser);

        // Denial must happen before the tool runs: the stub client throws if executed.
        await expect(client.callTool({ name: 'get_database_connections', arguments: {} })).rejects.toThrow(/Access denied/);
    });
});
