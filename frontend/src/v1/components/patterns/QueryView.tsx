import type { UseQueryResult } from "@tanstack/react-query";
import {
  forbiddenReason,
  isOrganizationMismatch,
  toApiError,
} from "@v1/services/errors";
import type { JSX, ReactNode } from "react";
import { ErrorState, LoadingDetail, NoPermission } from "./screen-states";

export type QueryViewProps<T> = Readonly<{
  query: UseQueryResult<T>;
  /**
   * Shown while loading; default the kit's `LoadingDetail`. A custom one
   * carries `STATE_TEST_IDS.loading` itself, as the kit's loading states do.
   */
  loading?: ReactNode;
  children: (data: T) => ReactNode;
}>;

/**
 * Renders a query's states: a skeleton while loading, an ErrorState with
 * Retry when the first fetch failed (a 401 keeps the skeleton; a 403 as
 * screen-states/README.md states), and
 * `children(data)` otherwise (a failed refresh keeps the data; app/query.ts
 * toasts it). Its NoPermission is an `h2`, for a QueryView inside the shell.
 */
export function QueryView<T>({
  query,
  loading,
  children,
}: QueryViewProps<T>): JSX.Element {
  const skeleton = <>{loading ?? <LoadingDetail />}</>;
  if (query.status === "pending") {
    return skeleton;
  }
  // The first fetch failed: decided on the cache, as app/query.ts does, not on `select`'s result.
  if (query.isError && query.dataUpdatedAt === 0) {
    // An expired session has already sent the page to sign in.
    return isExpired(query.error) ? (
      skeleton
    ) : (
      <FirstFetchError query={query} />
    );
  }
  // A select that throws during a fetch has no data; the boundary gets it once the fetch settles.
  if (query.isError && query.isFetching && query.data === undefined) {
    return skeleton;
  }
  return <>{children(query.data as T)}</>;
}

const isExpired = (error: unknown): boolean =>
  toApiError(error).kind === "unauthenticated";

/* Retry puts the query back to loading, so the alert gives way to the skeleton at once. */
function FirstFetchError({
  query,
}: Readonly<{ query: UseQueryResult<unknown> }>): JSX.Element {
  const error = toApiError(query.error);
  const staleOrganization = isOrganizationMismatch(error);
  if (error.kind === "forbidden" && !staleOrganization) {
    return (
      <NoPermission
        heading="h2"
        title="You don't have access to this"
        description={forbiddenReason(error)}
        requestId={error.requestId}
      />
    );
  }
  return (
    <ErrorState
      title={
        staleOrganization
          ? "Your organisation was changed in another tab."
          : error.message
      }
      requestId={error.requestId}
      {...(staleOrganization
        ? { onRetry: () => window.location.reload(), retryLabel: "Reload" }
        : { onRetry: () => void query.refetch() })}
    />
  );
}
