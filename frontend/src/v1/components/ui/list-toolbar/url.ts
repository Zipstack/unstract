import type { DataTableSort } from "@v1/components/ui/data-table";
import type {
  FacetConfig,
  FacetConfigs,
  ListFilters,
  ListState,
  ListStateConfig,
  QuickFilterConfigs,
} from "./types";

/*
 * The URL form of a list's state, and back. Pure, so the round trip is tested
 * without a router. The format:
 *
 *   ?q=masa&status=success&status=error&sort=-lastRun&page=2&pageSize=50
 *
 * - A value equal to its default is left out, so a list at rest has a clean URL.
 * - A multi-value facet repeats its key; values keep the menu's order.
 * - A key with only an empty value (`status=`) is "All" on a facet whose
 *   default is not empty, and "no sort" when the list has a default sort.
 * - `sort` is the column id, with `-` before it for descending.
 * - Parsing never throws: a value it does not know is dropped, and a facet or
 *   sort left with nothing valid falls back to its default.
 * - Parameters the list does not own (a drawer's `?id=`) are kept.
 */

export const DEFAULT_PAGE_SIZE = 25;
export const DEFAULT_PAGE_SIZES: readonly number[] = [10, 25, 50, 100];

const RESERVED = ["q", "sort", "page", "pageSize"] as const;

type AnyConfig = ListStateConfig<
  FacetConfigs,
  QuickFilterConfigs<FacetConfigs>
>;

/** The URL parameter names of a list. */
export function paramNames(config: AnyConfig) {
  const prefix = config.prefix ?? "";
  return {
    search: `${prefix}q`,
    sort: `${prefix}sort`,
    page: `${prefix}page`,
    pageSize: `${prefix}pageSize`,
    facet: (id: string) => `${prefix}${id}`,
  };
}

function facetEntries(config: AnyConfig): [string, FacetConfig][] {
  return Object.entries(config.filters ?? {});
}

/**
 * The list's own parameters as a string, so a URL change made by something
 * else (a drawer's `?id=`, a second list) can be told from one to this list.
 */
export function ownParamsKey(
  config: AnyConfig,
  params: URLSearchParams,
): string {
  const names = paramNames(config);
  const owned = [
    names.search,
    names.sort,
    names.page,
    names.pageSize,
    ...facetEntries(config).map(([id]) => names.facet(id)),
  ];
  return JSON.stringify(owned.map((name) => params.getAll(name)));
}

/**
 * Checks a list's config once, where it is declared, so a typo fails on the
 * first render of any test that uses it rather than as a quietly empty filter.
 * Returns the config unchanged, with its literal types kept for inference.
 */
export function defineListState<
  const F extends FacetConfigs = Record<never, FacetConfig>,
  const Q extends QuickFilterConfigs<F> = Record<never, never>,
>(config: ListStateConfig<F, Q>): ListStateConfig<F, Q> {
  const problems = listConfigProblems(config as AnyConfig);
  if (problems.length > 0) {
    throw new Error(`Invalid list state config: ${problems.join("; ")}`);
  }
  return config;
}

function facetProblems(id: string, facet: FacetConfig): string[] {
  const problems: string[] = [];
  if ((RESERVED as readonly string[]).includes(id)) {
    problems.push(`facet "${id}" uses a reserved parameter name`);
  }
  const values = facet.options?.map((o) => o.value);
  if (values?.includes("")) {
    problems.push(`facet "${id}" has an empty option value`);
  }
  if (values && new Set(values).size !== values.length) {
    problems.push(`facet "${id}" repeats an option value`);
  }
  const defaults = facet.defaultValue ?? [];
  if (new Set(defaults).size !== defaults.length) {
    problems.push(`facet "${id}" repeats a default value`);
  }
  if (!facet.multiple && defaults.length > 1) {
    problems.push(`single-value facet "${id}" has several defaults`);
  }
  if (values && defaults.some((v) => !values.includes(v))) {
    problems.push(`facet "${id}" defaults to a value it does not offer`);
  }
  return problems;
}

function quickFilterProblems(
  config: AnyConfig,
  id: string,
  set: Readonly<Record<string, readonly string[] | undefined>>,
): string[] {
  const problems: string[] = [];
  const entries = Object.entries(set).map(
    ([facetId, values]) => [facetId, values ?? []] as const,
  );
  for (const [facetId, values] of entries) {
    const facet = config.filters?.[facetId];
    if (new Set(values).size !== values.length) {
      problems.push(`quick filter "${id}" repeats a value on "${facetId}"`);
    }
    if (!facet) {
      problems.push(`quick filter "${id}" sets unknown facet "${facetId}"`);
      continue;
    }
    if (!facet.multiple && values.length > 1) {
      problems.push(
        `quick filter "${id}" sets several values on single-value facet "${facetId}"`,
      );
    }
    // Normalising would drop it, so the quick filter could never turn on.
    const offered = facet.options?.map((o) => o.value);
    if (offered && values.some((v) => !offered.includes(v))) {
      problems.push(
        `quick filter "${id}" sets a value "${facetId}" does not offer`,
      );
    }
  }
  // Turning it off restores the defaults, so one that sets only defaults
  // would be on at rest and could never be turned off.
  const atDefaults = entries.every(([facetId, values]) =>
    sameValues(values, config.filters?.[facetId]?.defaultValue ?? []),
  );
  if (atDefaults) {
    problems.push(`quick filter "${id}" sets only the facets' defaults`);
  }
  return problems;
}

/** Every problem with a config; empty when it is valid. */
export function listConfigProblems(config: AnyConfig): string[] {
  const problems = facetEntries(config).flatMap(([id, facet]) =>
    facetProblems(id, facet),
  );
  for (const [id, quick] of Object.entries(config.quickFilters ?? {})) {
    problems.push(...quickFilterProblems(config, id, quick.set));
  }
  const defaultSort = config.defaultSort?.columnId;
  const sortIds = config.sorts?.map((s) => s.columnId);
  if (defaultSort !== undefined && sortIds && !sortIds.includes(defaultSort)) {
    problems.push(`default sort "${defaultSort}" is not in sorts`);
  }
  // The implicit default too: a table must offer the size it starts with.
  const size = config.defaultPageSize ?? DEFAULT_PAGE_SIZE;
  if (!(config.pageSizes ?? DEFAULT_PAGE_SIZES).includes(size)) {
    problems.push(`default page size ${size} is not in pageSizes`);
  }
  return problems;
}

/** The state of a list with nothing in its URL. */
export function defaultListState<F extends FacetConfigs>(
  config: ListStateConfig<F, QuickFilterConfigs<F>>,
): ListState<F> {
  const filters: Record<string, readonly string[]> = {};
  for (const [id, facet] of facetEntries(config as AnyConfig)) {
    filters[id] = facet.defaultValue ?? [];
  }
  return {
    search: "",
    filters: filters as ListFilters<F>,
    sort: config.defaultSort ?? null,
    page: 1,
    pageSize: config.defaultPageSize ?? DEFAULT_PAGE_SIZE,
  };
}

/**
 * Keeps the valid values without repeats: a multi-value facet in its option
 * order, a single-value facet its first valid value as given.
 */
export function normaliseValues(
  facet: FacetConfig,
  values: readonly string[],
): string[] {
  const offered = facet.options?.map((o) => o.value);
  const valid = [
    ...new Set(
      values.filter((v) => v !== "" && (!offered || offered.includes(v))),
    ),
  ];
  if (!facet.multiple) {
    return valid.slice(0, 1);
  }
  return offered ? offered.filter((v) => valid.includes(v)) : valid;
}

/**
 * Whether the list can sort on a column: any column when it has no `sorts`,
 * otherwise only the ones `sorts` lists.
 */
export function sortOffered(config: AnyConfig, columnId: string): boolean {
  return !config.sorts || config.sorts.some((s) => s.columnId === columnId);
}

function parseSort(
  config: AnyConfig,
  raw: string | null,
): DataTableSort | null {
  const fallback = config.defaultSort ?? null;
  if (raw === null) {
    return fallback;
  }
  if (raw === "") {
    return null;
  }
  const descending = raw.startsWith("-");
  const columnId = descending ? raw.slice(1) : raw;
  return columnId !== "" && sortOffered(config, columnId)
    ? { columnId, direction: descending ? "desc" : "asc" }
    : fallback;
}

function parsePositiveInt(raw: string | null): number | null {
  if (raw === null || !/^[1-9]\d{0,8}$/.test(raw)) {
    return null;
  }
  return Number(raw);
}

/** Reads a list's state from its URL; never throws. */
export function parseListState<F extends FacetConfigs>(
  config: ListStateConfig<F, QuickFilterConfigs<F>>,
  params: URLSearchParams,
): ListState<F> {
  const any = config as AnyConfig;
  const names = paramNames(any);
  const defaults = defaultListState(config);
  const filters: Record<string, readonly string[]> = {};
  for (const [id, facet] of facetEntries(any)) {
    const raw = params.getAll(names.facet(id));
    const fallback = (defaults.filters as Record<string, readonly string[]>)[
      id
    ];
    if (raw.length === 0) {
      filters[id] = fallback;
    } else if (raw.every((v) => v === "")) {
      filters[id] = [];
    } else {
      const kept = normaliseValues(facet, raw);
      filters[id] = kept.length > 0 ? kept : fallback;
    }
  }
  const sizes = any.pageSizes ?? DEFAULT_PAGE_SIZES;
  const pageSize = parsePositiveInt(params.get(names.pageSize));
  return {
    search: (params.get(names.search) ?? "").trim(),
    filters: filters as ListFilters<F>,
    sort: parseSort(any, params.get(names.sort)),
    page: parsePositiveInt(params.get(names.page)) ?? 1,
    pageSize:
      pageSize !== null && sizes.includes(pageSize)
        ? pageSize
        : defaults.pageSize,
  };
}

/** Whether two value lists hold the same values, in any order, repeats ignored. */
export function sameValues(
  a: readonly string[],
  b: readonly string[],
): boolean {
  const left = new Set(a);
  const right = new Set(b);
  return left.size === right.size && [...left].every((v) => right.has(v));
}

function sameSort(a: DataTableSort | null, b: DataTableSort | null): boolean {
  return (
    a === b || (a?.columnId === b?.columnId && a?.direction === b?.direction)
  );
}

/** Repeats the key per value; no values is the key with an empty value. */
function appendFacet(
  params: URLSearchParams,
  name: string,
  values: readonly string[],
): void {
  if (values.length === 0) {
    params.append(name, "");
  }
  for (const value of values) {
    params.append(name, value);
  }
}

/** `name`, `-name` for descending, or empty for no sort. */
function sortParam(sort: DataTableSort | null): string {
  if (!sort) {
    return "";
  }
  return sort.direction === "desc" ? `-${sort.columnId}` : sort.columnId;
}

/**
 * Writes a list's state into a copy of `base`: the list's own parameters are
 * replaced and every other parameter is kept.
 */
export function serializeListState<F extends FacetConfigs>(
  config: ListStateConfig<F, QuickFilterConfigs<F>>,
  state: ListState<F>,
  base: URLSearchParams,
): URLSearchParams {
  const any = config as AnyConfig;
  const names = paramNames(any);
  const defaults = defaultListState(config);
  const next = new URLSearchParams(base);
  const facets = facetEntries(any);
  for (const name of [names.search, names.sort, names.page, names.pageSize]) {
    next.delete(name);
  }
  for (const [id] of facets) {
    next.delete(names.facet(id));
  }

  const search = state.search.trim();
  if (search !== "") {
    next.set(names.search, search);
  }
  const current = state.filters as Record<string, readonly string[]>;
  const resting = defaults.filters as Record<string, readonly string[]>;
  for (const [id, facet] of facets) {
    const values = normaliseValues(facet, current[id] ?? []);
    if (!sameValues(values, resting[id])) {
      appendFacet(next, names.facet(id), values);
    }
  }
  if (!sameSort(state.sort, defaults.sort)) {
    next.set(names.sort, sortParam(state.sort));
  }
  if (state.page > 1) {
    next.set(names.page, String(state.page));
  }
  if (state.pageSize !== defaults.pageSize) {
    next.set(names.pageSize, String(state.pageSize));
  }
  return next;
}

/** Whether every facet holds its default. */
export function filtersAtDefault<F extends FacetConfigs>(
  config: ListStateConfig<F, QuickFilterConfigs<F>>,
  filters: ListFilters<F>,
): boolean {
  const resting = defaultListState(config).filters as Record<
    string,
    readonly string[]
  >;
  const current = filters as Record<string, readonly string[]>;
  return Object.keys(resting).every((id) =>
    sameValues(current[id] ?? [], resting[id]),
  );
}

function byText(a: string, b: string): number {
  return a.localeCompare(b);
}

/**
 * A stable string of what narrows the rows (search and filters), for the
 * DataTable's `pagination.resetKey`. Sort and pages are left out: the table
 * handles those itself. Not a query key, since a server query depends on them.
 */
export function listStateKey<F extends FacetConfigs>(
  state: ListState<F>,
): string {
  const filters = Object.entries(
    state.filters as Record<string, readonly string[]>,
  )
    .map(([id, values]) => [id, [...values].sort(byText)] as const)
    .sort(([a], [b]) => byText(a, b));
  return JSON.stringify([state.search, filters]);
}

/**
 * A sort as a Django REST Framework `ordering` value: `-name` for
 * descending. `fields` maps a column id to the API's field name where they
 * differ. No sort gives `undefined`, so the parameter is left out.
 */
export function toOrdering(
  sort: DataTableSort | null,
  fields: Readonly<Record<string, string>> = {},
): string | undefined {
  if (!sort) {
    return undefined;
  }
  // Own keys only: a column id from the URL may be "constructor".
  const field = Object.hasOwn(fields, sort.columnId)
    ? fields[sort.columnId]
    : sort.columnId;
  return `${sort.direction === "desc" ? "-" : ""}${field}`;
}
