import { currentOrganizationId } from "./context";
import { http, orgPath, type RequestOptions } from "./http";

/*
 * Global search (PB-T16): one endpoint that finds anything the caller can
 * open, grouped by type. The contract is backend/global_search/README.md and
 * contract/search-response.schema.json; these types mirror the schema.
 */

/** Fewer characters than this (after trimming) never reach the server: it answers `groups: []`. */
export const SEARCH_MIN_LENGTH = 2;

/** The server rejects a longer query with a 400. */
export const SEARCH_MAX_LENGTH = 100;

/** Which ranking tier matched; the description tiers matched on the description, not the name. */
export type SearchMatch =
  | "name_prefix"
  | "name"
  | "description_prefix"
  | "description";

/**
 * Where a result opens: a route-registry key (`workflow.detail`) and its
 * params, always with `id`. Never a URL. A client that does not know the key
 * shows the result without a link.
 */
export type SearchRoute = Readonly<{
  key: string;
  params: Readonly<Record<string, string>>;
}>;

export type SearchResult = Readonly<{
  /** An open string: the server may add types the client does not know. */
  type: string;
  id: string;
  name: string;
  /** One display-only line, or null. Never parsed. */
  context: string | null;
  match: SearchMatch;
  route: SearchRoute;
}>;

export type SearchGroup = Readonly<{
  type: string;
  label: string;
  /** More matches than the `limit` shown; there is no total. */
  has_more: boolean;
  results: readonly SearchResult[];
}>;

export type SearchResponse = Readonly<{
  query: string;
  /** In the server's order (rail order); empty groups are omitted. */
  groups: readonly SearchGroup[];
  /** Types whose search failed; their groups are missing even if they had matches. */
  failed_types: readonly string[];
}>;

export type SearchParams = Readonly<{
  q: string;
  /** Results per type, 1 to 20; the server's default is 5. */
  limit?: number;
}>;

/** What a search source takes besides its params: the abort signal and the organisation. */
export type SearchRequestOptions = RequestOptions;

/** `GET /api/v1/unstract/<org>/search/?q=…`. */
export async function searchUnstract(
  params: SearchParams,
  { signal, org }: SearchRequestOptions = {},
): Promise<SearchResponse> {
  const { data } = await http.get<SearchResponse>(orgPath("/search/", org), {
    params: { q: params.q, limit: params.limit },
    signal,
  });
  return data;
}

/**
 * Query keys: per organisation and per results source, so a second source
 * (the LLMWhisperer portal) never shares a cache entry with this one.
 */
export const globalSearchKeys = {
  all: () => [currentOrganizationId(), "global-search"] as const,
  results: (source: string, params: SearchParams) =>
    [...globalSearchKeys.all(), "list", source, params] as const,
};
