/*
 * The Access tab's segments, each a route under it: Members is the tab's own
 * URL, Groups and Permissions sit below it.
 */

export const ACCESS_SEGMENTS = [
  { value: "members", label: "Members", segment: "" },
  { value: "groups", label: "Groups", segment: "groups" },
  { value: "permissions", label: "Permissions", segment: "permissions" },
] as const;

export type AccessSegment = (typeof ACCESS_SEGMENTS)[number]["value"];

// SEAM: P3-T06 UN-4351 — the frame's tabs.ts owns "/settings/platform/access"; build on its tabPath once it is on main.
const BASE = "/settings/platform/access";

/** The segment a pathname shows; anything unknown under Access is Members. */
export function segmentFromPath(pathname: string): AccessSegment {
  const at = pathname.indexOf(`${BASE}/`);
  const segment =
    at === -1 ? "" : pathname.slice(at + BASE.length + 1).split("/")[0];
  return (
    ACCESS_SEGMENTS.find((s) => s.segment !== "" && s.segment === segment)
      ?.value ?? "members"
  );
}

/** The URL of a segment in an organisation, whose URL name is passed as `useParams` gives it. */
export function segmentPath(orgName: string, value: AccessSegment): string {
  const { segment } = ACCESS_SEGMENTS.find((s) => s.value === value) ?? {
    segment: "",
  };
  const base = `/${encodeURIComponent(orgName)}${BASE}`;
  return segment ? `${base}/${segment}` : base;
}
