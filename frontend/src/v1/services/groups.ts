import { queryOptions } from "@tanstack/react-query";
import { currentOrganizationId } from "./context";
import { http, orgPath, type RequestOptions } from "./http";

/*
 * The organisation's groups: list, create, edit, delete, their members and
 * what is shared with them. Any member reads; writes and `resources/` are
 * admin-only on the backend (IsOrgAdminForWrite).
 */

/** A group, from `GET groups/`. */
export type Group = Readonly<{
  id: number;
  name: string;
  description: string;
  /** The creator's user id as a string; null when they have left. */
  createdBy: string | null;
  memberCount: number;
  /** ISO time. */
  createdAt: string;
}>;

/** A person in a group, from `GET groups/{id}/members/`. */
export type GroupMember = Readonly<{
  /** The user's numeric id as a string, as `users/` sends it. */
  userId: string;
  email: string;
  isServiceAccount: boolean;
}>;

/** The resource kinds the backend shares with groups (`SHAREABLE_RESOURCES`). */
export type GroupResourceKind =
  | "workflow"
  | "pipeline"
  | "api_deployment"
  | "connector_instance"
  | "adapter_instance"
  | "custom_tool"
  | "agentic_project"
  | "lookup";

/** A resource shared with a group, from `GET groups/{id}/resources/`. */
export type GroupResource = Readonly<{
  /** A kind this build does not know stays as sent. */
  kind: GroupResourceKind | (string & {});
  id: string;
  name: string;
}>;

export type GroupInput = Readonly<{ name: string; description: string }>;

type RawGroup = Readonly<{
  id: number;
  name: string;
  description?: string | null;
  created_by?: number | string | null;
  member_count?: number;
  created_at: string;
}>;

type RawGroupMember = Readonly<{
  user_id: number;
  email: string;
  is_service_account?: boolean;
}>;

type RawGroupResource = Readonly<{
  resource_type: string;
  resource_id: string;
  name: string;
}>;

const seg = (id: number): string => encodeURIComponent(String(id));

function toGroup(raw: RawGroup): Group {
  return {
    id: raw.id,
    name: raw.name,
    description: raw.description ?? "",
    createdBy:
      raw.created_by === null || raw.created_by === undefined
        ? null
        : String(raw.created_by),
    memberCount: raw.member_count ?? 0,
    createdAt: raw.created_at,
  };
}

function asList<T>(data: unknown, what: string): readonly T[] {
  if (!Array.isArray(data)) {
    throw new TypeError(`${what} reply was not a list`);
  }
  return data as readonly T[];
}

/** `GET groups/`. */
export async function listGroups({
  signal,
  org,
}: RequestOptions = {}): Promise<readonly Group[]> {
  const { data } = await http.get<unknown>(orgPath("/groups/", org), {
    signal,
  });
  return asList<RawGroup>(data, "Groups").map(toGroup);
}

/** `POST groups/`. The 201 carries no id: find the group by name in a fresh list. */
export async function createGroup(
  input: GroupInput,
  { signal, org }: RequestOptions = {},
): Promise<void> {
  await http.post(orgPath("/groups/", org), input, { signal });
}

/** `PATCH groups/{id}/`. */
export async function updateGroup(
  id: number,
  input: GroupInput,
  { signal, org }: RequestOptions = {},
): Promise<void> {
  await http.patch(orgPath(`/groups/${seg(id)}/`, org), input, { signal });
}

/** `DELETE groups/{id}/`. */
export async function deleteGroup(
  id: number,
  { signal, org }: RequestOptions = {},
): Promise<void> {
  await http.delete(orgPath(`/groups/${seg(id)}/`, org), { signal });
}

/** `GET groups/{id}/members/`. */
export async function listGroupMembers(
  id: number,
  { signal, org }: RequestOptions = {},
): Promise<readonly GroupMember[]> {
  const { data } = await http.get<unknown>(
    orgPath(`/groups/${seg(id)}/members/`, org),
    { signal },
  );
  return asList<RawGroupMember>(data, "Group members").map((m) => ({
    userId: String(m.user_id),
    email: m.email,
    isServiceAccount: m.is_service_account === true,
  }));
}

/** `POST groups/{id}/members/` with every id at once. */
export async function addGroupMembers(
  id: number,
  userIds: readonly string[],
  { signal, org }: RequestOptions = {},
): Promise<void> {
  await http.post(
    orgPath(`/groups/${seg(id)}/members/`, org),
    { user_ids: userIds.map(Number) },
    { signal },
  );
}

/** `DELETE groups/{id}/members/{userId}/`. */
export async function removeGroupMember(
  id: number,
  userId: string,
  { signal, org }: RequestOptions = {},
): Promise<void> {
  await http.delete(
    orgPath(`/groups/${seg(id)}/members/${encodeURIComponent(userId)}/`, org),
    { signal },
  );
}

/** `GET groups/{id}/resources/`: admins only. */
export async function listGroupResources(
  id: number,
  { signal, org }: RequestOptions = {},
): Promise<readonly GroupResource[]> {
  const { data } = await http.get<unknown>(
    orgPath(`/groups/${seg(id)}/resources/`, org),
    { signal },
  );
  return asList<RawGroupResource>(data, "Group resources").map((r) => ({
    kind: r.resource_type,
    id: r.resource_id,
    name: r.name,
  }));
}

/** Query keys: `[org, "groups", "list" | "members" | "resources", id?]`. */
export const groupKeys = {
  all: () => [currentOrganizationId(), "groups"] as const,
  list: () => [...groupKeys.all(), "list"] as const,
  members: (id: number) => [...groupKeys.all(), "members", id] as const,
  resources: (id: number) => [...groupKeys.all(), "resources", id] as const,
};

export const groupQueries = {
  list: () =>
    queryOptions({
      queryKey: groupKeys.list(),
      queryFn: ({ queryKey: [org], signal }) => listGroups({ signal, org }),
    }),
  members: (id: number) =>
    queryOptions({
      queryKey: groupKeys.members(id),
      queryFn: ({ queryKey: [org], signal }) =>
        listGroupMembers(id, { signal, org }),
    }),
  resources: (id: number) =>
    queryOptions({
      queryKey: groupKeys.resources(id),
      queryFn: ({ queryKey: [org], signal }) =>
        listGroupResources(id, { signal, org }),
    }),
};
