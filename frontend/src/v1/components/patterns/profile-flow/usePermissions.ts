import { useQuery } from "@tanstack/react-query";
import { canCreate, canDelete, canEdit } from "@v1/lib/permissions";
import { useSession } from "@v1/lib/session";
import { capabilityQueries } from "@v1/services/capabilities";
import type { ProfileApi } from "./api";
import type { Profile } from "./types";

type Gate = Pick<Profile, "isOwner" | "provisioned" | "deprecated">;

export type ProfilePermissions = Readonly<{
  /** The capability settings let the user add one; false until they load. */
  canAdd: boolean;
  canEdit: (profile: Gate) => boolean;
  canDelete: (profile: Gate) => boolean;
}>;

/**
 * What the user may do with this kind of profile (PB-T04, P0-T06). A view
 * removes an action the user may not take; it never shows it disabled.
 */
export function useProfilePermissions(api: ProfileApi): ProfilePermissions {
  const session = useSession();
  const capabilities = useQuery(capabilityQueries.list());
  const ownership = (profile: Gate) => ({
    is_owner: profile.isOwner,
  });
  return {
    canAdd: canCreate(capabilities.data, api.texts.capability),
    // As the backend and v0: a provisioned adapter is closed to everyone but
    // any member may remove it, and a deprecated one is no longer editable.
    canEdit: (profile) =>
      !profile.provisioned &&
      !profile.deprecated &&
      canEdit(session, ownership(profile)),
    canDelete: (profile) =>
      Boolean(profile.provisioned) || canDelete(session, ownership(profile)),
  };
}
