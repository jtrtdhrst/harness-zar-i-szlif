/** Exact company and profile bindings for the existing ZARI delivery roles.
 * This map is a transport allowlist, NOT a permission grant. Only the issuer's
 * per-run runtimeMcp assignments may become tool credentials.
 */
export const COMPANY_ID = '901fdd99-c51e-4542-826d-27b222dd30f0';
export const REVIEWER_ID = 'e3646cdf-8093-4645-a391-0418a0bcdcc4';
export const HERMES_ORIGIN = 'http://127.0.0.1:18642';
const profiles = Object.freeze({
  'f0ca0d73-8503-44c6-9ca3-5a568c6a620d': 'zari-engineer',
  'a4441248-5acc-4c49-87ef-a2a65b875351': 'zari-harness-engineer',
  'd1bfaecc-430b-4971-a88a-74497df70617': 'zari-cto',
  '7a169068-165a-4bef-a54f-a21ce586d652': 'zari-cho',
  'cc206bfe-fdc6-4d44-829a-6f9ab509a3b0': 'zari-coo',
  '88cdeddf-9106-4692-afc1-ecf0df3f1a2f': 'zari-mcp-engineer',
  'c95016db-207d-4d6f-b907-1f125317b959': 'zari-ui-qa',
  [REVIEWER_ID]: 'zari-github-pr-reviewer',
});
export function deliveryProfile(agentId) {
  return typeof agentId === 'string' && Object.hasOwn(profiles, agentId) ? profiles[agentId] : null;
}
