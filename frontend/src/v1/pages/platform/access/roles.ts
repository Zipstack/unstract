import { roleLabel } from "@v1/lib/organizations";
import type { Role } from "@v1/services/roles";

/*
 * Roles as Access shows them. OSS has `admin` and `user`; cloud's identity
 * provider adds supervisor and reviewer (Human Review) and a staff-only
 * platform admin role.
 */

const ADMIN_ROLES = new Set(["admin", "unstract_admin"]);
const MEMBER_ROLES = new Set(["user", "unstract_user"]);
// Staff administration of the whole platform, not a role in one organisation.
const HIDDEN_ROLES = new Set(["unstract_platform_admin"]);

export const isAdminRole = (name: string): boolean => ADMIN_ROLES.has(name);
export const isMemberRole = (name: string): boolean => MEMBER_ROLES.has(name);

const COPY = {
  member:
    "Builds and runs work. Cannot create adapters, mint keys, invite people or change defaults.",
  admin:
    "Everything a member can do, plus the admin-only capabilities on the Permissions tab.",
};

/** "Admin", "Member", "Reviewer"; an unknown role sentence-cased from its name. */
export function roleName(name: string): string {
  const known = roleLabel(name);
  if (known) {
    return known;
  }
  const words = name
    .replace(/^unstract_/, "")
    .replaceAll("_", " ")
    .trim();
  return words ? words[0].toUpperCase() + words.slice(1) : name;
}

/** The design's words for member and admin; the identity provider's for the rest. */
export function roleDescription(role: Role): string {
  if (isAdminRole(role.name)) {
    return COPY.admin;
  }
  if (isMemberRole(role.name)) {
    return COPY.member;
  }
  return role.description;
}

/** What a role change sends: the identity provider's id where it has ids (Auth0), else the name (OSS). */
export const roleValue = (role: Role): string => role.id ?? role.name;

/**
 * The roles the user may give: every organisation role for an admin; the
 * member role only for a member the organisation lets manage members, as the
 * backend's authorize_invite and authorize_role_change allow.
 */
export function assignableRoles(
  roles: readonly Role[],
  actorIsAdmin: boolean,
): readonly Role[] {
  const offered = roles.filter((r) => !HIDDEN_ROLES.has(r.name));
  return actorIsAdmin ? offered : offered.filter((r) => isMemberRole(r.name));
}

/** The role an invite starts with: the member role, else the first offered. */
export function defaultRole(roles: readonly Role[]): Role | undefined {
  return roles.find((r) => isMemberRole(r.name)) ?? roles[0];
}
