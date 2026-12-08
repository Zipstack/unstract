import type { DataTableSort } from "@v1/components/ui/data-table";

/** One value a facet offers. */
export type FacetOption<V extends string = string> = Readonly<{
  value: V;
  label: string;
}>;

/** One facet filter: a chip that opens a menu of values. */
export type FacetConfig<V extends string = string> = Readonly<{
  /** The chip's label and the menu's heading ("Status"). */
  label: string;
  /**
   * The values, in menu order. A URL value not listed here is dropped. Leave
   * it out when the values come from the server (owners): the page passes
   * them to `ListToolbar` as `options`, and any value in the URL is kept.
   */
  options?: readonly FacetOption<V>[];
  /** Several values at once (checkboxes) instead of one (radios). Default false. */
  multiple?: boolean;
  /** The "no filter" row and the chip's value when nothing is picked. Default "All". */
  allLabel?: string;
  /** The values the list starts with, and what Clear goes back to. Default none. */
  defaultValue?: readonly NoInfer<V>[];
}>;

export type FacetConfigs = Readonly<Record<string, FacetConfig>>;

/** The value type of a facet: its option values, or `string` without static options. */
export type FacetValue<C> = C extends {
  readonly options: readonly (infer O)[];
}
  ? O extends { readonly value: infer V extends string }
    ? V
    : string
  : string;

/** The selected values of every facet; an empty array is "All". */
export type ListFilters<F extends FacetConfigs> = {
  readonly [K in keyof F]: readonly FacetValue<F[K]>[];
};

/** A named preset ("Failing only") that sets some facets to fixed values. */
export type QuickFilterConfig<F extends FacetConfigs> = Readonly<{
  label: string;
  set: Partial<ListFilters<F>>;
}>;

export type QuickFilterConfigs<F extends FacetConfigs> = Readonly<
  Record<string, QuickFilterConfig<F>>
>;

/** A field the sort menu offers; `columnId` is the DataTable column it sorts. */
export type SortOption = Readonly<{ columnId: string; label: string }>;

export type ListStateConfig<
  F extends FacetConfigs = FacetConfigs,
  Q extends QuickFilterConfigs<F> = QuickFilterConfigs<F>,
> = Readonly<{
  filters?: F;
  quickFilters?: Q;
  /**
   * The sortable fields, in menu order. A URL sort on any other column is
   * dropped. Leave it out for a list with no sort menu: then any column id
   * in the URL is kept and the table ignores one it does not know.
   */
  sorts?: readonly SortOption[];
  /** The sort the list starts with. Default none. */
  defaultSort?: DataTableSort | null;
  /** Rows per page when the URL does not say. Default 25. */
  defaultPageSize?: number;
  /** The page sizes a URL may ask for. Default 10, 25, 50 and 100, as the table offers. */
  pageSizes?: readonly number[];
  /** Put before every parameter name, for a page that holds two lists ("runs."). */
  prefix?: string;
}>;

/** What a list shows: the parsed, typed form of its URL. */
export type ListState<F extends FacetConfigs = FacetConfigs> = Readonly<{
  search: string;
  filters: ListFilters<F>;
  sort: DataTableSort | null;
  /** 1-based. */
  page: number;
  pageSize: number;
}>;

/** One facet's counts, from the page (PB-T13 aggregates). */
export type FacetCounts<V extends string = string> = Readonly<{
  /** Shown on the "All" row. */
  total?: number;
  values: Readonly<Partial<Record<V, number>>>;
}>;

/**
 * Counts on the facet menus: still loading, not available (the menus work
 * without them), or ready. A facet missing from `facets` shows none.
 */
export type ListCounts<F extends FacetConfigs = FacetConfigs> =
  | Readonly<{ state: "loading" }>
  | Readonly<{ state: "unavailable" }>
  | Readonly<{
      state: "ready";
      facets: { readonly [K in keyof F]?: FacetCounts<FacetValue<F[K]>> };
    }>;

/** Runtime options for facets whose values come from the server. */
export type ListOptions<F extends FacetConfigs = FacetConfigs> = {
  readonly [K in keyof F]?: readonly FacetOption<FacetValue<F[K]>>[];
};
