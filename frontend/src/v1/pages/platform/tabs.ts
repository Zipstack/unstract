/*
 * The Platform page's tabs. Each tab is a route: General is the page's own
 * URL (the v0 one, kept), the rest sit under it. The registry entry (UN17)
 * lists the same paths.
 */

export const PLATFORM_TABS = [
  { value: "general", label: "General", segment: "" },
  { value: "access", label: "Access", segment: "access" },
  { value: "api-keys", label: "API keys", segment: "api-keys" },
  { value: "defaults", label: "Defaults", segment: "defaults" },
  { value: "audit-log", label: "Audit log", segment: "audit-log" },
] as const;

export type PlatformTab = (typeof PLATFORM_TABS)[number]["value"];

const BASE = "/settings/platform";

/** The tab a pathname shows; anything unknown under the page is General. */
export function tabFromPath(pathname: string): PlatformTab {
  const at = pathname.indexOf(`${BASE}/`);
  const segment =
    at === -1 ? "" : pathname.slice(at + BASE.length + 1).split("/")[0];
  return (
    PLATFORM_TABS.find((tab) => tab.segment !== "" && tab.segment === segment)
      ?.value ?? "general"
  );
}

/** The URL of a tab in an organisation, whose URL name is passed as `useParams` gives it. */
export function tabPath(orgName: string, tab: PlatformTab): string {
  const { segment } = PLATFORM_TABS.find((t) => t.value === tab) ?? {
    segment: "",
  };
  const base = `/${encodeURIComponent(orgName)}${BASE}`;
  return segment ? `${base}/${segment}` : base;
}
