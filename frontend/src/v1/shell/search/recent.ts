import type { SearchRoute } from "@v1/services/globalSearch";

/*
 * Recently opened (D-6): the last 8 results opened from the panel, per user
 * and organisation, in this browser's localStorage. Nothing else records
 * them and nothing leaves the browser. Sign-out clears them with the rest of
 * the user's storage (lib/browserStorage.ts keeps only UI preferences).
 */

export const RECENT_LIMIT = 8;

const PREFIX = "unstract.v1.search.recent.";

export type RecentItem = Readonly<{
  type: string;
  id: string;
  name: string;
  /** The type's label at the time it was opened, e.g. "Workflows". */
  label: string;
  route: SearchRoute;
}>;

export function recentKey(userId: string, orgId: string): string {
  return `${PREFIX}${userId}.${orgId}`;
}

function storage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function isRecent(value: unknown): value is RecentItem {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const item = value as Partial<RecentItem>;
  return (
    typeof item.type === "string" &&
    typeof item.id === "string" &&
    typeof item.name === "string" &&
    typeof item.label === "string" &&
    typeof item.route?.key === "string" &&
    typeof item.route.params === "object" &&
    item.route.params !== null
  );
}

/** Newest first; anything unreadable or malformed reads as nothing. */
export function readRecent(key: string): RecentItem[] {
  try {
    const parsed: unknown = JSON.parse(storage()?.getItem(key) ?? "[]");
    return Array.isArray(parsed)
      ? parsed.filter(isRecent).slice(0, RECENT_LIMIT)
      : [];
  } catch {
    return [];
  }
}

/** Puts `item` first, drops an older copy of it, keeps the newest 8. */
export function addRecent(key: string, item: RecentItem): RecentItem[] {
  const next = [
    item,
    ...readRecent(key).filter((r) => r.type !== item.type || r.id !== item.id),
  ].slice(0, RECENT_LIMIT);
  try {
    storage()?.setItem(key, JSON.stringify(next));
  } catch {
    // Full or refused: the list lasts for this page only.
  }
  return next;
}
