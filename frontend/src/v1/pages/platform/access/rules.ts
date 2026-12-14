import { type Capability, canCreate, isAdmin } from "@v1/lib/permissions";
import type { Distribution } from "@v1/lib/plugins";
import type { Session } from "@v1/lib/session";
import type { MemberRow } from "./model";

/*
 * What the signed-in user may do on Access. Actions they may not take are
 * left out, never shown disabled. The backend is the authority:
 * - invite and role change: admins, or members when the organisation opens
 *   `manage_members` to them (member role only, never on an admin);
 * - removing a member, granting admin, and every group write: admins only;
 * - OSS's auth service has no invitations and no removal.
 * SSO organisations refuse some of these too; the session does not say
 * which, so the backend's 403 explains it.
 */

export type AccessRules = Readonly<{
  isAdmin: boolean;
  /** Invite, and change roles: admins, or members `manage_members` lets. */
  canManageMembers: boolean;
  /** The build has invitations (not OSS). */
  hasInvitations: boolean;
  canInvite: boolean;
  /** Pending invitations are listed (they are for those who may invite). */
  canSeeInvitations: boolean;
  /** Create, edit and delete groups, and change who is in them. */
  canManageGroups: boolean;
  /** What a group reaches (`groups/{id}/resources/` is admin-only). */
  canSeeGrants: boolean;
  canChangeRole: (row: MemberRow) => boolean;
  canRemove: (row: MemberRow) => boolean;
}>;

export function accessRules(
  session: Session,
  capabilities: readonly Capability[] | undefined,
  distribution: Distribution,
): AccessRules {
  const admin = isAdmin(session);
  // `manage_members` is not a create capability, but canCreate reads any key the same way.
  const canManageMembers = admin || canCreate(capabilities, "manage_members");
  const hasInvitations = distribution !== "oss";
  const self = session.user.id;
  return {
    isAdmin: admin,
    canManageMembers,
    hasInvitations,
    canInvite: hasInvitations && canManageMembers,
    canSeeInvitations: hasInvitations && canManageMembers,
    canManageGroups: admin,
    canSeeGrants: admin,
    canChangeRole: (row) =>
      row.kind === "member" &&
      canManageMembers &&
      (admin || (!row.isAdmin && row.id !== self)),
    // Withdrawing an invitation is "remove" on its row.
    canRemove: (row) =>
      admin && hasInvitations && !(row.kind === "member" && row.id === self),
  };
}
