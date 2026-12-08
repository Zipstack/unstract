import { Button } from "@v1/components/ui/button";
import { DataTable, type DataTableColumn } from "@v1/components/ui/data-table";
import type { JSX, ReactElement } from "react";
import { type FacetCountsView, FacetFilter } from "./FacetFilter";
import { ListToolbar } from "./ListToolbar";
import type { FacetConfig, ListCounts } from "./types";
import { defineListState } from "./url";
import { useListState } from "./useListState";

/*
 * Every variant and state of the list toolbar, for the component gallery
 * (P1-T01, not merged yet: register these there, where each entry is shown in
 * Light, Dark and Unstract). Until then markup.test.tsx renders each one,
 * snapshots its markup and runs the accessibility scan on it in all three
 * modes. The toolbar keeps its state in the URL, so an entry names the URL it
 * starts at (`route`) and renders inside the app's router, as `renderV1`
 * gives it; it cannot carry a router of its own, since routers do not nest.
 */

export type ListToolbarGalleryEntry = Readonly<{
  name: string;
  element: ReactElement;
  /** The URL the entry starts at. Default `/`. */
  route?: string;
}>;

/** The API Deployments list of frames A01 to A12 (page 1078:935). */
export const DEPLOYMENT_LIST = defineListState({
  filters: {
    status: {
      label: "Status",
      multiple: true,
      allLabel: "All statuses",
      options: [
        { value: "success", label: "Success" },
        { value: "error", label: "Error" },
        { value: "never_run", label: "Never run" },
        { value: "inactive", label: "Inactive" },
      ],
    },
    owner: { label: "Owner", allLabel: "Anyone" },
    lastRun: {
      label: "Last run",
      allLabel: "Any time",
      options: [
        { value: "24h", label: "Last 24 hours" },
        { value: "7d", label: "Last 7 days" },
        { value: "30d", label: "Last 30 days" },
      ],
    },
  },
  quickFilters: {
    failing: { label: "Failing only", set: { status: ["error"] } },
  },
  sorts: [
    { columnId: "lastRun", label: "Last run" },
    { columnId: "name", label: "Name" },
    { columnId: "runs", label: "Total runs" },
  ],
  defaultSort: { columnId: "lastRun", direction: "desc" },
});

const OWNERS = [
  { value: "deepak", label: "Deepak" },
  { value: "ritwik", label: "Ritwik" },
  { value: "milan", label: "Milan" },
];

/** Frame A02's counts (1085:386). */
const READY_STATUS_COUNTS = {
  total: 333,
  values: { success: 318, error: 1, never_run: 9, inactive: 5 },
};

type CountsCase = "none" | "ready" | "loading" | "unavailable";

function listCounts(
  counts: CountsCase,
): ListCounts<NonNullable<typeof DEPLOYMENT_LIST.filters>> | undefined {
  if (counts === "none") {
    return undefined;
  }
  if (counts === "ready") {
    return { state: "ready", facets: { status: READY_STATUS_COUNTS } };
  }
  return { state: counts };
}

/** The same case as one facet menu sees it. */
function countsView(counts: Exclude<CountsCase, "ready">): FacetCountsView {
  return counts === "none" ? undefined : counts;
}

function DeploymentToolbar({
  counts = "ready",
  dateRange,
  actions,
}: Readonly<{
  counts?: CountsCase;
  dateRange?: ReactElement;
  actions?: ReactElement;
}>): JSX.Element {
  const list = useListState(DEPLOYMENT_LIST);
  return (
    <ListToolbar
      list={list}
      label="API deployments"
      searchPlaceholder="Search deployments — name, owner or workflow"
      options={{ owner: OWNERS }}
      counts={listCounts(counts)}
      dateRange={dateRange}
      actions={actions}
    />
  );
}

/** A list with only a search box (Workflows, frame 756:1037). */
const SEARCH_ONLY_LIST = defineListState({});

function SearchOnlyToolbar(): JSX.Element {
  const list = useListState(SEARCH_ONLY_LIST);
  return (
    <ListToolbar
      list={list}
      label="workflows"
      searchPlaceholder="Search by name or owner"
    />
  );
}

const STATUS_FACET: FacetConfig = DEPLOYMENT_LIST.filters
  ?.status as FacetConfig;
const LAST_RUN_FACET: FacetConfig = DEPLOYMENT_LIST.filters
  ?.lastRun as FacetConfig;

function OpenStatusMenu({
  counts,
  selected = [],
}: Readonly<{
  counts: CountsCase;
  selected?: readonly string[];
}>): JSX.Element {
  return (
    <FacetFilter
      config={STATUS_FACET}
      options={STATUS_FACET.options ?? []}
      selected={selected}
      onChange={() => undefined}
      counts={counts === "ready" ? READY_STATUS_COUNTS : countsView(counts)}
      active={selected.length > 0}
      defaultOpen
    />
  );
}

type GalleryDeployment = Readonly<{
  id: string;
  name: string;
  status: "success" | "error" | "never_run" | "inactive";
  owner: string;
  /** ISO dates, so snapshots stay fixed and text order is date order. */
  lastRun: string | null;
  runs: number;
}>;

const ROWS: GalleryDeployment[] = [
  {
    id: "d1",
    name: "invoice-parser",
    status: "success",
    owner: "deepak",
    lastRun: "2026-11-30",
    runs: 1204,
  },
  {
    id: "d2",
    name: "masa_cms",
    status: "error",
    owner: "ritwik",
    lastRun: "2026-11-29",
    runs: 88,
  },
  {
    id: "d3",
    name: "masa_eob_extraction",
    status: "success",
    owner: "milan",
    lastRun: "2026-11-27",
    runs: 431,
  },
  {
    id: "d4",
    name: "forsys_ami_api",
    status: "never_run",
    owner: "deepak",
    lastRun: null,
    runs: 0,
  },
  {
    id: "d5",
    name: "UCC_Formatting API",
    status: "inactive",
    owner: "milan",
    lastRun: "2026-10-02",
    runs: 12,
  },
];

// A column for every entry in the config's `sorts`, so each menu sort is also a header sort.
const COLUMNS: DataTableColumn<GalleryDeployment>[] = [
  { id: "name", header: "Name", sortKey: "name", cell: (d) => d.name },
  { id: "status", header: "Status", cell: (d) => d.status },
  { id: "owner", header: "Owner", cell: (d) => d.owner },
  {
    id: "lastRun",
    header: "Last run",
    sortKey: "lastRun",
    cell: (d) => d.lastRun ?? "Never",
  },
  {
    id: "runs",
    header: "Total runs",
    sortKey: "runs",
    align: "end",
    cell: (d) => d.runs,
  },
];

/** The rows' "today", fixed so the example and its snapshot never drift. */
const TODAY = Date.parse("2026-11-30");
const DAY_MS = 86_400_000;
const WINDOW_DAYS: Readonly<Record<string, number>> = {
  "24h": 1,
  "7d": 7,
  "30d": 30,
};

function ranInWindow(lastRun: string | null, window: string | undefined) {
  if (window === undefined) {
    return true;
  }
  const days = WINDOW_DAYS[window] ?? 0;
  return lastRun !== null && TODAY - Date.parse(lastRun) < days * DAY_MS;
}

/**
 * The toolbar and the DataTable on one list state, as P2-T04 composes them:
 * the table's header sort and the toolbar's sort menu are the same URL value,
 * and a filter change takes the client table back to page 1.
 */
export function DeploymentListWithTable(): JSX.Element {
  const list = useListState(DEPLOYMENT_LIST);
  const { search, filters } = list.state;
  const rows = ROWS.filter(
    (row) =>
      (search === "" ||
        row.name.toLowerCase().includes(search.toLowerCase())) &&
      (filters.status.length === 0 || filters.status.includes(row.status)) &&
      (filters.owner.length === 0 || filters.owner.includes(row.owner)) &&
      ranInWindow(row.lastRun, filters.lastRun[0]),
  );
  return (
    <DataTable
      label="API deployments"
      columns={COLUMNS}
      rows={rows}
      getRowId={(d) => d.id}
      getRowLabel={(d) => d.name}
      sort={list.state.sort}
      onSortChange={list.setSort}
      filtered={list.isFiltered}
      pagination={{ mode: "client", resetKey: list.key }}
      toolbar={
        <ListToolbar
          list={list}
          label="API deployments"
          options={{ owner: OWNERS }}
        />
      }
      noResults={<p className="ui:text-body-small">No deployments match.</p>}
    />
  );
}

export const LIST_TOOLBAR_GALLERY: readonly ListToolbarGalleryEntry[] = [
  { name: "No filter", element: <DeploymentToolbar /> },
  {
    name: "Filters active",
    route: "/?q=masa&status=error&owner=deepak&lastRun=7d&sort=name",
    element: <DeploymentToolbar />,
  },
  {
    name: "Several values on one facet",
    route: "/?status=success&status=error",
    element: <DeploymentToolbar />,
  },
  {
    name: "Quick filter on",
    route: "/?status=error",
    element: <DeploymentToolbar />,
  },
  {
    name: "Search only",
    route: "/?q=moody",
    element: <SearchOnlyToolbar />,
  },
  {
    name: "Date range slot and actions",
    element: (
      <DeploymentToolbar
        counts="none"
        dateRange={<Button variant="outline">Last 24 hours</Button>}
        actions={<Button variant="outline">Refresh</Button>}
      />
    ),
  },
  { name: "Menu open: counts", element: <OpenStatusMenu counts="ready" /> },
  {
    name: "Menu open: counts loading",
    element: <OpenStatusMenu counts="loading" />,
  },
  {
    name: "Menu open: counts unavailable",
    element: <OpenStatusMenu counts="unavailable" />,
  },
  {
    name: "Menu open: several values ticked",
    element: <OpenStatusMenu counts="ready" selected={["success", "error"]} />,
  },
  {
    name: "Menu open: single value",
    element: (
      <FacetFilter
        config={LAST_RUN_FACET}
        options={LAST_RUN_FACET.options ?? []}
        selected={["7d"]}
        onChange={() => undefined}
        counts={undefined}
        active
        defaultOpen
      />
    ),
  },
  {
    name: "With the data table",
    route: "/?status=success",
    element: <DeploymentListWithTable />,
  },
];
