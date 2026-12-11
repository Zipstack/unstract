import {
  type UseMutationResult,
  type UseQueryResult,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { ApiError, toApiError } from "@v1/services/errors";
import {
  type OrgGroup,
  type OrgMember,
  type ShareAccess,
  type ShareAdapter,
  sharingKeys,
  sharingQueries,
} from "@v1/services/sharing";
import type { ApplyStep } from "./draft";

export type ShareAccessQueries = Readonly<{
  access: UseQueryResult<ShareAccess>;
  members: UseQueryResult<readonly OrgMember[]>;
  groups: UseQueryResult<readonly OrgGroup[]>;
}>;

/** The three reads the dialog needs, fetched together while `enabled`. */
export function useShareAccess(
  adapter: ShareAdapter,
  resourceId: string,
  enabled = true,
): ShareAccessQueries {
  return {
    access: useQuery({
      ...sharingQueries.access(adapter, resourceId),
      enabled,
    }),
    members: useQuery({ ...sharingQueries.members(), enabled }),
    groups: useQuery({ ...sharingQueries.groups(), enabled }),
  };
}

/**
 * Apply stopped at `failed`; the steps before it landed, the rest were not
 * sent. It is the failed request's `ApiError` (kind, message, request id),
 * so it is reported like any other failed request.
 */
export class ShareApplyError extends ApiError {
  readonly applied: number;
  readonly total: number;
  readonly failed: ApplyStep;

  constructor(
    applied: number,
    total: number,
    failed: ApplyStep,
    cause: unknown,
  ) {
    const error = toApiError(cause);
    super({
      kind: error.kind,
      message: error.message,
      status: error.status,
      fieldErrors: error.fieldErrors,
      formErrors: error.formErrors,
      requestId: error.requestId,
      cause,
    });
    this.name = "ShareApplyError";
    this.applied = applied;
    this.total = total;
    this.failed = failed;
  }
}

/** Runs the steps one at a time, in order, and stops at the first failure. */
export async function runApplySteps(
  adapter: ShareAdapter,
  resourceId: string,
  steps: readonly ApplyStep[],
): Promise<void> {
  for (const [index, step] of steps.entries()) {
    try {
      // One call at a time: each step relies on the ones before it.
      if (step.kind === "addOwner") {
        await adapter.addOwner(resourceId, step.userId);
      } else if (step.kind === "removeOwner") {
        await adapter.removeOwner(resourceId, step.userId);
      } else {
        await adapter.share(resourceId, step.update);
      }
    } catch (error) {
      throw new ShareApplyError(index, steps.length, step, error);
    }
  }
}

/**
 * Applies a plan. Success or not, the access list is read again, so after a
 * partial failure the dialog shows what the backend holds now.
 */
export function useApplyShare(
  adapter: ShareAdapter,
  resourceId: string,
  selfId: string,
): UseMutationResult<void, ShareApplyError, readonly ApplyStep[]> {
  const queryClient = useQueryClient();
  const queryKey = sharingKeys.access(adapter.resource, resourceId);
  return useMutation<void, ShareApplyError, readonly ApplyStep[]>({
    mutationFn: (steps) => runApplySteps(adapter, resourceId, steps),
    // The dialog shows the failure itself.
    meta: { notify: false },
    onSuccess: (_data, steps) => {
      const leftOwnership = steps.some(
        (step) => step.kind === "removeOwner" && step.userId === selfId,
      );
      // A caller who gave up ownership may no longer read the list: a
      // refetch would fail, and toast, behind the success.
      return leftOwnership
        ? queryClient.removeQueries({ queryKey })
        : queryClient.invalidateQueries({ queryKey });
    },
    onError: () => queryClient.invalidateQueries({ queryKey }),
  });
}
