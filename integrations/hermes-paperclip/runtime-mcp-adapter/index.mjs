import { createServerAdapter as builtinHermesGateway } from '@paperclipai/hermes-paperclip-adapter/gateway';
import { executeNativeRun } from './native-mcp.mjs';
import { guardedDeliveryExecute } from './fetch-guard.mjs';
import { testAuthenticatedGatewayEnvironment } from './auth-probe.mjs';
/** Keep Paperclip's vendor-owned gateway execution, SSE, polling and stop intact. */
export function createServerAdapter() {
  const original = builtinHermesGateway();
  if (original.type !== 'hermes_gateway') throw Error('Unsupported built-in Hermes adapter');
  return { ...original, runtimeToolDelivery: 'native_mcp', testEnvironment(ctx) { return testAuthenticatedGatewayEnvironment(ctx, original.testEnvironment); }, execute(ctx) { return guardedDeliveryExecute(ctx, (activeCtx) => executeNativeRun(activeCtx, original.execute)); } };
}
