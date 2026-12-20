import { Server } from '@modelcontextprotocol/sdk/server/index.js';
import {
    CallToolRequestSchema,
    ErrorCode,
    ListToolsRequestSchema,
    McpError,
} from '@modelcontextprotocol/sdk/types.js';
import { z } from 'zod';
import { canAccessTool, type ToolContext, type ToolPrivilegeLevel, type UserContext } from '../tools/types.js';

// Define the structure expected by MCP for tool definitions
interface McpToolSchema {
    name: string;
    description?: string;
    // inputSchema is the JSON Schema object for MCP capabilities
    inputSchema: object;
}

// Base structure for our tool objects
export interface AppTool {
    name: string;
    description: string;
    inputSchema: z.ZodTypeAny; // Zod schema for parsing
    mcpInputSchema: object;    // Static JSON schema for MCP (Required)
    outputSchema: z.ZodTypeAny; // Zod schema for output (optional)
    privilegeLevel?: ToolPrivilegeLevel; // Privilege level for access control
    execute: (input: unknown, context: ToolContext) => Promise<unknown>;
}

export interface ToolDispatcherOptions {
    registeredTools: Map<string, AppTool>;
    availableTools: Map<string, AppTool>;
    selfhostedClient: ToolContext['selfhostedClient'];
    workspacePath?: string;
}

/**
 * Creates an MCP server that dispatches tool calls against the given tool maps.
 *
 * In HTTP mode a userContext is provided and privilege levels are enforced;
 * in stdio mode (no userContext) the process is a trusted local client and all
 * tools are accessible.
 */
export function createMcpServer(options: ToolDispatcherOptions, userContext?: UserContext): Server {
    const { registeredTools, availableTools, selfhostedClient, workspacePath } = options;

    // Prepare capabilities for the Server constructor
    const capabilitiesTools: Record<string, McpToolSchema> = {};
    for (const tool of registeredTools.values()) {
        capabilitiesTools[tool.name] = {
            name: tool.name,
            description: tool.description || 'Tool description missing',
            inputSchema: tool.mcpInputSchema,
        };
    }

    const capabilities = { tools: capabilitiesTools };

    const server = new Server(
        {
            name: 'self-hosted-supabase-mcp',
            version: '1.3.0',
        },
        {
            capabilities,
        },
    );

    // The ListTools handler should return the array matching McpToolSchema structure
    server.setRequestHandler(ListToolsRequestSchema, async () => ({
        // SECURITY: only advertise tools the caller's role can actually invoke.
        tools: Array.from(registeredTools.values())
            .filter((tool) => !userContext || canAccessTool(userContext.role, tool.privilegeLevel ?? 'regular'))
            .map((tool) => capabilitiesTools[tool.name]),
    }));

    server.setRequestHandler(CallToolRequestSchema, async (request) => {
        const toolName = request.params.name;

        // Look up the tool in the filtered 'registeredTools' Map
        // Map.has() and Map.get() are safe from prototype pollution
        const tool = registeredTools.get(toolName);
        if (!tool) {
            // Check if it existed originally but was filtered out
            if (availableTools.has(toolName)) {
                throw new McpError(ErrorCode.MethodNotFound, `Tool "${toolName}" is available but not enabled by the current server configuration.`);
            }
            // If the tool wasn't in the original list either, it's unknown
            throw new McpError(ErrorCode.MethodNotFound, `Unknown tool: ${toolName}`);
        }

        // SECURITY: Check privilege level in HTTP mode
        // In stdio mode (no userContext), all tools are accessible (trusted local process)
        if (userContext) {
            const toolPrivilegeLevel = tool.privilegeLevel ?? 'regular';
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

            // Validate and parse arguments using Zod schema
            const parsedArgs = (tool.inputSchema as z.ZodTypeAny).parse(
                request.params.arguments
            ) as Record<string, unknown>;

            // Create the context object using the imported type
            const context: ToolContext = {
                selfhostedClient,
                workspacePath,
                user: userContext, // Pass user context for audit logging
                log: (message, level = 'info') => {
                    // Simple logger using console.error (consistent with existing logs)
                    console.error(`[${level.toUpperCase()}] ${message}`);
                }
            };

            // Call the tool's execute method with validated arguments
            const result = await tool.execute(parsedArgs, context);

            return {
                content: [
                    {
                        type: 'text',
                        text: typeof result === 'string' ? result : JSON.stringify(result, null, 2),
                    },
                ],
            };
        } catch (error: unknown) {
            console.error(`Error executing tool ${toolName}:`, error);
            let errorMessage = `Error executing tool ${toolName}: `;
            if (error instanceof z.ZodError) {
                errorMessage += `Input validation failed: ${error.issues.map((e) => `${e.path.join('.')}: ${e.message}`).join(', ')}`;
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

    return server;
}
