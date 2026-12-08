import { useQuery } from "@tanstack/react-query";
import { canCreate, canDelete, canEdit } from "@v1/lib/permissions";
import { useSession } from "@v1/lib/session";
import { capabilityQueries } from "@v1/services/capabilities";
import type { ProfileApi } from "./api";
import type { Profile } from "./types";

export type ProfilePermissions = Readonly<{
  /** The capability settings let the user add one; false until they load. */
  canAdd: boolean;
  canEdit: (profile: Pick<Profile, "isOwner">) => boolean;
  canDelete: (profile: Pick<Profile, "isOwner">) => boolean;
}>;

/**
 * What the user may do with this kind of profile (PB-T04, P0-T06). A view
 * removes an action the user may not take; it never shows it disabled.
 */
export function useProfilePermissions(api: ProfileApi): ProfilePermissions {
  const session = useSession();
  const capabilities = useQuery(capabilityQueries.list());
  const ownership = (profile: Pick<Profile, "isOwner">) => ({
    is_owner: profile.isOwner,
  });
  return {
    canAdd: canCreate(capabilities.data, api.texts.capability),
    canEdit: (profile) => canEdit(session, ownership(profile)),
    canDelete: (profile) => canDelete(session, ownership(profile)),
  };
}
