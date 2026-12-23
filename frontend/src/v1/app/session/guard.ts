import type { RouteAccess } from "@v1/app/registry/types";
import type { Session } from "@v1/lib/session";

/*
 * The route guards: v1's counterpart of v0's RequireAuth, RequireGuest and
 * RequireAdmin. Pure, so the matrix is unit tested.
 */

export type GuardInput = Readonly<{
  access: RouteAccess;
  /** Null for a guest. */
  session: Session | null;
  /** The URL's `:orgName`; undefined on a route outside an organisation. */
  urlOrganization: string | undefined;
}>;

/**
 * `allow`: render the page. `sign-in`: to login, remembering the URL.
 * `enter-app`: a signed-in user on a guest-only page goes into the app.
 * `other-organization`: the URL names an organisation that is not the current
 * one; the user goes to the current one instead. Never for a `public` page.
 * `no-permission`: the no-permission state. `platform-admin`: the cloud
 * gate decides; without one, no permission.
 */
export type GuardDecision =
  | "allow"
  | "sign-in"
  | "enter-app"
  | "other-organization"
  | "no-permission"
  | "platform-admin";

export function guardRoute({
  access,
  session,
  urlOrganization,
}: GuardInput): GuardDecision {
  if (access === "guest") {
    return session ? "enter-app" : "allow";
  }
  // A public page takes the organisation from the session, not the URL, as
  // v0's marketplace landing does, so its URL's organisation is not checked.
  if (access === "public") {
    return "allow";
  }
  if (!session) {
    return "sign-in";
  }
  if (
    urlOrganization !== undefined &&
    urlOrganization !== session.organization.name
  ) {
    return "other-organization";
  }
  if (access === "admin") {
    return session.user.isAdmin ? "allow" : "no-permission";
  }
  return access === "platform-admin" ? "platform-admin" : "allow";
}
