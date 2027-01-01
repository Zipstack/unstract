import {
  EmptyState,
  NoPermission,
  NoResults,
} from "@v1/components/patterns/screen-states";
import { Button } from "@v1/components/ui/button";
import {
  DataTable,
  type DataTableRowAction,
} from "@v1/components/ui/data-table";
import { ACTION_ICONS } from "@v1/lib/icons";
import { ApiError } from "@v1/services/errors";
import {
  type JSX,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { clientRows } from "./clientRows";
import { ResourceDrawerHost } from "./ResourceDrawerHost";
import { deleteResource } from "./remove";
import { nextSelection, visibleSelection, withEveryPage } from "./selection";
import type {
  ResourceEmptyCopy,
  ResourceListProps,
  ResourceRowAction,
} from "./types";
import { useDrawerUrl } from "./useDrawerUrl";

const DELETE_ACTION_ID = "delete";

/** The page's actions the user may take: the rest are removed, never disabled. */
function allowedActions(
  actions: readonly ResourceRowAction[],
  readOnly: boolean,
): DataTableRowAction[] {
  return actions
    .filter(
      (action) =>
        action.allowed !== false && !(readOnly && action.changes !== false),
    )
    .map(({ allowed: _allowed, changes: _changes, ...action }) => action);
}

function defaultNoResults(search: string, title: string): ResourceEmptyCopy {
  if (search) {
    return {
      title: `Nothing matches “${search}”`,
      description: "Check the spelling, or clear the search.",
    };
  }
  return {
    title: `No ${title} match`,
    description: "No rows match these filters. Clear them to see everything.",
  };
}

/**
 * The resource list page (P2-T04): the context bar's title and primary
 * action, the toolbar, a table with one kebab per row, the detail drawer
 * (deep-linked by id), the create flow, delete through the confirm and the
 * five states. The page supplies the resource; see README.md.
 */
export function ResourceList<TRow>(
  props: ResourceListProps<TRow>,
): JSX.Element {
  const {
    title,
    contextBar: ContextBar,
    noun,
    list,
    data,
    paging,
    columns,
    getRowId,
    getRowLabel,
    getRowTone,
    renderExpanded,
    canExpand,
    rowActions,
    bulkActions,
    drawer,
    create,
    remove,
    access = "full",
    empty,
    noResults,
    toolbar,
    banner,
    drawerParam = "id",
    testIdPrefix,
    pageSizeOptions = props.list.config?.pageSizes,
  } = props;
  const [creating, setCreating] = useState(false);
  // Held here so ids of deleted rows, and in client mode rows the search hides, never reach a bulk action.
  const [selected, setSelected] = useState<readonly string[]>([]);
  // With server paging the table cannot tell which held ids a new search
  // hides, so a new search or filter starts the selection over.
  const [selectionKey, setSelectionKey] = useState(list.key);
  if (selectionKey !== list.key) {
    setSelectionKey(list.key);
    if (paging.mode === "server") {
      setSelected([]);
    }
  }
  // The row whose delete is under way: its drawer keeps the row it shows and stops fetching it.
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const readOnly = access !== "full";
  const drawerUrl = useDrawerUrl(drawerParam, drawer !== undefined);
  const { openId, closeIfOpen } = drawerUrl;
  // A deleted row's drawer stays frozen until its id leaves the URL; after
  // that the id is free, so a row that later takes it is not frozen.
  useEffect(() => {
    if (deletingId !== null && openId !== deletingId) {
      setDeletingId(null);
    }
  }, [openId, deletingId]);
  // The backend answers a server page past the end with a 404 and no count
  // (the last row of the last page deleted, or a pasted `?page=99`), which
  // would strand the list on an error, as Pagination needs a count to correct.
  const pastEnd =
    paging.mode === "server" &&
    data.status === "error" &&
    data.cause instanceof ApiError &&
    data.cause.status === 404 &&
    list.state.page > 1;
  // The count this list last showed, so a step lands on its last page.
  const shownTotal = useRef<{
    key: string | undefined;
    pageSize: number;
    total: number;
  } | null>(null);
  useEffect(() => {
    if (data.status === "success" && data.total !== undefined) {
      shownTotal.current = {
        key: list.key,
        pageSize: list.state.pageSize,
        total: data.total,
      };
    }
  }, [data.status, data.total, list.key, list.state.pageSize]);
  // Waits while a deleted row's drawer is in the URL: its Back would put
  // this page back. Page 1 never steps, so a 404 there shows the error.
  useEffect(() => {
    if (!pastEnd || deletingId !== null) {
      return;
    }
    const known = shownTotal.current;
    const lastPage =
      known !== null &&
      known.key === list.key &&
      known.pageSize === list.state.pageSize
        ? Math.ceil(known.total / known.pageSize)
        : 1;
    list.setPage(Math.max(1, Math.min(lastPage, list.state.page - 1)));
  }, [pastEnd, deletingId, list]);
  const openDrawer = (row: TRow) => drawerUrl.open(getRowId(row));

  const canRemove = useCallback(
    (row: TRow) =>
      remove !== undefined && !readOnly && (remove.allowed?.(row) ?? true),
    [remove, readOnly],
  );
  const removeRow = useCallback(
    async (row: TRow): Promise<boolean> => {
      if (!remove) {
        return false;
      }
      const id = getRowId(row);
      setDeletingId(id);
      let gone = false;
      try {
        gone = await deleteResource(remove, row, getRowLabel(row), noun);
      } finally {
        if (!gone) {
          setDeletingId(null);
        }
      }
      if (gone) {
        setSelected((ids) => ids.filter((held) => held !== id));
        // As the URL stands now: Back during the delete may have closed it.
        closeIfOpen(id);
      }
      return gone;
    },
    [remove, getRowLabel, getRowId, noun, closeIfOpen],
  );

  const actionsFor = useMemo(() => {
    if (!rowActions && !remove) {
      return undefined;
    }
    return (row: TRow): readonly DataTableRowAction[] => {
      const actions = allowedActions(rowActions?.(row) ?? [], readOnly);
      if (canRemove(row)) {
        actions.push({
          id: DELETE_ACTION_ID,
          label: remove?.label ?? `Delete ${noun}`,
          icon: ACTION_ICONS.delete,
          destructive: true,
          onSelect: () => void removeRow(row),
        });
      }
      return actions;
    };
  }, [rowActions, remove, readOnly, canRemove, removeRow, noun]);

  const canCreate =
    create !== undefined && !readOnly && create.allowed !== false;
  const createLabel = create?.label ?? `New ${noun}`;
  const startCreate = () => setCreating(true);

  if (access === "none") {
    return (
      <div className="ui:flex ui:min-h-0 ui:flex-1 ui:flex-col">
        <ContextBar title={title} />
        <NoPermission heading="h2" />
      </div>
    );
  }

  const { search, sort, page, pageSize } = list.state;
  const shown =
    paging.mode === "client"
      ? clientRows(data.rows ?? [], {
          paging,
          columns,
          getRowLabel,
          search,
          sort,
          page,
          pageSize,
        })
      : null;
  const rows = shown ? shown.rows : (data.rows ?? []);
  const total = shown ? shown.total : (data.total ?? 0);
  const shownIds = shown ? new Set(shown.matching.map(getRowId)) : null;
  let bulkFor = readOnly ? undefined : bulkActions;
  if (bulkFor && shown) {
    bulkFor = withEveryPage(bulkFor, shown.matching, getRowId);
  }
  const noResultsCopy = noResults?.(search) ?? defaultNoResults(search, title);

  return (
    <div className="ui:flex ui:min-h-0 ui:flex-1 ui:flex-col">
      <ContextBar
        title={title}
        actions={
          canCreate ? (
            <Button leadingIcon={ACTION_ICONS.add} onClick={startCreate}>
              {createLabel}
            </Button>
          ) : undefined
        }
      />
      <div className="ui:flex ui:flex-col ui:gap-4 ui:p-8">
        {banner}
        <DataTable
          label={title}
          columns={columns}
          rows={rows}
          getRowId={getRowId}
          getRowLabel={getRowLabel}
          getRowTone={getRowTone}
          renderExpanded={renderExpanded}
          canExpand={canExpand}
          onRowClick={drawer ? openDrawer : undefined}
          rowActions={actionsFor}
          selectable={bulkActions !== undefined && !readOnly}
          bulkActions={bulkFor}
          selectedIds={visibleSelection(selected, shownIds)}
          onSelectionChange={(ids) =>
            setSelected(nextSelection(selected, ids, shownIds))
          }
          sort={sort}
          onSortChange={list.setSort}
          pagination={{
            mode: "server",
            page,
            pageSize,
            total,
            onPageChange: list.setPage,
            onPageSizeChange: list.setPageSize,
            pageSizeOptions,
          }}
          // Stepping off a page past the end loads, never flashes the error.
          loading={data.status === "pending" || pastEnd}
          error={
            data.status === "error" && !pastEnd
              ? {
                  title: `Could not load ${title}`,
                  message: data.error,
                  onRetry: data.refetch,
                }
              : null
          }
          filtered={list.isFiltered}
          toolbar={toolbar}
          empty={
            <EmptyState
              icon={ACTION_ICONS.document}
              title={empty.title}
              description={empty.description}
              action={
                canCreate
                  ? {
                      label: createLabel,
                      icon: ACTION_ICONS.add,
                      onSelect: startCreate,
                    }
                  : undefined
              }
            />
          }
          noResults={
            <NoResults
              title={noResultsCopy.title}
              description={noResultsCopy.description}
              onClear={list.clear}
            />
          }
          footer={
            shown?.truncated && paging.mode === "client" ? (
              <p className="ui:m-0 ui:text-caption ui:text-muted-foreground">
                Showing the first {paging.limit} {title}. Search to find the
                others.
              </p>
            ) : undefined
          }
          testIdPrefix={testIdPrefix}
        />
      </div>
      {drawer && openId !== null && (
        <ResourceDrawerHost
          id={openId}
          noun={noun}
          drawer={drawer}
          rows={data.rows}
          listStatus={pastEnd ? "pending" : data.status}
          listError={data.error}
          onRetryList={data.refetch}
          getRowId={getRowId}
          onClose={drawerUrl.close}
          frozen={deletingId === openId}
          remove={(row) => (canRemove(row) ? () => removeRow(row) : undefined)}
        />
      )}
      {canCreate &&
        create.dialog({ open: creating, onOpenChange: setCreating })}
    </div>
  );
}
