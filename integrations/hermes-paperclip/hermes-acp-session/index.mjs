import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { execute as runAcpEngine } from '@paperclipai/adapter-utils/acpx-engine/execute';
import { sessionCodec } from '@paperclipai/adapter-utils/acpx-engine/session-codec';

// A company-owned, single-agent adapter. Never claim native Paperclip sandbox
// qualification: current Paperclip does not support sandbox for Hermes adapters.
export const type = 'zari_hermes_acp';
const COMPANY_ID = '901fdd99-c51e-4542-826d-27b222dd30f0';
const AGENT_ID = 'a4441248-5acc-4c49-87ef-a2a65b875351';
const HERMES_BINARY = '/opt/hermes/bin/hermes';
const HERMES_PROFILE = 'harness-engineer';
const HERMES_COMMAND = `${HERMES_BINARY} -p ${HERMES_PROFILE} acp`;
const runBinary = promisify(execFile);

function nonEmpty(value) {
  return typeof value === 'string' && value.trim().length > 0 ? value.trim() : null;
}

export function prepareHermesRun(ctx) {
  const actualAgent = nonEmpty(ctx?.agent?.id);
  const actualCompany = nonEmpty(ctx?.agent?.companyId ?? ctx?.companyId);
  const runId = nonEmpty(ctx?.runId);
  if (actualAgent !== AGENT_ID || actualCompany !== COMPANY_ID || !runId) {
    throw new Error('Hermes ACP run admission denied: agent, company or run identity mismatch');
  }
  if (ctx.executionTarget && ctx.executionTarget.kind === 'remote') {
    throw new Error('Hermes ACP remote execution is not qualified for this adapter');
  }
  if (ctx?.trustPreset === 'low_trust_review' || ctx?.trustPreset?.name === 'low_trust_review' ||
      ctx?.trustPreset?.preset === 'low_trust_review' || ctx?.permissions?.trustPreset === 'low_trust_review') {
    throw new Error('Hermes ACP reviewer requires a verified sandbox; local execution denied');
  }
  const config = ctx.config ?? {};
  if (config.agentCommand !== undefined || config.agent !== undefined || config.acpxAgent !== undefined ||
      config.provider !== undefined || config.profile !== undefined || config.mode !== undefined ||
      config.permissionMode !== undefined || config.nonInteractivePermissions !== undefined ||
      config.warmHandleIdleMs !== undefined) {
    throw new Error('Hermes ACP transport and permission settings are immutable');
  }
  if (config.model && config.model !== 'gpt-6-luna') {
    throw new Error('Hermes ACP requires the approved gpt-6-luna model');
  }
  return {
    ...ctx,
    config: {
      ...config,
      model: 'gpt-6-luna',
      provider: 'acpx',
      agent: 'custom',
      agentCommand: HERMES_COMMAND,
      mode: 'oneshot',
      permissionMode: 'deny',
      nonInteractivePermissions: 'deny',
      warmHandleIdleMs: 0,
    },
  };
}

export async function executeHermesAcp(ctx, executeAcp = runAcpEngine) {
  // ACPX returns its final assistant text in result.summary. In Hermes ACP,
  // no text_delta is guaranteed, so Paperclip must receive the final output.
  // Never send a duplicate if the stream already delivered assistant text.
  let streamed = false;
  const wrapped = {
    ...ctx,
    onLog: async (stream, chunk) => {
      if (stream === 'stdout' && typeof chunk === 'string') {
        try {
          const parsed = JSON.parse(chunk);
          if (parsed.type === 'acpx.text_delta' && parsed.channel === 'output' &&
              typeof parsed.text === 'string' && parsed.text.length > 0) streamed = true;
        } catch { /* Ordinary non-JSON logs never count as assistant output. */ }
      }
      await ctx.onLog(stream, chunk);
    },
  };
  const result = await executeAcp(prepareHermesRun(wrapped));
  const finalText = typeof result?.summary === 'string' ? result.summary.trim() : '';
  if (result?.exitCode === 0 && !streamed && finalText &&
      !['completed', 'end_turn', 'end_turn_with_draft'].includes(finalText)) {
    await ctx.onLog('stdout', JSON.stringify({
      type: 'acpx.text_delta', text: finalText, channel: 'output', tag: 'final',
    }) + '\n');
  }
  return result;
}

export function createServerAdapter({ executeAcp = runAcpEngine, checkBinary = runBinary } = {}) {
  return {
    type,
    execute(ctx) { return executeHermesAcp(ctx, executeAcp); },
    async testEnvironment(ctx) {
      try {
        prepareHermesRun({
          agent: { id: AGENT_ID, companyId: COMPANY_ID },
          runId: 'environment-check',
          config: ctx?.config ?? {},
        });
        const result = await checkBinary(HERMES_BINARY, ['-p', HERMES_PROFILE, 'acp', '--check'],
          { timeout: 10000, maxBuffer: 4096 });
        if (!/Hermes ACP check OK/.test(result.stdout ?? '')) throw new Error('ACP check did not confirm ready');
        for (const [field, expected] of [['model.provider', 'openai-codex'], ['model.default', 'gpt-6-luna']]) {
          const checked = await checkBinary(HERMES_BINARY,
            ['-p', HERMES_PROFILE, 'config', 'get', field],
            {timeout: 10000, maxBuffer: 4096});
          if (checked.stdout?.trim() !== expected) throw new Error('Hermes profile model pin missing');
        }
        return { status: 'pass', checks: [{ code: 'hermes_acp_ready', level: 'info',
          message: 'Hermes ACP executable is ready; agent authorization and tool delivery still require a real run.' }] };
      } catch {
        return { status: 'fail', checks: [{ code: 'hermes_acp_unavailable', level: 'error',
          message: 'Hermes ACP command/configuration preflight failed. No alternative runtime will be used.' }] };
      }
    },
    sessionCodec,
    // Opt into Paperclip's issuer-bound, per-run MCP grants. Without this declaration
    // the ACP engine receives no authorized GitHub tools even though Hermes supports
    // session/new MCP registration. Never substitute a persistent Hermes MCP token.
    runtimeToolDelivery: 'native_mcp',
    supportsLocalAgentJwt: true,
    supportsInstructionsBundle: false,
    requiresMaterializedRuntimeSkills: false,
    models: [{ id: 'gpt-6-luna', label: 'GPT-6 Luna (Hermes ACP)' }],
    getConfigSchema() { return { fields: [
      { key: 'model', label: 'Model', type: 'text', default: 'gpt-6-luna' },
      { key: 'cwd', label: 'Workspace', type: 'text' },
      { key: 'timeoutSec', label: 'Run timeout (seconds)', type: 'number', default: 300 },
    ] }; },
  };
}
