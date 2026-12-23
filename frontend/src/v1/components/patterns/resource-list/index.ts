/*
 * The public API of the resource list page pattern (P2-T04): the component
 * and its contract. The drawer host, client paging and the delete flow are
 * internals.
 */
export { ResourceList } from "./ResourceList";
export { inUseRefusal } from "./remove";
export type {
  ResourceAccess,
  ResourceContextBarProps,
  ResourceCreate,
  ResourceCreateDialogProps,
  ResourceDelete,
  ResourceDeleteText,
  ResourceDrawer,
  ResourceDrawerContext,
  ResourceEmptyCopy,
  ResourceListData,
  ResourceListPaging,
  ResourceListProps,
  ResourceListState,
  ResourceRowAction,
} from "./types";
