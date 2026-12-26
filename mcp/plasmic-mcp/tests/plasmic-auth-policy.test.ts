import assert from "node:assert/strict";
import test from "node:test";
import type { ToolDef } from "@design-stack/mcp-server";
import {
  parsePlasmicPolicies,
  toolsForPolicy,
  type PlasmicPolicy,
} from "../services/plasmic-mcp/auth-policy.ts";
import { PRODUCT_PLASMIC_PROJECT_ID } from "../services/plasmic-mcp/published-read-tools.ts";

function fixtureTool(name: string, run: () => void): ToolDef {
  return {
    name,
    description: name,
    schema: {},
    handler: async () => {
      run();
      return { called: name };
    },
  };
}

test("missing policy fails closed and invalid or unscoped policy is rejected", () => {
  assert.equal(parsePlasmicPolicies("").size, 0);
  assert.throws(
    () => parsePlasmicPolicies(JSON.stringify({
      "test-token": { profile: "admin", projectId: PRODUCT_PLASMIC_PROJECT_ID },
    })),
    /MCP_AUTH_POLICIES_INVALID/,
  );
  assert.throws(
    () => parsePlasmicPolicies(JSON.stringify({
      "test-token": { profile: "draft_read", projectId: "another-project" },
    })),
    /MCP_AUTH_POLICIES_INVALID/,
  );
});

test("draft readers and writers get only their explicit tool sets", () => {
  let calls = 0;
  const tools = [
    fixtureTool("plasmic_get_project", () => { calls += 1; }),
    fixtureTool("plasmic_create_branch", () => { calls += 1; }),
    fixtureTool("plasmic_publish_project", () => { calls += 1; }),
    fixtureTool("plasmic_delete", () => { calls += 1; }),
    fixtureTool("plasmic_list_projects", () => { calls += 1; }),
    fixtureTool("plasmic_unrecognized_future_tool", () => { calls += 1; }),
  ];
  const policy: PlasmicPolicy = {
    profile: "draft_read",
    projectId: PRODUCT_PLASMIC_PROJECT_ID,
  };
  const readerTools = toolsForPolicy(tools, policy);
  assert.deepEqual(readerTools.map((tool) => tool.name), ["plasmic_get_project"]);

  const writerTools = toolsForPolicy(tools, { ...policy, profile: "draft_write" });
  assert.deepEqual(
    writerTools.map((tool) => tool.name),
    ["plasmic_get_project", "plasmic_create_branch"],
  );
  assert.equal(writerTools.some((tool) => /publish|delete/.test(tool.name)), false);
});

test("project scope is checked before an allowed tool handler can run", async () => {
  let calls = 0;
  const [tool] = toolsForPolicy(
    [fixtureTool("plasmic_get_project", () => { calls += 1; })],
    { profile: "draft_read", projectId: PRODUCT_PLASMIC_PROJECT_ID },
  );
  await assert.rejects(
    () => tool!.handler({ projectId: "other-project" }),
    /PLASMIC_PROJECT_NOT_ALLOWED/,
  );
  await assert.rejects(
    () => tool!.handler({}),
    /PLASMIC_PROJECT_NOT_ALLOWED/,
  );
  assert.equal(calls, 0);
  await tool!.handler({ projectId: PRODUCT_PLASMIC_PROJECT_ID });
  assert.equal(calls, 1);
});

test("published readers see only the fixed published read surface", () => {
  const tools = [
    fixtureTool("plasmic_read_published_project", () => {}),
    fixtureTool("plasmic_render_published_component", () => {}),
    fixtureTool("plasmic_get_project", () => {}),
    fixtureTool("plasmic_publish_project", () => {}),
  ];
  assert.deepEqual(
    toolsForPolicy(tools, {
      profile: "published_read",
      projectId: PRODUCT_PLASMIC_PROJECT_ID,
    }).map((tool) => tool.name),
    ["plasmic_read_published_project", "plasmic_render_published_component"],
  );
});
