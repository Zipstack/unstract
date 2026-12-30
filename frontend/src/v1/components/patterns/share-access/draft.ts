import type {
  AccessUser,
  OrgGroup,
  OrgMember,
  ShareAccess,
  ShareUpdate,
} from "@v1/services/sharing";

/*
 * The share dialog's staged state and what Apply sends. Nothing reaches the
 * backend until Apply, so Cancel throws the draft away.
 */

export type ShareDraft = Readonly<{
  owners: readonly string[];
  viewers: readonly string[];
  groups: readonly number[];
  sharedToOrg: boolean;
}>;

/** A picker value: `user:<id>` or `group:<id>`, so people and groups share one list. */
export type PrincipalValue = `user:${string}` | `group:${number}`;

export const userValue = (id: string): PrincipalValue => `user:${id}`;
export const groupValue = (id: number): PrincipalValue => `group:${id}`;

export function parsePrincipal(
  value: string,
): Readonly<
  { kind: "user"; id: string } | { kind: "group"; id: number }
> | null {
  const user = /^user:(.+)$/.exec(value);
  if (user) {
    return { kind: "user", id: user[1] };
  }
  const group = /^group:(\d+)$/.exec(value);
  return group ? { kind: "group", id: Number(group[1]) } : null;
}

const ids = (users: readonly AccessUser[]): string[] => users.map((u) => u.id);

export function draftFrom(access: ShareAccess): ShareDraft {
  const owners = ids(access.owners);
  return {
    owners,
    // An id on both lists is an owner: the backend never keeps both rows.
    viewers: ids(access.sharedUsers).filter((id) => !owners.includes(id)),
    groups: access.sharedGroups.map((g) => g.id),
    sharedToOrg: access.sharedToOrg,
  };
}

const without = <T>(list: readonly T[], item: T): T[] =>
  list.filter((entry) => entry !== item);

/** Adds picked people as viewers and picked groups; anyone already listed is left as is. */
export function addPrincipals(
  draft: ShareDraft,
  values: readonly string[],
): ShareDraft {
  const viewers = [...draft.viewers];
  const groups = [...draft.groups];
  for (const value of values) {
    const principal = parsePrincipal(value);
    if (principal?.kind === "user") {
      const listed =
        draft.owners.includes(principal.id) || viewers.includes(principal.id);
      if (!listed) {
        viewers.push(principal.id);
      }
    } else if (principal?.kind === "group" && !groups.includes(principal.id)) {
      groups.push(principal.id);
    }
  }
  return { ...draft, viewers, groups };
}

export const removeViewer = (draft: ShareDraft, id: string): ShareDraft => ({
  ...draft,
  viewers: without(draft.viewers, id),
});

export const removeGroup = (draft: ShareDraft, id: number): ShareDraft => ({
  ...draft,
  groups: without(draft.groups, id),
});

export const promoteToOwner = (draft: ShareDraft, id: string): ShareDraft => ({
  ...draft,
  viewers: without(draft.viewers, id),
  owners: draft.owners.includes(id) ? draft.owners : [...draft.owners, id],
});

export const removeOwner = (draft: ShareDraft, id: string): ShareDraft => ({
  ...draft,
  owners: without(draft.owners, id),
});

export const setOrgShare = (draft: ShareDraft, on: boolean): ShareDraft => ({
  ...draft,
  sharedToOrg: on,
});

/**
 * The last-owner guard: an owner may lose ownership only while another owner
 * who is still in the organisation remains, as the backend requires.
 */
export function canDropOwner(
  draft: ShareDraft,
  id: string,
  memberIds: ReadonlySet<string>,
): boolean {
  return draft.owners.some((owner) => owner !== id && memberIds.has(owner));
}

export type ApplyStep = Readonly<
  | { kind: "addOwner"; userId: string }
  | { kind: "removeOwner"; userId: string }
  | { kind: "share"; update: ShareUpdate }
>;

const sameSet = <T>(a: readonly T[], b: readonly T[]): boolean =>
  a.length === b.length && a.every((item) => b.includes(item));

/**
 * The calls Apply makes, in order: new owners first (the backend refuses to
 * remove the last owner, and promotes a viewer in place), then other owners
 * removed, then the share, then the caller's own removal, after which they
 * may no longer be able to retry. An admin added at Can use is left out:
 * admins already see everything, and the share would e-mail them.
 */
export function planChanges(
  access: ShareAccess,
  draft: ShareDraft,
  selfId: string,
  adminIds: ReadonlySet<string> = new Set(),
): readonly ApplyStep[] {
  const before = draftFrom(access);
  const viewers = draft.viewers.filter(
    (id) => before.viewers.includes(id) || !adminIds.has(id),
  );
  const added = draft.owners.filter((id) => !before.owners.includes(id));
  const dropped = before.owners.filter((id) => !draft.owners.includes(id));
  const update: {
    sharedUsers?: readonly string[];
    sharedGroups?: readonly number[];
    sharedToOrg?: boolean;
  } = {};
  if (!sameSet(before.viewers, viewers)) {
    update.sharedUsers = viewers;
  }
  if (!sameSet(before.groups, draft.groups)) {
    update.sharedGroups = draft.groups;
  }
  if (before.sharedToOrg !== draft.sharedToOrg) {
    update.sharedToOrg = draft.sharedToOrg;
  }
  return [
    ...added.map((userId) => ({ kind: "addOwner" as const, userId })),
    ...dropped
      .filter((id) => id !== selfId)
      .map((userId) => ({ kind: "removeOwner" as const, userId })),
    ...(Object.keys(update).length > 0
      ? [{ kind: "share" as const, update }]
      : []),
    ...dropped
      .filter((id) => id === selfId)
      .map((userId) => ({ kind: "removeOwner" as const, userId })),
  ];
}

export type AccessRole = "owner" | "co-owner" | "viewer" | "group";

export type AccessRow = Readonly<{
  key: string;
  role: AccessRole;
  /** A user id, or a group id as a string. */
  id: string;
  name: string;
  /** A person's e-mail when known; null for a group. */
  email: string | null;
  detail: string;
  isSelf: boolean;
}>;

export const ADMIN_VIEWER_HINT =
  "Admins already have access. Make them a co-owner to give ownership.";

export const ROLE_LABELS: Readonly<Record<AccessRole, string>> = {
  owner: "Owner",
  "co-owner": "Co-owner",
  viewer: "Can use",
  group: "Can use",
};

/** "ada" from "ada@example.com": the backend sends no person's name. */
export const nameFromEmail = (email: string): string =>
  email.includes("@") ? email.slice(0, email.indexOf("@")) : email;

export const memberCountText = (count: number): string =>
  count === 1 ? "1 member" : `${count} members`;

type RowSources = Readonly<{
  access: ShareAccess;
  members: readonly OrgMember[];
  groups: readonly OrgGroup[];
  selfId: string;
}>;

/**
 * The SHARED WITH list: the creator, co-owners, then (unless the whole
 * organisation has it) people and groups.
 */
export function accessRows(
  draft: ShareDraft,
  { access, members, groups, selfId }: RowSources,
): readonly AccessRow[] {
  const memberById = new Map(members.map((m) => [m.id, m]));
  const known = new Map(
    [...access.owners, ...access.sharedUsers].map((u) => [u.id, u.email]),
  );
  const savedViewers = new Set(access.sharedUsers.map((u) => u.id));
  const person = (id: string, role: AccessRole): AccessRow => {
    const email = memberById.get(id)?.email ?? known.get(id) ?? null;
    // The row planChanges leaves out.
    const unsavedAdmin =
      role === "viewer" &&
      !savedViewers.has(id) &&
      memberById.get(id)?.isAdmin === true;
    let detail = email ?? "";
    if (unsavedAdmin) {
      detail = ADMIN_VIEWER_HINT;
    } else if (!email || !memberById.has(id)) {
      // A departed owner keeps an e-mail on the owner row, so membership decides.
      detail = "No longer in the organisation";
    }
    return {
      key: `user:${id}`,
      role,
      id,
      name: email ? nameFromEmail(email) : `User ${id}`,
      email,
      detail,
      isSelf: id === selfId,
    };
  };
  const owners = [...draft.owners].sort(
    (a, b) => Number(b === access.createdBy) - Number(a === access.createdBy),
  );
  const rows = owners.map((id) =>
    person(id, id === access.createdBy ? "owner" : "co-owner"),
  );
  if (draft.sharedToOrg) {
    return rows;
  }
  const groupById = new Map(groups.map((g) => [g.id, g]));
  const sharedGroupNames = new Map(
    access.sharedGroups.map((g) => [g.id, g.name]),
  );
  return [
    ...rows,
    ...draft.viewers.map((id) => person(id, "viewer")),
    ...draft.groups.map((id): AccessRow => {
      const group = groupById.get(id);
      return {
        key: `group:${id}`,
        role: "group",
        id: String(id),
        name: group?.name ?? sharedGroupNames.get(id) ?? `Group ${id}`,
        email: null,
        detail: group ? memberCountText(group.memberCount) : "Group",
        isSelf: false,
      };
    }),
  ];
}
