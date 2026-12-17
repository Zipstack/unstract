/*
 * The rail's destinations: what each product's rail lists, who sees each
 * item, where it goes and when it shows as active. Plain data and functions;
 * the rail draws them. The shell may not import app/ or plugins/, so the
 * caller passes the URL resolver and the destinations plugins provide.
 */
import type { Product } from "@v1/assets/marks";
import {
  PLATFORM_MENU_ICONS,
  RAIL_ICONS,
  type RailDestination,
} from "@v1/lib/icons";
import type { LucideIcon } from "lucide-react";
import { matchPath } from "react-router-dom";
import { type SearchSource, UNSTRACT_SEARCH_SOURCE } from "./search/sources";

/**
 * The v1 page that replaces a destination or a flyout row, once declared in
 * the registry: its page key and v1 pattern.
 */
export type DestinationPage = Readonly<{ key: string; pattern: string }>;

export type MenuRow = Readonly<{
  id: string;
  label: string;
  description: string;
  icon: LucideIcon;
  v0Path: string;
  /** Hidden from a viewer who is not an organisation admin. */
  adminOnly?: boolean;
  activeOn?: readonly string[];
  /** The v1 page that replaces it, once declared in the registry. */
  page?: DestinationPage;
}>;

export type Destination = Readonly<{
  /** A RailDestination. */
  id: string;
  label: string;
  /** Tooltip text; without it the collapsed rail's tooltip is the label alone. */
  description?: string;
  icon: LucideIcon;
  /** "BETA". */
  badge?: string;
  /** v0 route pattern, e.g. "/:orgName/tools". */
  v0Path: string;
  /** Extra v0 patterns that keep this item active, e.g. "/:orgName/lookups". */
  activeOn?: readonly string[];
  /** The v1 page that replaces it, once declared in the registry. */
  page?: DestinationPage;
  /** Shown only when a plugin provides this id. */
  plugin?: boolean;
  /** Stored session roles that may see it; absent means everyone. */
  roles?: readonly string[];
  /** Hidden from a viewer who is not staff. */
  staffOnly?: boolean;
  /** Opens a flyout of these rows instead of navigating. */
  menu?: readonly MenuRow[];
}>;

export type RailGroup = Readonly<{
  id: string;
  label: string;
  items: readonly Destination[];
}>;

export type ShellProduct = Readonly<{
  key: "document-studio" | "llm-whisperer" | "verticals";
  name: string;
  /** Null when the product switcher always draws the mark; the top bar then shows the name alone. */
  mark: Product | null;
  groups: readonly RailGroup[];
  /**
   * What the top bar's global search queries; null for a product with no
   * search, which then has no search trigger and no ⌘K or "/" shortcut.
   */
  search: SearchSource | null;
}>;

/**
 * (page key, v1 pattern, params) → URL, or null when the page is not declared.
 * `resolveUrl` from app/api.ts takes a `PageKey`, so the app adapts it
 * (RouteGate's `resolveRailUrl`); an unknown key gives null and the rail
 * falls back to the v0 path.
 */
export type UrlResolver = (
  page: string,
  pattern: string,
  params: Readonly<Record<string, string>>,
) => string | null;

export type Viewer = Readonly<{
  /** The organisation role as stored: `admin`/`user` in OSS, `unstract_*` in cloud. */
  role: string;
  isAdmin: boolean;
  isStaff: boolean;
  /** Rail destinations this build's plugins provide (`registry.rail`). */
  pluginDestinations: readonly RailDestination[];
}>;

type DestinationSpec = Omit<Destination, "id" | "icon"> & {
  id: RailDestination;
};

const destination = (spec: DestinationSpec): Destination => ({
  ...spec,
  icon: RAIL_ICONS[spec.id],
});

const PLATFORM_MENU: readonly MenuRow[] = [
  {
    id: "general",
    label: "General",
    description: "Platform Settings",
    icon: PLATFORM_MENU_ICONS.general,
    v0Path: "/:orgName/settings/platform",
  },
  {
    id: "access",
    label: "Access",
    description: "User Management · Groups",
    icon: PLATFORM_MENU_ICONS.access,
    v0Path: "/:orgName/users",
    adminOnly: true,
    activeOn: ["/:orgName/groups"],
  },
  {
    id: "api-keys",
    label: "API keys",
    description: "Platform, deployment and review keys",
    icon: PLATFORM_MENU_ICONS.apiKeys,
    v0Path: "/:orgName/settings/platform-api-keys",
    adminOnly: true,
    activeOn: [
      "/:orgName/settings/global-api-deployment-keys",
      "/:orgName/settings/agent-kv-keys",
    ],
  },
  {
    id: "defaults",
    label: "Defaults",
    description: "Default LLM Profile",
    icon: PLATFORM_MENU_ICONS.defaults,
    v0Path: "/:orgName/settings/triad",
  },
];

/** Document Studio's rail: labels from the design, paths from v0. */
export const DOCUMENT_STUDIO: ShellProduct = {
  key: "document-studio",
  search: UNSTRACT_SEARCH_SOURCE,
  name: "Document Studio",
  mark: "document-studio",
  groups: [
    {
      id: "build",
      label: "BUILD",
      items: [
        destination({
          id: "prompt-studio",
          label: "Prompt Studio",
          description: "Create structured data from unstructured documents",
          v0Path: "/:orgName/tools",
          activeOn: ["/:orgName/lookups"],
        }),
        destination({
          id: "agentic-studio",
          label: "Agentic Studio",
          description: "Build and manage AI-powered extraction workflows",
          badge: "BETA",
          v0Path: "/:orgName/agentic-prompt-studio",
          plugin: true,
        }),
        destination({
          id: "workflows",
          label: "Workflows",
          description: "Build no-code data workflows for unstructured data",
          v0Path: "/:orgName/workflows",
        }),
      ],
    },
    {
      id: "deploy",
      label: "DEPLOY",
      items: [
        destination({
          id: "api-deployments",
          label: "API Deployments",
          description: "Unstructured to structured APIs",
          v0Path: "/:orgName/api",
        }),
        destination({
          id: "etl-pipelines",
          label: "ETL Pipelines",
          description: "Run a workflow on a schedule, source to destination",
          v0Path: "/:orgName/etl",
        }),
        destination({
          id: "task-pipelines",
          label: "Task Pipelines",
          description: "Ad-hoc unstructured data task pipelines",
          v0Path: "/:orgName/task",
        }),
      ],
    },
    {
      id: "monitor",
      label: "MONITOR",
      items: [
        destination({
          id: "dashboard",
          label: "Dashboard",
          description: "View platform usage metrics and analytics",
          v0Path: "/:orgName/dashboard",
        }),
        destination({
          id: "logs",
          label: "Logs",
          description: "Records system events for monitoring and debugging",
          v0Path: "/:orgName/logs",
        }),
        destination({
          id: "human-review",
          label: "Human Review",
          description: "Human-in-the-loop document review",
          v0Path: "/:orgName/review",
          plugin: true,
          roles: ["unstract_reviewer", "unstract_supervisor", "unstract_admin"],
          activeOn: ["/:orgName/simple_review"],
        }),
      ],
    },
    {
      id: "settings",
      label: "SETTINGS",
      items: [
        destination({
          id: "llms",
          label: "LLMs",
          description: "Setup platform wide access to Large Language Models",
          v0Path: "/:orgName/settings/llms",
        }),
        destination({
          id: "vector-dbs",
          label: "Vector DBs",
          description: "Setup platform wide access to Vector DBs",
          v0Path: "/:orgName/settings/vectorDbs",
        }),
        destination({
          id: "embedding",
          label: "Embedding",
          description: "Setup platform wide access to Embedding models",
          v0Path: "/:orgName/settings/embedding",
        }),
        destination({
          id: "text-extractor",
          label: "Text Extractor",
          description: "Setup platform wide access to Text extractor services",
          v0Path: "/:orgName/settings/textExtractor",
        }),
        destination({
          id: "connectors",
          label: "Connectors",
          description: "Manage connectors for data sources and destinations",
          v0Path: "/:orgName/settings/connectors",
        }),
        destination({
          id: "platform",
          label: "Platform",
          description: "Settings for the platform",
          v0Path: "/:orgName/settings/platform",
          menu: PLATFORM_MENU,
        }),
      ],
    },
  ],
};

/**
 * LLMWhisperer's rail: every destination comes from a plugin. No search until
 * the portal has a search source: Unstract's would find Document Studio's items.
 */
export const LLM_WHISPERER: ShellProduct = {
  key: "llm-whisperer",
  search: null,
  name: "LLMWhisperer",
  mark: "llmwhisperer",
  groups: [
    {
      id: "manage",
      label: "MANAGE",
      items: [
        destination({
          id: "lw-dashboard",
          label: "Dashboard",
          v0Path: "/llm-whisperer/:orgName/dashboard",
          plugin: true,
        }),
        destination({
          id: "lw-api-keys",
          label: "API Keys",
          v0Path: "/llm-whisperer/:orgName/api-keys",
          plugin: true,
        }),
        destination({
          id: "lw-playground",
          label: "Playground",
          v0Path: "/llm-whisperer/:orgName/playground",
          plugin: true,
        }),
        destination({
          id: "lw-account",
          label: "My Account",
          v0Path: "/llm-whisperer/:orgName/account",
          page: { key: "LW05", pattern: "/llm-whisperer/:orgName/account" },
          plugin: true,
        }),
      ],
    },
  ],
};

/**
 * API Hub's rail (frames NEW01, NEW02). Every destination comes from the
 * cloud plugin. Its URLs have no organisation (D15). The product switcher
 * draws the mark, and there is no search source yet.
 */
export const API_HUB: ShellProduct = {
  key: "verticals",
  search: null,
  name: "API Hub",
  mark: null,
  groups: [
    {
      id: "navigation",
      label: "NAVIGATION",
      items: [
        destination({
          id: "hub-home",
          label: "Home",
          v0Path: "/verticals",
          page: { key: "AH02", pattern: "/verticals" },
          plugin: true,
        }),
        destination({
          id: "hub-subscriptions",
          label: "Subscriptions",
          v0Path: "/verticals/subscriptions",
          page: { key: "AH07", pattern: "/verticals/subscriptions" },
          plugin: true,
        }),
        destination({
          id: "hub-administration",
          label: "Administration",
          v0Path: "/verticals/administration",
          plugin: true,
          staffOnly: true,
        }),
      ],
    },
  ],
};

function canSee(item: Destination, viewer: Viewer): boolean {
  if (item.plugin && !viewer.pluginDestinations.some((id) => id === item.id)) {
    return false;
  }
  if (item.staffOnly && !viewer.isStaff) {
    return false;
  }
  return !item.roles || item.roles.includes(viewer.role);
}

/** The product's groups as this viewer sees them: hidden items, rows and empty groups dropped. */
export function visibleGroups(
  product: ShellProduct,
  viewer: Viewer,
): readonly RailGroup[] {
  return product.groups
    .map((group) => ({
      ...group,
      items: group.items
        .filter((item) => canSee(item, viewer))
        .map((item) =>
          item.menu
            ? {
                ...item,
                menu: item.menu.filter((r) => viewer.isAdmin || !r.adminOnly),
              }
            : item,
        ),
    }))
    .filter((group) => group.items.length > 0);
}

/** A v0 pattern with `:orgName` filled in, encoded as it appears in a URL. */
function fill(pattern: string, orgName: string): string {
  return pattern
    .split("/")
    .map((segment) =>
      segment === ":orgName" ? encodeURIComponent(orgName) : segment,
    )
    .join("/");
}

/** The v1 page's URL when the resolver knows it, else the v0 path. */
export function destinationHref(
  item: Pick<Destination, "v0Path" | "page">,
  orgName: string,
  resolve: UrlResolver,
): string {
  const v1 = item.page
    ? resolve(item.page.key, item.page.pattern, { orgName })
    : null;
  return v1 ?? fill(item.v0Path, orgName);
}

/**
 * The pathname matches the pattern, with `:orgName` filled and any other
 * param taking any one segment, or continues it at a `/`. Case-sensitive.
 */
function under(pathname: string, pattern: string, orgName: string): boolean {
  return (
    matchPath(
      { path: fill(pattern, orgName), caseSensitive: true, end: false },
      pathname,
    ) !== null
  );
}

/** True when the pathname is this item's page or below it; a menu item when any row is. */
export function isActive(
  item: Pick<Destination, "v0Path" | "activeOn" | "menu">,
  orgName: string,
  pathname: string,
): boolean {
  const patterns = [item.v0Path, ...(item.activeOn ?? [])];
  return (
    patterns.some((p) => under(pathname, p, orgName)) ||
    (item.menu ?? []).some((row) => isActive(row, orgName, pathname))
  );
}

/** Segments in the longest of the item's patterns, or its rows', the pathname is under; 0 for none. */
function matchedDepth(
  item: Destination,
  orgName: string,
  pathname: string,
): number {
  const patterns = [item, ...(item.menu ?? [])].flatMap((d) => [
    d.v0Path,
    ...(d.activeOn ?? []),
  ]);
  return Math.max(
    0,
    ...patterns
      .filter((p) => under(pathname, p, orgName))
      .map((p) => p.split("/").filter(Boolean).length),
  );
}

/**
 * The one rail item to show as active: the item whose matching pattern is
 * the most specific, so API Hub's Home (`/verticals`) gives way to
 * Subscriptions on `/verticals/subscriptions`. Null when none matches.
 */
export function activeItemId(
  groups: readonly RailGroup[],
  orgName: string,
  pathname: string,
): string | null {
  let active: string | null = null;
  let best = 0;
  for (const item of groups.flatMap((group) => group.items)) {
    const depth = matchedDepth(item, orgName, pathname);
    if (depth > best) {
      active = item.id;
      best = depth;
    }
  }
  return active;
}
