import { queryOptions } from "@tanstack/react-query";
import { currentOrganizationId } from "./context";
import { http, orgPath, type RequestOptions } from "./http";

/* The roles the organisation's identity provider offers. */

/**
 * A role, from `GET roles`. OSS sends `admin` and `user` with no id; Auth0
 * sends its own ids, which a role change must use.
 */
export type Role = Readonly<{
  id: string | null;
  name: string;
  description: string;
}>;

type RawRole = Readonly<{
  id?: string | null;
  name: string;
  description?: string | null;
}>;

/** `GET roles` (no trailing slash). */
export async function listRoles({
  signal,
  org,
}: RequestOptions = {}): Promise<readonly Role[]> {
  const { data } = await http.get<{ members?: unknown }>(
    orgPath("/roles", org),
    { signal },
  );
  if (!Array.isArray(data?.members)) {
    throw new TypeError("Roles reply carried no roles");
  }
  return (data.members as readonly RawRole[]).map((r) => ({
    id: r.id ?? null,
    name: r.name,
    description: r.description ?? "",
  }));
}

/** Query keys: `[org, "roles"]`. */
export const roleKeys = {
  all: () => [currentOrganizationId(), "roles"] as const,
};

export const roleQueries = {
  list: () =>
    queryOptions({
      queryKey: roleKeys.all(),
      queryFn: ({ queryKey: [org], signal }) => listRoles({ signal, org }),
      // Roles change only with a deployment.
      staleTime: Number.POSITIVE_INFINITY,
    }),
};
