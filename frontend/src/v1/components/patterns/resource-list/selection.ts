import type { DataTableBulkContext } from "@v1/components/ui/data-table";
import type { ReactNode } from "react";

/*
 * Selection in client mode, where the pattern holds every row. Only rows the
 * list shows (matching the search and filters, within the limit) count as
 * selected, as the table does with client pagination; hidden ones come back
 * when the search clears. With server paging (`shownIds` null) the selection
 * is the table's as it is.
 */

/** The selected ids the list shows. */
export function visibleSelection(
  selected: readonly string[],
  shownIds: ReadonlySet<string> | null,
): readonly string[] {
  return shownIds ? selected.filter((id) => shownIds.has(id)) : selected;
}

/** The selection after the table reports `ids`, the selected rows it shows. */
export function nextSelection(
  selected: readonly string[],
  ids: readonly string[],
  shownIds: ReadonlySet<string> | null,
): readonly string[] {
  // None shown selected (Clear selection, or the last one unticked) clears
  // the hidden ones too: the bulk bar has gone, so nothing may stay selected
  // out of sight and come back when the search clears.
  if (!shownIds || ids.length === 0) {
    return ids;
  }
  return [...selected.filter((id) => !shownIds.has(id)), ...ids];
}

/**
 * The page's bulk actions, given the selected rows of every page. The table
 * holds one page, so its own `selectedRows` would miss rows selected on
 * other pages.
 */
export function withEveryPage<TRow>(
  bulkActions: (context: DataTableBulkContext<TRow>) => ReactNode,
  shown: readonly TRow[],
  getRowId: (row: TRow) => string,
): (context: DataTableBulkContext<TRow>) => ReactNode {
  return (context) => {
    const ids = new Set(context.selectedIds);
    return bulkActions({
      ...context,
      selectedRows: shown.filter((row) => ids.has(getRowId(row))),
    });
  };
}
