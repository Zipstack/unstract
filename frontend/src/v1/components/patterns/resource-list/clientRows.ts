import type {
  DataTableColumn,
  DataTableSort,
  DataTableSortValue,
} from "@v1/components/ui/data-table";
import type { ResourceListPaging } from "./types";

type ClientPaging<TRow> = Extract<ResourceListPaging<TRow>, { mode: "client" }>;

export type ClientRowsInput<TRow> = Readonly<{
  paging: ClientPaging<TRow>;
  columns: readonly DataTableColumn<TRow>[];
  getRowLabel: (row: TRow) => string;
  search: string;
  sort: DataTableSort | null;
  page: number;
  pageSize: number;
}>;

export type ClientRows<TRow> = Readonly<{
  /** The rows on the current page. */
  rows: readonly TRow[];
  /** Rows shown across every page: the matches, up to the limit. */
  total: number;
  /** The rows shown across every page, sorted: the matches, up to the limit. */
  matching: readonly TRow[];
  /** More rows match than the stated limit; the rest are not shown. */
  truncated: boolean;
}>;

const collator = new Intl.Collator(undefined, {
  numeric: true,
  sensitivity: "base",
});

// As the data table sorts: NaN and an invalid date count as missing.
function normalise(value: DataTableSortValue | undefined): DataTableSortValue {
  if (value === undefined || value === null) {
    return null;
  }
  if (value instanceof Date) {
    return Number.isNaN(value.getTime()) ? null : value.getTime();
  }
  if (typeof value === "number" && Number.isNaN(value)) {
    return null;
  }
  return value;
}

/**
 * Two present values, as the data table compares them: numbers (dates are
 * numbers by now) and booleans by value when both are that type; text, and
 * mixed types as text, case-blind and numeric-aware ("run 2" before "run 10").
 */
function compareValues(
  x: Exclude<DataTableSortValue, null>,
  y: Exclude<DataTableSortValue, null>,
): number {
  if (typeof x === "number" && typeof y === "number") {
    return x - y;
  }
  if (typeof x === "boolean" && typeof y === "boolean") {
    return Number(x) - Number(y);
  }
  return collator.compare(String(x), String(y));
}

function sortValueOf<TRow>(
  column: DataTableColumn<TRow>,
  row: TRow,
): DataTableSortValue | undefined {
  const key = column.sortKey;
  if (typeof key === "function") {
    return key(row);
  }
  return key === undefined
    ? undefined
    : (row[key as keyof TRow] as DataTableSortValue | undefined);
}

function sortRows<TRow>(
  rows: readonly TRow[],
  columns: readonly DataTableColumn<TRow>[],
  sort: DataTableSort | null,
): readonly TRow[] {
  const column = sort && columns.find((c) => c.id === sort.columnId);
  if (!sort || !column?.sortKey) {
    return rows;
  }
  const sign = sort.direction === "asc" ? 1 : -1;
  return [...rows].sort((a, b) => {
    const x = normalise(sortValueOf(column, a));
    const y = normalise(sortValueOf(column, b));
    // Missing last whichever way the column sorts.
    if (x === null && y === null) {
      return 0;
    }
    if (x === null || y === null) {
      return x === null ? 1 : -1;
    }
    return sign * compareValues(x, y);
  });
}

/**
 * Searches, filters, sorts and pages an endpoint's whole list in the
 * browser, up to the page spec's stated limit.
 */
export function clientRows<TRow>(
  all: readonly TRow[],
  {
    paging,
    columns,
    getRowLabel,
    search,
    sort,
    page,
    pageSize,
  }: ClientRowsInput<TRow>,
): ClientRows<TRow> {
  const needle = search.trim().toLowerCase();
  const matchesSearch =
    paging.matchesSearch ??
    ((row: TRow) => getRowLabel(row).toLowerCase().includes(needle));
  // Search and filters reach every row; only what is shown is capped, so a
  // row past the limit is found by searching for it, as the footer says.
  const matching = all.filter(
    (row) =>
      (needle === "" || matchesSearch(row, needle)) &&
      (paging.matchesFilters?.(row) ?? true),
  );
  const truncated = matching.length > paging.limit;
  const ordered = sortRows(matching, columns, sort);
  const sorted = truncated ? ordered.slice(0, paging.limit) : ordered;
  // A page past the end shows the last page while the table corrects the
  // URL, never an empty table for one render.
  const lastPage = Math.max(Math.ceil(sorted.length / pageSize), 1);
  const start = (Math.min(Math.max(page, 1), lastPage) - 1) * pageSize;
  return {
    rows: sorted.slice(start, start + pageSize),
    total: sorted.length,
    matching: sorted,
    truncated,
  };
}
