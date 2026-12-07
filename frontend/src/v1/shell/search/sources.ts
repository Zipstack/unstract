import {
  type SearchParams,
  type SearchRequestOptions,
  type SearchResponse,
  searchUnstract,
} from "@v1/services/globalSearch";
import type { LucideIcon } from "lucide-react";
import {
  LIST_SEARCH_PARAM,
  type RouteMap,
  type RouteTarget,
  UNSTRACT_LISTS,
  UNSTRACT_ROUTES,
} from "./routes";

/*
 * Where the panel's results come from. Two kinds:
 *
 * - A results source answers a query from a server with the shared search
 *   envelope, and says how its route keys open. Unstract's is the only one
 *   today. LLMWhisperer's portal search (PB-T18, UN-4302) uses the same
 *   envelope and becomes a second source once the LLMWhisperer shell
 *   (P2-T03, UN-4303) mounts the panel; it is not built here.
 * - A products source (cloud only) is local: typing a product's name offers
 *   to open it. Its list and navigation live in the cloud plugin, which
 *   provides one when the panel is mounted.
 */

/** A server search with the shared response envelope. */
export type SearchSource = Readonly<{
  /** Part of the query key, so two sources never share a cache entry. */
  id: string;
  search: (
    params: SearchParams,
    options: SearchRequestOptions,
  ) => Promise<SearchResponse>;
  /** Route key -> page; a key missing here shows its result without a link. */
  routes: RouteMap;
  /** Result type -> its list page, for "More". */
  lists: Readonly<Record<string, RouteTarget>>;
  /** Type key -> label, for types named only in `failed_types`. */
  labels: Readonly<Record<string, string>>;
  /** The list pages' search param; null hides "More" (see LIST_SEARCH_PARAM). */
  listSearchParam: string | null;
}>;

/** The labels the Unstract API gives each type (README, Types), plus cloud's two. */
const UNSTRACT_LABELS: Readonly<Record<string, string>> = {
  prompt_studio_project: "Prompt Studio projects",
  agentic_project: "Agentic Studio projects",
  workflow: "Workflows",
  api_deployment: "API deployments",
  etl_pipeline: "ETL pipelines",
  task_pipeline: "Task pipelines",
  review_queue: "Review queues",
  llm: "LLMs",
  vector_db: "Vector DBs",
  embedding: "Embedding",
  text_extractor: "Text Extractor",
  connector: "Connectors",
};

export const UNSTRACT_SEARCH_SOURCE: SearchSource = {
  id: "unstract",
  search: searchUnstract,
  routes: UNSTRACT_ROUTES,
  lists: UNSTRACT_LISTS,
  labels: UNSTRACT_LABELS,
  listSearchParam: LIST_SEARCH_PARAM,
};

/** One product the panel can offer to open. */
export type ProductLink = Readonly<{
  id: string;
  name: string;
  /** The product's one-line description. */
  description?: string;
  /** Defaults to the product switcher's glyph. */
  icon?: LucideIcon;
  /** The product the user is in: shown, but it cannot be opened. */
  current?: boolean;
  /** Opens the product (the switcher's chooseProduct in cloud). */
  open: () => void;
}>;

/** The products matching a query, in the order to show them; [] for none. */
export type ProductSource = (query: string) => readonly ProductLink[];
