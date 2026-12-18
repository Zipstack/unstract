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
import {
  defineListState,
  ListToolbar,
  useListState,
} from "@v1/components/ui/list-toolbar";
import { DrawerSection } from "@v1/components/ui/overlay";
import { ACTION_ICONS } from "@v1/lib/icons";
import { ApiError } from "@v1/services/errors";
import type { JSX, ReactElement } from "react";
import { ResourceList } from "./ResourceList";
import type {
  ResourceAccess,
  ResourceContextBarProps,
  ResourceCreate,
  ResourceCreateDialogProps,
  ResourceDelete,
  ResourceDrawer,
  ResourceListData,
  ResourceListProps,
  ResourceRowAction,
} from "./types";

/*
 * The reference implementation: a mock resource (API deployments, after frames
 * A01 to A12, page 1078:935) on the pattern, in every state. List state lives
 * in the URL, so an entry names the URL it starts at (`route`) and renders
 * inside the app's router, as `renderV1` gives it.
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

/*
 * The mock list's state, declared once at module scope as a page declares
 * its own: a status facet and the three sortable columns. `useListState`
 * holds it in the URL and the list toolbar (P1-T12) edits it.
 */
export const MOCK_LIST = defineListState({
  filters: {
    status: {
      label: "Status",
      allLabel: "All statuses",
      options: [
        { value: "failed", label: "Failed" },
        { value: "succeeded", label: "Succeeded" },
      ],
    },
  },
  sorts: [
    { columnId: "name", label: "Name" },
    { columnId: "owner", label: "Owner" },
    { columnId: "runs", label: "Total runs" },
  ],
});

const statusOf = (row: MockDeployment) =>
  row.failing ? "failed" : "succeeded";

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
  /** Called with a row's id when its delete runs; the delete waits for it. */
  onDelete?: (id: string) => void | Promise<void>;
  onRetry?: () => void;
  /** Turns on selection; the bulk bar shows what it would act on. */
  bulkActions?: NonNullable<ResourceListProps<MockDeployment>["bulkActions"]>;
}>;

/**
 * The context bar a page would pass from `@v1/shell`, drawn in place: a
 * pattern's gallery and tests may not import the shell.
 */
function MockContextBar({
  title,
  actions,
}: ResourceContextBarProps): JSX.Element {
  return (
    <div
      data-slot="context-bar"
      className="ui:flex ui:h-13 ui:min-w-0 ui:shrink-0 ui:items-center ui:gap-2.5 ui:border-b ui:border-border ui:px-4"
    >
      <h1 className="ui:m-0 ui:min-w-0 ui:truncate ui:text-body ui:font-semibold ui:text-foreground">
        {title}
      </h1>
      {actions && (
        <div className="ui:ml-auto ui:flex ui:shrink-0 ui:items-center ui:gap-2">
          {actions}
        </div>
      )}
    </div>
  );
}

/** What every page of the mock resource shares: the props a page writes once. */
export const MOCK_RESOURCE = {
  title: "API deployments",
  contextBar: MockContextBar,
  noun: "API deployment",
  columns: MOCK_COLUMNS,
  getRowId: (row: MockDeployment) => row.id,
  getRowLabel: (row: MockDeployment) => row.name,
  empty: {
    title: "No API deployments yet",
    description:
      "An API deployment turns a workflow into an HTTPS endpoint your systems can post documents to.",
  },
  testIdPrefix: "mock-deployment-list",
} as const;

const MOCK_SORT_VALUES: Readonly<
  Record<string, (row: MockDeployment) => string | number>
> = {
  name: (row) => row.name,
  owner: (row) => row.owner,
  runs: (row) => row.totalRuns,
};

/** The mock endpoint's ordering: the list's sort, as a server applies it. */
function serverSort(
  rows: readonly MockDeployment[],
  sort: DataTableSort | null,
): readonly MockDeployment[] {
  const value = sort ? MOCK_SORT_VALUES[sort.columnId] : undefined;
  if (!sort || !value) {
    return rows;
  }
  const sign = sort.direction === "asc" ? 1 : -1;
  return [...rows].sort((a, b) => {
    const x = value(a);
    const y = value(b);
    if (x === y) {
      return 0;
    }
    return x < y ? -sign : sign;
  });
}

function mockRowActions(row: MockDeployment): readonly ResourceRowAction[] {
  return [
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
  ];
}

function MockExpanded({ row }: Readonly<{ row: MockDeployment }>): JSX.Element {
  return (
    <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
      Runs the {row.workflow} workflow.
    </p>
  );
}

function MockDrawerActions({
  remove,
}: Readonly<{ remove: () => Promise<boolean> }>): JSX.Element {
  return (
    <Button variant="outline" onClick={() => void remove()}>
      Delete
    </Button>
  );
}

const MOCK_DRAWER: ResourceDrawer<MockDeployment> = {
  title: (row) => row.name,
  description: (row) => `API deployment · owner ${row.owner}`,
  content: (row) => (
    <DrawerSection title="Workflow">{row.workflow}</DrawerSection>
  ),
  // Null, not an empty element, so a drawer with nothing to do has no footer.
  actions: (_row, { remove }) =>
    remove ? <MockDrawerActions remove={remove} /> : null,
};

const MOCK_CREATE: ResourceCreate = {
  dialog: (props) => <MockCreateDialog {...props} />,
};

function mockRemove(
  onDelete: MockResourceListProps["onDelete"],
): ResourceDelete<MockDeployment> {
  return {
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
      await onDelete?.(row.id);
    },
  };
}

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
  const list = useListState(MOCK_LIST);
  const { search, filters, sort, page, pageSize } = list.state;
  // An empty facet is "All".
  const matchesStatus = (row: MockDeployment) =>
    filters.status.length === 0 || filters.status.includes(statusOf(row));
  // The "server": searches, filters, sorts and pages the fixture as an endpoint would.
  const matching = serverSort(
    rows.filter(
      (row) =>
        row.name.toLowerCase().includes(search.toLowerCase()) &&
        matchesStatus(row),
    ),
    sort,
  );
  const loaded = clientLimit
    ? rows
    : matching.slice((page - 1) * pageSize, page * pageSize);
  const data: ResourceListData<MockDeployment> = {
    status,
    rows: status === "success" ? loaded : undefined,
    total: matching.length,
    error:
      status === "error"
        ? "The server did not answer. Try again in a moment."
        : undefined,
    refetch: onRetry,
  };
  return (
    <ResourceList
      {...MOCK_RESOURCE}
      list={list}
      data={data}
      paging={
        clientLimit
          ? {
              mode: "client",
              limit: clientLimit,
              matchesFilters: matchesStatus,
            }
          : { mode: "server" }
      }
      getRowTone={(row) => (row.failing ? "failure" : "default")}
      renderExpanded={(row) => <MockExpanded row={row} />}
      rowActions={mockRowActions}
      drawer={MOCK_DRAWER}
      create={MOCK_CREATE}
      remove={mockRemove(onDelete)}
      access={access}
      bulkActions={bulkActions}
      toolbar={
        <ListToolbar
          list={list}
          label="API deployments"
          searchPlaceholder="Search deployments by name"
        />
      }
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
  {
    name: "Filtered and sorted",
    element: <MockResourceList />,
    route: "/?status=failed&sort=-runs",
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
