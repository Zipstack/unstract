/** Wording and navigation rules for the organisation switcher (page 19). */

// Stored roles: `admin`/`user` in OSS, `unstract_*` in cloud (account_v2/ReadMe.md).
const ROLE_LABELS: Record<string, string> = {
  admin: "Admin",
  unstract_admin: "Admin",
  user: "Member",
  unstract_user: "Member",
  unstract_supervisor: "Supervisor",
  unstract_reviewer: "Reviewer",
};

export function roleLabel(role: string | undefined): string | undefined {
  return role === undefined ? undefined : ROLE_LABELS[role];
}

export interface OrganizationDetails {
  role?: string;
  member_count?: number;
  region?: string;
}

/**
 * "Admin · 40 members · US". The list leaves a field out when this deployment
 * cannot answer for it (OSS has no regions), so a missing part is skipped.
 * v1 shows the region code as the backend sends it, with no label mapping.
 */
export function describeOrganization({
  role,
  member_count,
  region,
}: OrganizationDetails): string {
  const members =
    member_count === undefined
      ? undefined
      : `${member_count} member${member_count === 1 ? "" : "s"}`;
  return [roleLabel(role), members, region].filter(Boolean).join(" · ");
}

export function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) {
    return "?";
  }
  return words
    .slice(0, 2)
    .map((word) => word[0].toUpperCase())
    .join("");
}

/** One letter, for the small marks (the account trigger, the organisation pill). */
export function initial(name: string): string {
  return name.trim()[0]?.toUpperCase() ?? "?";
}

/** Two letters for an organisation avatar; a one-word name gives its first two. */
export function organizationInitials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) {
    return "?";
  }
  const letters =
    words.length === 1 ? [...words[0]].slice(0, 2) : words.map((w) => w[0]);
  return letters.slice(0, 2).join("").toUpperCase();
}

/**
 * The first path segment of every LLMWhisperer page: the registry reserves it
 * (`app/registry/patterns.ts`, which repeats it so the E2E harness can load
 * that file without the `@v1` alias; a test keeps them equal) and the app
 * frames pages under it in LLMWhisperer's shell (`app/V1App.tsx`). It is a reservation by
 * v0's cloud router, which serves it ahead of `/:orgName/`; the backend does
 * not stop an organisation taking the name.
 */
export const LLM_WHISPERER_PREFIX = "llm-whisperer";

/**
 * The first path segment of every API Hub page, reserved and used the same
 * way. API Hub URLs carry no organisation (D15).
 */
export const API_HUB_PREFIX = "verticals";

/**
 * Where the app lands after switching: the same section in the new
 * organisation, else its dashboard, in the same product. Paths are
 * `/<org name>/<section>/...`, or `/llm-whisperer/<org name>/<section>/...`
 * on an LLMWhisperer page (prefix in any case, as the router matches it). An
 * API Hub page (`/verticals/<section>/...`) keeps its section: its URL has no
 * organisation.
 * ponytail: keeps only the section, since a record id below it belongs to the
 * old organisation; ask the route registry which sections exist once it does.
 */
export function landingPath(
  pathname: string,
  fromOrg: string,
  toOrg: string,
): string {
  const segments = pathname.split("/").filter(Boolean);
  if (segments[0]?.toLowerCase() === API_HUB_PREFIX) {
    return segments[1]
      ? `/${API_HUB_PREFIX}/${segments[1]}`
      : `/${API_HUB_PREFIX}`;
  }
  const inLlmWhisperer = segments[0]?.toLowerCase() === LLM_WHISPERER_PREFIX;
  const [org, section] = inLlmWhisperer ? segments.slice(1) : segments;
  const prefix = inLlmWhisperer ? `/${LLM_WHISPERER_PREFIX}` : "";
  return org === fromOrg && section
    ? `${prefix}/${toOrg}/${section}`
    : `${prefix}/${toOrg}/dashboard`;
}

/** v0's sign-in page; for a signed-in user it opens their home instead. */
export const SIGN_IN_PATH = "/landing";
/** v0's organisation picker, for a user with several and none current; it reads them from the navigation state. */
export const CHOOSE_ORGANIZATION_PATH = "/setOrg";

/**
 * Where an ended session sends the user. A known cause carries `code` and
 * `domain`, which v0's /error page explains (useSessionValid.js); signing in
 * again would only fail the same way. An empty body goes back to sign-in.
 * These are app routes, not API URLs, so they live here and not in services/.
 */
export function sessionEndedPath(body: unknown): string {
  const { code, domain } = (body ?? {}) as { code?: unknown; domain?: unknown };
  if (typeof code !== "string" || code === "") {
    return SIGN_IN_PATH;
  }
  const query = new URLSearchParams({ code });
  if (typeof domain === "string" && domain !== "") {
    query.set("domain", domain);
  }
  return `/error?${query}`;
}
