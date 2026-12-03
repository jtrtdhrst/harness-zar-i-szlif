import { CallToolRequestSchema, ErrorCode, ListToolsRequestSchema, McpError } from '@modelcontextprotocol/sdk/types.js';
import type { Server } from '@modelcontextprotocol/sdk/server/index.js';
import { z } from 'zod';
import type { SelfhostedSupabaseClient } from '../client/index.js';
import type { AppTool } from '../tools/registry.js';
import { canAccessTool, type ToolContext, type UserContext } from '../tools/types.js';

interface McpToolHandlerOptions {
    availableTools: { has(name: string): boolean };
    registeredTools: Map<string, AppTool>;
    selfhostedClient: SelfhostedSupabaseClient;
    workspacePath: string;
    userContext?: UserContext;
}

export function registerMcpToolHandlers(server: Server, options: McpToolHandlerOptions): void {
    const { availableTools, registeredTools, selfhostedClient, workspacePath, userContext } = options;

    server.setRequestHandler(ListToolsRequestSchema, async () => ({
        tools: Array.from(registeredTools.values())
            .filter((tool) => {
                if (!userContext) return true;
                return Boolean(tool.privilegeLevel && canAccessTool(userContext.role, tool.privilegeLevel));
            })
            .map((tool) => ({
                name: tool.name,
                description: tool.description,
                inputSchema: tool.mcpInputSchema,
            })),
    }));

    server.setRequestHandler(CallToolRequestSchema, async (request) => {
        const toolName = request.params.name;
        const tool = registeredTools.get(toolName);
        if (!tool) {
            if (availableTools.has(toolName)) {
                throw new McpError(ErrorCode.MethodNotFound, `Tool "${toolName}" is available but not enabled by the current server configuration.`);
            }
            throw new McpError(ErrorCode.MethodNotFound, `Unknown tool: ${toolName}`);
        }

        if (userContext) {
            const toolPrivilegeLevel = tool.privilegeLevel;
            if (!toolPrivilegeLevel) {
                console.error(`[SECURITY] Access denied: tool ${toolName} declares no privilege level`);
                throw new McpError(ErrorCode.InvalidRequest, `Access denied: Tool '${toolName}' has no declared privilege level.`);
            }
            if (!canAccessTool(userContext.role, toolPrivilegeLevel)) {
                console.error(`[SECURITY] Access denied: User ${userContext.email || userContext.userId} (role: ${userContext.role}) attempted to access ${toolName} (requires: ${toolPrivilegeLevel})`);
                throw new McpError(
                    ErrorCode.InvalidRequest,
                    `Access denied: Tool '${toolName}' requires '${toolPrivilegeLevel}' privilege. ` +
                    `Your role '${userContext.role}' does not have sufficient permissions.`
                );
            }
        }

        try {
            if (typeof tool.execute !== 'function') {
                throw new Error(`Tool ${toolName} does not have an execute method.`);
            }

            const parsedArgs = (tool.inputSchema as z.ZodTypeAny).parse(request.params.arguments) as Record<string, unknown>;
            const context: ToolContext = {
                selfhostedClient,
                workspacePath,
                user: userContext,
                log: (message, level = 'info') => console.error(`[${level.toUpperCase()}] ${message}`),
            };
            const result = await tool.execute(parsedArgs, context);

            return {
                content: [{ type: 'text', text: typeof result === 'string' ? result : JSON.stringify(result, null, 2) }],
            };
        } catch (error: unknown) {
            console.error(`Error executing tool ${toolName}:`, error);
            let errorMessage = `Error executing tool ${toolName}: `;
            if (error instanceof z.ZodError) {
                errorMessage += `Input validation failed: ${error.issues.map((issue) => `${issue.path.join('.')}: ${issue.message}`).join(', ')}`;
            } else if (error instanceof Error) {
                errorMessage += error.message;
            } else {
                errorMessage += String(error);
            }
            return {
                content: [{ type: 'text', text: errorMessage }],
                isError: true,
            };
        }
    });
}
