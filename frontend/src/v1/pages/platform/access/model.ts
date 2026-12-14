import type { Group, GroupMember } from "@v1/services/groups";
import type { Invitation } from "@v1/services/invitations";
import type { Member } from "@v1/services/members";
import { nameFromEmail } from "./seams/sharePattern";

/*
 * The Members list as pure data: members and pending invitations in one
 * list, who belongs to which group, and the words of the banners. No React.
 */

export type MemberStatus = "active" | "invited" | "expired";

type RowBase = Readonly<{
  /** Unique across both kinds. */
  key: string;
  email: string;
  /** The e-mail's local part: the backend sends no person's name. */
  name: string;
  status: MemberStatus;
}>;

/** Someone who has joined. */
export type JoinedRow = RowBase &
  Readonly<{
    kind: "member";
    /** The user id, as `users/` sends it. */
    id: string;
    role: string;
    isAdmin: boolean;
    groups: readonly Group[];
  }>;

/** An invitation not accepted yet. */
export type InvitedRow = RowBase &
  Readonly<{
    kind: "invitation";
    /** The invitation's id. */
    id: string;
    sentAt: string;
    expiresAt: string;
  }>;

export type MemberRow = JoinedRow | InvitedRow;

/** The facet value for members in no group. */
export const NO_GROUP = "none";

/** user id → the groups they are in, from each group's member list. */
export function groupsByUser(
  groups: readonly Group[],
  membersOf: ReadonlyMap<number, readonly GroupMember[]>,
): ReadonlyMap<string, readonly Group[]> {
  const map = new Map<string, Group[]>();
  for (const group of groups) {
    for (const member of membersOf.get(group.id) ?? []) {
      const list = map.get(member.userId) ?? [];
      list.push(group);
      map.set(member.userId, list);
    }
  }
  return map;
}

const isExpired = (invitation: Invitation, now: number): boolean => {
  const at = Date.parse(invitation.expiresAt);
  return !Number.isNaN(at) && at <= now;
};

/**
 * Members (service accounts left out: they are platform API keys, not
 * people), then invitations, oldest first. An invitation to someone who has
 * since joined is dropped.
 */
export function buildRows(
  members: readonly Member[],
  invitations: readonly Invitation[],
  groupsOf: ReadonlyMap<string, readonly Group[]>,
  now: number,
): readonly MemberRow[] {
  const people = members.filter((m) => !m.is_service_account);
  const joined = new Set(people.map((m) => m.email.toLowerCase()));
  const memberRows = people.map<JoinedRow>((m) => ({
    kind: "member",
    key: `user:${m.id}`,
    id: m.id,
    email: m.email,
    name: nameFromEmail(m.email),
    role: m.role,
    isAdmin: m.is_admin,
    groups: groupsOf.get(m.id) ?? [],
    status: "active",
  }));
  const invitedRows = invitations
    .filter((i) => !joined.has(i.email.toLowerCase()))
    .sort((a, b) => Date.parse(a.createdAt) - Date.parse(b.createdAt))
    .map<InvitedRow>((i) => ({
      kind: "invitation",
      key: `invite:${i.id}`,
      id: i.id,
      email: i.email,
      name: nameFromEmail(i.email),
      sentAt: i.createdAt,
      expiresAt: i.expiresAt,
      status: isExpired(i, now) ? "expired" : "invited",
    }));
  return [...memberRows, ...invitedRows];
}

export type RowFilters = Readonly<{
  search: string;
  /** Role names; empty is every role. */
  roles: readonly string[];
  /** Group ids as strings, or NO_GROUP; empty is any group. */
  groups: readonly string[];
  /** Empty is every status. */
  statuses: readonly ("active" | "invited")[];
}>;

/** Search looks at name and e-mail; a role or group filter leaves invitations out, as they have neither. */
export function filterRows(
  rows: readonly MemberRow[],
  { search, roles, groups, statuses }: RowFilters,
): readonly MemberRow[] {
  const needle = search.trim().toLowerCase();
  return rows.filter((row) => {
    if (
      needle !== "" &&
      !row.email.toLowerCase().includes(needle) &&
      !row.name.toLowerCase().includes(needle)
    ) {
      return false;
    }
    if (statuses.length > 0) {
      const status = row.status === "active" ? "active" : "invited";
      if (!statuses.includes(status)) {
        return false;
      }
    }
    if (
      roles.length > 0 &&
      (row.kind !== "member" || !roles.includes(row.role))
    ) {
      return false;
    }
    if (groups.length > 0) {
      if (row.kind !== "member") {
        return false;
      }
      const ids = row.groups.map((g) => String(g.id));
      const inNone = ids.length === 0 && groups.includes(NO_GROUP);
      if (!inNone && !ids.some((id) => groups.includes(id))) {
        return false;
      }
    }
    return true;
  });
}

const DAY = 24 * 60 * 60 * 1000;
const HOUR = 60 * 60 * 1000;
const MINUTE = 60 * 1000;

const plural = (n: number, word: string): string =>
  `${n} ${word}${n === 1 ? "" : "s"}`;

/** "21 days", "5 hours", "3 minutes", "moments" since `iso`. */
export function age(iso: string, now: number): string {
  const ms = Math.max(0, now - Date.parse(iso));
  if (ms >= DAY) {
    return plural(Math.floor(ms / DAY), "day");
  }
  if (ms >= HOUR) {
    return plural(Math.floor(ms / HOUR), "hour");
  }
  if (ms >= MINUTE) {
    return plural(Math.floor(ms / MINUTE), "minute");
  }
  return "moments";
}

/** "sent 21 days ago", "sent moments ago". */
export const sentText = (iso: string, now: number): string =>
  `sent ${age(iso, now)} ago`;

/** "Invited · 2 days", or "Link expired". */
export function statusText(row: MemberRow, now: number): string {
  if (row.kind === "member") {
    return "Active";
  }
  return row.status === "expired"
    ? "Link expired"
    : `Invited · ${age(row.sentAt, now)}`;
}

const DATE = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
});

/** "4 Apr 2026"; "—" for a time that does not parse. */
export function formatDate(iso: string): string {
  const at = Date.parse(iso);
  return Number.isNaN(at) ? "—" : DATE.format(at);
}

/** The Members banner (P04): admins, members outside every group, and invitations waiting. */
export function membersBanner(
  rows: readonly MemberRow[],
  now: number,
): Readonly<{ title: string; detail: string }> {
  const joined = rows.filter((r): r is JoinedRow => r.kind === "member");
  const invited = rows.filter((r): r is InvitedRow => r.kind === "invitation");
  const admins = joined.filter((r) => r.isAdmin).length;
  const ungrouped = joined.filter((r) => r.groups.length === 0).length;
  const title = `${admins} of ${plural(joined.length, "member")} ${admins === 1 ? "is an admin" : "are admins"}`;
  const parts = [
    `${plural(ungrouped, "member")} ${ungrouped === 1 ? "belongs" : "belong"} to no group`,
  ];
  if (invited.length > 0) {
    const oldest = age(invited[0].sentAt, now);
    parts.push(
      invited.length === 1
        ? `1 invitation has been pending for ${oldest}`
        : `${invited.length} invitations pending, the oldest for ${oldest}`,
    );
  }
  return { title, detail: parts.join(" · ") };
}

/** The banner over the invitations alone (P08). */
export function invitationsBanner(
  rows: readonly MemberRow[],
): Readonly<{ title: string; detail: string }> {
  const invited = rows.filter((r): r is InvitedRow => r.kind === "invitation");
  const expired = invited.filter((r) => r.status === "expired").length;
  const title =
    invited.length === 1
      ? "1 invitation is still unanswered"
      : `${invited.length} invitations are still unanswered`;
  let detail = "Each one shows as Invited until its link is used.";
  if (expired === 1) {
    detail =
      invited.length === 1
        ? "Its link has expired, so it can no longer be used."
        : "One link has expired, so that one can no longer be used.";
  } else if (expired > 1) {
    detail = `${expired} links have expired, so those can no longer be used.`;
  }
  return { title, detail };
}

/** The Groups banner (P09). */
export function groupsBanner(rows: readonly MemberRow[]): string {
  const joined = rows.filter((r): r is JoinedRow => r.kind === "member");
  const ungrouped = joined.filter((r) => r.groups.length === 0).length;
  return `${ungrouped} of ${plural(joined.length, "member")} ${ungrouped === 1 ? "belongs" : "belong"} to no group`;
}

// A pragmatic address check; the identity provider has the last word.
const EMAIL = /^[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+$/;

export const isEmail = (text: string): boolean => EMAIL.test(text.trim());

/** Typed or pasted text split on commas, semicolons, spaces and new lines, without blanks. */
export function splitEmails(text: string): readonly string[] {
  return text
    .split(/[\s,;]+/)
    .map((part) => part.trim())
    .filter(Boolean);
}

export { plural };
