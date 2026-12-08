import type { DataTableSort } from "@v1/components/ui/data-table";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useSearchParams } from "react-router-dom";
import type {
  FacetConfigs,
  FacetValue,
  ListFilters,
  ListState,
  ListStateConfig,
  QuickFilterConfigs,
} from "./types";
import {
  defaultListState,
  filtersAtDefault,
  listStateKey,
  normaliseValues,
  parseListState,
  sameValues,
  serializeListState,
} from "./url";

/** How long typing waits before the search reaches the URL. */
export const SEARCH_DEBOUNCE_MS = 300;

/** What `useListState` returns: the state, and the only ways to change it. */
export type ListStateHandle<
  F extends FacetConfigs = FacetConfigs,
  Q extends QuickFilterConfigs<F> = QuickFilterConfigs<F>,
> = Readonly<{
  config: ListStateConfig<F, Q>;
  /** The state in the URL: what the list shows and what to fetch. */
  state: ListState<F>;
  /** The search box's text. It reaches `state.search` after a pause in typing. */
  searchInput: string;
  /** Changes with search or filters; pass it as the table's `pagination.resetKey`. */
  key: string;
  /** Search or a filter differs from the defaults: the table's `filtered`. */
  isFiltered: boolean;
  /** The quick filters whose values are all set. */
  activeQuickFilters: readonly (keyof Q & string)[];
  /** Typing: updates `searchInput` now and the URL after a pause (now when emptied). */
  setSearch: (text: string) => void;
  /** Puts `searchInput` in the URL now (Enter). */
  commitSearch: () => void;
  setFilter: <K extends keyof F & string>(
    id: K,
    values: readonly FacetValue<F[K]>[],
  ) => void;
  /** Sets the quick filter's values, or puts those facets back to their defaults when it is on. */
  toggleQuickFilter: (id: keyof Q & string) => void;
  setSort: (sort: DataTableSort | null) => void;
  setPage: (page: number) => void;
  setPageSize: (pageSize: number) => void;
  /** Search and filters back to their defaults; sort and page size stay. */
  clear: () => void;
}>;

type WriteOptions = Readonly<{ replace?: boolean }>;

/** Whether every facet the quick filter sets holds exactly its values. */
function quickFilterActive(
  set: Readonly<Record<string, readonly string[] | undefined>>,
  filters: Readonly<Record<string, readonly string[]>>,
): boolean {
  const entries = Object.entries(set);
  return (
    entries.length > 0 &&
    entries.every(([id, values]) => sameValues(filters[id] ?? [], values ?? []))
  );
}

/**
 * A list's search, filters, sort and page, held in the URL query so a list
 * can be shared and survives a reload. The one place v1 reads and writes list
 * state in the URL; `ListToolbar` and the `DataTable` both work from it.
 *
 * Search replaces the history entry (typing is not a step back); filters,
 * sort and page add one, so Back undoes them. Any change to search, filters
 * or sort goes back to page 1.
 */
export function useListState<
  F extends FacetConfigs,
  Q extends QuickFilterConfigs<F>,
>(config: ListStateConfig<F, Q>): ListStateHandle<F, Q> {
  const [params, setParams] = useSearchParams();
  const state = useMemo(() => parseListState(config, params), [config, params]);

  // The params as last written, so two writes before a render compose.
  const paramsRef = useRef(params);
  // The query this hook last wrote. A URL that differs came from outside:
  // Back, Forward or a link.
  const ownWrite = useRef<string | null>(null);
  // Set while a commit applies an outside change, until its effects have run.
  // The DataTable resets to page 1 from an effect when its sort changes; on
  // Back that would push over the entry just restored and drop Forward, so
  // `setPage` is ignored in that window: the URL already holds the page.
  const syncingFromUrl = useRef(false);
  useLayoutEffect(() => {
    paramsRef.current = params;
    syncingFromUrl.current = params.toString() !== ownWrite.current;
    ownWrite.current = null;
  }, [params]);
  // After every commit. Effects run children first, so by now the table's
  // have seen the change.
  useEffect(() => {
    syncingFromUrl.current = false;
  });

  const write = useCallback(
    (
      update: (current: ListState<F>) => ListState<F>,
      options: WriteOptions = {},
    ) => {
      const base = paramsRef.current;
      const next = serializeListState(
        config,
        update(parseListState(config, base)),
        base,
      );
      if (next.toString() === base.toString()) {
        return;
      }
      paramsRef.current = next;
      ownWrite.current = next.toString();
      setParams(next, { replace: options.replace ?? false });
    },
    [config, setParams],
  );

  // Search: the box shows what was typed; the URL catches up after a pause.
  const [searchInput, setSearchInput] = useState(state.search);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  // The search this hook last wrote, to tell its own write from Back or a link.
  const written = useRef(state.search);
  const latestInput = useRef(searchInput);

  const cancelPending = useCallback(() => {
    clearTimeout(timer.current);
    timer.current = undefined;
  }, []);

  useEffect(() => cancelPending, [cancelPending]);

  useEffect(() => {
    if (state.search !== written.current) {
      written.current = state.search;
      cancelPending();
      latestInput.current = state.search;
      setSearchInput(state.search);
    }
  }, [state.search, cancelPending]);

  const commit = useCallback(
    (text: string) => {
      cancelPending();
      const search = text.trim();
      written.current = search;
      write((s) => (s.search === search ? s : { ...s, search, page: 1 }), {
        replace: true,
      });
    },
    [cancelPending, write],
  );

  const setSearch = useCallback(
    (text: string) => {
      latestInput.current = text;
      setSearchInput(text);
      cancelPending();
      if (text.trim() === "") {
        commit(text);
        return;
      }
      timer.current = setTimeout(() => commit(text), SEARCH_DEBOUNCE_MS);
    },
    [cancelPending, commit],
  );

  const commitSearch = useCallback(() => commit(latestInput.current), [commit]);

  const setFilter = useCallback(
    <K extends keyof F & string>(
      id: K,
      values: readonly FacetValue<F[K]>[],
    ) => {
      const facet = config.filters?.[id];
      if (!facet) {
        return;
      }
      const kept = normaliseValues(facet, values);
      write((s) => ({
        ...s,
        filters: { ...s.filters, [id]: kept } as ListFilters<F>,
        page: 1,
      }));
    },
    [config, write],
  );

  const toggleQuickFilter = useCallback(
    (id: keyof Q & string) => {
      const quick = config.quickFilters?.[id];
      if (!quick) {
        return;
      }
      const set = quick.set as Record<string, readonly string[] | undefined>;
      const resting = defaultListState(config).filters as Record<
        string,
        readonly string[]
      >;
      write((s) => {
        const current = s.filters as Record<string, readonly string[]>;
        const on = quickFilterActive(set, current);
        const filters: Record<string, readonly string[]> = { ...current };
        for (const [facetId, values] of Object.entries(set)) {
          filters[facetId] = on ? resting[facetId] : (values ?? []);
        }
        return { ...s, filters: filters as ListFilters<F>, page: 1 };
      });
    },
    [config, write],
  );

  const setSort = useCallback(
    (sort: DataTableSort | null) => write((s) => ({ ...s, sort, page: 1 })),
    [write],
  );

  const setPage = useCallback(
    (page: number) => {
      if (syncingFromUrl.current) {
        return;
      }
      write((s) => ({ ...s, page: Math.max(1, Math.floor(page)) }));
    },
    [write],
  );

  const setPageSize = useCallback(
    (pageSize: number) => write((s) => ({ ...s, pageSize, page: 1 })),
    [write],
  );

  const clear = useCallback(() => {
    cancelPending();
    written.current = "";
    latestInput.current = "";
    setSearchInput("");
    const resting = defaultListState(config);
    write((s) => ({ ...s, search: "", filters: resting.filters, page: 1 }));
  }, [cancelPending, config, write]);

  const activeQuickFilters = useMemo(
    () =>
      Object.entries(config.quickFilters ?? {})
        .filter(([, quick]) =>
          quickFilterActive(
            quick.set as Record<string, readonly string[] | undefined>,
            state.filters as Record<string, readonly string[]>,
          ),
        )
        .map(([id]) => id as keyof Q & string),
    [config, state.filters],
  );

  return {
    config,
    state,
    searchInput,
    key: listStateKey(state),
    isFiltered: state.search !== "" || !filtersAtDefault(config, state.filters),
    activeQuickFilters,
    setSearch,
    commitSearch,
    setFilter,
    toggleQuickFilter,
    setSort,
    setPage,
    setPageSize,
    clear,
  };
}
