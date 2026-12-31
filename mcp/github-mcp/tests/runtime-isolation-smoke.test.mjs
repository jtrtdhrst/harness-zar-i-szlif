import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';

const image = process.env.GITHUB_MCP_RUNTIME_IMAGE;

function docker(args) {
  const result = spawnSync('docker', args, { encoding: 'utf8' });
  if (result.error) throw result.error;
  return result;
}

function mustDocker(args, label) {
  const result = docker(args);
  if (result.status !== 0) {
    throw new Error(label + ' failed: ' + (result.stderr || result.stdout));
  }
  return result.stdout;
}

test(
  'production image runs as 10001:10001 and cannot read a root:1000 0750/0640 mount',
  { skip: image ? false : 'set GITHUB_MCP_RUNTIME_IMAGE to run the built-image smoke' },
  function () {
    assert.ok(image, 'runtime image reference is required');
    const identity = mustDocker(
      [
        'run', '--rm', '--network', 'none', '--entrypoint', 'node', image,
        '-e', 'process.stdout.write(process.getuid() + ":" + process.getgid())',
      ],
      'runtime identity probe',
    ).trim();
    assert.equal(identity, '10001:10001');

    const parent = mkdtempSync(join(tmpdir(), 'ghops-runtime-isolation-'));
    try {
      mustDocker(
        [
          'run', '--rm', '--user', '0:0', '--network', 'none',
          '--entrypoint', 'sh', '-v', parent + ':/parent', image, '-c',
          'set -eu; mkdir -m 0750 /parent/legacy; printf %s representative-legacy-credential | tee /parent/legacy/credential; chown 0:1000 /parent/legacy /parent/legacy/credential; chmod 0750 /parent/legacy; chmod 0640 /parent/legacy/credential',
        ],
        'mount fixture creation',
      );
      const probe = mustDocker(
        [
          'run', '--rm', '--network', 'none', '--read-only', '--tmpfs', '/tmp',
          '-v', join(parent, 'legacy') + ':/fixture:ro',
          '--entrypoint', 'node', image, '-e',
          [
            'const fs = require("node:fs");',
            'const uid = process.getuid();',
            'const gid = process.getgid();',
            'if (uid !== 10001 || gid !== 10001) throw new Error("unexpected runtime identity " + uid + ":" + gid);',
            'fs.accessSync("/app/server.mjs", fs.constants.R_OK);',
            'let denied = false;',
            'try { fs.readFileSync("/fixture/credential", "utf8"); } catch (error) { denied = error.code === "EACCES" || error.code === "EPERM"; }',
            'if (!denied) throw new Error("runtime user read the root:1000 0750/0640 fixture");',
            'process.stdout.write("uid=" + uid + ":" + gid + " app-readable fixture-denied");',
          ].join(' '),
        ],
        'mount isolation probe',
      );
      assert.equal(probe, 'uid=10001:10001 app-readable fixture-denied');
    } finally {
      docker([
        'run', '--rm', '--user', '0:0', '--network', 'none',
        '--entrypoint', 'sh', '-v', parent + ':/parent', image, '-c',
        'rm -rf /parent/legacy',
      ]);
      try { rmSync(parent, { recursive: true, force: true }); } catch {}
    }
  },
);
