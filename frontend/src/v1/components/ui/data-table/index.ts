/*
 * The public API of the data table: the component and its types. Everything
 * else here (helpers, hooks, constants, the gallery) is private, so it can
 * change without touching the contract.
 */
export {
  type ComparisonColumn,
  type ComparisonRow,
  ComparisonTable,
  type ComparisonTableProps,
} from "./ComparisonTable";
export { DataTable } from "./DataTable";
export type {
  DataTableAlign,
  DataTableBulkContext,
  DataTableCellContext,
  DataTableColumn,
  DataTableColumnPriority,
  DataTableColumnWidth,
  DataTableError,
  DataTablePagination,
  DataTableProps,
  DataTableRowAction,
  DataTableRowTone,
  DataTableSort,
  DataTableSortDirection,
  DataTableSortField,
  DataTableSortValue,
} from "./types";
