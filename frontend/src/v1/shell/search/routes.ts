import type { SearchRoute } from "@v1/services/globalSearch";

/*
 * Turning a search result's route key into a URL (decision
 * FrontendV1:GlobalSearchRouteResolution). The panel keeps this local map of
 * route key -> {page, v1 pattern}, and no URLs: the route registry's
 * `resolveUrl` decides between v1 and v0, and returns null for a page it
 * does not know. Null means the row is shown without a link; a screen is
 * never guessed.
 *
 * The v1 patterns follow the drawer link format proposed on UN-4319
 * (`/:orgName/<list path>/:id`). No page declares them yet (the registry
 * ships empty), so every result resolves to null until its page lands; the
 * page's own go-live work must declare the same pattern, or change it here.
 */

/**
 * (page key, v1 pattern, params) -> URL, or null when the page is not
 * declared. The app passes the registry's `resolveUrl` (app/api.ts); the
 * shell may not import app/, so it arrives as a prop. Same shape as the
 * app shell's `UrlResolver` (unstract#2554).
 */
export type SearchUrlResolver = (
  page: string,
  v1Pattern: string,
  params: Readonly<Record<string, string>>,
) => string | null;

/** A v1 page and one of its route patterns. */
export type RouteTarget = Readonly<{ page: string; v1Pattern: string }>;

/** Route key -> the page a result opens on; null when its params name no page. */
export type RouteMap = Readonly<
  Record<
    string,
    (params: Readonly<Record<string, string>>) => RouteTarget | null
  >
>;

const target = (page: string, v1Pattern: string) => (): RouteTarget => ({
  page,
  v1Pattern,
});

/** Adapter kind (`adapter_type`) -> its settings page (P3-T01 to P3-T04). */
const ADAPTER_PAGES: Readonly<Record<string, RouteTarget>> = {
  LLM: { page: "UN12", v1Pattern: "/:orgName/settings/llms/:id" },
  VECTOR_DB: { page: "UN13", v1Pattern: "/:orgName/settings/vectorDbs/:id" },
  EMBEDDING: { page: "UN14", v1Pattern: "/:orgName/settings/embedding/:id" },
  X2TEXT: { page: "UN15", v1Pattern: "/:orgName/settings/textExtractor/:id" },
};

// Both adapter keys open the adapter's drawer: `adapter.info` is the
// read-only drawer for people who may not edit it (F-1, comments on UN-4337,
// UN-4340, UN-4338 and UN-4341).
const adapter = (params: Readonly<Record<string, string>>) =>
  ADAPTER_PAGES[params.adapter_type ?? ""] ?? null;

/** The Unstract search API's route keys (backend/global_search/README.md, Types). */
export const UNSTRACT_ROUTES: RouteMap = {
  "prompt_studio_project.detail": target("UN03", "/:orgName/tools/:id"),
  "workflow.detail": target("UN05", "/:orgName/workflows/:id"),
  "api_deployment.detail": target("UN06", "/:orgName/api/:id"),
  "etl_pipeline.detail": target("UN07", "/:orgName/etl/:id"),
  "task_pipeline.detail": target("UN08", "/:orgName/task/:id"),
  "adapter.detail": adapter,
  "adapter.info": adapter,
  "connector.detail": target("UN16", "/:orgName/settings/connectors/:id"),
};

/** Each type's list page, for the "More" row. */
export const UNSTRACT_LISTS: Readonly<Record<string, RouteTarget>> = {
  prompt_studio_project: { page: "UN03", v1Pattern: "/:orgName/tools" },
  workflow: { page: "UN05", v1Pattern: "/:orgName/workflows" },
  api_deployment: { page: "UN06", v1Pattern: "/:orgName/api" },
  etl_pipeline: { page: "UN07", v1Pattern: "/:orgName/etl" },
  task_pipeline: { page: "UN08", v1Pattern: "/:orgName/task" },
  llm: { page: "UN12", v1Pattern: "/:orgName/settings/llms" },
  vector_db: { page: "UN13", v1Pattern: "/:orgName/settings/vectorDbs" },
  embedding: { page: "UN14", v1Pattern: "/:orgName/settings/embedding" },
  text_extractor: {
    page: "UN15",
    v1Pattern: "/:orgName/settings/textExtractor",
  },
  connector: { page: "UN16", v1Pattern: "/:orgName/settings/connectors" },
};

/**
 * The query parameter v1 list pages read their search from.
 *
 * TODO(UN-4319): P2-T04 (the resource list pattern) has not named it yet.
 * Until it does, this stays null and no group shows "More".
 */
export const LIST_SEARCH_PARAM: string | null = null;

/** The `:name` params of a pattern, without the final `*`. */
export function patternParams(pattern: string): string[] {
  return [...pattern.matchAll(/:([A-Za-z0-9_]+)/g)].map((match) => match[1]);
}

/**
 * Calls the resolver with exactly the pattern's params. A param that is
 * missing or empty gives null without calling it: the registry would throw
 * or build a wrong URL (`/:orgName/x` with "" drops a segment).
 */
function resolveTarget(
  resolve: SearchUrlResolver,
  { page, v1Pattern }: RouteTarget,
  values: Readonly<Record<string, string | undefined>>,
): string | null {
  const params: Record<string, string> = {};
  for (const name of patternParams(v1Pattern)) {
    const value = values[name];
    if (!value) {
      return null;
    }
    params[name] = value;
  }
  return resolve(page, v1Pattern, params);
}

/** The URL a result opens, or null: unknown key, unknown adapter kind, or a page the registry does not know. */
export function resultUrl(
  route: SearchRoute | null,
  orgName: string,
  routes: RouteMap,
  resolve: SearchUrlResolver,
): string | null {
  if (!route || !Object.hasOwn(routes, route.key)) {
    return null;
  }
  const found = routes[route.key](route.params);
  return found
    ? resolveTarget(resolve, found, { ...route.params, orgName })
    : null;
}

/**
 * The list URL "More" opens, filtered by the query, or null: no list for the
 * type, no agreed search param, or a list page the registry does not know.
 * The query is appended after resolving; the registry takes no query.
 */
export function moreUrl(
  type: string,
  query: string,
  orgName: string,
  lists: Readonly<Record<string, RouteTarget>>,
  resolve: SearchUrlResolver,
  searchParam: string | null = LIST_SEARCH_PARAM,
): string | null {
  if (!searchParam || !Object.hasOwn(lists, type)) {
    return null;
  }
  const url = resolveTarget(resolve, lists[type], { orgName });
  if (url === null) {
    return null;
  }
  const search = new URLSearchParams({ [searchParam]: query.trim() });
  return `${url}${url.includes("?") ? "&" : "?"}${search}`;
}
