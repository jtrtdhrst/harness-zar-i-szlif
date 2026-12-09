/**
 * Run-scoped protection for the pinned native Hermes Gateway adapter's fetch.
 * That adapter uses implicit redirect:'follow', including for bearer-bearing
 * POST /v1/runs. This guard rejects redirects and foreign destinations without
 * modifying the vendor package or changing requests from unrelated agents.
 *
 * The singleton wrapper is installed once, with AsyncLocalStorage separating
 * concurrent Paperclip runs. Unexpected replacement of the wrapper fails closed.
 */
import { AsyncLocalStorage } from 'node:async_hooks';
const scoped = new AsyncLocalStorage();
const REVIEWER_ID = 'e3646cdf-8093-4645-a391-0418a0bcdcc4';
const ROOT = 'http://127.0.0.1:18642';
const PROFILE_PATH = '/p/zari-github-pr-reviewer';
const ALLOWED_PATH = /^\/p\/zari-github-pr-reviewer\/v1\/runs(?:\/[A-Za-z0-9._:-]{1,255}(?:\/(?:events|stop))?)?$/;
let guardedFetch = null;

function deny(code) {
  return { exitCode: 1, signal: null, timedOut: false, errorCode: code,
    errorMessage: `Native Hermes transport rejected (${code}); no untrusted destination dispatched.` };
}
function isTrustedRequest(input) {
  try {
    const raw = typeof input === 'string' || input instanceof URL ? input : input?.url;
    if (typeof raw !== 'string' && !(raw instanceof URL)) return false;
    const u = new URL(raw);
    return u.origin === ROOT && !u.username && !u.password && !u.search && !u.hash &&
      u.pathname.startsWith(`${PROFILE_PATH}/v1/runs`) && ALLOWED_PATH.test(u.pathname);
  } catch { return false; }
}
function ensureGuardInstalled() {
  if (guardedFetch) return globalThis.fetch === guardedFetch;
  const nativeFetch = globalThis.fetch;
  if (typeof nativeFetch !== 'function') return false;
  guardedFetch = function guardedPaperclipFetch(input, init) {
    if (scoped.getStore() !== REVIEWER_ID) return nativeFetch(input, init);
    if (!isTrustedRequest(input)) throw new Error('Hermes transport target denied');
    if (init?.redirect && init.redirect !== 'error') throw new Error('Hermes redirect mode denied');
    // Undici/Node rejects any 30x response before following the Location,
    // keeping short-lived API and run-scoped MCP tokens within the trusted hop.
    return nativeFetch(input, { ...init, redirect: 'error' });
  };
  globalThis.fetch = guardedFetch;
  return true;
}
export function guardedReviewerExecute(ctx, execute) {
  if (ctx?.agent?.id !== REVIEWER_ID) return execute(ctx);
  if (!ensureGuardInstalled()) return Promise.resolve(deny('fetch_guard_unavailable'));
  return scoped.run(REVIEWER_ID, () => execute(ctx));
}
