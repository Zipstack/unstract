import { queryOptions } from "@tanstack/react-query";
import { currentOrganizationId } from "./context";
import { http, orgPath, type RequestOptions } from "./http";

/*
 * Sharing: the organisation's people and groups, and each shareable resource's
 * access list, share, and co-owner endpoints. A resource is reached through a
 * `ShareAdapter`, so the share dialog never names a resource.
 */

/** A member of the organisation, from `GET users/`. */
export type OrgMember = Readonly<{
  /** The user's numeric id, as a string. */
  id: string;
  email: string;
  isAdmin: boolean;
  isServiceAccount: boolean;
}>;

/** A sharing group, from `GET groups/`. */
export type OrgGroup = Readonly<{
  id: number;
  name: string;
  memberCount: number;
}>;

/** A person on a resource's access list; `email` is missing where the backend sends only a username. */
export type AccessUser = Readonly<{ id: string; email: string | null }>;

/** Who can reach a resource, from its `users/` endpoint. */
export type ShareAccess = Readonly<{
  /** Every owner, the creator included. */
  owners: readonly AccessUser[];
  /** Direct viewers ("can use"), never an owner. */
  sharedUsers: readonly AccessUser[];
  sharedGroups: readonly Readonly<{ id: number; name: string }>[];
  sharedToOrg: boolean;
  /** The creator's id, which the dialog labels "Owner"; null when unknown. */
  createdBy: string | null;
}>;

/** A replace-style share update; an axis left out is not touched. */
export type ShareUpdate = Readonly<{
  sharedUsers?: readonly string[];
  sharedGroups?: readonly number[];
  sharedToOrg?: boolean;
}>;

/** The typed contract a shareable resource supplies. */
export type ShareAdapter = Readonly<{
  /** Names the resource in query keys, e.g. "adapter". */
  resource: string;
  getAccess: (id: string, options?: RequestOptions) => Promise<ShareAccess>;
  share: (
    id: string,
    update: ShareUpdate,
    options?: RequestOptions,
  ) => Promise<void>;
  addOwner: (
    id: string,
    userId: string,
    options?: RequestOptions,
  ) => Promise<void>;
  removeOwner: (
    id: string,
    userId: string,
    options?: RequestOptions,
  ) => Promise<void>;
}>;

/** One row of `GET users/` as sent. */
export type RawMember = Readonly<{
  id: string | number;
  email: string;
  is_admin?: boolean;
  is_service_account?: boolean;
}>;

/** One row of `GET groups/` as sent. */
export type RawGroup = Readonly<{
  id: number;
  name: string;
  member_count?: number;
}>;

export type RawUser = Readonly<{
  id: string | number;
  email?: string | null;
  username?: string | null;
}>;

/** The fields v1 reads from any resource's `users/` reply. */
export type RawAccess = Readonly<{
  shared_users?: readonly RawUser[] | null;
  shared_groups?: readonly Readonly<{ id: number; name: string }>[] | null;
  co_owners?: readonly RawUser[] | null;
  shared_to_org?: boolean | null;
  created_by?: RawUser | string | number | null;
  /** Pipelines send `created_by` as a username, and the e-mail here. */
  created_by_email?: string | null;
}>;

/** `GET /api/v1/unstract/<org>/users/`. */
export async function listOrgMembers({
  signal,
  org,
}: RequestOptions = {}): Promise<readonly OrgMember[]> {
  const { data } = await http.get<{ members?: readonly RawMember[] }>(
    orgPath("/users/", org),
    { signal },
  );
  if (!Array.isArray(data?.members)) {
    throw new TypeError("Members reply carried no members");
  }
  return data.members.map((member) => ({
    id: String(member.id),
    email: member.email,
    isAdmin: member.is_admin === true,
    isServiceAccount: member.is_service_account === true,
  }));
}

/** `GET /api/v1/unstract/<org>/groups/`. */
export async function listGroups({
  signal,
  org,
}: RequestOptions = {}): Promise<readonly OrgGroup[]> {
  const { data } = await http.get<readonly RawGroup[]>(
    orgPath("/groups/", org),
    { signal },
  );
  if (!Array.isArray(data)) {
    throw new TypeError("Groups reply was not a list");
  }
  return data.map((group) => ({
    id: group.id,
    name: group.name,
    memberCount: group.member_count ?? 0,
  }));
}

const toAccessUser = (user: RawUser): AccessUser => ({
  id: String(user.id),
  email: user.email ?? null,
});

function creatorId(createdBy: RawAccess["created_by"]): string | null {
  if (createdBy === null || createdBy === undefined) {
    return null;
  }
  return typeof createdBy === "object"
    ? String(createdBy.id)
    : String(createdBy);
}

/** Every resource's `users/` reply, read the same way. */
export function toShareAccess(raw: RawAccess): ShareAccess {
  const owners = (raw.co_owners ?? []).map(toAccessUser);
  const byEmail = raw.created_by_email
    ? owners.find((owner) => owner.email === raw.created_by_email)
    : undefined;
  return {
    owners,
    sharedUsers: (raw.shared_users ?? []).map(toAccessUser),
    sharedGroups: (raw.shared_groups ?? []).map(({ id, name }) => ({
      id,
      name,
    })),
    sharedToOrg: raw.shared_to_org === true,
    createdBy: byEmail ? byEmail.id : creatorId(raw.created_by),
  };
}

type AdapterPaths = Readonly<{
  resource: string;
  access: (id: string) => `/${string}`;
  share: (id: string) => `/${string}`;
  owners: (id: string) => `/${string}`;
}>;

const seg = encodeURIComponent;

/** A `ShareAdapter` over the backend's shared share and owner endpoints. */
function restShareAdapter(paths: AdapterPaths): ShareAdapter {
  return {
    resource: paths.resource,
    async getAccess(id, { signal, org } = {}) {
      const { data } = await http.get<RawAccess>(
        orgPath(paths.access(id), org),
        { signal },
      );
      return toShareAccess(data);
    },
    async share(id, update, { signal, org } = {}) {
      const body: Record<string, unknown> = {};
      if (update.sharedUsers !== undefined) {
        body.shared_users = update.sharedUsers.map(Number);
      }
      if (update.sharedGroups !== undefined) {
        body.shared_groups = update.sharedGroups;
      }
      if (update.sharedToOrg !== undefined) {
        body.shared_to_org = update.sharedToOrg;
      }
      await http.post(orgPath(paths.share(id), org), body, { signal });
    },
    async addOwner(id, userId, { signal, org } = {}) {
      await http.post(
        orgPath(paths.owners(id), org),
        { user_id: Number(userId) },
        { signal },
      );
    },
    async removeOwner(id, userId, { signal, org } = {}) {
      await http.delete(orgPath(`${paths.owners(id)}${seg(userId)}/`, org), {
        signal,
      });
    },
  };
}

/*
 * One adapter per shareable resource, with the paths v0 calls. Adapters,
 * connectors and Prompt Studio read their access list at
 * `<resource>/users/<id>/`; the rest at `<resource>/<id>/users/`.
 */
export const shareAdapters = {
  adapter: restShareAdapter({
    resource: "adapter",
    access: (id) => `/adapter/users/${seg(id)}/`,
    share: (id) => `/adapter/${seg(id)}/share/`,
    owners: (id) => `/adapter/${seg(id)}/owners/`,
  }),
  connector: restShareAdapter({
    resource: "connector",
    access: (id) => `/connector/users/${seg(id)}/`,
    share: (id) => `/connector/${seg(id)}/share/`,
    owners: (id) => `/connector/${seg(id)}/owners/`,
  }),
  promptStudio: restShareAdapter({
    resource: "prompt-studio",
    // The backend route has no trailing slash.
    access: (id) => `/prompt-studio/users/${seg(id)}`,
    share: (id) => `/prompt-studio/${seg(id)}/share/`,
    owners: (id) => `/prompt-studio/${seg(id)}/owners/`,
  }),
  workflow: restShareAdapter({
    resource: "workflow",
    access: (id) => `/workflow/${seg(id)}/users/`,
    share: (id) => `/workflow/${seg(id)}/share/`,
    owners: (id) => `/workflow/${seg(id)}/owners/`,
  }),
  pipeline: restShareAdapter({
    resource: "pipeline",
    access: (id) => `/pipeline/${seg(id)}/users/`,
    share: (id) => `/pipeline/${seg(id)}/share/`,
    owners: (id) => `/pipeline/${seg(id)}/owners/`,
  }),
  apiDeployment: restShareAdapter({
    resource: "api-deployment",
    access: (id) => `/api/deployment/${seg(id)}/users/`,
    share: (id) => `/api/deployment/${seg(id)}/share/`,
    owners: (id) => `/api/deployment/${seg(id)}/owners/`,
  }),
} as const satisfies Record<string, ShareAdapter>;

/** Query keys: `[org, "sharing", "members" | "groups" | "access", …]`. */
export const sharingKeys = {
  all: () => [currentOrganizationId(), "sharing"] as const,
  members: () => [...sharingKeys.all(), "members"] as const,
  groups: () => [...sharingKeys.all(), "groups"] as const,
  access: (resource: string, id: string) =>
    [...sharingKeys.all(), "access", resource, id] as const,
};

export const sharingQueries = {
  members: () =>
    queryOptions({
      queryKey: sharingKeys.members(),
      queryFn: ({ queryKey: [org], signal }) => listOrgMembers({ signal, org }),
    }),
  groups: () =>
    queryOptions({
      queryKey: sharingKeys.groups(),
      queryFn: ({ queryKey: [org], signal }) => listGroups({ signal, org }),
    }),
  access: (adapter: ShareAdapter, id: string) =>
    queryOptions({
      queryKey: sharingKeys.access(adapter.resource, id),
      queryFn: ({ queryKey: [org], signal }) =>
        adapter.getAccess(id, { signal, org }),
    }),
};
