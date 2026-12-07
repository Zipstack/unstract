/*
 * Global search (P2-T10, UN-4278). Not mounted yet: the app shell (P2-T01,
 * unstract#2554) adds a `search` slot to its top bar, and a follow-up drops
 * `<GlobalSearch resolveUrl={…} />` into it, with cloud's `products` source.
 */
export { GlobalSearch, type GlobalSearchProps } from "./GlobalSearch";
export {
  GlobalSearchPanel,
  type GlobalSearchPanelProps,
  SEARCH_DEBOUNCE_MS,
} from "./GlobalSearchPanel";
export {
  GlobalSearchTrigger,
  type GlobalSearchTriggerProps,
} from "./GlobalSearchTrigger";
export {
  LIST_SEARCH_PARAM,
  type RouteMap,
  type RouteTarget,
  type SearchUrlResolver,
} from "./routes";
export { useGlobalSearchShortcut } from "./shortcut";
export {
  type ProductLink,
  type ProductSource,
  type SearchSource,
  UNSTRACT_SEARCH_SOURCE,
} from "./sources";
