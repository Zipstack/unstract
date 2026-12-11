import { useQuery } from "@tanstack/react-query";
import { canChangePlatformSettings } from "@v1/lib/permissions";
import { useSession } from "@v1/lib/session";
import { capabilityQueries } from "@v1/services/capabilities";
import { memberQueries } from "@v1/services/members";

export type PlatformAccess = Readonly<{
  /** The organisation-wide settings on General. */
  canChangeSettings: boolean;
}>;

/**
 * What the signed-in user may change on the Platform page. A capability
 * read that fails leaves admins only, as the backend's own default.
 */
export function usePlatformAccess(): PlatformAccess {
  const session = useSession();
  const capabilities = useQuery(capabilityQueries.list());
  return {
    canChangeSettings: canChangePlatformSettings(session, capabilities.data),
  };
}

/** The e-mails of the organisation's admins, without the signed-in user or service accounts. */
export function useOtherAdmins(): readonly string[] {
  const session = useSession();
  const members = useQuery({
    ...memberQueries.list(),
    select: (rows) =>
      rows
        .filter(
          (m) =>
            m.is_admin && !m.is_service_account && m.id !== session.user.id,
        )
        .map((m) => m.email),
  });
  return members.data ?? [];
}
