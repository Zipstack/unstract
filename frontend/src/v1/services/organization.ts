import { queryOptions } from "@tanstack/react-query";
import { currentOrganizationId } from "./context";
import { http, orgPath, type RequestOptions } from "./http";

/* The current organisation's identity and its organisation-wide settings. */

/** `GET organization`: the current organisation. */
export type OrganizationInfo = Readonly<{
  /** The URL name. */
  name: string;
  display_name: string;
  organization_id: string;
  created_at: string;
}>;

/** `GET notifications/settings/`: how often notifications are batched. */
export type NotificationSettings = Readonly<{ club_interval_seconds: number }>;

/** `GET /api/v1/unstract/<org>/organization` (no trailing slash; answers 201). */
export async function getOrganization({
  signal,
  org,
}: RequestOptions = {}): Promise<OrganizationInfo> {
  const { data } = await http.get<{ organization?: OrganizationInfo }>(
    orgPath("/organization", org),
    { signal },
  );
  if (!data?.organization) {
    throw new TypeError("Organization reply carried no organization");
  }
  return data.organization;
}

/** `GET notifications/settings/`: admins, or members the capability lets change platform defaults. */
export async function getNotificationSettings({
  signal,
  org,
}: RequestOptions = {}): Promise<NotificationSettings> {
  const { data } = await http.get<NotificationSettings>(
    orgPath("/notifications/settings/", org),
    { signal },
  );
  return data;
}

/** `PATCH notifications/settings/`; the backend accepts 60 to 7200 seconds. */
export async function updateNotificationSettings(
  input: NotificationSettings,
  { signal, org }: RequestOptions = {},
): Promise<NotificationSettings> {
  const { data } = await http.patch<NotificationSettings>(
    orgPath("/notifications/settings/", org),
    input,
    { signal },
  );
  return data;
}

/** Query keys: `[org, "organization", "detail" | "notifications"]`. */
export const organizationKeys = {
  all: () => [currentOrganizationId(), "organization"] as const,
  detail: () => [...organizationKeys.all(), "detail"] as const,
  notifications: () => [...organizationKeys.all(), "notifications"] as const,
};

export const organizationQueries = {
  detail: () =>
    queryOptions({
      queryKey: organizationKeys.detail(),
      queryFn: ({ queryKey: [org], signal }) =>
        getOrganization({ signal, org }),
    }),
  notifications: () =>
    queryOptions({
      queryKey: organizationKeys.notifications(),
      queryFn: ({ queryKey: [org], signal }) =>
        getNotificationSettings({ signal, org }),
    }),
};
