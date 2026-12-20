import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';

export const ROOT_COMMANDS = [
  'agent', 'autopilot', 'chat', 'doc', 'issue', 'label', 'project', 'property',
  'repo', 'skill', 'squad', 'view', 'workflow', 'workspace', 'daemon',
  'runtime', 'attachment', 'auth', 'config', 'login', 'setup', 'update',
  'user', 'version',
];

const LOCAL_ONLY = /^(daemon\.|auth\.|config\.|login$|setup\.|update$|version$|runtime\.profile\.|workspace\.switch$)/;
const HOST_FILES = /^(attachment\.|agent\.avatar$)/;
const OMIT_FILE_FLAGS = /(?:^|[-_])(?:file|stdin)(?:$|[-_])/i;
const CONFIRMATION_REQUIRED = new Set([
  'autopilot.trigger', 'autopilot.trigger-add',
  'chat.wakeup.create', 'chat.wakeup.update',
  'issue.assign', 'issue.batch.update', 'issue.comment.add', 'issue.create',
  'issue.rerun-task', 'issue.status', 'issue.update',
  'issue.wakeup.create', 'issue.wakeup.trigger', 'issue.wakeup.update',
  'doc.comment.add', 'doc.create', 'doc.edit', 'doc.folder.create',
  'doc.folder.move', 'doc.folder.update', 'doc.move', 'doc.restore', 'doc.update',
  'repo.add',
]);
const DESTRUCTIVE_OPERATION = /\.(?:delete|remove|stop|restart|restore|archive|kill|reset|revoke|unset-path|cancel-task|rerun-task|trigger)$/;
const MUTATING_OPERATION = /(?:^|\.)(?:create|update|edit(?:-[a-z0-9]+)*|delete|remove|add|link|unlink|disable|enable|archive|unarchive|restore|move|assign|status|resolve|unresolve|cancel|trigger(?:-(?:add|delete|rotate-url|update))?|set(?:-role)?|unset|invite|copy|duplicate|pin|unpin|reorder|rename|finish|checkin|checkout|import|refresh|upsert|concurrency)$/;
export const PINNED_MULTICA_VERSION = '0.15.1';
export const PINNED_MULTICA_COMMIT = 'ad2c3d2f2bed6d0e07b7bb53973fab090d00680e';

// Capabilities requested for Workspace Docs that the official v0.15.1 CLI
// deliberately does not expose. They are recorded here (and in the README)
// instead of being advertised as tools or emulated through privileged APIs:
// upstream reserves them for people, and the adapter must preserve that.
export const HUMAN_ONLY_CAPABILITIES = [
  ['doc.comment.start', 'Start an anchored discussion', 'A person starts the discussion on the document in the Multica web UI; an agent can then list and reply to it.'],
  ['doc.comment.edit', 'Edit a discussion comment', 'A person edits it in the Multica web UI, or upstream adds an authorized CLI command. The CLI has no doc-comment edit operation.'],
  ['doc.comment.resolve', 'Resolve a discussion', 'A person resolves it in the Multica web UI; upstream reserves resolving a discussion for people.'],
  ['doc.comment.reopen', 'Reopen a resolved discussion', 'A person reopens it in the Multica web UI; upstream reserves reopening a discussion for people.'],
  ['doc.comment.delete', 'Delete a discussion or comment', 'A person deletes it in the Multica web UI; upstream reserves deleting comments for people.'],
  ['doc.delete', 'Permanently delete a document', 'A person deletes the document in the Multica web UI when they are permitted; agents use doc.move to an Archive folder for reversible archival. The CLI has no doc delete operation.'],
  ['doc.folder.delete', 'Delete a folder', 'A person deletes the folder in the Multica web UI when they are permitted; the CLI has no folder delete operation.'],
].map(([action, title, requiredAction]) => ({
  action,
  status: 'HUMAN_ONLY',
  title,
  reason: 'No supported authorized CLI path exists in the pinned Multica v0.15.1; upstream reserves this operation for people and the adapter does not bypass native checks, impersonate a person, or reuse a person’s token.',
  requiredAction,
}));

const SEMANTIC_GUIDANCE = {
  'autopilot.list': 'Find configured automations and inspect status before changing or triggering one. This is a read-only listing; status accepts active or paused.',
  'autopilot.trigger': 'Manually starts an autopilot run and may create or update an issue. Use only when an immediate run is intended; confirmation is required.',
  'issue.batch.update': 'Apply the same fields to several issues. Prefer --dry-run first; --no-start prevents the update from starting agent runs. Use issue.update when records need different values.',
  'issue.cancel-task': 'Interrupts an in-progress or queued agent run. Confirm the exact run/issue first; this action is not a substitute for changing issue status.',
  'issue.pull-requests.link': 'Link an already-synced pull request to an issue by URL. This changes Multica issue metadata, not GitHub PR state.',
  'issue.pull-requests.unlink': 'Remove a linked pull request from an issue. This does not close or modify the GitHub pull request.',
  'issue.rerun-task': 'Starts another execution using a prior run’s agent and trigger context. Inspect the prior run and current prerequisites first; confirmation is required.',
  'issue.run-messages': 'Read one execution’s message trace. --since is a sequence-number cursor for incremental reads, not a timestamp.',
  'issue.runs': 'Inspect execution history. Use --active for in-flight work and --siblings to include the parent and sibling issues before dispatching or retrying.',
  'issue.list': 'List and filter native issues, including --blocked. A failed agent run does not itself close an issue or release its dependents; dependency state is owned by Multica.',
  'issue.update': 'Update one issue. --blocked-by adds prerequisites and --remove-blocked-by removes manual blockers; native dependents wait until every blocker is done or closed/cancelled, or removed. Failed runs alone do not release blockers, and backlog still suppresses auto-start. Use --no-start for non-dispatching edits.',
  'issue.wakeup.create': 'Create an event, time, or stored-condition wakeup. Prefer one --until-* condition when the platform can observe the predicate; event rules can start agent runs, so scope actor/task filters and expiry.',
  'issue.wakeup.events': 'Read supported event names and filters before creating a wakeup; this command does not register or trigger one.',
  'issue.wakeup.list': 'List configured wakeups for an issue without changing them.',
  'issue.wakeup.runs': 'Inspect executions started by a wakeup; use this to verify its effects rather than assuming registration succeeded.',
  'issue.wakeup.trigger': 'Immediately starts the wakeup target as though its rule fired. Use only when an immediate run is intended; confirmation is required.',
  'doc.create': 'Create a durable shared-knowledge document only when explicitly requested. Search/list first, choose an existing folder, set workspace/private visibility deliberately, and send content inline; host-local files and stdin are not accepted.',
  'doc.list': 'List documents and folders visible to this caller in the selected workspace. Native scope defaults and ACLs apply; do not widen scope or share private content.',
  'doc.search': 'Search accessible document titles and content before creating a knowledge page; native workspace/private ACLs remain authoritative. Do not copy private results into shared issues or docs.',
  'doc.get': 'Read a document and its current native revision. Supply that revision as --base-revision for doc.update or doc.restore; the native server rejects stale revisions and merge conflicts.',
  'doc.edit': 'Prefer a surgical edit: quote unique current Markdown with --old and provide --new. The native server applies it to the live document or refuses if the quote is missing/ambiguous.',
  'doc.update': 'Replace a document title/content only with --base-revision from a preceding doc.get. Native optimistic concurrency rejects stale revisions/conflicts; prefer doc.edit for targeted changes.',
  'doc.history': 'Inspect saved document versions and select a version for native restore.',
  'doc.restore': 'Restore a historical version as a new saved version. Requires --base-revision from current doc.get; stale revisions are refused by Multica.',
  'doc.move': 'Move a document entity (identified by doc-id, not a folder) to a destination folder or root. Use an Archive folder for reversible archival; permanent deletion is not supported by the CLI and is not emulated. Cross-scope visibility changes are human-only; preserve native permission denials.',
  'doc.comment.add': 'Reply in an existing document discussion: --parent is the thread’s first comment or any reply in it, and the reply joins that same discussion. Send the reply inline with --content; host-local content-file/stdin inputs are not accepted. Starting a discussion, editing, resolving, reopening and deleting comments are reserved for people and are not exposed; confirmation is required because this changes the shared discussion.',
  'doc.comment.list': 'List the discussion threads on a document, each root comment followed by its replies; --thread reads one discussion and --include-resolved also returns resolved threads. A root comment’s anchor quote is the doc text it was left on. Starting a discussion, editing, resolving, reopening and deleting comments are reserved for people and are not exposed.',
  'doc.folder.create': 'Create a knowledge folder only when explicitly requested; check doc.folder.list first and choose workspace/private visibility deliberately.',
  'doc.folder.move': 'Move a folder within the native knowledge hierarchy; Multica enforces workspace/private access. Cross-scope visibility changes are human-only; preserve native permission denials.',
  'doc.folder.update': 'Rename/update a knowledge folder within the caller’s native workspace permissions.',
  'squad.update': 'Update squad fields. --handoff-mode=direct allows members to hand work to one another; leader mode routes replies to the leader. Changing this requires squad-management permission.',
};

export function semanticDescription(path, confirmationRequired = false) {
  const guidance = SEMANTIC_GUIDANCE[path] || `Run the native ${path} operation using the caller’s Multica identity and permission scope.`;
  return confirmationRequired ? `${guidance} Mutating or run-starting action: set confirm=true.` : guidance;
}

export function isHostLocalFlag(path, name) {
  return OMIT_FILE_FLAGS.test(name)
    || name === 'attachment'
    || name === 'avatar'
    || (name === 'path' && path.startsWith('runtime.profile.'));
}

function help(cli, path) {
  const run = spawnSync(cli, [...path, '--help'], {
    encoding: 'utf8',
    timeout: 5000,
    maxBuffer: 1024 * 1024,
    env: { PATH: process.env.PATH || '/usr/local/bin:/usr/bin:/bin', HOME: '/tmp/multica-catalog' },
  });
  return { text: `${run.stdout || ''}\n${run.stderr || ''}`, code: run.status ?? 1 };
}

export function parseSubcommands(text) {
  const section = text.match(/(?:^|\n)COMMANDS\s*\n([\s\S]*?)(?:\n\s*\n|\nFLAGS\b|$)/);
  if (!section) return [];
  return [...section[1].matchAll(/^\s{2,}([a-z][a-z0-9-]*):\s*(.*)$/gm)]
    .map(([, name]) => name);
}

function jsonType(flagType) {
  if (/^(?:bool|boolean)$/.test(flagType)) return { type: 'boolean' };
  if (/^(?:int|int8|int16|int32|int64|uint|uint8|uint16|uint32|uint64|count)$/.test(flagType)) return { type: 'integer' };
  if (/^(?:float32|float64|number)$/.test(flagType)) return { type: 'number' };
  if (flagType === 'duration') return { type: 'string' };
  if (/^(?:stringArray|stringSlice|strings|intSlice)$/.test(flagType)) {
    return { type: 'array', items: /int/i.test(flagType) ? { type: 'integer' } : { type: 'string' } };
  }
  if (/^(?:stringToString|mapStringString)$/.test(flagType)) return { type: 'object', additionalProperties: { type: 'string' } };
  return { type: 'string' };
}

export function parseFlags(text) {
  const start = text.search(/(?:^|\n)FLAGS\s*\n/);
  if (start < 0) return [];
  const tail = text.slice(start).replace(/^.*?FLAGS\s*\n/, '');
  const block = tail.split(/\n(?:INHERITED FLAGS|LEARN MORE)\b/)[0];
  const flags = [];
  for (const line of block.split('\n')) {
    const match = line.match(/^\s{2,}(?:-[a-z],\s*)?--([a-z][a-z0-9-]*)(?:\s+([A-Za-z][A-Za-z0-9]*))?\s{2,}(.*)$/i);
    if (!match || match[1] === 'help') continue;
    const [, name, rawType = 'bool', description] = match;
    flags.push({
      name,
      rawType,
      schema: jsonType(rawType),
      description: description.trim(),
      required: /\(required\)\s*$/i.test(description),
    });
  }
  return flags;
}

export function parsePositionals(text, path) {
  const usageSection = text.match(/(?:^|\n)USAGE[ \t]*\n([\s\S]*?)(?:\n\s*\n|$)/)?.[1];
  const usage = usageSection?.match(/^\s+multica\s+(.+)$/m)?.[1]?.trim();
  if (!usage) return [];
  const tokens = usage.split(/\s+/).slice(path.split('.').length);
  const positionals = [];
  for (const token of tokens) {
    if (token === '[flags]' || token === '[flags...]') break;
    // Cobra renders value alternatives as one token, e.g. `<limit|none>`; use the
    // first alternative as the input property name so the positional is not dropped.
    const required = /^<([a-z][a-z0-9|_-]*)>$/i.exec(token);
    const optional = /^\[([a-z][a-z0-9|_-]*)\]$/i.exec(token);
    const repeated = /^<([a-z][a-z0-9_-]*)>\.\.\.$/i.exec(token);
    const match = required || optional || repeated;
    if (!match) continue;
    positionals.push({ name: match[1].split('|')[0], required: Boolean(required || repeated), repeated: Boolean(repeated) });
  }
  return positionals;
}

export function isLocalOnly(path) {
  // workspace.switch persists a default workspace in the profile's shared HOME,
  // so it would silently retarget other callers of the same MCP container.
  return LOCAL_ONLY.test(path);
}

function classification(path, flags) {
  if (isLocalOnly(path)) {
    return { status: 'ARCHITECTURALLY_INCOMPATIBLE', reason: 'This CLI command manages local authentication, configuration, daemon state, or runtime profile files; a remote MCP container must not impersonate or control the host CLI runtime.' };
  }
  if (HOST_FILES.test(path)) {
    return { status: 'BLOCKED', reason: 'The CLI command reads or writes a path on the CLI host, which is not the MCP caller’s filesystem.' };
  }
  const requiredLocalFile = flags.find((flag) => flag.required && isHostLocalFlag(path, flag.name));
  if (requiredLocalFile) {
    return { status: 'BLOCKED', reason: `Required CLI flag --${requiredLocalFile.name} is a host-local file/path input; no caller-byte transport is provided.` };
  }
  return { status: 'PASS_NATIVE', reason: `Invoked through the pinned Multica v${PINNED_MULTICA_VERSION} CLI using the caller’s bearer token; Multica remains the authorization authority.` };
}

// The CLI may print the short commit (local builds) or the full 40-hex commit
// (release images). Accept any unambiguous prefix of the pinned commit, but
// never a different commit that merely shares its leading characters.
export function isPinnedMulticaCli(versionText) {
  const version = PINNED_MULTICA_VERSION.replaceAll('.', '\\.');
  const match = new RegExp(`^multica v?${version} \\(commit: ([0-9a-f]{9,40})(?![0-9a-f])`)
    .exec(String(versionText || '').trim());
  return Boolean(match) && PINNED_MULTICA_COMMIT.startsWith(match[1]);
}

export function buildCatalog(cli = process.env.MULTICA_CLI || '/usr/local/bin/multica') {
  const versionRun = spawnSync(cli, ['--version'], {
    encoding: 'utf8', timeout: 5000, maxBuffer: 64 * 1024,
    env: { PATH: process.env.PATH || '/usr/local/bin:/usr/bin:/bin', HOME: '/tmp/multica-catalog' },
  });
  const versionText = `${versionRun.stdout || ''}${versionRun.stderr || ''}`.trim();
  if (versionRun.status !== 0 || !isPinnedMulticaCli(versionText)) {
    throw new Error(`Pinned Multica CLI mismatch; expected v${PINNED_MULTICA_VERSION} commit ${PINNED_MULTICA_COMMIT.slice(0, 9)}.`);
  }

  const paths = [];
  const visit = (parts, depth = 0) => {
    if (depth > 5) return;
    const { text, code } = help(cli, parts);
    if (code !== 0 && !text.includes('COMMANDS')) return;
    const children = parseSubcommands(text);
    if (children.length) {
      for (const child of children) visit([...parts, child], depth + 1);
    } else {
      paths.push(parts.join('.'));
    }
  };
  for (const root of ROOT_COMMANDS) visit([root]);

  const entries = [...new Set(paths)].sort().map((path) => {
    const parts = path.split('.');
    const { text } = help(cli, parts);
    const flags = parseFlags(text);
    const positionals = parsePositionals(text, path);
    const { status, reason } = classification(path, flags);
    const exposed = flags.filter((flag) => flag.name !== 'help' && !isHostLocalFlag(path, flag.name));
    const properties = Object.fromEntries(exposed.map((flag) => [flag.name, {
      ...flag.schema,
      description: flag.description,
    }]));
    if (path.startsWith('doc.')) {
      for (const field of ['content', 'old', 'new']) {
        if (properties[field]?.type === 'string') properties[field].maxLength = 65_536;
      }
      if (properties.title?.type === 'string') properties.title.maxLength = 512;
    }
    for (const positional of positionals) {
      properties[positional.name] = positional.repeated
        ? { type: 'array', items: { type: 'string' }, description: `Positional argument for ${path}.` }
        : { type: 'string', description: `Positional argument for ${path}.` };
    }
    properties.workspace_id = {
      type: 'string',
      description: 'Optional Multica workspace UUID. Forwarded as native CLI context; Multica validates membership and role.',
    };
    const confirmationRequired = CONFIRMATION_REQUIRED.has(path)
      || DESTRUCTIVE_OPERATION.test(path)
      || MUTATING_OPERATION.test(path);
    if (confirmationRequired) {
      properties.confirm = { type: 'boolean', description: 'Must be true before this mutating, destructive, or run-creating operation is dispatched.' };
    }
    const required = [
      ...exposed.filter((flag) => flag.required).map((flag) => flag.name),
      ...positionals.filter((positional) => positional.required).map((positional) => positional.name),
    ];
    return {
      path,
      name: `multica__${path.replaceAll('.', '__')}`,
      status,
      reason,
      description: semanticDescription(path, confirmationRequired),
      destructive: Object.hasOwn(properties, 'confirm'),
      nativeFlags: flags.map(({ name, rawType, required }) => ({ name, type: rawType, required })),
      positionals,
      omittedFlags: flags.filter((flag) => isHostLocalFlag(path, flag.name)).map(({ name, description }) => ({ name, reason: 'host-local file/path/stdin is not accepted over MCP', description })),
      inputSchema: { type: 'object', properties, required, additionalProperties: false },
    };
  });
  return {
    schemaVersion: 1,
    generatedAt: new Date().toISOString(),
    multica: { version: PINNED_MULTICA_VERSION, commit: PINNED_MULTICA_COMMIT, cliVersion: versionText },
    adapter: { version: '0.2.0', transports: ['stdio', 'streamable-http'], tokenFlow: 'per-request bearer PAT or task-scoped mat_ token; no credential fallback' },
    counts: {
      total: entries.length,
      passNative: entries.filter((x) => x.status === 'PASS_NATIVE').length,
      blocked: entries.filter((x) => x.status === 'BLOCKED').length,
      incompatible: entries.filter((x) => x.status === 'ARCHITECTURALLY_INCOMPATIBLE').length,
      humanOnly: HUMAN_ONLY_CAPABILITIES.length,
    },
    humanOnly: HUMAN_ONLY_CAPABILITIES,
    operations: entries,
  };
}

export function loadPaperclipBaseline(path = new URL('./docs/paperclip-tool-baseline.json', import.meta.url)) {
  const value = JSON.parse(readFileSync(path, 'utf8'));
  const names = [...value.tools, ...(value.additionalTools || [])];
  if (names.length !== 200 || new Set(names).size !== 200) throw new Error(`Expected 200 unique read-only Paperclip baseline tools, got ${names.length}.`);
  return {
    ...value,
    tools: names.map((name) => ({ name, status: value.directParity, reason: value.reason })),
  };
}
