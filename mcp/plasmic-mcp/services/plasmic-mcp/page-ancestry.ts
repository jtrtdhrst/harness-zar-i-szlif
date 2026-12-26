/**
 * Exact project/page ancestry helpers.
 *
 * Validates that a write target belongs to the intended selected Page, or to a
 * reusable Component when no page ownership applies. Foreign/unreachable
 * elements are rejected before save when the bundle has page roots.
 */
type Entry = Record<string, unknown>;

const refId = (value: unknown): string | undefined => {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    const v = (value as { __ref?: unknown }).__ref;
    if (typeof v === "string") return v;
  }
  if (typeof value === "string") return value;
  return undefined;
};

export const FOREIGN_ELEMENT_ERROR =
  "WRONG_PAGE_OR_FOREIGN_ELEMENT: target is not reachable from the selected native Page in this project " +
  "(FOREIGN_ELEMENT/UNREACHABLE_ELEMENT/ELEMENT_NOT_IN_PAGE/NOT_PAGE_ELEMENT/PAGE_ANCESTRY/PAGE_OWNERSHIP)";

function walkReachableIds(map: Record<string, unknown>, rootIid: string): Set<string> {
  const result = new Set<string>();
  const stack = [rootIid];
  const push = (v: unknown) => {
    if (Array.isArray(v)) { for (const item of v) push(item); return; }
    if (v && typeof v === "object") {
      const r = (v as { __ref?: unknown }).__ref;
      if (typeof r === "string") { if (!result.has(r)) stack.push(r); return; }
      for (const inner of Object.values(v as Entry)) push(inner);
    }
  };
  while (stack.length > 0) {
    const iid = stack.pop()!;
    if (result.has(iid)) continue;
    const entry = map[iid];
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) continue;
    result.add(iid);
    for (const value of Object.values(entry as Entry)) push(value);
  }
  return result;
}

export function collectPageRoots(map: Record<string, unknown>): Array<{ pageId: string; rootIid: string }> {
  const roots: Array<{ pageId: string; rootIid: string }> = [];
  for (const [iid, entry] of Object.entries(map)) {
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) continue;
    const e = entry as Entry;
    if (e.__type !== "Component" || !e.pageMeta) continue;
    const root = refId(e.tplTree);
    if (root && map[root]) roots.push({ pageId: iid, rootIid: root });
  }
  return roots;
}

export function collectComponentRoots(map: Record<string, unknown>): Array<{ componentId: string; rootIid: string; isPage: boolean }> {
  const roots: Array<{ componentId: string; rootIid: string; isPage: boolean }> = [];
  for (const [iid, entry] of Object.entries(map)) {
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) continue;
    const e = entry as Entry;
    if (e.__type !== "Component") continue;
    const root = refId(e.tplTree);
    if (!root || !map[root]) continue;
    roots.push({ componentId: iid, rootIid: root, isPage: !!e.pageMeta });
  }
  return roots;
}

export function collectPageElementIds(map: Record<string, unknown>): Set<string> {
  const result = new Set<string>();
  for (const { rootIid } of collectPageRoots(map)) {
    for (const id of walkReachableIds(map, rootIid)) result.add(id);
  }
  return result;
}

export function hasPageRoots(map: Record<string, unknown>): boolean {
  return collectPageRoots(map).length > 0;
}

export function assertPageAncestry(
  map: Record<string, unknown>,
  targetId: string,
  opts?: { pageId?: string },
): void {
  const pageRoots = collectPageRoots(map);
  if (pageRoots.length === 0) return;

  const entry = map[targetId];
  const type = entry && typeof entry === "object" && !Array.isArray(entry)
    ? (entry as Record<string, unknown>).__type : undefined;
  // Native element/text nodes that can be targeted by write tools.
  const isTargetNode = type === "TplTag" || type === "TplComponent" || type === "RawText";
  if (!isTargetNode) return;

  // Explicit page selection: target must be reachable from that page's tree.
  if (opts?.pageId) {
    const selected = pageRoots.find((p) => p.pageId === opts.pageId);
    if (!selected) throw new Error(`WRONG_PAGE_OR_FOREIGN_ELEMENT: selected pageId "${opts.pageId}" not found`);
    const allowed = walkReachableIds(map, selected.rootIid);
    if (!allowed.has(targetId)) throw new Error(FOREIGN_ELEMENT_ERROR);
    return;
  }

  // No explicit page: allow targets owned by any page OR by any reusable
  // component. Reject only foreign/unreachable targets (not in any component
  // tree) so component-edit operations keep working in projects that also have
  // pages.
  for (const { rootIid } of collectComponentRoots(map)) {
    const allowed = walkReachableIds(map, rootIid);
    if (allowed.has(targetId)) return;
  }
  throw new Error(FOREIGN_ELEMENT_ERROR);
}
