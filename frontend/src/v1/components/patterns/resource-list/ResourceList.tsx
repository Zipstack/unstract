import { NoPermission } from "@v1/components/patterns/NoPermission";
import { Button } from "@v1/components/ui/button";
import {
  DataTable,
  type DataTableRowAction,
} from "@v1/components/ui/data-table";
import { ACTION_ICONS } from "@v1/lib/icons";
import { type JSX, useCallback, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ContextBar } from "./ContextBar";
import { clientRows } from "./clientRows";
import { ResourceDrawerHost } from "./ResourceDrawerHost";
import { deleteResource } from "./remove";
import { EmptyState, NoResults } from "./states";
import type { ResourceListProps, ResourceRowAction } from "./types";

const DELETE_ACTION_ID = "delete";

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
    pageSizeOptions,
  } = props;
  const [params, setParams] = useSearchParams();
  const [creating, setCreating] = useState(false);
  const readOnly = access !== "full";
  const openId = drawer ? params.get(drawerParam) : null;

  // Open pushes a history entry, so Back closes the drawer; close replaces it.
  const openDrawer = useCallback(
    (row: TRow) => {
      setParams((prev) => {
        const next = new URLSearchParams(prev);
        next.set(drawerParam, getRowId(row));
        return next;
      });
    },
    [drawerParam, getRowId, setParams],
  );
  const closeDrawer = useCallback(() => {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete(drawerParam);
        return next;
      },
      { replace: true },
    );
  }, [drawerParam, setParams]);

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
      const gone = await deleteResource(remove, row, getRowLabel(row), noun);
      if (gone && openId === getRowId(row)) {
        closeDrawer();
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
          bulkActions={readOnly ? undefined : bulkActions}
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
          remove={(row) => (canRemove(row) ? () => removeRow(row) : undefined)}
        />
      )}
      {canCreate &&
        create.dialog({ open: creating, onOpenChange: setCreating })}
    </div>
  );
}
