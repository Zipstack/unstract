import type { UseQueryResult } from "@tanstack/react-query";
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
import type { ShareAdapter } from "@v1/services/sharing";
import { type JSX, useState } from "react";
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
  const queries = useShareAccess(adapter, resourceId, open);
  const apply = useApplyShare(adapter, resourceId, session.user.id);
  // Remounting the form after a partly saved Apply drops the draft, so the
  // refetched list shows what was saved instead of the user's leftovers.
  const [formKey, setFormKey] = useState(0);

  const handleOpenChange = (next: boolean) => {
    if (!next) {
      apply.reset();
    }
    onOpenChange(next);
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
            key={formKey}
            access={queries.access.data}
            members={queries.members.data}
            groups={queries.groups.data}
            selfId={session.user.id}
            orgName={session.organization.displayName}
            orgShareDescription={orgShareDescription}
            allowOrgShare={allowOrgShare}
            canEdit={canEdit}
            applying={apply.isPending}
            error={apply.error ? <ApplyFailed error={apply.error} /> : null}
            onStartOver={() => {
              if (!apply.isPending) {
                apply.reset();
              }
            }}
            onApply={(steps) =>
              apply.mutate(steps, {
                onSuccess: () => {
                  toast.success("Sharing updated");
                  onApplied?.();
                  handleOpenChange(false);
                },
                onError: (failure) => {
                  if (failure.applied > 0) {
                    setFormKey((k) => k + 1);
                  }
                },
              })
            }
          />
        ) : (
          <DialogBody>
            {/* The first read still loading, or failed: its skeleton or its error with Retry. */}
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

/** Why Apply stopped; the list below already shows what was saved. */
function ApplyFailed({
  error,
}: Readonly<{ error: ShareApplyError }>): JSX.Element {
  const notSent = error.total - error.applied;
  return (
    <InlineAlert kind="error" title={error.message}>
      {error.applied > 0
        ? `${error.applied} of ${error.total} changes were saved; the other ${notSent} were not. The list shows the access as it is now.`
        : "No changes were saved; your changes are still here to try again."}
      {error.requestId ? (
        <>
          {" "}
          Request ID <InlineCode variant="plain">{error.requestId}</InlineCode>
        </>
      ) : null}
    </InlineAlert>
  );
}
