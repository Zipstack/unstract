import { Button } from "@v1/components/ui/button";
import type {
  DataTableColumn,
  DataTableSort,
} from "@v1/components/ui/data-table";
import {
  Dialog,
  DialogBody,
  DialogCancel,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from "@v1/components/ui/dialog";
import { DrawerSection } from "@v1/components/ui/overlay";
import { ACTION_ICONS } from "@v1/lib/icons";
import { ApiError } from "@v1/services/errors";
import { type JSX, type ReactElement, useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import { ResourceList } from "./ResourceList";
import type {
  ResourceAccess,
  ResourceCreateDialogProps,
  ResourceListData,
  ResourceListProps,
  ResourceListState,
} from "./types";

/*
 * The reference implementation: a mock resource (API deployments, after frames
 * A01 to A12, page 1078:935) on the pattern, in every state. For the component
 * gallery (P1-T01, not merged yet: register these there, where each entry is
 * shown in Light, Dark and Unstract). Until then markup.test.tsx renders each
 * one, snapshots its markup and runs the accessibility scan in all three
 * modes. List state lives in the URL, so an entry names the URL it starts at
 * (`route`) and renders inside the app's router, as `renderV1` gives it.
 */

export type ResourceListGalleryEntry = Readonly<{
  name: string;
  element: ReactElement;
  /** The URL the entry starts at. Default `/`. */
  route?: string;
}>;

/** The mock resource. */
export type MockDeployment = Readonly<{
  id: string;
  name: string;
  workflow: string;
  owner: string;
  totalRuns: number;
  failing: boolean;
  /** Used by a pipeline, so the server refuses to delete it (409). */
  inUse: boolean;
  isOwner: boolean;
}>;

const NAMES = [
  "health-monitoring API",
  "API Hub - Purchase Order API",
  "masa_cms",
  "masa_eob_extraction",
  "UCC_Formatting API",
  "forsys_ami_api",
  "invoice-parser",
];

/** `count` rows, the same every call: the second is failing, the third in use. */
export function mockDeployments(count: number): MockDeployment[] {
  return Array.from({ length: count }, (_, i) => {
    const base = NAMES[i % NAMES.length];
    return {
      id: `dep-${i + 1}`,
      name:
        i < NAMES.length ? base : `${base} ${Math.floor(i / NAMES.length) + 1}`,
      workflow: `${base.toLowerCase().replaceAll(/[^a-z0-9]+/g, "_")}_workflow`,
      owner: ["ritwik", "milan", "vikash"][i % 3],
      totalRuns: (i * 7919) % 300_000,
      failing: i % 7 === 1,
      inUse: i % 7 === 2,
      isOwner: i % 4 !== 3,
    };
  });
}

export const MOCK_COLUMNS: readonly DataTableColumn<MockDeployment>[] = [
  {
    id: "name",
    header: "Name",
    sortKey: "name",
    width: "xl",
    cell: (row) => (
      <span className="ui:block ui:truncate ui:font-medium">{row.name}</span>
    ),
  },
  {
    id: "workflow",
    header: "Workflow",
    priority: 2,
    cell: (row) => <span className="ui:block ui:truncate">{row.workflow}</span>,
  },
  {
    id: "owner",
    header: "Owner",
    sortKey: "owner",
    priority: 2,
    cell: (row) => row.owner,
  },
  {
    id: "status",
    header: "Status",
    cell: (row) =>
      row.failing ? (
        <span className="ui:text-destructive">Failed</span>
      ) : (
        <span className="ui:text-muted-foreground">Succeeded</span>
      ),
  },
  {
    id: "runs",
    header: "Total runs",
    sortKey: "totalRuns",
    align: "end",
    priority: 3,
    cell: (row) => row.totalRuns.toLocaleString("en-US"),
  },
];

function parseSort(value: string | null): DataTableSort | null {
  if (!value) {
    return null;
  }
  const desc = value.startsWith("-");
  return {
    columnId: desc ? value.slice(1) : value,
    direction: desc ? "desc" : "asc",
  };
}

/*
 * A stand-in for `useListState` (P1-T12, #2603) holding search, sort, page
 * and page size in the URL, so the gallery and tests run before the list
 * toolbar lands. It goes when the toolbar is wired in.
 */
export function useMockListState(): ResourceListState {
  const [params, setParams] = useSearchParams();
  return useMemo(() => {
    const search = params.get("q") ?? "";
    const write = (changes: Record<string, string | null>) =>
      setParams((prev) => {
        const next = new URLSearchParams(prev);
        for (const [key, value] of Object.entries(changes)) {
          if (value === null) {
            next.delete(key);
          } else {
            next.set(key, value);
          }
        }
        return next;
      });
    return {
      state: {
        search,
        sort: parseSort(params.get("sort")),
        page: Number(params.get("page") ?? "1") || 1,
        pageSize: Number(params.get("pageSize") ?? "25") || 25,
      },
      key: search,
      isFiltered: search !== "",
      setSort: (sort) =>
        write({
          sort: sort
            ? `${sort.direction === "desc" ? "-" : ""}${sort.columnId}`
            : null,
          page: null,
        }),
      setPage: (page) => write({ page: page === 1 ? null : String(page) }),
      setPageSize: (pageSize) =>
        write({ pageSize: String(pageSize), page: null }),
      clear: () => write({ q: null, page: null }),
    };
  }, [params, setParams]);
}

function MockCreateDialog({
  open,
  onOpenChange,
}: ResourceCreateDialogProps): JSX.Element {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined}>
        <DialogHeader title="New API deployment" />
        <DialogBody>The page's own create flow goes here.</DialogBody>
        <DialogFooter>
          <DialogCancel />
          <Button size="lg" onClick={() => onOpenChange(false)}>
            Create
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export type MockResourceListProps = Readonly<{
  status?: ResourceListData<MockDeployment>["status"];
  rows?: readonly MockDeployment[];
  access?: ResourceAccess;
  /** `client` pages in the browser with this limit; default server paging. */
  clientLimit?: number;
  /** Called with a row's id when its delete runs. */
  onDelete?: (id: string) => void;
  onRetry?: () => void;
  /** Turns on selection; the bulk bar shows what it would act on. */
  bulkActions?: ResourceListProps<MockDeployment>["bulkActions"];
}>;

/** The mock resource on the pattern: what a page supplies, and nothing more. */
export function MockResourceList({
  status = "success",
  rows = mockDeployments(8),
  access = "full",
  clientLimit,
  onDelete,
  onRetry = () => undefined,
  bulkActions,
}: MockResourceListProps): JSX.Element {
  const list = useMockListState();
  const { search, page, pageSize } = list.state;
  // The "server": searches and pages the fixture as an endpoint would.
  const matching = rows.filter((row) =>
    row.name.toLowerCase().includes(search.toLowerCase()),
  );
  const serverPage = matching.slice((page - 1) * pageSize, page * pageSize);
  const data: ResourceListData<MockDeployment> = {
    status,
    rows: status === "success" ? (clientLimit ? rows : serverPage) : undefined,
    total: matching.length,
    error:
      status === "error"
        ? "The server did not answer. Try again in a moment."
        : undefined,
    refetch: onRetry,
  };
  return (
    <ResourceList
      title="API deployments"
      noun="API deployment"
      list={list}
      data={data}
      paging={
        clientLimit
          ? { mode: "client", limit: clientLimit }
          : { mode: "server" }
      }
      columns={MOCK_COLUMNS}
      getRowId={(row) => row.id}
      getRowLabel={(row) => row.name}
      getRowTone={(row) => (row.failing ? "failure" : "default")}
      renderExpanded={(row) => (
        <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
          Runs the {row.workflow} workflow.
        </p>
      )}
      rowActions={(row) => [
        {
          id: "logs",
          label: "View logs",
          icon: ACTION_ICONS.view,
          changes: false,
          onSelect: () => undefined,
        },
        {
          id: "edit",
          label: "Edit deployment",
          icon: ACTION_ICONS.edit,
          allowed: row.isOwner,
          onSelect: () => undefined,
        },
      ]}
      drawer={{
        title: (row) => row.name,
        description: (row) => `API deployment · owner ${row.owner}`,
        content: (row) => (
          <DrawerSection title="Workflow">{row.workflow}</DrawerSection>
        ),
        actions: (_row, { remove }) =>
          remove ? (
            <Button variant="outline" onClick={() => void remove()}>
              Delete
            </Button>
          ) : undefined,
      }}
      create={{ dialog: (props) => <MockCreateDialog {...props} /> }}
      remove={{
        allowed: (row) => row.isOwner,
        confirm: () => ({
          description: "Systems that post to its endpoint will get errors.",
        }),
        run: async (row) => {
          if (row.inUse) {
            throw new ApiError({
              kind: "client",
              status: 409,
              message:
                "A pipeline still uses this deployment. Remove it from the pipeline first.",
            });
          }
          onDelete?.(row.id);
        },
      }}
      access={access}
      bulkActions={bulkActions}
      empty={{
        title: "No API deployments yet",
        description:
          "An API deployment turns a workflow into an HTTPS endpoint your systems can post documents to.",
      }}
      testIdPrefix="mock-deployment-list"
    />
  );
}

export const RESOURCE_LIST_GALLERY: readonly ResourceListGalleryEntry[] = [
  { name: "Rest", element: <MockResourceList /> },
  { name: "Loading", element: <MockResourceList status="pending" /> },
  { name: "Empty", element: <MockResourceList rows={[]} /> },
  {
    name: "No results",
    element: <MockResourceList />,
    route: "/?q=rent%20roll",
  },
  { name: "Error", element: <MockResourceList status="error" /> },
  { name: "Read-only", element: <MockResourceList access="read-only" /> },
  { name: "No permission", element: <MockResourceList access="none" /> },
  {
    name: "Drawer open (deep link)",
    element: <MockResourceList />,
    route: "/?id=dep-1",
  },
  {
    name: "Client paging past its limit",
    element: <MockResourceList rows={mockDeployments(40)} clientLimit={30} />,
  },
];
