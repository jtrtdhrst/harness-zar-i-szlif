/**
 * Exact project/page ancestry helpers.
 *
 * A native element is considered page-owned only when it is reachable from the
 * tplTree of at least one Component that carries a pageMeta (a Page) within
 * the same bundle. Bundles without any page root disable the check so legacy
 * component-level fixtures keep working; once a page root exists, foreign or
 * unreachable elements are rejected before any save.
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
  "WRONG_PAGE_OR_FOREIGN_ELEMENT: target is not reachable from any native Page in this project " +
  "(FOREIGN_ELEMENT/UNREACHABLE_ELEMENT/ELEMENT_NOT_IN_PAGE/NOT_PAGE_ELEMENT/PAGE_ANCESTRY/PAGE_OWNERSHIP)";

export function collectPageRoots(map: Record<string, unknown>): string[] {
  const roots: string[] = [];
  for (const entry of Object.values(map)) {
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) continue;
    const e = entry as Entry;
    if (e.__type !== "Component" || !e.pageMeta) continue;
    const root = refId(e.tplTree);
    if (root && map[root]) roots.push(root);
  }
  return roots;
}

export function collectPageElementIds(map: Record<string, unknown>): Set<string> {
  const result = new Set<string>();
  const roots = collectPageRoots(map);
  const walk = (iid: string, visited: Set<string>) => {
    if (visited.has(iid)) return;
    visited.add(iid);
    if (!map[iid]) return;
    result.add(iid);
    const entry = map[iid];
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) return;
    const children = (entry as Entry).children;
    if (Array.isArray(children)) {
      for (const child of children) {
        const cid = refId(child);
        if (cid) walk(cid, visited);
      }
    }
    // Some roots store their subtree under tplTree; follow it once.
    const tplTree = refId((entry as Entry).tplTree);
    if (tplTree && tplTree !== iid) walk(tplTree, visited);
  };
  for (const root of roots) walk(root, new Set());
  return result;
}

export function hasPageRoots(map: Record<string, unknown>): boolean {
  return collectPageRoots(map).length > 0;
}

export function assertPageAncestry(map: Record<string, unknown>, targetId: string): void {
  const pageElements = collectPageElementIds(map);
  if (pageElements.size === 0) return;
  const entry = map[targetId];
  const type = entry && typeof entry === "object" && !Array.isArray(entry)
    ? (entry as Record<string, unknown>).__type : undefined;
  // Page ancestry applies to native elements (TplTag/TplComponent), not to
  // component/token entries, which are validated by their own operations.
  if (type !== "TplTag" && type !== "TplComponent") return;
  if (!pageElements.has(targetId)) {
    throw new Error(FOREIGN_ELEMENT_ERROR);
  }
}