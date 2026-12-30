import { isDeepStrictEqual } from "node:util";

// Cienki klient WAB REST (zweryfikowane w AppServer.ts self-hosta):
// POST /api/v1/auth/login, GET/POST /api/v1/projects,
// GET /api/v1/projects/:projectBranchId (pełny bundle),
// POST /api/v1/projects/:projectBranchId/revisions/:rev (zapis, także incremental).
export interface PlasmicClientOptions {
  baseUrl: string; // np. http://plasmic-wab:3004
  email?: string;
  password?: string;
  /** Rotowalny team API token (nagłówek x-plasmic-team-token). Alternatywa dla sesji. */
  teamToken?: string;
  fetchImpl?: typeof fetch;
}

interface ApiProject {
  id: string;
  name: string;
  [k: string]: unknown;
}

export interface ProjectRev {
  revision: number;
  revId: string;
  bundle: BundleDoc;
  project: ApiProject;
  modelVersion?: number;
  hostlessDataVersion?: number;
}

/** Published PkgVersion metadata (no bundle model). */
export interface ProjectVersionMeta {
  id: string;
  version: string;
  branchId?: string | null;
  revisionId?: string | null;
  createdAt: string | Date;
  tags?: string[];
  description?: string | null;
}

/**
 * WAB publish route response (MayTriggerPaywall). Only `paywall: "pass"`
 * committed a PkgVersion; any other value was rolled back by WAB.
 */
export interface PublishProjectApiResponse {
  paywall?: string;
  response?: { pkg?: { id?: string; version?: string; pkgId?: string } };
  description?: string;
  [key: string]: unknown;
}

export interface BundleDoc {
  map: Record<string, Record<string, unknown>>;
  [k: string]: unknown;
}

export interface BundleEntry {
  iid: string;
  type: string;
  name: string;
  raw: Record<string, unknown>;
}

/** Plasmic WAB Studio comments are stored outside design-revision bundles. */
export interface PlasmicModelAddr {
  uuid: string;
  iid: string;
}
export interface PlasmicComment {
  id: string;
  body: string;
  commentThreadId: string;
  createdAt?: string;
  updatedAt?: string;
  createdById?: string;
  deletedAt?: string | null;
}
/** Resolve/reopen audit rows (WAB `comment_thread_history`), newest semantics kept server-side. */
export interface PlasmicCommentThreadHistory {
  id: string;
  resolved: boolean;
  commentThreadId?: string;
  createdAt?: string;
  createdById?: string;
}
export interface PlasmicCommentThread {
  id: string;
  location: { subject: PlasmicModelAddr; variants: PlasmicModelAddr[] };
  resolved: boolean;
  comments: PlasmicComment[];
  createdAt?: string;
  updatedAt?: string;
  createdById?: string;
  commentThreadHistories?: PlasmicCommentThreadHistory[];
}

/** Authenticated human user behind the current session (never carries email to tools). */
export interface PlasmicSelfUser {
  id: string;
  firstName?: string;
  lastName?: string;
}
export interface PlasmicCommentResponse {
  threads: PlasmicCommentThread[];
  reactions: Array<Record<string, unknown>>;
  users: Array<{
    id: string;
    firstName?: string;
    lastName?: string;
    name?: string;
  }>;
  selfNotificationSettings?: { notifyAbout: string };
}

function isObj(v: unknown): v is Record<string, unknown> {
  return !!v && typeof v === "object" && !Array.isArray(v);
}

/** WAB ids are opaque path segments; reject empty/untrimmed/"@" (project@branch separator). */
function assertApiId(value: unknown, name: string): asserts value is string {
  if (typeof value !== "string" || !value.trim() || value.trim() !== value || value.includes("@")) {
    throw new Error(`INVALID_${name}`);
  }
}

/** Latest published version by createdAt (WAB sorts by semver, not by time). */
function latestByCreatedAt<T extends { createdAt: string | Date }>(versions: T[]): T | null {
  return versions
    .slice()
    .sort((a, b) => String(b.createdAt).localeCompare(String(a.createdAt)))[0] ?? null;
}

/**
 * WAB accepts client-generated comment/thread/history IDs only in these forms
 * (routes/comments.ts -> DbMgr isUuidV4 || isShortUuidV4). We generate UUIDv4
 * and accept Studio's short UUIDs on read-back paths; WAB stays authoritative.
 */
const UUID_V4_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const SHORT_UUID_RE = /^[0-9A-Za-z]{22}$/;
export function isCommentEntityId(value: unknown): boolean {
  return typeof value === "string" && (UUID_V4_RE.test(value) || SHORT_UUID_RE.test(value));
}

/** Studio comment bodies are markdown; keep a bounded, explicit ceiling. */
export const MAX_COMMENT_BODY = 20_000;

// Heurystyka typów bundle (Plasmic map: iid -> {__type, ...}).
// Dokładne markery weryfikuje test integracyjny na żywym WAB.
function entryType(raw: Record<string, unknown>): string {
  return String(raw.__type ?? raw.type ?? "unknown");
}

function entryName(raw: Record<string, unknown>, iid: string): string {
  return String(raw.name ?? raw.uuid ?? iid);
}

// Hash schematu modelu WAB (src/wab/shared/model/classes-metas.ts).
// Weryfikowany w ensureSchemaIsUpToDate przy każdym save; przy upgrade
// Plasmic odczytaj ponownie: node -r esbuild-register gen-hash.ts w kontenerze wab.
// Pinned to the live WAB e2e0b744 model schema (2026-11-18).
// The deployed Coolify service explicitly sets PLASMIC_MODEL_SCHEMA_HASH.
// A WAB upgrade must re-derive this from WAB classes-metas.ts and test real writes.
export function resolveModelSchemaHash(raw: string | undefined): number {
  if (raw === undefined) return -706852506;
  if (!/^-?\d+$/.test(raw.trim())) {
    throw new Error("INVALID_PLASMIC_MODEL_SCHEMA_HASH: expected an integer");
  }
  const value = Number(raw);
  if (!Number.isSafeInteger(value)) {
    throw new Error("INVALID_PLASMIC_MODEL_SCHEMA_HASH: outside safe integer range");
  }
  return value;
}
const MODEL_SCHEMA_HASH = resolveModelSchemaHash(process.env.PLASMIC_MODEL_SCHEMA_HASH);

export class PlasmicClient {
  private base: string;
  private cookies: string[] = [];
  private fetchImpl: typeof fetch;
  private loggedIn = false;
  private opts: PlasmicClientOptions;

  constructor(opts: PlasmicClientOptions) {
    this.opts = opts;
    this.base = opts.baseUrl.replace(/\/$/, "");
    this.fetchImpl = opts.fetchImpl ?? fetch;
  }

  private csrf?: string;
  /** One shared in-flight login/refresh; cleared when it settles. */
  private authPromise?: Promise<void>;

  private storeCookies(res: Response): void {
    // Zachowaj wszystkie ciasteczka (sesja + CSRF), nie tylko pierwsze.
    const getSetCookie = (res.headers as Headers & { getSetCookie?: () => string[] }).getSetCookie;
    const all: string[] = typeof getSetCookie === "function"
      ? getSetCookie.call(res.headers)
      : (res.headers.get("set-cookie")?.split(/,(?=[^;,]+=[^;,]*;)/) ?? []);
    for (const c of all) {
      const pair = c.split(";")[0]!.trim();
      if (!pair) continue;
      const name = pair.split("=")[0];
      this.cookies = [...this.cookies.filter((x) => !x.startsWith(name + "=")), pair];
    }
  }
  private async req<T>(
    path: string,
    init?: RequestInit,
    retriedAuth = false,
    /** Set only for requests issued by doLogin(), which must never re-authenticate recursively. */
    insideAuth = false,
  ): Promise<T> {
    const res = await this.fetchImpl(this.base + path, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(this.cookies.length ? { Cookie: this.cookies.join("; ") } : {}),
        ...(this.csrf ? { "X-CSRF-Token": this.csrf } : {}),
        ...(this.opts.teamToken
          ? { "x-plasmic-team-token": this.opts.teamToken }
          : {}),
        ...(init?.headers ?? {}),
      },
    });
    this.storeCookies(res);
    if (!res.ok) {
      const body = (await res.text()).slice(0, 300);
      // WAB rotation/restart invalidates the cached session while the process
      // stays up. A GET is safe to replay once after a fresh login; a write is
      // not replayed implicitly because the first request may have committed.
      const method = (init?.method ?? "GET").toUpperCase();
      const replaySafe = method === "GET" || method === "HEAD";
      const sessionLost =
        res.status === 401 ||
        (res.status === 403 && /must be a normal user/i.test(body));
      if (sessionLost && !insideAuth && !replaySafe) {
        throw new Error(
          `Plasmic ${res.status} ${path}: session lost during ${method}; re-authenticate and retry the write explicitly: ${body}`,
        );
      }
      // A GET is replay-safe: join any in-flight login/refresh, then retry once
      // against the resulting consistent session. Requests issued by the login
      // itself never recurse into another login.
      if (!retriedAuth && !insideAuth && sessionLost && replaySafe &&
          this.opts.email && this.opts.password) {
        this.loggedIn = false;
        await this.login();
        return this.req<T>(path, init, true);
      }
      throw new Error(`Plasmic ${res.status} ${path}: ${body}`);
    }
    const text = await res.text();
    return (text ? JSON.parse(text) : undefined) as T;
  }

  /**
   * Authenticate, sharing one in-flight login/refresh between concurrent
   * callers so cookies, CSRF and loggedIn always describe one session. The
   * shared promise is cleared on settle, so a failed login can be retried.
   */
  async login(): Promise<void> {
    if (!this.authPromise) {
      const pending = this.doLogin().finally(() => {
        if (this.authPromise === pending) this.authPromise = undefined;
      });
      this.authPromise = pending;
    }
    return this.authPromise;
  }

  private async doLogin(): Promise<void> {
    const { email, password } = this.opts;
    if (!email || !password) {
      throw new Error("PLASMIC_EMAIL/PLASMIC_PASSWORD not configured (read-only mode)");
    }
    // WAB wymaga tokenu CSRF: najpierw pobierz (ustawia też ciasteczka).
    const csrf = await this.req<{ csrf: string }>("/api/v1/auth/csrf", undefined, false, true);
    this.csrf = csrf.csrf;
    await this.req("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }, false, true);
    // Serwer rotuje token po zalogowaniu — odśwież.
    this.csrf = (await this.req<{ csrf: string }>("/api/v1/auth/csrf", undefined, false, true)).csrf;
    this.loggedIn = true;
  }

  async ensureAuth(): Promise<void> {
    if (!this.loggedIn && this.opts.email && this.opts.password) {
      await this.login();
    }
  }

  async listProjects(): Promise<ApiProject[]> {
    await this.ensureAuth();
    const res = await this.req<{ projects: ApiProject[] }>("/api/v1/projects");
    return res.projects;
  }

  async createProject(name: string, workspaceId?: string): Promise<ApiProject> {
    await this.ensureAuth();
    const res = await this.req<{ project: ApiProject }>(`/api/v1/projects`, {
      method: "POST",
      body: JSON.stringify(workspaceId ? { name, workspaceId } : { name }),
    });
    return res.project;
  }

  /**
   * WAB: GET /api/v1/data-source/sources. Workspace data sources are returned
   * grouped per workspace; this flattens them. Credentials are omitted by WAB.
   */
  async listDataSources(): Promise<Array<Record<string, unknown>>> {
    await this.ensureAuth();
    const res = await this.req<unknown>("/api/v1/data-source/sources");
    const groups = Array.isArray(res) ? res : isObj(res) ? [res] : [];
    const sources: Array<Record<string, unknown>> = [];
    for (const group of groups) {
      if (!isObj(group) || !Array.isArray(group.dataSources)) continue;
      for (const source of group.dataSources) if (isObj(source)) sources.push(source);
    }
    return sources;
  }

  /**
   * WAB: POST /api/v1/data-source/sources/:dataSourceId/op-id. The server owns
   * the operation UUID (it reuses an existing row or creates one), so the
   * adapter must never compute it locally.
   */
  async getDataSourceOperationId(
    dataSourceId: string,
    op: { projectId: string; name: string; templates: Record<string, string>; roleId?: string },
  ): Promise<string> {
    await this.ensureAuth();
    const res = await this.req<{ opId?: unknown }>(
      `/api/v1/data-source/sources/${encodeURIComponent(dataSourceId)}/op-id`,
      { method: "POST", body: JSON.stringify(op) },
    );
    if (!isObj(res) || typeof res.opId !== "string" || !res.opId) {
      throw new Error("DATA_SOURCE_OP_ID_INVALID: WAB did not return a string opId");
    }
    return res.opId;
  }


  /**
   * Read Studio comments including element locations and thread replies.
   * WAB: GET /api/v1/comments/:projectBranchId, where the separator is "@" (project@branch); branchId is omitted for main.
   * WAB independently requires commenter-level access to that branch.
   */
  async getComments(projectId: string, branchId?: string): Promise<PlasmicCommentResponse> {
    // "@" is WAB's project/branch separator (parseProjectBranchId); allowing it
    // inside either half would silently retarget the read at another scope.
    if (!projectId.trim() || projectId !== projectId.trim() || projectId.includes("@") ||
        (branchId !== undefined &&
          (!branchId.trim() || branchId !== branchId.trim() || branchId.includes("@")))) {
      throw new Error("INVALID_COMMENT_PROJECT_BRANCH");
    }
    await this.ensureAuth();
    const projectBranchId = branchId ? `${projectId}@${branchId}` : projectId;
    const result = await this.req<PlasmicCommentResponse>(
      `/api/v1/comments/${encodeURIComponent(projectBranchId)}`,
    );
    // Fail closed if WAB version or authentication proxy returns a mismatched shape.
    if (!isObj(result) || !Array.isArray(result.threads) || !Array.isArray(result.users) ||
        !Array.isArray(result.reactions) ||
        !result.threads.every((thread) => isObj(thread) &&
          typeof thread.id === "string" && typeof thread.resolved === "boolean" &&
          isObj(thread.location) && isObj(thread.location.subject) &&
          typeof thread.location.subject.iid === "string" &&
          typeof thread.location.subject.uuid === "string" &&
          Array.isArray(thread.location.variants) &&
          thread.location.variants.every((v: unknown) => isObj(v) &&
            typeof v.iid === "string" && typeof v.uuid === "string") &&
          Array.isArray(thread.comments) &&
          thread.comments.every((c: unknown) => isObj(c) && typeof c.id === "string" &&
            typeof c.body === "string"))) {
      throw new Error("COMMENTS_RESPONSE_INVALID: unexpected WAB comments schema");
    }
    return result;
  }

  /**
   * Structured WAB comment writes (verified against upstream pinned SHA
   * 85b861115687fde8e7970a9f270660aecb62b38e, routes/comments.ts):
   *   POST   /api/v1/comments/:projectBranchId                     (root thread)
   *   POST   /api/v1/comments/:projectBranchId/thread/:threadId    (reply)
   *   PUT    /api/v1/comments/:projectBranchId/comment/:commentId  (edit body)
   *   PUT    /api/v1/comments/:projectBranchId/thread/:threadId    (resolve/reopen)
   * Comment and thread IDs are CLIENT-generated UUIDs in WAB, so a retry with
   * the same IDs is observable as a duplicate rather than an invisible double.
   */
  get hasUserSession(): boolean {
    return !!(this.opts.email && this.opts.password);
  }

  /** Current authenticated human identity, or null (team token / anonymous). WAB: GET /api/v1/auth/self. */
  async getSelfUser(): Promise<PlasmicSelfUser | null> {
    if (!this.hasUserSession) return null;
    try {
      const res = await this.req<{ user?: { id?: string; firstName?: string; lastName?: string } }>(
        "/api/v1/auth/self",
      );
      const id = res?.user?.id;
      if (typeof id !== "string" || !id) return null;
      return { id, firstName: res.user?.firstName, lastName: res.user?.lastName };
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      // 401/403 means "no user actor" (team-token mode), not a transient error.
      if (/^Plasmic (401|403) /.test(message)) return null;
      throw e;
    }
  }

  private commentScope(projectId: string, branchId?: string): string {
    const invalid = (value: string | undefined) =>
      value !== undefined && (!value.trim() || value !== value.trim() || value.includes("@"));
    if (invalid(projectId) || invalid(branchId)) {
      throw new Error("INVALID_COMMENT_PROJECT_BRANCH");
    }
    return branchId ? `${projectId}@${branchId}` : projectId;
  }

  private assertCommentEntityId(value: string, field: string): void {
    if (!isCommentEntityId(value)) {
      throw new Error(`INVALID_COMMENT_${field}: expected a UUIDv4 (or WAB short UUID)`);
    }
  }

  private commentBody(body: string): string {
    if (typeof body !== "string" || !body.trim()) {
      throw new Error("INVALID_COMMENT_BODY: body must be non-empty");
    }
    if (body.length > MAX_COMMENT_BODY) {
      throw new Error(`COMMENT_BODY_TOO_LONG: ${body.length} > ${MAX_COMMENT_BODY}`);
    }
    // eslint-disable-next-line no-control-regex
    if (/[\u0000]/.test(body)) {
      throw new Error("INVALID_COMMENT_BODY: NUL is not allowed");
    }
    return body;
  }

  private commentLocation(location: {
    subject: { iid: string; uuid: string };
    variants?: Array<{ iid: string; uuid: string }>;
  }) {
    const addr = (value: { iid?: string; uuid?: string } | undefined, label: string) => {
      const iid = value?.iid;
      const uuid = value?.uuid;
      if (typeof iid !== "string" || !iid.trim() || typeof uuid !== "string" || !uuid.trim()) {
        throw new Error(`INVALID_COMMENT_ANCHOR: ${label} needs non-empty iid and uuid`);
      }
      return { iid, uuid };
    };
    const variants = location.variants ?? [];
    if (!Array.isArray(variants)) throw new Error("INVALID_COMMENT_ANCHOR: variants must be an array");
    return {
      subject: addr(location.subject, "subject"),
      variants: variants.map((v, i) => addr(v, `variants[${i}]`)),
    };
  }

  /** WAB: POST /api/v1/comments/:projectBranchId — create the root comment of a new anchored thread. */
  async createCommentThread(
    projectId: string,
    branchId: string | undefined,
    data: {
      commentThreadId: string;
      commentId: string;
      body: string;
      location: { subject: { iid: string; uuid: string }; variants?: Array<{ iid: string; uuid: string }> };
    },
  ): Promise<void> {
    this.assertCommentEntityId(data.commentThreadId, "THREAD_ID");
    this.assertCommentEntityId(data.commentId, "COMMENT_ID");
    const body = this.commentBody(data.body);
    const location = this.commentLocation(data.location);
    const scope = this.commentScope(projectId, branchId);
    await this.ensureAuth();
    await this.req(`/api/v1/comments/${encodeURIComponent(scope)}`, {
      method: "POST",
      body: JSON.stringify({
        commentThreadId: data.commentThreadId,
        commentId: data.commentId,
        body,
        location,
      }),
    });
  }

  /** WAB: POST /api/v1/comments/:projectBranchId/thread/:threadId — append a reply. */
  async replyToCommentThread(
    projectId: string,
    branchId: string | undefined,
    threadId: string,
    data: { commentId: string; body: string },
  ): Promise<void> {
    this.assertCommentEntityId(threadId, "THREAD_ID");
    this.assertCommentEntityId(data.commentId, "COMMENT_ID");
    const body = this.commentBody(data.body);
    const scope = this.commentScope(projectId, branchId);
    await this.ensureAuth();
    await this.req(
      `/api/v1/comments/${encodeURIComponent(scope)}/thread/${encodeURIComponent(threadId)}`,
      { method: "POST", body: JSON.stringify({ id: data.commentId, body }) },
    );
  }

  /** WAB: PUT /api/v1/comments/:projectBranchId/comment/:commentId — WAB itself requires author == actor. */
  async editCommentBody(
    projectId: string,
    branchId: string | undefined,
    commentId: string,
    body: string,
  ): Promise<void> {
    this.assertCommentEntityId(commentId, "COMMENT_ID");
    const next = this.commentBody(body);
    const scope = this.commentScope(projectId, branchId);
    await this.ensureAuth();
    await this.req(
      `/api/v1/comments/${encodeURIComponent(scope)}/comment/${encodeURIComponent(commentId)}`,
      { method: "PUT", body: JSON.stringify({ body: next }) },
    );
  }

  /** WAB: PUT /api/v1/comments/:projectBranchId/thread/:threadId — resolve or reopen. */
  async setCommentThreadResolved(
    projectId: string,
    branchId: string | undefined,
    threadId: string,
    data: { historyId: string; resolved: boolean },
  ): Promise<void> {
    this.assertCommentEntityId(threadId, "THREAD_ID");
    this.assertCommentEntityId(data.historyId, "HISTORY_ID");
    const scope = this.commentScope(projectId, branchId);
    await this.ensureAuth();
    await this.req(
      `/api/v1/comments/${encodeURIComponent(scope)}/thread/${encodeURIComponent(threadId)}`,
      { method: "PUT", body: JSON.stringify({ id: data.historyId, resolved: data.resolved }) },
    );
  }

  /** Studio WAB REST: GET /api/v1/projects/:projectId/branches. */
  async listBranches(projectId: string): Promise<{ branches: Array<{
    id: string; name: string; status?: string; hostUrl?: string;
  }> }> {
    await this.ensureAuth();
    return this.req(`/api/v1/projects/${encodeURIComponent(projectId)}/branches`);
  }

  /** Create a Plasmic *design* branch, not a GitHub source branch. */
  async createBranch(
    projectId: string,
    name: string,
    opts: { sourceBranchId?: string; base?: "latest" } = {},
  ): Promise<{ branch: { id: string; name: string; status?: string } }> {
    if (!name.trim() || name.trim() !== name) {
      throw new Error("INVALID_BRANCH_NAME: supply a nonempty trimmed name");
    }
    if (opts.sourceBranchId && opts.base) {
      throw new Error("INVALID_BRANCH_BASE: sourceBranchId and base are exclusive");
    }
    // WAB base:"new" may invoke publishProject(). Never expose that path.
    if (opts.base && opts.base !== "latest") {
      throw new Error("BRANCH_BASE_FORBIDDEN: only latest is allowed");
    }
    await this.ensureAuth();
    const existing = await this.listBranches(projectId);
    if (existing.branches.some((b) => b.name === name)) {
      throw new Error(`BRANCH_EXISTS: ${name}`);
    }
    if (opts.sourceBranchId && opts.sourceBranchId !== "main" &&
        !existing.branches.some((branch) => branch.id === opts.sourceBranchId)) {
      throw new Error("BRANCH_SOURCE_NOT_FOUND: " + opts.sourceBranchId);
    }
    const created = await this.req<{ branch: { id: string; name: string; status?: string } }>(
      `/api/v1/projects/${encodeURIComponent(projectId)}/branches`,
      { method: "POST", body: JSON.stringify({ name, ...opts, ...(!opts.sourceBranchId ? { base: "latest" } : {}) }) },
    );
    // Treat an unverified write as an error; avoid blindly retrying POST.
    const after = await this.listBranches(projectId);
    if (!created.branch?.id || !after.branches.some((b) => b.id === created.branch.id)) {
      throw new Error("BRANCH_CREATE_UNVERIFIED: check Studio before retrying");
    }
    return created;
  }

  /** Delete one existing non-main design branch and verify it is gone. */
  async deleteBranch(projectId: string, branchId: string): Promise<void> {
    if (!projectId.trim() || projectId !== projectId.trim() ||
        !branchId.trim() || branchId !== branchId.trim() || branchId === "main") {
      throw new Error("INVALID_BRANCH_DELETE_TARGET");
    }
    await this.ensureAuth();
    const { branches } = await this.listBranches(projectId);
    if (!branches.some((branch) => branch.id === branchId)) {
      throw new Error(`BRANCH_NOT_FOUND: ${branchId}`);
    }
    await this.req(
      `/api/v1/projects/${encodeURIComponent(projectId)}/branches/${encodeURIComponent(branchId)}`,
      { method: "DELETE" },
    );
    if ((await this.listBranches(projectId)).branches.some((branch) => branch.id === branchId)) {
      throw new Error(`BRANCH_DELETE_UNVERIFIED: ${branchId}`);
    }
  }

  /** Plasmic server performs the merge computation, but never commits. */
  async previewMerge(
    projectId: string,
    fromBranchId: string,
    toBranchId: string,
  ): Promise<unknown> {
    if (!fromBranchId || !toBranchId || fromBranchId === toBranchId ||
        (fromBranchId === "main" && toBranchId === "main")) {
      throw new Error("INVALID_MERGE_BRANCHES");
    }
    await this.ensureAuth();
    const { branches } = await this.listBranches(projectId);
    const hasBranch = (branchId: string) => branchId === "main" ||
      branches.some((branch) => branch.id === branchId);
    if (!hasBranch(fromBranchId) || !hasBranch(toBranchId)) {
      throw new Error("MERGE_BRANCH_NOT_FOUND");
    }
    return this.req(`/api/v1/projects/${encodeURIComponent(projectId)}/merge`, {
      method: "POST",
      body: JSON.stringify({
        subject: { fromBranchId, toBranchId },
        pretend: true,
        autoCommitOnToBranch: false,
      }),
    });
  }

  /** Execute the native WAB branch merge. Unlike previewMerge, this can publish package versions. */
  async mergeBranch(
    projectId: string,
    fromBranchId: string,
    toBranchId: string,
    opts: {
      expectedSourceRevision: number;
      expectedTargetRevision: number;
      description?: string;
      tags?: string[];
    },
  ): Promise<Record<string, unknown>> {
    if (!projectId.trim() || projectId !== projectId.trim() ||
        !fromBranchId.trim() || fromBranchId !== fromBranchId.trim() ||
        !toBranchId.trim() || toBranchId !== toBranchId.trim() ||
        fromBranchId === toBranchId || (fromBranchId === "main" && toBranchId === "main")) {
      throw new Error("INVALID_MERGE_BRANCHES");
    }
    if (!Number.isInteger(opts.expectedSourceRevision) || opts.expectedSourceRevision < 1 ||
        !Number.isInteger(opts.expectedTargetRevision) || opts.expectedTargetRevision < 1) {
      throw new Error("INVALID_MERGE_REVISIONS");
    }
    await this.ensureAuth();
    const { branches } = await this.listBranches(projectId);
    const hasBranch = (branchId: string) => branchId === "main" ||
      branches.some((branch) => branch.id === branchId);
    if (!hasBranch(fromBranchId) || !hasBranch(toBranchId)) {
      throw new Error("MERGE_BRANCH_NOT_FOUND");
    }
    return this.req<Record<string, unknown>>(
      "/api/v1/projects/" + encodeURIComponent(projectId) + "/merge",
      {
        method: "POST",
        body: JSON.stringify({
          subject: { fromBranchId, toBranchId },
          pretend: false,
          autoCommitOnToBranch: false,
          resolution: {
            expectedFromRevisionNum: opts.expectedSourceRevision,
            expectedToRevisionNum: opts.expectedTargetRevision,
            picks: {},
          },
          ...(opts.description ? { description: opts.description } : {}),
          tags: opts.tags ?? [],
        }),
      },
    );
  }

  /** WAB REST: GET /api/v1/projects/:projectId/pkg (null before the first publish). */
  async getProjectPkg(projectId: string): Promise<{ id: string; name?: string } | null> {
    assertApiId(projectId, "PROJECT_ID");
    await this.ensureAuth();
    const res = await this.req<{ pkg: { id: string; name?: string } | null }>(
      `/api/v1/projects/${encodeURIComponent(projectId)}/pkg`,
    );
    return res.pkg ?? null;
  }

  /**
   * Published versions of one pkg, filtered by design branch.
   * WAB: GET /api/v1/pkgs/:pkgId/versions-without-data?branchId=...
   * (main versions have no branchId, so omit it for main).
   */
  async listPkgVersions(pkgId: string, branchId?: string): Promise<ProjectVersionMeta[]> {
    assertApiId(pkgId, "PKG_ID");
    if (branchId !== undefined) assertApiId(branchId, "BRANCH_ID");
    await this.ensureAuth();
    const query = branchId
      ? `?branchId=${encodeURIComponent(JSON.stringify(branchId))}`
      : "";
    const res = await this.req<{ pkgVersions: ProjectVersionMeta[] }>(
      `/api/v1/pkgs/${encodeURIComponent(pkgId)}/versions-without-data${query}`,
    );
    return res.pkgVersions ?? [];
  }

  /** Restore one exact published package version into a new WAB project revision. */
  async restoreVersion(
    projectId: string,
    pkgId: string,
    version: string,
    branchId?: string,
  ): Promise<{ rev: { id: string; revision: number } }> {
    assertApiId(projectId, "PROJECT_ID");
    assertApiId(pkgId, "PKG_ID");
    if (branchId !== undefined) assertApiId(branchId, "BRANCH_ID");
    if (!version || version.trim() !== version) throw new Error("INVALID_VERSION");
    await this.ensureAuth();
    return this.req<{ rev: { id: string; revision: number } }>(
      "/api/v1/projects/" + encodeURIComponent(projectId) + "/revert-to-version",
      {
        method: "PUT",
        body: JSON.stringify({ pkgId, version, ...(branchId ? { branchId } : {}) }),
      },
    );
  }

  /** Latest published version on a branch, or null when the project was never published. */
  async getLatestPublishedVersion(
    projectId: string,
    branchId?: string,
  ): Promise<ProjectVersionMeta | null> {
    const pkg = await this.getProjectPkg(projectId);
    if (!pkg) return null;
    return latestByCreatedAt(await this.listPkgVersions(pkg.id, branchId));
  }

  /** WAB REST: GET /api/v1/projects/:projectId/revs/:revisionId (revision with data). */
  async getProjectRevisionById(projectId: string, revisionId: string): Promise<ProjectRev> {
    assertApiId(projectId, "PROJECT_ID");
    assertApiId(revisionId, "REVISION_ID");
    await this.ensureAuth();
    const res = await this.req<{
      rev: { id: string; revision: number; data: string };
      project: ApiProject;
      modelVersion?: number;
      hostlessDataVersion?: number;
    }>(`/api/v1/projects/${encodeURIComponent(projectId)}/revs/${encodeURIComponent(revisionId)}`);
    return this.toProjectRev(res);
  }

  /**
   * WAB REST: POST /api/v1/projects/:projectId/publish (requires team content
   * permission). `revisionNum` pins the exact revision being published, so a
   * concurrent Studio save can never be included implicitly. Omitting
   * `version` lets WAB compute the next semver from the actual diff.
   */
  async publishProject(
    projectId: string,
    body: {
      revisionNum: number;
      version?: string;
      tags?: string[];
      description?: string;
      hostLessPackage?: boolean;
      waitPrefill?: boolean;
    },
  ): Promise<PublishProjectApiResponse> {
    assertApiId(projectId, "PROJECT_ID");
    if (!Number.isInteger(body.revisionNum) || body.revisionNum < 1) {
      throw new Error("INVALID_PUBLISH_REVISION");
    }
    await this.ensureAuth();
    return this.req<PublishProjectApiResponse>(
      `/api/v1/projects/${encodeURIComponent(projectId)}/publish`,
      {
        method: "POST",
        body: JSON.stringify({
          projectId,
          revisionNum: body.revisionNum,
          ...(body.version ? { version: body.version } : {}),
          tags: body.tags ?? [],
          description: body.description ?? "",
          hostLessPackage: body.hostLessPackage ?? false,
          waitPrefill: body.waitPrefill ?? false,
        }),
      },
    );
  }

  private toProjectRev(res: {
    rev: { id: string; revision: number; data: string };
    project: ApiProject;
    modelVersion?: number;
    hostlessDataVersion?: number;
  }): ProjectRev {
    let bundle: BundleDoc;
    try {
      bundle = JSON.parse(res.rev.data) as BundleDoc;
    } catch {
      throw new Error("Plasmic: cannot parse revision bundle JSON");
    }
    if (!isObj(bundle.map)) {
      throw new Error("Plasmic: bundle has no map");
    }
    return {
      revision: res.rev.revision,
      revId: res.rev.id,
      bundle,
      project: res.project,
      modelVersion: res.modelVersion,
      hostlessDataVersion: res.hostlessDataVersion,
    };
  }

  async getProjectRev(
    projectId: string,
    branchId?: string,
  ): Promise<ProjectRev> {
    await this.ensureAuth();
    const spec = branchId ? `${projectId}@${branchId}` : projectId;
    const res = await this.req<{
      rev: { id: string; revision: number; data: string };
      project: ApiProject;
      modelVersion?: number;
      hostlessDataVersion?: number;
    }>(`/api/v1/projects/${encodeURIComponent(spec)}`);
    return this.toProjectRev(res);
  }

  /** Wszystkie wpisy z nazwą i typem (bazowo do listowania). */
  listEntries(bundle: BundleDoc): BundleEntry[] {
    return Object.entries(bundle.map)
      .filter(([, v]) => isObj(v) && "__type" in (v as object) && "name" in (v as object))
      .map(([iid, raw]) => ({
        iid,
        type: entryType(raw as Record<string, unknown>),
        name: entryName(raw as Record<string, unknown>, iid),
        raw: raw as Record<string, unknown>,
      }));
  }

  /** Strony = komponenty z pageMeta-obiektem; reszta z nazwą = komponenty. */
  listPages(bundle: BundleDoc): BundleEntry[] {
    return this.listEntries(bundle).filter(
      (e) => isObj(e.raw.pageMeta) && e.type.toLowerCase().includes("component"),
    );
  }

  listComponents(bundle: BundleDoc): BundleEntry[] {
    return this.listEntries(bundle).filter(
      (e) => !isObj(e.raw.pageMeta) && e.type.toLowerCase().includes("component"),
    );
  }

  listStyleTokens(bundle: BundleDoc): BundleEntry[] {
    return Object.entries(bundle.map)
      .filter(([, v]) => isObj(v) && entryType(v).toLowerCase().includes("token"))
      .map(([iid, raw]) => ({
        iid,
        type: entryType(raw),
        name: entryName(raw, iid),
        raw,
      }));
  }

  /**
   * Zapis inkrementalny (Etap 1): patch mapy + usuwane iids.
   * Serwer odrzuca niezgodny numer rewizji (ochrona przed konfliktami).
   */
  async saveIncremental(
    projectId: string,
    nextRevision: number,
    patch: {
      map?: Record<string, Record<string, unknown>>;
      toDeleteIids?: string[];
    },
    branchId?: string,
    meta?: {
      modelVersion?: number;
      hostlessDataVersion?: number;
      bundleVersion?: string;
      bundleRoot?: string;
      bundleDeps?: unknown[];
    },
  ): Promise<unknown> {
    await this.ensureAuth();
    const spec = branchId ? `${projectId}@${branchId}` : projectId;
    return this.req(
      `/api/v1/projects/${encodeURIComponent(spec)}/revisions/${nextRevision}`,
      {
        method: "POST",
        // Kształt jak Studio (bundleChanges/fastBundle): data to częściowy
        // Bundle {version, map} jako string; pełne wpisy w map.
        body: JSON.stringify({
          incremental: true,
          modelSchemaHash: MODEL_SCHEMA_HASH,
          modelVersion: meta?.modelVersion,
          hostlessDataVersion: meta?.hostlessDataVersion,
          data: JSON.stringify({
            version: meta?.bundleVersion,
            root: meta?.bundleRoot,
            deps: meta?.bundleDeps ?? [],
            map: patch.map ?? {},
          }),
          toDeleteIids: patch.toDeleteIids ?? [],
        }),
      },
    );
  }

  /**
   * Zapis pełnego bundle (non-incremental). Używane, gdy zmiana dotyka
   * struktury (np. nowa strona z Arena/tpl wygenerowana przez model WAB).
   * Serwer waliduje bundle (checkBundleFields/checkRefsInBundle).
   */
  async saveFull(
    projectId: string,
    nextRevision: number,
    bundle: BundleDoc,
    branchId?: string,
    meta?: { modelVersion?: number; hostlessDataVersion?: number },
  ): Promise<unknown> {
    await this.ensureAuth();
    const spec = branchId ? `${projectId}@${branchId}` : projectId;
    return this.req(
      `/api/v1/projects/${encodeURIComponent(spec)}/revisions/${nextRevision}`,
      {
        method: "POST",
        // Kształt jak Studio (SharedApi.saveProjectRevChanges): bundle jako STRING w polu data.
        body: JSON.stringify({
          modelSchemaHash: MODEL_SCHEMA_HASH,
          modelVersion: meta?.modelVersion,
          hostlessDataVersion: meta?.hostlessDataVersion,
          data: JSON.stringify(bundle),
        }),
      },
    );
  }

  /**
   * Read-modify-write z ponownym odczytem (Etap 1: resolution + re-read).
   * mutate dostaje świeży bundle i zwraca patch albo null (brak zmian).
   */
  async mutate(
    projectId: string,
    branchId: string | undefined,
    mutate: (bundle: BundleDoc) =>
      | { map?: Record<string, Record<string, unknown>>; toDeleteIids?: string[] }
      | null
      | Promise<{ map?: Record<string, Record<string, unknown>>; toDeleteIids?: string[] } | null>,
    opts?: { dryRun?: boolean; saveMode?: "incremental" | "full" },
  ): Promise<{ revision: number; dryRun: boolean; changed: string[] }> {
    const rev = await this.getProjectRev(projectId, branchId);
    const patch = await mutate(rev.bundle);
    const changed = [
      ...Object.keys(patch?.map ?? {}),
      ...(patch?.toDeleteIids ?? []).map((i) => `-${i}`),
    ];
    if (!patch || changed.length === 0) {
      return { revision: rev.revision, dryRun: true, changed: [] };
    }
    if (opts?.dryRun) {
      return { revision: rev.revision, dryRun: true, changed };
    }
    const intendedRevision = rev.revision + 1;
    if (opts?.saveMode === "full") {
      // WAB validates a complete reference graph for structural changes.
      // Sending only new Component/Arena entries as an incremental patch
      // can trigger UnknownReferencesError (412) on existing Site refs.
      const map = { ...rev.bundle.map, ...(patch.map ?? {}) };
      for (const iid of patch.toDeleteIids ?? []) delete map[iid];
      await this.saveFull(projectId, intendedRevision, { ...rev.bundle, map }, branchId, {
        modelVersion: rev.modelVersion,
        hostlessDataVersion: rev.hostlessDataVersion,
      });
    } else {
      await this.saveIncremental(projectId, intendedRevision, patch, branchId, {
        modelVersion: rev.modelVersion,
        hostlessDataVersion: rev.hostlessDataVersion,
        bundleVersion: (rev.bundle as Record<string, unknown>).version as string | undefined,
        bundleRoot: (rev.bundle as Record<string, unknown>).root as string | undefined,
        bundleDeps: (rev.bundle as Record<string, unknown>).deps as unknown[] | undefined,
      });
    }
    const after = await this.getProjectRev(projectId, branchId);
    const missingWrites = Object.entries(patch.map ?? {}).filter(([id, expected]) => {
      const actual = after.bundle.map[id];
      return !actual || Object.entries(expected).some(([field, value]) =>
        !isDeepStrictEqual(actual[field], value),
      );
    }).map(([id]) => id);
    const failedDeletes = (patch.toDeleteIids ?? []).filter((id) => !!after.bundle.map[id]);
    if (after.revision < intendedRevision || missingWrites.length || failedDeletes.length) {
      throw new Error(
        `WRITE_READBACK_UNVERIFIED (may have committed): expected revision ${intendedRevision}, got ${after.revision}; missing=${missingWrites.join(",")}; notDeleted=${failedDeletes.join(",")}. Inspect before retrying.`,
      );
    }
    return { revision: after.revision, dryRun: false, changed };
  }
}
