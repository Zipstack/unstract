import type {
  DataTableColumn,
  DataTableSort,
} from "@v1/components/ui/data-table";
import {
  compareSortValues,
  sortValue,
} from "@v1/components/ui/data-table/columns";
import { describe, expect, it } from "vitest";
import { clientRows } from "./clientRows";

type Row = Readonly<{
  id: string;
  name: string;
  runs: number | null;
  at: Date | null;
  owner: string;
}>;

const COLUMNS: readonly DataTableColumn<Row>[] = [
  { id: "name", header: "Name", sortKey: "name", cell: (r) => r.name },
  { id: "runs", header: "Runs", sortKey: "runs", cell: (r) => r.runs },
  { id: "at", header: "At", sortKey: (r) => r.at, cell: () => null },
  { id: "owner", header: "Owner", cell: (r) => r.owner },
];

const ROWS: readonly Row[] = [
  { id: "a", name: "run 10", runs: 3, at: new Date("2026-01-02"), owner: "x" },
  { id: "b", name: "Run 2", runs: null, at: new Date("invalid"), owner: "y" },
  {
    id: "c",
    name: "run 1",
    runs: Number.NaN,
    at: new Date("2026-01-01"),
    owner: "x",
  },
  { id: "d", name: "other", runs: 1, at: null, owner: "y" },
];

const ids = (rows: readonly Row[]) => rows.map((r) => r.id);

function run(
  sort: DataTableSort | null,
  extra: Partial<Parameters<typeof clientRows<Row>>[1]> = {},
) {
  return clientRows(ROWS, {
    paging: { mode: "client", limit: 100 },
    columns: COLUMNS,
    getRowLabel: (r) => r.name,
    search: "",
    sort,
    page: 1,
    pageSize: 25,
    ...extra,
  });
}

describe("clientRows", () => {
  it("shows the last page for a page past the end, never an empty one", () => {
    const shown = run(
      { columnId: "name", direction: "asc" },
      {
        page: 9,
        pageSize: 3,
      },
    );
    expect(ids(shown.rows)).toEqual(["a"]);
    expect(shown.total).toBe(4);
  });

  it("sorts text case-blind and numeric-aware", () => {
    expect(ids(run({ columnId: "name", direction: "asc" }).rows)).toEqual([
      "d",
      "c",
      "b",
      "a",
    ]);
    expect(ids(run({ columnId: "name", direction: "desc" }).rows)).toEqual([
      "a",
      "b",
      "c",
      "d",
    ]);
  });

  it("puts missing values (null, NaN, invalid dates) last in both directions", () => {
    expect(ids(run({ columnId: "runs", direction: "asc" }).rows)).toEqual([
      "d",
      "a",
      "b",
      "c",
    ]);
    expect(ids(run({ columnId: "runs", direction: "desc" }).rows)).toEqual([
      "a",
      "d",
      "b",
      "c",
    ]);
    expect(ids(run({ columnId: "at", direction: "asc" }).rows)).toEqual([
      "c",
      "a",
      "b",
      "d",
    ]);
  });

  it("keeps the order for no sort, an unknown column or one that cannot sort", () => {
    const original = ids(ROWS);
    expect(ids(run(null).rows)).toEqual(original);
    expect(ids(run({ columnId: "nope", direction: "asc" }).rows)).toEqual(
      original,
    );
    expect(ids(run({ columnId: "owner", direction: "asc" }).rows)).toEqual(
      original,
    );
  });

  it("searches the label by default, or with the page's matcher, and filters", () => {
    expect(ids(run(null, { search: "  RUN " }).rows)).toEqual(["a", "b", "c"]);
    expect(
      ids(
        run(null, {
          search: "Y",
          paging: {
            mode: "client",
            limit: 100,
            matchesSearch: (r, s) => r.owner === s,
            matchesFilters: (r) => r.id !== "d",
          },
        }).rows,
      ),
    ).toEqual(["b"]);
  });

  it("pages, counts the matches and states when the limit cut rows", () => {
    const paged = run(null, { page: 2, pageSize: 3 });
    expect(ids(paged.rows)).toEqual(["d"]);
    expect(paged.total).toBe(4);
    expect(paged.truncated).toBe(false);
    const capped = run(null, { paging: { mode: "client", limit: 2 } });
    expect(ids(capped.rows)).toEqual(["a", "b"]);
    expect(capped.total).toBe(2);
    expect(capped.truncated).toBe(true);
  });

  it("sorts a column of mixed numbers and text as text, as the table does", () => {
    const mixed: readonly DataTableColumn<Row>[] = [
      {
        id: "mixed",
        header: "Mixed",
        sortKey: (r) => (r.id === "b" ? "Unknown" : (r.runs ?? 0)),
        cell: () => null,
      },
    ];
    const sorted = clientRows(
      ROWS.map((r) => ({ ...r, runs: r.runs ?? 7 })).filter(
        (r) => !Number.isNaN(r.runs),
      ),
      {
        paging: { mode: "client", limit: 100 },
        columns: mixed,
        getRowLabel: (r) => r.name,
        search: "",
        sort: { columnId: "mixed", direction: "asc" },
        page: 1,
        pageSize: 25,
      },
    );
    // 1, 3, then "Unknown": numbers before letters, compared as text.
    expect(ids(sorted.rows)).toEqual(["d", "a", "b"]);
  });

  it("orders a column of mixed dates and numbers as the table does", () => {
    // By value the date (2026) comes first; as text "2000000000000" does.
    const values: Record<string, Date | number> = {
      a: new Date("2026-01-02"),
      d: 2_000_000_000_000,
    };
    const mixed: DataTableColumn<Row> = {
      id: "mixed",
      header: "Mixed",
      sortKey: (r) => values[r.id] ?? null,
      cell: () => null,
    };
    const rows = ROWS.filter((r) => r.id in values);
    const table = [...rows].sort((x, y) => {
      const a = sortValue(mixed, x) ?? null;
      const b = sortValue(mixed, y) ?? null;
      return a === null || b === null ? 0 : compareSortValues(a, b);
    });
    const listed = clientRows(rows, {
      paging: { mode: "client", limit: 100 },
      columns: [mixed],
      getRowLabel: (r) => r.name,
      search: "",
      sort: { columnId: "mixed", direction: "asc" },
      page: 1,
      pageSize: 25,
    });
    expect(ids(listed.rows)).toEqual(ids(table));
    expect(ids(table)).toEqual(["d", "a"]);
  });

  it("searches past the limit, so a row it cut is found by searching", () => {
    const found = run(null, {
      search: "other",
      paging: { mode: "client", limit: 2 },
    });
    expect(ids(found.rows)).toEqual(["d"]);
    expect(found.truncated).toBe(false);
  });

  it("caps after sorting: the first rows in the list's order", () => {
    const capped = run(
      { columnId: "name", direction: "asc" },
      { paging: { mode: "client", limit: 2 } },
    );
    expect(ids(capped.rows)).toEqual(["d", "c"]);
    expect(capped.truncated).toBe(true);
  });
});
