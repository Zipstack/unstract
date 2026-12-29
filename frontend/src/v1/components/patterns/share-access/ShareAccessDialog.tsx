import { type UseQueryResult, useQueryClient } from "@tanstack/react-query";
import { QueryView } from "@v1/components/patterns/QueryView";
import { InlineCode } from "@v1/components/ui/code";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogHeader,
} from "@v1/components/ui/dialog";
import {
  InlineAlert,
  Skeleton,
  SkeletonAvatar,
  SkeletonText,
} from "@v1/components/ui/feedback";
import { toast } from "@v1/lib/notify";
import { useSession } from "@v1/lib/session";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { type ShareAdapter, sharingKeys } from "@v1/services/sharing";
import { type JSX, useEffect, useRef, useState } from "react";
import { ShareAccessForm } from "./ShareAccessForm";
import {
  type ShareAccessQueries,
  type ShareApplyError,
  useApplyShare,
  useShareAccess,
} from "./useShareAccess";

export type ShareAccessDialogProps = Readonly<{
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The resource's share endpoints, e.g. `shareAdapters.adapter`. */
  adapter: ShareAdapter;
  resourceId: string;
  /** Shown in the title: Share “{resourceName}”. */
  resourceName: string;
  /** The line under the title: what access means for this resource. */
  description?: string;
  /** The second line of the organisation-wide switch. */
  orgShareDescription?: string;
  /** False hides the organisation-wide switch. */
  allowOrgShare?: boolean;
  /** Whether the user may change access (an owner or an admin); the resource decides. */
  canEdit: boolean;
  /** After a successful Apply, e.g. to refresh the resource list. */
  onApplied?: () => void;
}>;

/**
 * The one share dialog: organisation-wide sharing, people and group search,
 * the access list with co-owners, and the last-owner guard. The resource
 * supplies only its endpoints, through `adapter`.
 */
export function ShareAccessDialog({
  open,
  onOpenChange,
  adapter,
  resourceId,
  resourceName,
  description,
  orgShareDescription,
  allowOrgShare = true,
  canEdit,
  onApplied,
}: ShareAccessDialogProps): JSX.Element {
  const session = useSession();
  const queryClient = useQueryClient();
  const queries = useShareAccess(adapter, resourceId, open);
  // Edits made while Retry reads would be lost when its success remounts the form.
  const [retrying, setRetrying] = useState(false);
  // The re-read after a partly saved Apply failed; the cached list predates the Apply.
  const [refreshFailed, setRefreshFailed] = useState(false);
  // A plan built from a cached list could undo someone else's change, so a
  // reopened form, or one moved to another resource, waits for the read that
  // starts, and stays locked if it fails.
  const [openedAt, setOpenedAt] = useState(() => Date.now());
  const [wasOpen, setWasOpen] = useState(open);
  if (wasOpen !== open) {
    setWasOpen(open);
    if (open) {
      setOpenedAt(Date.now());
    }
  }
  // A draft belongs to one resource: Apply never sends its edits to another.
  const target = `${session.organization.id}:${adapter.resource}:${resourceId}`;
  const [shownTarget, setShownTarget] = useState(target);
  if (shownTarget !== target) {
    setShownTarget(target);
    setRefreshFailed(false);
    setRetrying(false);
    setOpenedAt(Date.now());
  }
  const stale = queries.access.dataUpdatedAt < openedAt;
  const rereading = stale && queries.access.isFetching;
  const rereadFailed =
    stale &&
    !queries.access.isFetching &&
    queries.access.isError &&
    queries.access.errorUpdatedAt >= openedAt;
  const apply = useApplyShare(adapter, resourceId, session.user.id);
  // Remounting the form after a partly saved Apply drops the draft, so the
  // refetched list shows what was saved instead of the user's leftovers.
  const [formKey, setFormKey] = useState(0);
  // A Retry or Apply that ends after the target changed must not remount the
  // new target's form.
  const targetRef = useRef(target);
  useEffect(() => {
    targetRef.current = target;
  }, [target]);
  // The resource the last Apply went to: its error is not this one's.
  const [appliedTarget, setAppliedTarget] = useState<string | null>(null);
  const applyError = appliedTarget === target ? apply.error : null;

  const handleOpenChange = (next: boolean) => {
    if (!next) {
      apply.reset();
      setRefreshFailed(false);
    }
    onOpenChange(next);
  };

  const retryRead = () => {
    const started = target;
    // Read through the client, not the observer: the observer follows the
    // dialog to a new resource, this read must not.
    const key = sharingKeys.access(adapter.resource, resourceId);
    setRetrying(true);
    void queryClient.refetchQueries({ queryKey: key, exact: true }).then(() => {
      if (targetRef.current !== started) {
        return;
      }
      setRetrying(false);
      if (queryClient.getQueryState(key)?.status === "success") {
        setRefreshFailed(false);
        setFormKey((k) => k + 1);
      }
    });
  };

  return (
    <Dialog open={open} onOpenChange={handleOpenChange} busy={apply.isPending}>
      <DialogContent
        size="md"
        {...(description ? {} : { "aria-describedby": undefined })}
      >
        <DialogHeader
          title={`Share “${resourceName}”`}
          description={description}
        />
        {queries.access.data && queries.members.data && queries.groups.data ? (
          <ShareAccessForm
            key={`${target}:${formKey}`}
            access={queries.access.data}
            members={queries.members.data}
            groups={queries.groups.data}
            selfId={session.user.id}
            orgName={session.organization.displayName}
            orgShareDescription={orgShareDescription}
            allowOrgShare={allowOrgShare}
            canEdit={canEdit}
            applying={apply.isPending}
            // Against a list from before the partly saved Apply, another
            // Apply would resend the saved steps, which the backend refuses.
            locked={retrying || refreshFailed || rereading || rereadFailed}
            error={
              applyError ? (
                <ApplyFailed
                  error={applyError}
                  refreshFailed={refreshFailed}
                  onRetry={retrying ? undefined : retryRead}
                />
              ) : rereadFailed ? (
                <InlineAlert
                  title="Could not read who has access"
                  onRetry={() => void queries.access.refetch()}
                >
                  {queries.access.error?.message}
                </InlineAlert>
              ) : null
            }
            onStartOver={() => {
              if (!apply.isPending && !retrying) {
                apply.reset();
                setRefreshFailed(false);
              }
            }}
            onApply={(steps) => {
              const started = target;
              setAppliedTarget(started);
              apply.mutate(steps, {
                onSuccess: () => {
                  toast.success("Sharing updated");
                  onApplied?.();
                  handleOpenChange(false);
                },
                onError: (failure) => {
                  if (failure.applied > 0) {
                    // Saved steps can change the caller's rows (is_owner).
                    onApplied?.();
                  }
                  if (failure.applied === 0 || targetRef.current !== started) {
                    return;
                  }
                  // useApplyShare's onError has awaited the read by now.
                  const read = queryClient.getQueryState(
                    sharingKeys.access(adapter.resource, resourceId),
                  );
                  if (read?.status === "error") {
                    setRefreshFailed(true);
                  } else {
                    setRefreshFailed(false);
                    setFormKey((k) => k + 1);
                  }
                },
              });
            }}
          />
        ) : (
          <DialogBody>
            <QueryView query={firstUnready(queries)} loading={<LoadingRows />}>
              {() => null}
            </QueryView>
          </DialogBody>
        )}
      </DialogContent>
    </Dialog>
  );
}

const firstUnready = (queries: ShareAccessQueries): UseQueryResult<unknown> =>
  [queries.access, queries.members, queries.groups].find(
    (query) => query.data === undefined,
  ) ?? queries.access;

function LoadingRows(): JSX.Element {
  return (
    <div data-testid={STATE_TEST_IDS.loading}>
      <Skeleton label="Loading access" className="ui:flex ui:flex-col ui:gap-4">
        <SkeletonText lines={2} />
        {[0, 1, 2].map((row) => (
          <div key={row} className="ui:flex ui:items-center ui:gap-3">
            <SkeletonAvatar size="md" />
            <SkeletonText lines={2} className="ui:flex-1" />
          </div>
        ))}
      </Skeleton>
    </div>
  );
}

/** Why Apply stopped, and whether the list below shows what was saved. */
function ApplyFailed({
  error,
  refreshFailed,
  onRetry,
}: Readonly<{
  error: ShareApplyError;
  refreshFailed: boolean;
  /** Undefined while a Retry runs. */
  onRetry?: () => void;
}>): JSX.Element {
  const notSent = error.total - error.applied;
  const saved = `${error.applied} of ${error.total} changes were saved; the other ${notSent} were not.`;
  let detail =
    "No changes were saved; your changes are still here to try again.";
  if (error.applied > 0) {
    detail = refreshFailed
      ? `${saved} The access list could not be read again, so it may be out of date. Retry reads it; until then it can't be changed.`
      : `${saved} The list shows the access as it is now.`;
  }
  return (
    <InlineAlert
      kind="error"
      title={error.message}
      onRetry={refreshFailed ? onRetry : undefined}
    >
      {detail}
      {error.requestId ? (
        <>
          {" "}
          Request ID <InlineCode variant="plain">{error.requestId}</InlineCode>
        </>
      ) : null}
    </InlineAlert>
  );
}
