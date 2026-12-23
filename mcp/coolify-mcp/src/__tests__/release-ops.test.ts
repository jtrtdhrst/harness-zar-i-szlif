import { describe, it, expect, beforeEach, afterEach } from '@jest/globals';
import { mkdtempSync, writeFileSync, chmodSync, symlinkSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Client, InMemoryTransport } from '@modelcontextprotocol/client';
import { CoolifyMcpServer } from '../lib/mcp-server.js';
import type { CoolifyClient } from '../lib/coolify-client.js';
import {
  validateCatalog, validatePath, readReleaseCatalog, releaseStatus,
  releasePreflight, releaseDrift, observeRuntime, ReleaseRefusal,
} from '../lib/release-ops.js';

const UUID = 'f7smgdueq8frlex9lfhp9iji';
const COMPONENT = '4stkxzxvghaogtvnqpymacll';
const SHA = '1'.repeat(40);
const DIGEST = 'sha256:' + 'a'.repeat(64);
const IMAGE = 'ghcr.io/jtrtdhrst/coolify-mcp@' + DIGEST;
const target = {
  uuid: UUID, kind: 'service' as const, component_uuid: COMPONENT,
  source_sha: SHA, image: IMAGE, promotion: 'auto_main' as const,
};
const catalog = { schema_version: 1, targets: [target] };
let dir: string;
let file: string;
let previousEnable: string | undefined;
let previousCatalog: string | undefined;

function fakeClient(image = IMAGE, status = 'running:healthy') {
  return {
    getService: async () => ({
      uuid: UUID, status,
      applications: [{ uuid: COMPONENT, image, status }],
    }),
  } as unknown as CoolifyClient;
}
function runtimeClient(options: {
  configurationImage?: string;
  applicationStatus?: string | null;
  applicationCommitSha?: string | null;
  deploymentStatus?: string;
  deploymentCommitSha?: string | null;
  noDeployments?: boolean;
  imageReference?: string | null;
  buildSecrets?: boolean | 'unknown';
  buildPack?: string | null;
  buildServerEnabled?: boolean | null;
} = {}) {
  const {
    configurationImage = IMAGE,
    applicationStatus = 'running:healthy',
    applicationCommitSha = SHA,
    deploymentStatus = 'finished',
    deploymentCommitSha = SHA,
    noDeployments = false,
    imageReference = IMAGE,
    buildSecrets,
    buildPack,
    buildServerEnabled,
  } = options;
  return {
    ...fakeClient(configurationImage),
    observeApplicationRuntime: async (uuid: string) => ({
      application_uuid: uuid,
      application: {
        name: 'coolify-mcp', status: applicationStatus, git_commit_sha: applicationCommitSha,
      },
      build_secrets: buildSecrets,
      build_pack: buildPack,
      build_server_enabled: buildServerEnabled,
      reported_rollback_image_reference: imageReference,
      current_image_digest: null,
      latest_deployments: noDeployments
        ? []
        : [{
            deployment_uuid: 'deployment-1',
            status: deploymentStatus,
            commit: deploymentCommitSha,
            is_webhook: true,
            is_api: false,
            created_at: '2026-01-03T00:00:00Z',
            updated_at: '2026-01-03T00:05:00Z',
          }],
      provenance_verified: false,
      observation_gaps: [
        ...(!imageReference ? ['rollback_image'] : []),
        'actual_runtime_image_unavailable',
        'runtime_source_sha_unavailable',
      ],
    }),
  } as unknown as CoolifyClient;
}
function assertRefusal(code: string, fn: () => unknown) {
  expect(fn).toThrow(new ReleaseRefusal(code));
}

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), 'zis-coolify-release-'));
  file = join(dir, 'catalog.json');
  writeFileSync(file, JSON.stringify(catalog), { mode: 0o600 });
  previousEnable = process.env.COOLIFY_ZIS_RELEASE_TOOLS;
  previousCatalog = process.env.COOLIFY_RELEASE_CATALOG_FILE;
  process.env.COOLIFY_ZIS_RELEASE_TOOLS = 'true';
  process.env.COOLIFY_RELEASE_CATALOG_FILE = file;
});
afterEach(() => {
  if (previousEnable === undefined) delete process.env.COOLIFY_ZIS_RELEASE_TOOLS;
  else process.env.COOLIFY_ZIS_RELEASE_TOOLS = previousEnable;
  if (previousCatalog === undefined) delete process.env.COOLIFY_RELEASE_CATALOG_FILE;
  else process.env.COOLIFY_RELEASE_CATALOG_FILE = previousCatalog;
  rmSync(dir, { recursive: true, force: true });
});

describe('release catalog security: negative cases', () => {
  it('rejects mutable tags, invalid SHA, wrong promotion and duplicate targets', () => {
    assertRefusal('invalid_target', () => validateCatalog({ schema_version: 1, targets: [{ ...target, image: 'ghcr.io/x/y:latest' }] }));
    assertRefusal('invalid_target', () => validateCatalog({ schema_version: 1, targets: [{ ...target, source_sha: 'main' }] }));
    assertRefusal('invalid_target', () => validateCatalog({ schema_version: 1, targets: [{ ...target, promotion: 'override' }] }));
    assertRefusal('duplicate_target', () => validateCatalog({ schema_version: 1, targets: [target, target] }));
  });
  it('rejects path traversal and non-main branch', () => {
    for (const path of ['../secret', 'a/../b', 'a//b', './x', 'a\nfoo']) expect(validatePath(path)).toBe(false);
    assertRefusal('untrusted_branch', () => validateCatalog({ schema_version: 1, targets: [{ ...target, git_branch: 'ci-approved' }] }));
  });
  it('rejects symlinks, group-writable catalog, missing catalog', () => {
    chmodSync(file, 0o666);
    assertRefusal('release_catalog_untrusted_permissions', () => readReleaseCatalog(file));
    chmodSync(file, 0o600);
    symlinkSync(file, join(dir, 'link.json'));
    assertRefusal('release_catalog_untrusted_permissions', () => readReleaseCatalog(join(dir, 'link.json')));
    assertRefusal('release_catalog_missing', () => readReleaseCatalog(join(dir, 'missing.json')));
    assertRefusal('release_catalog_not_mounted', () => readReleaseCatalog('relative.json'));
  });
  it('rejects ambiguous Compose components', async () => {
    const ambiguous = {
      getService: async () => ({
        uuid: UUID, applications: [
          { uuid: COMPONENT, image: IMAGE }, { uuid: 'anothercomponent123456789', image: IMAGE },
        ],
      }),
    } as unknown as CoolifyClient;
    const noComponentCatalog = { schema_version: 1, targets: [{ ...target, component_uuid: undefined }] };
    writeFileSync(file, JSON.stringify(noComponentCatalog));
    await expect(releaseStatus(ambiguous, UUID, file)).rejects.toThrow('compose_component_ambiguous_or_missing');
    const mismatched = {
      getService: async () => ({
        uuid: 'another-service-uuid',
        applications: [{ uuid: COMPONENT, image: IMAGE }],
      }),
    } as unknown as CoolifyClient;
    await expect(releaseStatus(mismatched, UUID, file)).rejects.toThrow('resource_mismatch');
  });
});

describe('uncataloged machine observation', () => {
  it('reads only the sanitized native metadata when no catalog is configured', async () => {
    delete process.env.COOLIFY_RELEASE_CATALOG_FILE;
    const observed = await observeRuntime(runtimeClient(), UUID, undefined, true);
    expect(observed.provenance_status).toBe('NOT_VERIFIED');
    expect(observed.provenance_verified).toBe(false);
    expect(observed.release_authorized).toBe(false);
    expect(observed.production_e2e_verified).toBe(false);
    expect(observed.observation_gaps).toContain('release_catalog_not_mounted');
    expect(observed.observation_gaps).toContain('actual_runtime_image_unavailable');
    expect(observed.observation_gaps).toContain('runtime_source_sha_unavailable');
    expect(observed.runtime_image_digest).toBeNull();
    expect(observed.runtime_source_sha).toBeNull();
    expect(observed.coolify_reported_rollback_image_reference).toBe(IMAGE);
  });
  it('passes the allowlisted build-secret mode and build metadata through', async () => {
    delete process.env.COOLIFY_RELEASE_CATALOG_FILE;
    const enabled = await observeRuntime(
      runtimeClient({ buildSecrets: true, buildPack: 'dockerfile', buildServerEnabled: false }),
      UUID,
      undefined,
      true,
    );
    expect(enabled.build_secrets).toBe(true);
    expect(enabled.build_pack).toBe('dockerfile');
    expect(enabled.build_server_enabled).toBe(false);
    expect(enabled.provenance_status).toBe('NOT_VERIFIED');
    expect(enabled.provenance_verified).toBe(false);

    const disabled = await observeRuntime(
      runtimeClient({ buildSecrets: false, buildPack: 'nixpacks', buildServerEnabled: true }),
      UUID,
      undefined,
      true,
    );
    expect(disabled.build_secrets).toBe(false);
    expect(disabled.build_pack).toBe('nixpacks');
    expect(disabled.build_server_enabled).toBe(true);
  });
  it('fails closed to unknown when build fields are absent', async () => {
    delete process.env.COOLIFY_RELEASE_CATALOG_FILE;
    const observed = await observeRuntime(runtimeClient(), UUID, undefined, true);
    expect(observed.build_secrets).toBe('unknown');
    expect(observed.build_pack).toBeNull();
    expect(observed.build_server_enabled).toBeNull();
  });
  it('keeps the catalog requirement for the operator surface', async () => {
    delete process.env.COOLIFY_RELEASE_CATALOG_FILE;
    const observed = await observeRuntime(runtimeClient(), UUID);
    expect(observed.observation_gaps).toEqual(['release_catalog_not_mounted']);
  });
  it('fails closed on an invalid catalog even for a machine identity', async () => {
    writeFileSync(file, '{broken');
    const observed = await observeRuntime(runtimeClient(), UUID, file, true);
    expect(observed.observation_gaps).toEqual(['release_catalog_invalid_json']);
  });
});

describe('release evidence: never declare production verified without runtime SHA/E2E', () => {
  it('shows CONFIG_MATCH_ONLY_NOT_DONE even when healthy', async () => {
    const status = await releaseStatus(fakeClient(), UUID, file);
    expect(status.status).toBe('CONFIG_MATCH_ONLY_NOT_DONE');
    expect(status.config_matches_catalog).toBe(true);
    expect(status.release_verified).toBe(false);
    expect(status.runtime_source_sha_verified).toBe(false);
    expect(status.production_e2e_verified).toBe(false);
  });
  it('fails closed on wrong digest', async () => {
    const status = await releaseStatus(fakeClient(IMAGE.replace('aaaa', 'bbbb')), UUID, file);
    expect(status.status).toBe('BLOCKED');
    expect(status.blockers).toContain('configured_image_not_pinned_to_approved_digest');
  });
  it('HOLD blocks even when image matches', async () => {
    writeFileSync(file, JSON.stringify({ schema_version: 1, targets: [{ ...target, promotion: 'hold' }] }));
    const status = await releaseStatus(fakeClient(), UUID, file);
    expect(status.blockers).toContain('hold');
  });
  it('preflight refuses unreviewed user-supplied SHA/digest', async () => {
    const wrong = await releasePreflight(fakeClient(), {
      uuid: UUID, source_sha: '2'.repeat(40), image_digest: DIGEST,
    }, file);
    expect(wrong.authorized_to_deploy).toBe(false);
    expect(wrong.blockers).toContain('source_sha_not_in_catalog');
    const matched = await releasePreflight(fakeClient(), {
      uuid: UUID, source_sha: SHA, image_digest: DIGEST,
    }, file);
    expect(matched.authorized_to_deploy).toBe(false);
    expect(matched.blockers).toContain('independent_release_admission_required');
    await expect(releasePreflight(fakeClient(), {
      uuid: UUID, source_sha: SHA, image_digest: 'sha256:latest',
    }, file)).rejects.toThrow('invalid_candidate');
  });
  it('drift scan captures Coolify read errors without marking success', async () => {
    const failing = { getService: async () => { throw new Error('unavailable'); } } as unknown as CoolifyClient;
    const report = await releaseDrift(failing, file);
    expect(report.checked).toBe(1);
    expect(report.all_production_verified).toBe(false);
    expect(report.results[0].status).toBe('BLOCKED');
  });

  it('does not promote rollback metadata or deployment history into running provenance', async () => {
    const result = await observeRuntime(runtimeClient(), UUID, file);
    expect(result.coolify_reported_rollback_image_reference).toBe(IMAGE);
    expect(result.runtime_image_reference).toBeNull();
    expect(result.runtime_image_digest).toBeNull();
    expect(result.catalog_source_sha).toBe(SHA);
    expect(result.runtime_source_sha).toBeNull();
    expect(result.provenance_status).toBe('NOT_VERIFIED');
    expect(result.provenance_verified).toBe(false);
    expect(result.observation_gaps).toContain('actual_runtime_image_unavailable');
    expect(result.observation_gaps).toContain('runtime_source_sha_unavailable');
    expect(result.release_authorized).toBe(false);
  });

  it('does not treat the application configuration commit as the running source revision', async () => {
    const result = await observeRuntime(
      runtimeClient({ applicationCommitSha: SHA, noDeployments: true }), UUID, file,
    );

    expect(result.provenance_status).toBe('NOT_VERIFIED');
    expect(result.provenance_verified).toBe(false);
    expect(result.runtime_source_sha).toBeNull();
    expect(result.observation_gaps).toContain('runtime_source_sha_unavailable');
  });

  it('does not treat the latest finished deployment as the running source revision', async () => {
    const result = await observeRuntime(runtimeClient({
      applicationCommitSha: '2'.repeat(40),
      deploymentCommitSha: SHA,
    }), UUID, file);

    expect(result.runtime_source_sha).toBeNull();
    expect(result.provenance_status).toBe('NOT_VERIFIED');
    expect(result.provenance_verified).toBe(false);
  });

  it('does not verify provenance from an unfinished latest deployment', async () => {
    const result = await observeRuntime(
      runtimeClient({ deploymentStatus: 'in_progress', deploymentCommitSha: SHA }), UUID, file,
    );

    expect(result.provenance_status).toBe('NOT_VERIFIED');
    expect(result.provenance_verified).toBe(false);
    expect(result.runtime_source_sha).toBeNull();
    expect(result.observation_gaps).toContain('runtime_source_sha_unavailable');
  });

  it('does not verify the runtime image when configured service evidence mismatches the catalog', async () => {
    const result = await observeRuntime(runtimeClient({
      configurationImage: IMAGE.replace('aaaa', 'bbbb'),
    }), UUID, file);
    expect(result.configuration_matches_catalog).toBe(false);
    expect(result.provenance_status).toBe('MISMATCH');
    expect(result.provenance_verified).toBe(false);
  });

  it.each(['running:unhealthy', 'stopped'])(
    'does not verify runtime provenance when the application is %s', async (status) => {
      const result = await observeRuntime(runtimeClient({ applicationStatus: status }), UUID, file);
      expect(result.provenance_status).toBe('NOT_VERIFIED');
      expect(result.provenance_verified).toBe(false);
      expect(result.observation_gaps).toContain('application_not_running_healthy');
    },
  );

  it('does not call deployment history a running source SHA mismatch', async () => {
    const result = await observeRuntime(runtimeClient({
      deploymentCommitSha: '2'.repeat(40),
    }), UUID, file);
    expect(result.provenance_status).toBe('NOT_VERIFIED');
    expect(result.provenance_verified).toBe(false);
    expect(result.observation_gaps).toContain('runtime_source_sha_unavailable');
  });

  it('keeps provenance not verified when the latest deployment source SHA is unavailable', async () => {
    const result = await observeRuntime(runtimeClient({ deploymentCommitSha: null }), UUID, file);
    expect(result.provenance_status).toBe('NOT_VERIFIED');
    expect(result.provenance_verified).toBe(false);
    expect(result.observation_gaps).toContain('runtime_source_sha_unavailable');
  });

  it('does not treat rollback image metadata as a runtime digest, and fails closed without a catalog', async () => {
    const observe = (image: string | null) => ({
      ...fakeClient(),
      observeApplicationRuntime: async (uuid: string) => ({
        application_uuid: uuid,
        application: { name: 'coolify-mcp', status: 'running:healthy', git_commit_sha: SHA },
        reported_rollback_image_reference: image,
        current_image_digest: null,
        latest_deployments: [],
        provenance_verified: false,
        observation_gaps: [
          ...(!image ? ['rollback_image'] : []),
          'actual_runtime_image_unavailable',
          'runtime_source_sha_unavailable',
        ],
      }),
    }) as unknown as CoolifyClient;
    const mismatch = await observeRuntime(observe(IMAGE.replace('aaaa', 'bbbb')), UUID, file);
    expect(mismatch.provenance_status).toBe('NOT_VERIFIED');
    expect(mismatch.provenance_verified).toBe(false);
    const mutable = await observeRuntime(observe('ghcr.io/jtrtdhrst/coolify-mcp:latest'), UUID, file);
    expect(mutable.provenance_status).toBe('NOT_VERIFIED');
    expect(mutable.provenance_verified).toBe(false);
    const absentCatalog = await observeRuntime(observe(IMAGE), UUID, join(dir, 'missing.json'));
    expect(absentCatalog.provenance_status).toBe('NOT_VERIFIED');
    expect(absentCatalog.provenance_verified).toBe(false);
  });
});

describe('MCP E2E in-memory (real tools/list and tools/call)', () => {
  it('registers release tools and the runtime observer without granting deployment authorization', async () => {
    const server = new CoolifyMcpServer({ baseUrl: 'http://localhost:3000', accessToken: 'fixture' });
    // Inject a deterministic Coolify API fixture while keeping the real MCP client transport.
    (server as unknown as { client: { getService: () => Promise<unknown> } }).client.getService =
      async () => ({ uuid: UUID, status: 'running:healthy',
        applications: [{ uuid: COMPONENT, image: IMAGE }] });
    (server as unknown as { client: { observeApplicationRuntime: (uuid: string) => Promise<unknown> } }).client.observeApplicationRuntime =
      async (uuid: string) => ({
        application_uuid: uuid,
        application: { name: 'coolify-mcp', status: 'running:healthy', git_commit_sha: SHA },
        reported_rollback_image_reference: IMAGE,
        current_image_digest: null,
        latest_deployments: [{
          deployment_uuid: 'deployment-1',
          status: 'finished',
          commit: SHA,
          is_webhook: true,
          is_api: false,
          created_at: '2026-01-03T00:00:00Z',
          updated_at: '2026-01-03T00:05:00Z',
        }],
        provenance_verified: false,
        observation_gaps: ['actual_runtime_image_unavailable', 'runtime_source_sha_unavailable'],
      });
    const client = new Client({ name: 'coolify-release-e2e', version: '1.0.0' });
    const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
    try {
      await Promise.all([server.connect(serverTransport), client.connect(clientTransport)]);
      const tools = await client.listTools();
      const releaseNames = tools.tools.filter((t) => t.name.startsWith('release_')).map((t) => t.name);
      expect(releaseNames.sort()).toEqual([
        'release_catalog', 'release_drift', 'release_inventory',
        'release_preflight', 'release_status',
      ]);
      const runtimeObserver = tools.tools.find((tool) => tool.name === 'observe_application_runtime');
      expect(runtimeObserver?.title).toBe('Observe application runtime');
      expect(runtimeObserver?.annotations?.readOnlyHint).toBe(true);
      const result = await client.callTool({
        name: 'release_preflight',
        arguments: { uuid: UUID, source_sha: SHA, image_digest: DIGEST },
      });
      const value = JSON.parse((result.content[0] as { text: string }).text) as {
        authorized_to_deploy: boolean; status: string;
      };
      expect(value.authorized_to_deploy).toBe(false);
      expect(value.status).toBe('NOT_AUTHORIZED');
      const observation = await client.callTool({
        name: 'observe_application_runtime', arguments: { uuid: UUID },
      });
      const observed = JSON.parse((observation.content[0] as { text: string }).text) as {
        provenance_status: string; provenance_verified: boolean; release_authorized: boolean;
      };
      expect(observed.provenance_status).toBe('NOT_VERIFIED');
      expect(observed.provenance_verified).toBe(false);
      expect(observed.release_authorized).toBe(false);
    } finally {
      await Promise.all([client.close(), server.close()]);
    }
  });
  it('does not register new tools when opt-in is disabled', async () => {
    delete process.env.COOLIFY_ZIS_RELEASE_TOOLS;
    const server = new CoolifyMcpServer({ baseUrl: 'http://localhost:3000', accessToken: 'fixture' });
    const client = new Client({ name: 'coolify-release-disabled', version: '1.0.0' });
    const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
    try {
      await Promise.all([server.connect(serverTransport), client.connect(clientTransport)]);
      const tools = await client.listTools();
      expect(tools.tools.some((t) => t.name.startsWith('release_'))).toBe(false);
      // The scoped observer belongs to machine identities, not the operator surface.
      expect(tools.tools.some((t) => t.name === 'observe_application_runtime')).toBe(false);
    } finally {
      await Promise.all([client.close(), server.close()]);
    }
  });
});
