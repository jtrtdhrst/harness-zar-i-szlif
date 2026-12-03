import { afterEach, describe, expect, test } from 'bun:test';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { InMemoryTransport } from '@modelcontextprotocol/sdk/inMemory.js';
import { Server } from '@modelcontextprotocol/sdk/server/index.js';
import type { AppTool } from '../../tools/registry.js';
import { ALL_TOOLS } from '../../tools/registry.js';
import type { SelfhostedSupabaseClient } from '../../client/index.js';
import { registerMcpToolHandlers } from '../../server/mcp-tool-handlers.js';

const sensitiveNames = ['get_function_definition', 'get_trigger_definition'];
const executions: string[] = [];

afterEach(() => executions.splice(0, executions.length));

function buildTool(name: string): AppTool {
    const source = ALL_TOOLS.find((tool) => tool.name === name);
    if (!source) throw new Error(`Missing tool fixture: ${name}`);
    return {
        ...source,
        execute: async () => {
            executions.push(name);
            return `executed:${name}`;
        },
    };
}

async function connectForRole(role: string) {
    const tools = [...sensitiveNames, 'list_tables'].map(buildTool);
    const registeredTools = new Map(tools.map((tool) => [tool.name, tool]));
    const server = new Server({ name: 'policy-test', version: '1.0.0' }, { capabilities: { tools: {} } });
    registerMcpToolHandlers(server, {
        availableTools: new Set(registeredTools.keys()),
        registeredTools,
        selfhostedClient: {} as SelfhostedSupabaseClient,
        workspacePath: '/test',
        userContext: { userId: 'test-user', email: null, role },
    });
    const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
    const client = new Client({ name: 'policy-test-client', version: '1.0.0' });
    await server.connect(serverTransport);
    await client.connect(clientTransport);
    return { client, server };
}

const deniedRoles = ['authenticated', 'anon', 'unrecognized_role'];

describe('MCP protocol tool visibility and invocation policy', () => {
    test.each(deniedRoles)('%s cannot list or invoke sensitive function-source tools', async (role) => {
        const { client, server } = await connectForRole(role);
        try {
            const { tools } = await client.listTools();
            const listedNames = tools.map((tool) => tool.name);
            for (const name of sensitiveNames) expect(listedNames).not.toContain(name);
            if (role === 'authenticated') {
                expect(listedNames).toContain('list_tables');
            } else {
                expect(listedNames).not.toContain('list_tables');
            }

            for (const name of sensitiveNames) {
                await expect(client.callTool({ name, arguments: { function_name: 'example', table: 'example', trigger_name: 'example' } })).rejects.toThrow();
            }
            expect(executions).toEqual([]);
            if (role === 'authenticated') {
                const regularResult = await client.callTool({ name: 'list_tables', arguments: {} });
                expect(regularResult.isError).not.toBe(true);
                expect(executions).toEqual(['list_tables']);
            }
        } finally {
            await client.close();
            await server.close();
        }
    });

    test('service_role can list and invoke both sensitive function-source tools', async () => {
        const { client, server } = await connectForRole('service_role');
        try {
            const { tools } = await client.listTools();
            const listedNames = tools.map((tool) => tool.name);
            for (const name of sensitiveNames) expect(listedNames).toContain(name);

            for (const name of sensitiveNames) {
                const arguments_ = name === 'get_function_definition'
                    ? { function_name: 'example' }
                    : { table: 'example', trigger_name: 'example' };
                const result = await client.callTool({ name, arguments: arguments_ });
                expect(result.isError).not.toBe(true);
            }
            expect(executions).toEqual(sensitiveNames);
        } finally {
            await client.close();
            await server.close();
        }
    });
});
