import { Command } from 'commander';
import { Server } from '@modelcontextprotocol/sdk/server/index.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { SelfhostedSupabaseClient } from './client/index.js';
import { HttpMcpServer } from './server/http-server.js';
import { registerMcpToolHandlers } from './server/mcp-tool-handlers.js';
import { ALL_TOOLS, buildToolRegistry, type AppTool } from './tools/registry.js';
import type { UserContext } from './tools/types.js';

// Node.js built-in modules
import * as fs from 'node:fs';
import * as path from 'node:path';

// Define the structure expected by MCP for tool definitions
interface McpToolSchema {
    name: string;
    description?: string;
    // inputSchema is the JSON Schema object for MCP capabilities
    inputSchema: object; 
}


// Main function
async function main() {
    const program = new Command();

    program
        .name('self-hosted-supabase-mcp')
        .description('MCP Server for self-hosted Supabase instances')
        .option('--url <url>', 'Supabase project URL', process.env.SUPABASE_URL)
        .option('--anon-key <key>', 'Supabase anonymous key', process.env.SUPABASE_ANON_KEY)
        .option('--service-key <key>', 'Supabase service role key (optional)', process.env.SUPABASE_SERVICE_ROLE_KEY)
        .option('--db-url <url>', 'Direct database connection string (optional, for pg fallback)', process.env.DATABASE_URL)
        .option('--jwt-secret <secret>', 'Supabase JWT secret (optional, needed for some tools)', process.env.SUPABASE_AUTH_JWT_SECRET)
        .option('--workspace-path <path>', 'Workspace root path (for file operations)', process.cwd())
        .option('--tools-config <path>', 'Path to a JSON file specifying which tools to enable (e.g., { "enabledTools": ["tool1", "tool2"] }). If omitted, all tools are enabled.')
        .option('--transport <type>', 'Transport mode: stdio or http (default: stdio)', 'stdio')
        .option('--port <number>', 'HTTP server port (default: 3000)', '3000')
        .option('--host <string>', 'HTTP server host (default: 127.0.0.1)', '127.0.0.1')
        .option('--cors-origins <origins>', 'Comma-separated list of allowed CORS origins (default: localhost only)')
        .option('--rate-limit-window <ms>', 'Rate limit window in milliseconds (default: 60000)', '60000')
        .option('--rate-limit-max <count>', 'Max requests per rate limit window (default: 100)', '100')
        .option('--request-timeout <ms>', 'Request timeout in milliseconds (default: 30000)', '30000')
        .parse(process.argv);

    const options = program.opts();

    if (!options.url) {
        console.error('Error: Supabase URL is required. Use --url or SUPABASE_URL.');
        throw new Error('Supabase URL is required.');
    }
    if (!options.anonKey) {
        console.error('Error: Supabase Anon Key is required. Use --anon-key or SUPABASE_ANON_KEY.');
        throw new Error('Supabase Anon Key is required.');
    }

    // Validate transport option
    const transport = options.transport as string;
    if (transport !== 'stdio' && transport !== 'http') {
        console.error('Error: Invalid transport. Must be "stdio" or "http".');
        throw new Error('Invalid transport mode.');
    }

    // HTTP mode requires JWT secret for authentication
    if (transport === 'http' && !options.jwtSecret) {
        console.error('Error: --jwt-secret is required for HTTP transport mode.');
        throw new Error('JWT secret is required for HTTP mode.');
    }

    console.error(`Initializing Self-Hosted Supabase MCP Server (transport: ${transport})...`);

    try {
        const selfhostedClient = await SelfhostedSupabaseClient.create({
            supabaseUrl: options.url,
            supabaseAnonKey: options.anonKey,
            supabaseServiceRoleKey: options.serviceKey,
            databaseUrl: options.dbUrl,
            jwtSecret: options.jwtSecret,
        });

        console.error('Supabase client initialized successfully.');

        // Tools come from the single registry module so every tool is guaranteed to
        // declare an explicit privilege level; undeclared tools are refused at startup.
        const availableTools: Map<string, AppTool> = buildToolRegistry(ALL_TOOLS, (message, level) => {
            console.error(level === 'error' ? message : `[REGISTRY] ${message}`);
        });

        // --- Tool Filtering Logic ---
        // Use Map for registered tools (copy from available tools initially)
        let registeredTools = new Map<string, AppTool>(availableTools);
        const toolsConfigPath = options.toolsConfig as string | undefined;
        let enabledToolNames: Set<string> | null = null; // Use Set for efficient lookup

        if (toolsConfigPath) {
            try {
                const resolvedPath = path.resolve(toolsConfigPath);
                console.error(`Attempting to load tool configuration from: ${resolvedPath}`);
                if (!fs.existsSync(resolvedPath)) {
                    throw new Error(`Tool configuration file not found at ${resolvedPath}`);
                }
                const configFileContent = fs.readFileSync(resolvedPath, 'utf-8');
                const configJson = JSON.parse(configFileContent);

                if (!configJson || typeof configJson !== 'object' || !Array.isArray(configJson.enabledTools)) {
                     throw new Error('Invalid config file format. Expected { "enabledTools": ["tool1", ...] }.');
                }

                // Validate that enabledTools contains only strings
                const toolNames = configJson.enabledTools as unknown[];
                if (!toolNames.every((name): name is string => typeof name === 'string')) {
                    throw new Error('Invalid config file content. "enabledTools" must be an array of strings.');
                }

                enabledToolNames = new Set(toolNames.map(name => name.trim()).filter(name => name.length > 0));

            } catch (error: unknown) {
                console.error(`Error loading or parsing tool config file '${toolsConfigPath}':`, error instanceof Error ? error.message : String(error));
                console.error('Falling back to enabling all tools due to config error.');
                enabledToolNames = null; // Reset to null to signify fallback
            }
        }

        if (enabledToolNames !== null) { // Check if we successfully got names from config
            console.error(`Whitelisting tools based on config: ${Array.from(enabledToolNames).join(', ')}`);

            // Create new Map with only whitelisted tools
            registeredTools = new Map<string, AppTool>();
            for (const [toolName, tool] of availableTools) {
                if (enabledToolNames.has(toolName)) {
                    registeredTools.set(toolName, tool);
                } else {
                    console.error(`Tool ${toolName} disabled (not in config whitelist).`);
                }
            }

            // Check if any tools specified in the config were not found in availableTools
            // Map.has() is safe from prototype pollution
            for (const requestedName of enabledToolNames) {
                if (!availableTools.has(requestedName)) {
                    console.warn(`Warning: Tool "${requestedName}" specified in config file not found.`);
                }
            }
        } else {
            console.error("No valid --tools-config specified or error loading config, enabling all available tools.");
            // registeredTools already defaults to all tools, so no action needed here
        }
        // --- End Tool Filtering Logic ---

        // Prepare capabilities for the Server constructor
        const capabilitiesTools: Record<string, McpToolSchema> = {};
        // Use the potentially filtered 'registeredTools' map (using Map.values())
        for (const tool of registeredTools.values()) {
            capabilitiesTools[tool.name] = {
                name: tool.name,
                description: tool.description || 'Tool description missing',
                inputSchema: tool.mcpInputSchema,
            };
        }

        const capabilities = { tools: capabilitiesTools };

        // Factory function to create a configured MCP server instance
        // This is needed for HTTP mode where each request may need a fresh server
        // In HTTP mode, userContext is provided for privilege-level enforcement
        const createMcpServer = (userContext?: UserContext): Server => {
            const server = new Server(
                {
                    name: 'self-hosted-supabase-mcp',
                    version: '1.3.0',
                },
                {
                    capabilities,
                },
            );

            registerMcpToolHandlers(server, {
                availableTools,
                registeredTools,
                selfhostedClient,
                workspacePath: options.workspacePath as string,
                userContext,
            });

            return server;
        };

        // Start the appropriate transport
        if (transport === 'http') {
            console.error('Starting MCP Server in HTTP mode...');

            // Parse CORS origins if provided
            const corsOrigins = options.corsOrigins
                ? (options.corsOrigins as string).split(',').map(o => o.trim()).filter(o => o.length > 0)
                : undefined;

            const httpServer = new HttpMcpServer(
                {
                    port: parseInt(options.port as string, 10),
                    host: options.host as string,
                    jwtSecret: options.jwtSecret as string,
                    corsOrigins,
                    rateLimitWindowMs: parseInt(options.rateLimitWindow as string, 10),
                    rateLimitMaxRequests: parseInt(options.rateLimitMax as string, 10),
                    requestTimeoutMs: parseInt(options.requestTimeout as string, 10),
                },
                createMcpServer
            );

            await httpServer.start();

            // Handle graceful shutdown
            // Use void to properly handle async handlers in process.on callbacks
            process.on('SIGINT', () => {
                void (async () => {
                    console.error('Shutting down...');
                    await httpServer.stop();
                    process.exit(0);
                })();
            });

            process.on('SIGTERM', () => {
                void (async () => {
                    console.error('Shutting down...');
                    await httpServer.stop();
                    process.exit(0);
                })();
            });
        } else {
            // WARNING: Stdio mode has NO authentication - all tools accessible
            console.error('Starting MCP Server in stdio mode...');
            console.error('');
            console.error('================================================================================');
            console.error('WARNING: Stdio mode has NO authentication. All tools (including privileged');
            console.error('         tools) are accessible. Only use stdio mode with trusted local clients.');
            console.error('         For remote access, use HTTP mode with JWT authentication.');
            console.error('================================================================================');
            console.error('');
            const server = createMcpServer();
            const stdioTransport = new StdioServerTransport();
            await server.connect(stdioTransport);
            console.error('MCP Server connected to stdio.');
        }

    } catch (error) {
        console.error('Failed to initialize or start the MCP server:', error);
        throw error; // Rethrow to ensure the process exits non-zero if init fails
    }
}

main().catch((error) => {
    console.error('Unhandled error in main function:', error);
    process.exit(1); // Exit with error code
});