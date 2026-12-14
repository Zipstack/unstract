import { queryOptions } from "@tanstack/react-query";
import type { Capability, CapabilityKey } from "@v1/lib/permissions";
import { currentOrganizationId } from "./context";
import { http, orgPath, type RequestOptions } from "./http";

/* What the organisation's capability settings let the signed-in user do. */

/** Who may use a capability. */
export type CapabilitySetting = "admins_only" | "any_member";

/** One row of `organization/capabilities/` as the backend sends it. */
export type CapabilityDetail = Capability &
  Readonly<{
    label: string;
    description: string;
    setting: CapabilitySetting;
    /** False while the endpoints it governs do not enforce it: only `admins_only` is accepted. */
    configurable: boolean;
  }>;

type CapabilitiesReply = { capabilities?: CapabilityDetail[] };

function rowsOf(
  data: CapabilitiesReply | undefined,
): readonly CapabilityDetail[] {
  if (!Array.isArray(data?.capabilities)) {
    throw new TypeError("Capabilities reply carried no capabilities");
  }
  return data.capabilities;
}

/** `GET /api/v1/unstract/<org>/organization/capabilities/`: any member. */
export async function listCapabilities({
  signal,
  org,
}: RequestOptions = {}): Promise<readonly CapabilityDetail[]> {
  const { data } = await http.get<CapabilitiesReply>(
    orgPath("/organization/capabilities/", org),
    { signal },
  );
  return rowsOf(data);
}

/** `PATCH organization/capabilities/`: admins only. Answers every row, as the GET does. */
export async function updateCapabilities(
  changes: Readonly<Partial<Record<CapabilityKey, CapabilitySetting>>>,
  { signal, org }: RequestOptions = {},
): Promise<readonly CapabilityDetail[]> {
  const { data } = await http.patch<CapabilitiesReply>(
    orgPath("/organization/capabilities/", org),
    changes,
    { signal },
  );
  return rowsOf(data);
}

/** Query keys: `[org, "capabilities"]`. */
export const capabilityKeys = {
  all: () => [currentOrganizationId(), "capabilities"] as const,
};

/** Read with `canUse()` (or `canCreate()`, `canDeleteWorkflowOrDeployment()`) from `@v1/lib/permissions`. */
export const capabilityQueries = {
  list: () =>
    queryOptions({
      queryKey: capabilityKeys.all(),
      queryFn: ({ queryKey: [org], signal }) =>
        listCapabilities({ signal, org }),
    }),
};
