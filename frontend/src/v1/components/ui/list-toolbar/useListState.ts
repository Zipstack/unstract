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
  DEFAULT_PAGE_SIZES,
  defaultListState,
  filtersAtDefault,
  listStateKey,
  normaliseValues,
  ownParamsKey,
  parseListState,
  sameValues,
  serializeListState,
  sortOffered,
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
 * sort, page and page size add one, so Back undoes them. Any change to
 * search, filters or sort goes back to page 1; a page size change keeps the
 * first row on screen in view.
 */
export function useListState<
  F extends FacetConfigs,
  Q extends QuickFilterConfigs<F>,
>(config: ListStateConfig<F, Q>): ListStateHandle<F, Q> {
  const [params, setParams] = useSearchParams();
  const state = useMemo(() => parseListState(config, params), [config, params]);

  // Search: the box shows what was typed; the URL catches up after a pause.
  const [searchInput, setSearchInput] = useState(state.search);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const latestInput = useRef(searchInput);

  const cancelPending = useCallback(() => {
    clearTimeout(timer.current);
    timer.current = undefined;
  }, []);

  useEffect(() => cancelPending, [cancelPending]);

  // The params as last written, so two writes before a render compose.
  const paramsRef = useRef(params);
  // This list's own parameters as last seen or written. A change to them that
  // this hook did not write came from Back, Forward or a link. Changes to
  // other parameters (a drawer's `?id=`, a second list) are not this list's.
  const ownParams = useRef(ownParamsKey(config, params));
  // Set while a commit applies an outside change of sort, until its effects
  // have run. The DataTable asks for page 1 from an effect when its sort
  // changes; on Back that would push over the entry just restored and drop
  // Forward, so `setPage(1)` is ignored in that window: the URL already holds
  // the page. Other pages still go through, so Pagination can bring a pasted
  // `?page=9` into range.
  const restoringSort = useRef(false);
  const sortKey = JSON.stringify(state.sort);
  const lastSortKey = useRef(sortKey);
  useLayoutEffect(() => {
    paramsRef.current = params;
    const own = ownParamsKey(config, params);
    const outside = own !== ownParams.current;
    ownParams.current = own;
    restoringSort.current = outside && sortKey !== lastSortKey.current;
    lastSortKey.current = sortKey;
    if (outside) {
      // The URL wins: a search still waiting would replace the entry just
      // restored, even when Back changed only a filter.
      cancelPending();
      latestInput.current = state.search;
      setSearchInput(state.search);
    }
  }, [config, params, sortKey, state.search, cancelPending]);
  // Set by a page-size write until the next commit. Pagination asks for the
  // page that keeps the first row in view in the same handler, and that page
  // belongs to the size's entry, so one Back undoes both.
  const sizeWritten = useRef(false);
  // True from this hook's layout effects to its passive effects: the window in
  // which the children's effects run. A page asked for there is a correction,
  // not a step: Pagination bringing a page past the end into range once the
  // count arrives or shrinks. Pushing it would make Back land on the page past
  // the end, which is corrected and pushed again, so Back could not leave.
  const inEffects = useRef(false);
  useLayoutEffect(() => {
    inEffects.current = true;
  });
  // After every commit. Effects run children first, so by now the table's
  // have seen the change.
  useEffect(() => {
    restoringSort.current = false;
    sizeWritten.current = false;
    inEffects.current = false;
  });

  const write = useCallback(
    (
      update: (current: ListState<F>) => ListState<F>,
      options: WriteOptions = {},
    ): boolean => {
      const base = paramsRef.current;
      const next = serializeListState(
        config,
        update(parseListState(config, base)),
        base,
      );
      if (next.toString() === base.toString()) {
        return false;
      }
      paramsRef.current = next;
      ownParams.current = ownParamsKey(config, next);
      setParams(next, { replace: options.replace ?? false });
      return true;
    },
    [config, setParams],
  );

  const commit = useCallback(
    (text: string) => {
      cancelPending();
      const search = text.trim();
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
    (sort: DataTableSort | null) => {
      // The URL drops a sort on a column `sorts` leaves out, so writing one
      // would leave the header unchanged and a dead parameter in the URL.
      if (sort && !sortOffered(config, sort.columnId)) {
        console.warn(
          `[v1 list] sort on column "${sort.columnId}" ignored: add it to the list's \`sorts\` to make it sortable`,
        );
        return;
      }
      write((s) => ({ ...s, sort, page: 1 }));
    },
    [config, write],
  );

  const setPage = useCallback(
    (page: number) => {
      if (restoringSort.current && page === 1) {
        return;
      }
      write((s) => ({ ...s, page: Math.max(1, Math.floor(page)) }), {
        replace: sizeWritten.current || inEffects.current,
      });
    },
    [write],
  );

  const setPageSize = useCallback(
    (pageSize: number) => {
      // The URL drops a size `pageSizes` leaves out, so writing one would
      // reset the page and snap the selector back to the default.
      if (!(config.pageSizes ?? DEFAULT_PAGE_SIZES).includes(pageSize)) {
        console.warn(
          `[v1 list] page size ${pageSize} ignored: add it to the list's \`pageSizes\`, and pass \`pageSizeOptions: list.config.pageSizes\` to the table`,
        );
        return;
      }
      // Keep the first row on screen in view, as Pagination does. Pagination
      // sends that page only when it differs from the current one, so the
      // size must not reset the page on its own.
      const update = (s: ListState<F>): ListState<F> => ({
        ...s,
        pageSize,
        page: Math.floor(((s.page - 1) * s.pageSize) / pageSize) + 1,
      });
      if (write(update)) {
        sizeWritten.current = true;
      }
    },
    [config, write],
  );

  const clear = useCallback(() => {
    cancelPending();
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
