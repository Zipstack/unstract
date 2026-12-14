import { queryOptions } from "@tanstack/react-query";
import { currentOrganizationId } from "./context";
import { http, orgPath, type RequestOptions } from "./http";

/* Invitations not yet accepted. OSS has none: its auth service does not implement them. */

/** A pending invitation, from `GET invitation/`. The backend sends no role. */
export type Invitation = Readonly<{
  id: string;
  email: string;
  /** ISO time. */
  createdAt: string;
  /** ISO time; after it the link no longer works. */
  expiresAt: string;
}>;

type RawInvitation = Readonly<{
  id: string;
  email: string;
  created_at: string;
  expires_at: string;
}>;

/** `GET invitation/`. */
export async function listInvitations({
  signal,
  org,
}: RequestOptions = {}): Promise<readonly Invitation[]> {
  const { data } = await http.get<{ members?: unknown }>(
    orgPath("/invitation/", org),
    { signal },
  );
  if (!Array.isArray(data?.members)) {
    throw new TypeError("Invitations reply carried no invitations");
  }
  return (data.members as readonly RawInvitation[]).map((i) => ({
    id: i.id,
    email: i.email,
    createdAt: i.created_at,
    expiresAt: i.expires_at,
  }));
}

/** `DELETE invitation/{id}/`: withdraws it, so the link stops working. */
export async function revokeInvitation(
  id: string,
  { signal, org }: RequestOptions = {},
): Promise<void> {
  await http.delete(orgPath(`/invitation/${encodeURIComponent(id)}/`, org), {
    signal,
  });
}

/** Query keys: `[org, "invitations", "list"]`. */
export const invitationKeys = {
  all: () => [currentOrganizationId(), "invitations"] as const,
  list: () => [...invitationKeys.all(), "list"] as const,
};

export const invitationQueries = {
  list: () =>
    queryOptions({
      queryKey: invitationKeys.list(),
      queryFn: ({ queryKey: [org], signal }) =>
        listInvitations({ signal, org }),
    }),
};
