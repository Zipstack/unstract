import { NoPermission } from "@v1/components/patterns/NoPermission";
import { Button } from "@v1/components/ui/button";
import {
  DataTable,
  type DataTableBulkContext,
  type DataTableRowAction,
} from "@v1/components/ui/data-table";
import { ACTION_ICONS } from "@v1/lib/icons";
import { type JSX, useCallback, useEffect, useMemo, useState } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { ContextBar } from "./ContextBar";
import { clientRows } from "./clientRows";
import { ResourceDrawerHost } from "./ResourceDrawerHost";
import { deleteResource } from "./remove";
import { EmptyState, NoResults } from "./states";
import type { ResourceListProps, ResourceRowAction } from "./types";

const DELETE_ACTION_ID = "delete";
/** The history state key marking a drawer entry this list pushed. */
const DRAWER_STATE = "resourceListDrawer";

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
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const [creating, setCreating] = useState(false);
  // Held here so ids of deleted rows, and in client mode rows the search hides, never reach a bulk action.
  const [selected, setSelected] = useState<readonly string[]>([]);
  // The row whose delete is under way: its drawer keeps the row it shows and stops fetching it.
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const readOnly = access !== "full";
  const openId = drawer ? params.get(drawerParam) : null;
  // A deleted row's drawer stays frozen until its id leaves the URL; after
  // that the id is free, so a row that later takes it is not frozen.
  useEffect(() => {
    if (deletingId !== null && openId !== deletingId) {
      setDeletingId(null);
    }
  }, [openId, deletingId]);

  // Open pushes a history entry marked as this list's, so Back closes the
  // drawer. Close goes back over that entry; a drawer that arrived by link
  // has no entry of ours, so its id is replaced away instead.
  const openDrawer = useCallback(
    (row: TRow) => {
      const id = getRowId(row);
      // A second click before the drawer covers the row would push a second
      // entry, and Close would go back to the first, still open.
      if (id === openId) {
        return;
      }
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.set(drawerParam, id);
          return next;
        },
        { state: { [DRAWER_STATE]: id } },
      );
    },
    [drawerParam, getRowId, setParams, openId],
  );
  const pushedId = (location.state as Record<string, unknown> | null)?.[
    DRAWER_STATE
  ];
  const closeDrawer = useCallback(() => {
    if (pushedId !== undefined && pushedId === openId) {
      navigate(-1);
      return;
    }
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete(drawerParam);
        return next;
      },
      { replace: true },
    );
  }, [drawerParam, setParams, navigate, pushedId, openId]);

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
        // A deleted row stays frozen until its id leaves the URL (see above).
        if (!gone) {
          setDeletingId(null);
        }
      }
      if (gone) {
        setSelected((ids) => ids.filter((held) => held !== id));
        if (openId === id) {
          closeDrawer();
        }
      }
      return gone;
    },
    [remove, getRowLabel, getRowId, noun, openId, closeDrawer],
  );

  // Actions the user may not take are removed, never shown disabled.
  const actionsFor = useMemo(() => {
    if (!rowActions && !remove) {
      return undefined;
    }
    return (row: TRow): readonly DataTableRowAction[] => {
      const own = (rowActions?.(row) ?? []).filter(
        (action: ResourceRowAction) =>
          action.allowed !== false && !(readOnly && action.changes !== false),
      );
      const actions: DataTableRowAction[] = own.map(
        ({ allowed: _allowed, changes: _changes, ...action }) => action,
      );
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
        <NoPermission />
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
  // Client mode: only rows matching the search and filters count as selected,
  // as the table does with client pagination; hidden ones come back when the
  // search clears.
  const matchingIds = shown ? new Set(shown.matching.map(getRowId)) : null;
  const selectedIds = matchingIds
    ? selected.filter((id) => matchingIds.has(id))
    : selected;
  // The table holds one page, so its `selectedRows` would miss rows selected
  // on other pages; in client mode the pattern holds them all.
  const bulkFor =
    readOnly || !bulkActions
      ? undefined
      : shown
        ? (context: DataTableBulkContext<TRow>) =>
            bulkActions({
              ...context,
              selectedRows: shown.matching.filter((row) =>
                context.selectedIds.includes(getRowId(row)),
              ),
            })
        : bulkActions;
  const onSelectionChange = (ids: readonly string[]) =>
    setSelected(
      matchingIds
        ? [...selected.filter((id) => !matchingIds.has(id)), ...ids]
        : ids,
    );
  const noResultsCopy = noResults?.(search) ?? {
    title: search ? `Nothing matches “${search}”` : `No ${title} match`,
    description: search
      ? "Check the spelling, or clear the search."
      : "No rows match these filters. Clear them to see everything.",
  };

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
          selectedIds={selectedIds}
          onSelectionChange={onSelectionChange}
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
          loading={data.status === "pending"}
          error={
            data.status === "error"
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
            shown?.truncated ? (
              <p className="ui:m-0 ui:text-caption ui:text-muted-foreground">
                Showing the first {paging.mode === "client" ? paging.limit : 0}{" "}
                {title}. Search to find the others.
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
          listSettled={data.status !== "pending"}
          getRowId={getRowId}
          onClose={closeDrawer}
          frozen={deletingId === openId}
          remove={(row) => (canRemove(row) ? () => removeRow(row) : undefined)}
        />
      )}
      {canCreate &&
        create.dialog({ open: creating, onOpenChange: setCreating })}
    </div>
  );
}
