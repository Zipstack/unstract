import { queryOptions } from "@tanstack/react-query";
import { currentOrganizationId } from "./context";
import { http, orgPath, type RequestOptions } from "./http";

/* The organisation's members, as any member may list them. */

/** A row of `GET users/`. */
export type Member = Readonly<{
  /** The user's numeric id, as a string. */
  id: string;
  email: string;
  role: string;
  is_admin: boolean;
  is_service_account: boolean;
}>;

/** `GET /api/v1/unstract/<org>/users/`. */
export async function listMembers({
  signal,
  org,
}: RequestOptions = {}): Promise<Member[]> {
  const { data } = await http.get<{ members?: Member[] }>(
    orgPath("/users/", org),
    { signal },
  );
  if (!Array.isArray(data?.members)) {
    throw new TypeError("Members reply carried no members");
  }
  return data.members;
}

/** Query keys: `[org, "members", "list"]`. */
export const memberKeys = {
  all: () => [currentOrganizationId(), "members"] as const,
  list: () => [...memberKeys.all(), "list"] as const,
};

export const memberQueries = {
  list: () =>
    queryOptions({
      queryKey: memberKeys.list(),
      queryFn: ({ queryKey: [org], signal }) => listMembers({ signal, org }),
    }),
};
