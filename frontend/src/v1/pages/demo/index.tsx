/*
 * Development-only demo pages that prove the version switch (UN-4271). They
 * ship in every build but are reachable only with VITE_V1_DEV_ROUTES=true.
 * DemoReviewPage stands in for Human Review: its "Switch to old version"
 * control is the shape of the one P6-T07 builds. DemoPage also lists the
 * organisation's LLM adapters, the sample of the data layer (UN-4313).
 */

import { useQuery } from "@tanstack/react-query";
import { QueryView } from "@v1/components/patterns/QueryView";
// TEMP (UN-4347): for dev testing only. Never merge this.
import { DataTable, type DataTableColumn } from "@v1/components/ui/data-table";
import { ListToolbar, useListState } from "@v1/components/ui/list-toolbar";
import { DEPLOYMENT_LIST } from "@v1/components/ui/list-toolbar/list-toolbar.gallery";
import { THEME_MODES } from "@v1/lib/theme";
import { adapterQueries } from "@v1/services/adapters";
import { useOldVersionStore } from "@v1/stores/oldVersion";
import { selectThemeMode, useThemeStore } from "@v1/stores/theme";
import { type JSX, useState } from "react";
import { Link, useParams } from "react-router-dom";

// TEMP (UN-4347): for dev testing only. Never merge this.
type PreviewRow = Readonly<{
  id: string;
  name: string;
  status: "success" | "error" | "never_run" | "inactive";
  owner: string;
  lastRun: string | null;
  runs: number;
}>;
const PREVIEW_STATUSES = ["success", "error", "never_run", "inactive"] as const;
const PREVIEW_OWNERS = ["deepak", "ritwik", "milan"] as const;
const PREVIEW_ROWS: PreviewRow[] = Array.from({ length: 60 }, (_, i) => ({
  id: `d${i + 1}`,
  name: `deployment-${String(i + 1).padStart(2, "0")}`,
  status:
    PREVIEW_STATUSES[i % 7 === 0 ? 1 : i % 4 === 1 ? 2 : i % 9 === 3 ? 3 : 0],
  owner: PREVIEW_OWNERS[i % 3],
  lastRun:
    i % 4 === 1 ? null : `2026-11-${String(30 - (i % 28)).padStart(2, "0")}`,
  runs: (i * 37) % 1500,
}));
const PREVIEW_COLUMNS: DataTableColumn<PreviewRow>[] = [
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
type CountsMode = "ready" | "loading" | "unavailable" | "none";

function ListToolbarPreview(): JSX.Element {
  const mode = useThemeStore(selectThemeMode);
  const setPreference = useThemeStore((s) => s.setPreference);
  const [counts, setCounts] = useState<CountsMode>("ready");
  const list = useListState(DEPLOYMENT_LIST);
  const { search, filters } = list.state;
  const rows = PREVIEW_ROWS.filter(
    (row) =>
      (search === "" || row.name.includes(search.toLowerCase())) &&
      (filters.status.length === 0 || filters.status.includes(row.status)) &&
      (filters.owner.length === 0 || filters.owner.includes(row.owner)),
  );
  const tally = Object.fromEntries(
    PREVIEW_STATUSES.map((s) => [
      s,
      PREVIEW_ROWS.filter((r) => r.status === s).length,
    ]),
  );
  return (
    <section className="ui:flex ui:flex-col ui:gap-4">
      <h2 className="ui:text-section-title ui:text-foreground">
        List toolbar preview (UN-4347)
      </h2>
      <div className="ui:flex ui:flex-wrap ui:items-center ui:gap-2 ui:text-body-small ui:text-foreground">
        <span>Theme</span>
        {THEME_MODES.map((theme) => (
          <button
            key={theme}
            type="button"
            aria-pressed={mode === theme}
            onClick={() => setPreference(theme)}
            className="ui:cursor-pointer ui:rounded-md ui:border ui:border-solid ui:border-border ui:bg-card ui:px-3 ui:py-1 ui:text-foreground ui:aria-pressed:bg-primary-muted"
          >
            {theme}
          </button>
        ))}
        <span className="ui:ms-4">Counts</span>
        {(["ready", "loading", "unavailable", "none"] as const).map((c) => (
          <button
            key={c}
            type="button"
            aria-pressed={counts === c}
            onClick={() => setCounts(c)}
            className="ui:cursor-pointer ui:rounded-md ui:border ui:border-solid ui:border-border ui:bg-card ui:px-3 ui:py-1 ui:text-foreground ui:aria-pressed:bg-primary-muted"
          >
            {c}
          </button>
        ))}
      </div>
      <DataTable
        label="API deployments"
        columns={PREVIEW_COLUMNS}
        rows={rows}
        getRowId={(d) => d.id}
        getRowLabel={(d) => d.name}
        sort={list.state.sort}
        onSortChange={list.setSort}
        filtered={list.isFiltered}
        pagination={{ mode: "client", defaultPageSize: 10, resetKey: list.key }}
        toolbar={
          <ListToolbar
            list={list}
            label="API deployments"
            searchPlaceholder="Search deployments — name, owner or workflow"
            options={{
              owner: PREVIEW_OWNERS.map((o) => ({
                value: o,
                label: o[0].toUpperCase() + o.slice(1),
              })),
            }}
            counts={
              counts === "none"
                ? undefined
                : counts === "ready"
                  ? {
                      state: "ready",
                      facets: {
                        status: { total: PREVIEW_ROWS.length, values: tally },
                      },
                    }
                  : { state: counts }
            }
          />
        }
        noResults={
          <p className="ui:text-body-small ui:text-foreground">
            No deployments match.
          </p>
        }
      />
    </section>
  );
}

function LlmAdapters(): JSX.Element {
  const adapters = useQuery(adapterQueries.list({ adapterType: "LLM" }));
  return (
    <QueryView query={adapters}>
      {(rows) =>
        rows.length === 0 ? (
          <p className="ui:text-body-small">No LLM adapters yet.</p>
        ) : (
          <ul className="ui:flex ui:flex-col ui:gap-1">
            {rows.map((row) => (
              <li key={row.id}>{row.adapter_name}</li>
            ))}
          </ul>
        )
      }
    </QueryView>
  );
}

export function DemoPage(): JSX.Element {
  return (
    <main
      className="ui:flex ui:min-h-full ui:flex-col ui:gap-4 ui:bg-background ui:p-6"
      data-testid="v1-demo"
    >
      <h1 className="ui:text-page-title ui:text-foreground">v1 demo page</h1>
      <section className="ui:flex ui:flex-col ui:gap-2">
        <h2 className="ui:text-section-title">LLM adapters</h2>
        <LlmAdapters />
      </section>
      {/* TEMP (UN-4347): for dev testing only. Never merge this. */}
      <ListToolbarPreview />
    </main>
  );
}

export function DemoReviewPage(): JSX.Element {
  // useParams decodes, so encode again to keep e.g. `a%2Fb` one segment.
  const org = encodeURIComponent(useParams().orgName ?? "");
  const setOldVersion = useOldVersionStore((s) => s.setOldVersion);
  return (
    <main className="ui:p-6" data-testid="v1-demo-review">
      <h1 className="ui:text-page-title">v1 demo review</h1>
      <nav className="ui:flex ui:gap-4">
        <Link to={`/${org}/v1-demo-review`}>Queue</Link>
        <Link to={`/${org}/v1-demo-review/details`}>Details</Link>
      </nav>
      <button type="button" onClick={() => setOldVersion(true)}>
        Switch to old version
      </button>
    </main>
  );
}
