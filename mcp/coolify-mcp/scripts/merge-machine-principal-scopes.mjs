#!/usr/bin/env node
/**
 * One-shot migration helper: add explicit per-role `allowed_uuids` to an
 * existing `MCP_MACHINE_PRINCIPALS_JSON` value without touching any existing
 * principal fingerprint.
 *
 * Why this exists: a principal entry without `allowed_uuids` is valid and
 * fail-closed, but it silently exposes only metadata tools. That is exactly
 * how the deployed principals lost the data tools after the scoped runtime
 * observer shipped. The server keeps accepting the legacy shape so an
 * in-flight migration cannot brick the service, and this helper is the safe
 * way to complete the migration: it preserves every existing `id` and
 * `token_sha256` byte-for-byte, preserves entries the reviewed inventory does
 * not name, and refuses to overwrite an already-different scope unless the
 * operator explicitly asks for it.
 *
 * The reviewed scope inventory is `config/machine-principal-scopes.json`:
 * non-secret role -> exact Coolify resource UUIDs. It contains no token
 * fingerprints, no bearer values and no wildcard. Only UUIDs that already
 * appear in the reviewed release inventory belong there.
 *
 * The startup path applies the same inventory in memory with the same shared
 * validation (`src/lib/machine-scope-inventory.mjs`), so an operator run and
 * a server boot can never disagree about what the reviewed scope means.
 *
 * Usage (never paste the current value into shell history; read it from the
 * Coolify environment or a private file):
 *
 *   node scripts/merge-machine-principal-scopes.mjs \
 *     --principals-file ./current-principals.json \
 *     --scopes-file ./config/machine-principal-scopes.json
 *
 *   --replace  overwrite a principal's existing non-empty, different scope
 *   --check    exit 1 when the migration would change anything, print nothing
 *
 * Output is the complete migrated JSON on stdout, ready to paste back into the
 * existing Coolify environment variable. Errors never echo a fingerprint.
 */
import { readFileSync } from 'node:fs';
import {
  isMigrationComplete,
  mergeMachinePrincipalScopes,
  parseScopeInventory,
} from '../src/lib/machine-scope-inventory.mjs';

export { isMigrationComplete, mergeMachinePrincipalScopes, parseScopeInventory };

function readArg(argv, name) {
  const index = argv.indexOf(name);
  if (index === -1) return undefined;
  const value = argv[index + 1];
  if (value === undefined || value.startsWith('--')) {
    throw new Error(`${name} requires a value`);
  }
  return value;
}

function main(argv) {
  const principalsFile = readArg(argv, '--principals-file');
  const scopesFile = readArg(argv, '--scopes-file');
  if (!principalsFile || !scopesFile) {
    throw new Error('--principals-file and --scopes-file are required');
  }
  const principalsRaw = readFileSync(principalsFile, 'utf8');
  const inventoryRaw = readFileSync(scopesFile, 'utf8');
  if (argv.includes('--check')) {
    if (isMigrationComplete(principalsRaw, inventoryRaw)) return 0;
    process.stderr.write('machine principal scopes are not migrated yet\n');
    return 1;
  }
  process.stdout.write(
    mergeMachinePrincipalScopes(principalsRaw, inventoryRaw, {
      replace: argv.includes('--replace'),
    }) + '\n',
  );
  return 0;
}

if (import.meta.url === `file://${process.argv[1]}`) {
  try {
    process.exitCode = main(process.argv.slice(2));
  } catch (error) {
    process.stderr.write(`merge-machine-principal-scopes: ${error.message}\n`);
    process.exitCode = 2;
  }
}
