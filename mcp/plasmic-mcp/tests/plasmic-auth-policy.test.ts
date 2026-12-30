import assert from "node:assert/strict";
import test from "node:test";
import type { ToolDef } from "@design-stack/mcp-server";
import {
  parsePlasmicPolicies,
  toolsForPolicy,
  type PlasmicPolicy,
} from "../services/plasmic-mcp/auth-policy.ts";
import { PRODUCT_PLASMIC_PROJECT_ID } from "../services/plasmic-mcp/published-read-tools.ts";

const EXTRA_PROJECT_ID = "3Y96T8FkNRiKW5TQmbSpnK";

function fixtureTool(name: string, run: (args: Record<string, unknown>) => void = () => {}): ToolDef {
  return {
    name,
    description: name,
    schema: { projectId: { type: "string" } },
    handler: async (args) => {
      run(args);
      return { called: name };
    },
  };
}

test("missing policy fails closed and invalid or unscoped policy is rejected", () => {
  assert.equal(parsePlasmicPolicies("").size, 0);
  const invalidPolicies = [
    { profile: "admin", projectId: PRODUCT_PLASMIC_PROJECT_ID },
    { profile: "draft_read", projectId: "another-project" },
    { profile: "lifecycle_write", projectId: PRODUCT_PLASMIC_PROJECT_ID, allowedProjectIds: "extra" },
    { profile: "lifecycle_write", projectId: PRODUCT_PLASMIC_PROJECT_ID, allowedProjectIds: [] },
    { profile: "lifecycle_write", projectId: PRODUCT_PLASMIC_PROJECT_ID, allowedProjectIds: [EXTRA_PROJECT_ID, EXTRA_PROJECT_ID] },
    { profile: "lifecycle_write", projectId: PRODUCT_PLASMIC_PROJECT_ID, allowedProjectIds: [" extra "] },
    { profile: "lifecycle_write", projectId: PRODUCT_PLASMIC_PROJECT_ID, allowedProjectIds: ["*"] },
    { profile: "lifecycle_write", projectId: PRODUCT_PLASMIC_PROJECT_ID, allowedProjectIds: ["project/one"] },
    { profile: "lifecycle_write", projectId: PRODUCT_PLASMIC_PROJECT_ID, allowedProjectIds: ["too-short"] },
    { profile: "lifecycle_write", projectId: PRODUCT_PLASMIC_PROJECT_ID, allowedProjectIds: ["3Y96T8FkNRiKW5TQmbSpnK?"] },
    { profile: "lifecycle_write", projectId: PRODUCT_PLASMIC_PROJECT_ID, allowedProjectIds: [PRODUCT_PLASMIC_PROJECT_ID] },
    { profile: "draft_write", projectId: PRODUCT_PLASMIC_PROJECT_ID, allowedProjectIds: [EXTRA_PROJECT_ID] },
  ];
  for (const policy of invalidPolicies) {
    assert.throws(
      () => parsePlasmicPolicies(JSON.stringify({ "test-token": policy })),
      /MCP_AUTH_POLICIES_INVALID/,
    );
  }
});

test("draft profiles retain their restricted tool sets", () => {
  const tools = [
    fixtureTool("plasmic_get_project"),
    fixtureTool("plasmic_create_branch"),
    fixtureTool("plasmic_list_versions"),
    fixtureTool("plasmic_delete_branch"),
    fixtureTool("plasmic_merge_branch"),
    fixtureTool("plasmic_restore_version"),
    fixtureTool("plasmic_publish_project"),
    fixtureTool("plasmic_list_projects"),
    fixtureTool("plasmic_unrecognized_future_tool"),
  ];
  const policy: PlasmicPolicy = {
    profile: "draft_read",
    projectId: PRODUCT_PLASMIC_PROJECT_ID,
  };
  assert.deepEqual(
    toolsForPolicy(tools, policy).map((tool) => tool.name),
    ["plasmic_get_project", "plasmic_list_versions"],
  );
  assert.deepEqual(
    toolsForPolicy(tools, { ...policy, profile: "draft_write" }).map((tool) => tool.name),
    ["plasmic_get_project", "plasmic_create_branch", "plasmic_list_versions"],
  );
  assert.deepEqual(
    toolsForPolicy(tools, { ...policy, profile: "published_read" }).map((tool) => tool.name),
    [],
  );
});

test("lifecycle_write exposes only reads and the three guarded lifecycle writes", () => {
  const tools = [
    fixtureTool("plasmic_get_project"),
    fixtureTool("plasmic_list_versions"),
    fixtureTool("plasmic_delete_branch"),
    fixtureTool("plasmic_merge_branch"),
    fixtureTool("plasmic_restore_version"),
    fixtureTool("plasmic_create_branch"),
    fixtureTool("plasmic_publish_project"),
    fixtureTool("plasmic_read_published_project"),
  ];
  const policy = {
    profile: "lifecycle_write" as const,
    projectId: PRODUCT_PLASMIC_PROJECT_ID,
    allowedProjectIds: [EXTRA_PROJECT_ID],
  };
  assert.deepEqual(
    toolsForPolicy(tools, policy).map((tool) => tool.name),
    [
      "plasmic_get_project",
      "plasmic_list_versions",
      "plasmic_delete_branch",
      "plasmic_merge_branch",
      "plasmic_restore_version",
    ],
  );
});

test("exact project allowlist accepts configured projects and blocks cross-project handlers", async () => {
  let calls = 0;
  const tools = toolsForPolicy(
    [fixtureTool("plasmic_delete_branch", () => { calls += 1; })],
    {
      profile: "lifecycle_write",
      projectId: PRODUCT_PLASMIC_PROJECT_ID,
      allowedProjectIds: [EXTRA_PROJECT_ID],
    },
  );
  const tool = tools[0]!;
  await tool.handler({ projectId: PRODUCT_PLASMIC_PROJECT_ID });
  await tool.handler({ projectId: EXTRA_PROJECT_ID });
  assert.equal(calls, 2);

  await assert.rejects(
    () => tool.handler({ projectId: "unlisted-project" }),
    /PLASMIC_PROJECT_NOT_ALLOWED/,
  );
  await assert.rejects(
    () => tool.handler({}),
    /PLASMIC_PROJECT_NOT_ALLOWED/,
  );
  assert.equal(calls, 2);
});

test("published readers see only the fixed published read surface", () => {
  const tools = [
    fixtureTool("plasmic_read_published_project"),
    fixtureTool("plasmic_render_published_component"),
    fixtureTool("plasmic_get_project"),
    fixtureTool("plasmic_delete_branch"),
  ];
  assert.deepEqual(
    toolsForPolicy(tools, {
      profile: "published_read",
      projectId: PRODUCT_PLASMIC_PROJECT_ID,
    }).map((tool) => tool.name),
    ["plasmic_read_published_project", "plasmic_render_published_component"],
  );
});
