import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button } from "@v1/components/ui/button";
import {
  Dialog,
  DialogBody,
  DialogCancel,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from "@v1/components/ui/dialog";
import { Avatar } from "@v1/components/ui/display";
import { InlineAlert } from "@v1/components/ui/feedback";
import { Radio, RadioGroup } from "@v1/components/ui/toggles";
import { toast } from "@v1/lib/notify";
import { useSession } from "@v1/lib/session";
import type { JoinedRow } from "@v1/pages/platform/access/model";
import {
  isAdminRole,
  roleDescription,
  roleName,
  roleValue,
} from "@v1/pages/platform/access/roles";
import { toApiError } from "@v1/services/errors";
import { memberKeys } from "@v1/services/members";
import type { Role } from "@v1/services/roles";
import { sessionKeys } from "@v1/services/session";
import { setMemberRole } from "@v1/services/users";
import { type JSX, useState } from "react";
import { RolesUnavailable } from "./RolesUnavailable";

export type ChangeRoleDialogProps = Readonly<{
  row: JoinedRow;
  onOpenChange: (open: boolean) => void;
  /** The roles the user may give, already narrowed for them. */
  roles: readonly Role[];
  /** How many admins the organisation has now. */
  adminCount: number;
  /** Set when the roles failed to load: retries them. */
  onRetryRoles?: () => void;
}>;

/** Change role (frame P06). Mounted while open. */
export function ChangeRoleDialog({
  row,
  onOpenChange,
  roles,
  adminCount,
  onRetryRoles,
}: ChangeRoleDialogProps): JSX.Element {
  const { organization, user } = useSession();
  const queryClient = useQueryClient();
  const [picked, setPicked] = useState(row.role);
  const pickedRole = roles.find((r) => r.name === picked);
  const promoting = !row.isAdmin && isAdminRole(picked);
  const demoting = row.isAdmin && !isAdminRole(picked);
  const demotingLast = demoting && adminCount <= 1;
  const demotingSelf = demoting && !demotingLast && row.id === user.id;

  const save = useMutation({
    mutationFn: (role: Role) => setMemberRole(row.email, roleValue(role)),
    meta: { notify: false },
    onSuccess: async (_, role) => {
      await queryClient.invalidateQueries({ queryKey: memberKeys.all() });
      if (row.id === user.id) {
        // Their own role: what the page lets them do follows the session.
        await queryClient.invalidateQueries({
          queryKey: sessionKeys.current(),
        });
      }
      toast.success(`${row.name} is now ${roleName(role.name).toLowerCase()}`);
      onOpenChange(false);
    },
  });
  const error = save.error ? toApiError(save.error) : null;

  return (
    <Dialog open onOpenChange={onOpenChange} busy={save.isPending}>
      <DialogContent size="md" data-testid="access-change-role">
        <DialogHeader
          leading={<Avatar name={row.email} size="md" decorative />}
          title={`Change ${row.name}’s role`}
          description="A role decides what someone may create and change. Group membership is separate and does not change here."
        />
        <DialogBody>
          <div className="ui:flex ui:flex-col ui:gap-3">
            <RadioGroup
              aria-label="Role"
              value={picked}
              onValueChange={setPicked}
            >
              {roles.map((r) => (
                <Radio
                  key={r.name}
                  value={r.name}
                  label={roleName(r.name)}
                  description={roleDescription(r)}
                  className="ui:rounded-md ui:border ui:border-border ui:px-3 ui:py-2"
                />
              ))}
            </RadioGroup>
            {onRetryRoles ? <RolesUnavailable onRetry={onRetryRoles} /> : null}
            {promoting ? (
              <InlineAlert
                kind="warning"
                title={`${organization.displayName} would have ${adminCount + 1} admins`}
              >
                Admins can mint keys that reach your data from outside the
                product.
              </InlineAlert>
            ) : null}
            {demotingLast ? (
              <InlineAlert
                kind="warning"
                title={`${row.name} is the only admin`}
                data-testid="access-last-admin"
              >
                Make someone else an admin first, so {organization.displayName}{" "}
                keeps one.
              </InlineAlert>
            ) : null}
            {demotingSelf ? (
              <InlineAlert
                kind="warning"
                title="You would stop being an admin"
                data-testid="access-self-demotion"
              >
                You lose access to Platform at once, and only another admin can
                make you one again.
              </InlineAlert>
            ) : null}
            {error ? (
              <InlineAlert title={error.message}>
                {error.requestId ? `Request ID ${error.requestId}` : null}
              </InlineAlert>
            ) : null}
          </div>
        </DialogBody>
        <DialogFooter>
          <DialogCancel />
          <Button
            size="lg"
            loading={save.isPending}
            disabled={
              !save.isPending &&
              (picked === row.role || demotingLast || !pickedRole)
            }
            onClick={() => pickedRole && save.mutate(pickedRole)}
          >
            Save role
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
