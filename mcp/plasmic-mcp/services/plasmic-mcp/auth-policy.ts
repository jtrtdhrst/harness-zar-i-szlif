import type { ToolDef } from "@design-stack/mcp-server";
import { z } from "zod";
import { PRODUCT_PLASMIC_PROJECT_ID } from "./published-read-tools.ts";

export type PlasmicProfile = "draft_read" | "draft_write" | "published_read";

export interface PlasmicPolicy {
  profile: PlasmicProfile;
  projectId: string;
}

const READ_TOOLS = new Set([
  "plasmic_list_versions",
  "plasmic_list_comments",
  "plasmic_get_element_comments",
  "plasmic_get_comment_thread",
  "plasmic_list_branches",
  "plasmic_preview_merge",
  "plasmic_get_project",
  "plasmic_list_pages",
  "plasmic_list_components",
  "plasmic_list_tokens",
  "plasmic_read_page",
  "plasmic_read_component",
  "plasmic_read_component_tree",
  "plasmic_validate",
  "plasmic_get_changes",
  "plasmic_read_ui_outline",
  "plasmic_search_components",
  "plasmic_get_component_spec",
  "plasmic_plan_composition",
  "plasmic_get_capabilities",
  "plasmic_list_data_queries",
  "plasmic_get_data_query",
  "plasmic_get_published_revision",
]);

const DRAFT_WRITE_TOOLS = new Set([
  "plasmic_create_branch",
  "plasmic_create_comment_thread",
  "plasmic_reply_comment_thread",
  "plasmic_edit_own_comment",
  "plasmic_resolve_comment_thread",
  "plasmic_create_page",
  "plasmic_create_component",
  "plasmic_insert",
  "plasmic_update",
  "plasmic_set_props",
  "plasmic_set_styles",
  "plasmic_use_component",
  "plasmic_append_ui_tree",
  "plasmic_batch_set_styles",
  "plasmic_compose_components",
  "plasmic_create_data_query",
  "plasmic_update_data_query",
  "plasmic_bind_data_query",
]);

const PUBLISHED_READ_TOOLS = new Set([
  "plasmic_read_published_project",
  "plasmic_render_published_component",
]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

export function parsePlasmicPolicies(raw?: string): Map<string, PlasmicPolicy> {
  if (!raw?.trim()) return new Map();
  const parsed: unknown = JSON.parse(raw);
  if (!isRecord(parsed)) throw new Error("MCP_AUTH_POLICIES_INVALID");

  const policies = new Map<string, PlasmicPolicy>();
  for (const [token, value] of Object.entries(parsed)) {
    if (!token || !isRecord(value)) throw new Error("MCP_AUTH_POLICIES_INVALID");
    const profile = value.profile;
    if (profile !== "draft_read" && profile !== "draft_write" && profile !== "published_read") {
      throw new Error("MCP_AUTH_POLICIES_INVALID");
    }
    if (value.projectId !== PRODUCT_PLASMIC_PROJECT_ID) {
      throw new Error("MCP_AUTH_POLICIES_INVALID");
    }
    policies.set(token, { profile, projectId: PRODUCT_PLASMIC_PROJECT_ID });
  }
  return policies;
}

export function toolsForPolicy(tools: ToolDef[], policy: PlasmicPolicy): ToolDef[] {
  const allowed = policy.profile === "draft_read"
    ? READ_TOOLS
    : policy.profile === "draft_write"
      ? new Set([...READ_TOOLS, ...DRAFT_WRITE_TOOLS])
      : PUBLISHED_READ_TOOLS;

  return tools
    .filter((tool) => allowed.has(tool.name))
    .map((tool) => {
      if (policy.profile === "published_read") return tool;
      return {
        ...tool,
        schema: {
          ...tool.schema,
          projectId: z.literal(policy.projectId),
        },
        handler: async (args: Record<string, unknown>) => {
          if (args.projectId !== policy.projectId) {
            throw new Error("PLASMIC_PROJECT_NOT_ALLOWED");
          }
          return tool.handler(args);
        },
      };
    });
}
