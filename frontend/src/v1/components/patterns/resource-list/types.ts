import type { UseQueryOptions } from "@tanstack/react-query";
import type {
  DataTableBulkContext,
  DataTableColumn,
  DataTableRowAction,
  DataTableRowTone,
  DataTableSort,
} from "@v1/components/ui/data-table";
import type { ComponentType, ReactNode } from "react";

/* The resource list pattern's contract, shared by every list page: add fields, never rename them. */

/**
 * The list state the pattern reads. `ListStateHandle` from
 * `@v1/components/ui/list-toolbar` (`useListState`) satisfies it; the page
 * keeps the typed handle for its own query and its filters.
 */
export type ResourceListState = Readonly<{
  state: Readonly<{
    search: string;
    sort: DataTableSort | null;
    /** 1-based. */
    page: number;
    pageSize: number;
  }>;
  /** The list's config; its `pageSizes` are the sizes the table offers. */
  config?: Readonly<{ pageSizes?: readonly number[] }>;
  /** Search or a filter narrows the list: no rows means no results. */
  isFiltered: boolean;
  /**
   * Changes with search or filters (`useListState`'s `key`). With server
   * paging the selection clears when it changes, so a bulk action never
   * reaches rows the new search hides.
   */
  key?: string;
  setSort: (sort: DataTableSort | null) => void;
  setPage: (page: number) => void;
  setPageSize: (pageSize: number) => void;
  /** Search and filters back to their defaults. */
  clear: () => void;
}>;

/** What the page's list query gave. `total` is required with server paging. */
export type ResourceListData<TRow> = Readonly<{
  status: "pending" | "error" | "success";
  /** The rows loaded: one page with server paging, every row otherwise. */
  rows: readonly TRow[] | undefined;
  /** Rows across every page (server paging). */
  total?: number;
  /** A plain-language cause, shown under the error title. */
  error?: ReactNode;
  /**
   * The list query's error itself. With server paging, a 404 `ApiError` on a
   * page past the first is a page past the end: the list steps back to one.
   */
  cause?: unknown;
  refetch: () => void;
}>;

/**
 * Where paging, sorting and filtering run. `server`: the endpoint does them
 * from the list state, and `rows` is one page. `client`: the endpoint returns
 * every row and the pattern searches, filters, sorts and pages them in the
 * browser, showing at most `limit` rows (the page spec states the limit).
 * Search and filters reach every row, so one past the limit is found by
 * searching; while more match, the footer says only the first `limit` show.
 */
export type ResourceListPaging<TRow> =
  | Readonly<{ mode: "server" }>
  | Readonly<{
      mode: "client";
      limit: number;
      /** Gets the search trimmed and lower case. Default: the row label contains it. */
      matchesSearch?: (row: TRow, search: string) => boolean;
      /** The page's facet filters, applied in the browser. Default: every row. */
      matchesFilters?: (row: TRow) => boolean;
    }>;

/**
 * One row action. `allowed: false` removes it (never disabled). In a
 * read-only list only actions with `changes: false` stay (View logs, Copy).
 */
export type ResourceRowAction = Omit<DataTableRowAction, "disabled"> &
  Readonly<{
    allowed?: boolean;
    /** False for an action that changes nothing. Default true. */
    changes?: boolean;
  }>;

/** The destructive confirm's text for one row. */
export type ResourceDeleteText = Readonly<{
  /** Default `Delete “<label>”?`. */
  title?: string;
  /** What deleting it does to whatever uses it. */
  description: string;
  /** The red note. Default "This cannot be undone." */
  consequence?: string;
}>;

/** Delete, asked through the destructive confirm. */
export type ResourceDelete<TRow> = Readonly<{
  /** Default true. False removes Delete for that row. */
  allowed?: (row: TRow) => boolean;
  /** The menu item's label. Default `Delete <noun>`. */
  label?: string;
  confirm: (row: TRow) => ResourceDeleteText;
  /**
   * Deletes the row and refreshes the list (invalidate the list query in the
   * mutation). A throw the `refusal` recognises shows the blocked confirm;
   * any other throw stays in the confirm with its message.
   */
  run: (row: TRow) => Promise<void>;
  /**
   * The server's reason when it refused the delete (the resource is in use),
   * else null. Default: a 409 `ApiError`'s message.
   */
  refusal?: (error: unknown, row: TRow) => string | null;
  /** The blocked confirm's way out ("See where it is used"); it closes it. */
  blockedLink?: (
    row: TRow,
  ) => Readonly<{ label: string; onSelect: () => void }>;
}>;

/** What the create flow's dialog is given. */
export type ResourceCreateDialogProps = Readonly<{
  open: boolean;
  onOpenChange: (open: boolean) => void;
}>;

/** The entry to the create flow: the context bar's primary action and the empty state's. */
export type ResourceCreate = Readonly<{
  /** Default true. False removes the button. */
  allowed?: boolean;
  /** Default `New <noun>`. */
  label?: string;
  /** The page's create dialog, opened by the pattern. */
  dialog: (props: ResourceCreateDialogProps) => ReactNode;
}>;

/** What drawer actions can ask of the pattern. */
export type ResourceDrawerContext = Readonly<{
  /** Asks the delete confirm; resolves true once the row is gone. Absent when Delete is not allowed. */
  remove?: () => Promise<boolean>;
  close: () => void;
}>;

/** The detail drawer a row click opens. Its id is in the URL, so it deep-links. */
export type ResourceDrawer<TRow> = Readonly<{
  title: (row: TRow) => string;
  description?: (row: TRow) => ReactNode;
  badge?: (row: TRow) => ReactNode;
  content: (row: TRow) => ReactNode;
  actions?: (row: TRow, context: ResourceDrawerContext) => ReactNode;
  size?: "md" | "lg";
  /**
   * Loads one row by id, for a deep link to a row that is not on the page
   * (another page of a server list). Without it, such a link says the row
   * was not found.
   */
  rowQuery?: (
    id: string,
  ) => UseQueryOptions<TRow, Error, TRow, readonly unknown[]>;
}>;

/** A state's copy: the empty state is the page's own words. */
export type ResourceEmptyCopy = Readonly<{
  title: string;
  description: ReactNode;
}>;

/**
 * `full`: every allowed action. `read-only`: the list shows, but create,
 * delete, selection and every action that changes something are removed.
 * `none`: the read-only chrome (title only) over the no-permission state.
 */
export type ResourceAccess = "full" | "read-only" | "none";

/** What the pattern gives the context bar: `ContextBarProps` from `@v1/shell` accepts it. */
export type ResourceContextBarProps = Readonly<{
  title: string;
  actions?: ReactNode;
}>;

export type ResourceListProps<TRow> = Readonly<{
  /** The page's title ("API Deployments"): the context bar's h1 and the table's label. */
  title: string;
  /**
   * The shell's context bar: pass `ContextBar` from `@v1/shell`. A pattern
   * may not import the shell (the shell imports patterns), so the page hands
   * it in; the pattern renders it with the title and the create action.
   */
  contextBar: ComponentType<ResourceContextBarProps>;
  /** One of them, lower case ("API deployment"): "New API deployment", "Delete API deployment". */
  noun: string;
  list: ResourceListState;
  data: ResourceListData<TRow>;
  paging: ResourceListPaging<TRow>;

  columns: readonly DataTableColumn<TRow>[];
  getRowId: (row: TRow) => string;
  getRowLabel: (row: TRow) => string;
  /** The failure tint; the only saturated colour on a list at rest. */
  getRowTone?: (row: TRow) => DataTableRowTone;
  renderExpanded?: (row: TRow) => ReactNode;
  canExpand?: (row: TRow) => boolean;
  rowActions?: (row: TRow) => readonly ResourceRowAction[];
  /** Adds selection; the bar's actions are the page's. Removed when read-only. */
  bulkActions?: (context: DataTableBulkContext<TRow>) => ReactNode;

  drawer?: ResourceDrawer<TRow>;
  create?: ResourceCreate;
  remove?: ResourceDelete<TRow>;
  access?: ResourceAccess;

  empty: ResourceEmptyCopy;
  /** No results: default `Nothing matches “<search>”` and "Check the spelling, or clear the search." */
  noResults?: (search: string) => ResourceEmptyCopy;

  /** The list toolbar (P1-T12), over the table. */
  toolbar?: ReactNode;
  /** Above the toolbar: the page's failing banner. */
  banner?: ReactNode;
  /** The URL parameter holding the open drawer's row id. Default "id". */
  drawerParam?: string;
  /** Test ids after the screen ("api-deployment-list"), passed on to the table. */
  testIdPrefix?: string;
  /**
   * Sizes the user may pick. Default `list.config.pageSizes`, so the table
   * never offers a size `useListState` would ignore.
   */
  pageSizeOptions?: readonly number[];
}>;
