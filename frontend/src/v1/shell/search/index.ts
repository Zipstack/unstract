/* Global search components and extension-point types. */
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
  type SearchPageKey,
  type SearchUrlResolver,
} from "./routes";
export { useGlobalSearchShortcut } from "./shortcut";
export {
  type ProductLink,
  type ProductSource,
  type SearchSource,
  UNSTRACT_SEARCH_SOURCE,
} from "./sources";
