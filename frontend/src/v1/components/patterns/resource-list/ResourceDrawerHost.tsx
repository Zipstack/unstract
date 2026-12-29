import {
  skipToken,
  type UseQueryResult,
  useQuery,
} from "@tanstack/react-query";
import { QueryView } from "@v1/components/patterns/QueryView";
import {
  ErrorState,
  LoadingDetail,
} from "@v1/components/patterns/screen-states";
import { InlineAlert } from "@v1/components/ui/feedback";
import { Drawer } from "@v1/components/ui/overlay";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { ApiError } from "@v1/services/errors";
import { type JSX, type ReactNode, useRef } from "react";
import type { ResourceDrawer } from "./types";

export type ResourceDrawerHostProps<TRow> = Readonly<{
  /** The row id from the URL. */
  id: string;
  noun: string;
  drawer: ResourceDrawer<TRow>;
  /** The rows the list holds; the row is looked up here first. */
  rows: readonly TRow[] | undefined;
  /** Once the list has loaded, a row it lacks is not coming. */
  listStatus: "pending" | "error" | "success";
  /** Why the list failed, in plain language. */
  listError?: ReactNode;
  onRetryList: () => void;
  getRowId: (row: TRow) => string;
  onClose: () => void;
  /** Its delete is under way: keep the row shown and fetch nothing, as it is going. */
  frozen: boolean;
  /** The delete for this row, when the user may delete it. */
  remove: (row: TRow) => (() => Promise<boolean>) | undefined;
}>;

const capitalise = (text: string) =>
  text.charAt(0).toUpperCase() + text.slice(1);

/**
 * The detail drawer for the row named in the URL. A row on the page opens at
 * once; one that is not (a deep link to another page) loads through the
 * page's `rowQuery`, else the drawer says it was not found.
 */
export function ResourceDrawerHost<TRow>({
  id,
  noun,
  drawer,
  rows,
  listStatus,
  listError,
  onRetryList,
  getRowId,
  onClose,
  frozen,
  remove,
}: ResourceDrawerHostProps<TRow>): JSX.Element {
  const last = useRef<TRow | undefined>(undefined);
  const listed = rows?.find((row) => getRowId(row) === id);
  const fetchOwn =
    !frozen && listed === undefined && drawer.rowQuery !== undefined;
  const own = drawer.rowQuery?.(id);
  // The page's options whole (select, retry, enabled…); only the fetch is gated.
  const query = useQuery({
    ...own,
    queryKey: own?.queryKey ?? ["resource-list", "no-row-query", id],
    queryFn: fetchOwn && own?.queryFn ? own.queryFn : skipToken,
  });
  const found = listed ?? (fetchOwn ? query.data : undefined);
  const row =
    frozen && last.current !== undefined && getRowId(last.current) === id
      ? last.current
      : found;
  last.current = row;
  const onOpenChange = (open: boolean) => {
    if (!open) {
      onClose();
    }
  };

  const fallback = capitalise(noun);
  // One drawer throughout, so a row that loads late fills it rather than replacing it.
  return (
    <Drawer
      open
      onOpenChange={onOpenChange}
      title={row === undefined ? fallback : drawer.title(row)}
      description={row === undefined ? undefined : drawer.description?.(row)}
      badge={row === undefined ? undefined : drawer.badge?.(row)}
      size={drawer.size}
      actions={
        row === undefined
          ? undefined
          : drawer.actions?.(row, { remove: remove(row), close: onClose })
      }
      data-testid="resource-drawer"
    >
      {row === undefined ? (
        <Missing
          loading={fetchOwn ? query : null}
          listStatus={listStatus}
          listError={listError}
          onRetryList={onRetryList}
          noun={fallback}
        />
      ) : (
        drawer.content(row)
      )}
    </Drawer>
  );
}

/** The drawer's body while it has no row: loading it, failed, or not found. */
function Missing({
  loading,
  listStatus,
  listError,
  onRetryList,
  noun,
}: Readonly<{
  /** The page's row query, while it is the one finding the row. */
  loading: UseQueryResult | null;
  listStatus: "pending" | "error" | "success";
  listError?: ReactNode;
  onRetryList: () => void;
  noun: string;
}>): JSX.Element {
  // A 404 is a stale link, not a failure Retry could fix.
  const gone =
    loading?.error instanceof ApiError && loading.error.status === 404;
  if (loading && !gone) {
    return <QueryView query={loading}>{() => null}</QueryView>;
  }
  if (!gone && listStatus === "pending") {
    return <LoadingDetail label={`Loading ${noun}`} />;
  }
  // A failed list says nothing about whether the row exists.
  if (!gone && listStatus === "error") {
    return (
      <ErrorState title={`Could not load ${noun}`} onRetry={onRetryList}>
        {listError}
      </ErrorState>
    );
  }
  return (
    <InlineAlert
      kind="warning"
      title={`${noun} not found`}
      data-testid={STATE_TEST_IDS.error}
    >
      It may have been deleted, or the link is out of date.
    </InlineAlert>
  );
}
