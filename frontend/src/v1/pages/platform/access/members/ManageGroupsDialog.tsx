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
import { InlineAlert } from "@v1/components/ui/feedback";
import { Field } from "@v1/components/ui/form";
import { MultiSelect } from "@v1/components/ui/select";
import { toast } from "@v1/lib/notify";
import { groupErrorMessage } from "@v1/pages/platform/access/groups/groupErrors";
import { type JoinedRow, plural } from "@v1/pages/platform/access/model";
import { toApiError } from "@v1/services/errors";
import {
  addGroupMembers,
  type Group,
  groupKeys,
  removeGroupMember,
} from "@v1/services/groups";
import { type JSX, useState } from "react";

export type ManageGroupsDialogProps = Readonly<{
  row: JoinedRow;
  onOpenChange: (open: boolean) => void;
  groups: readonly Group[];
}>;

/** Thrown when some changes saved before one failed. */
class PartialSave extends Error {
  constructor(
    readonly saved: number,
    readonly failure: unknown,
  ) {
    super("Some group changes were not saved");
  }
}

/** Manage groups (row menu, P05): which groups one member is in. Mounted while open. */
export function ManageGroupsDialog({
  row,
  onOpenChange,
  groups,
}: ManageGroupsDialogProps): JSX.Element {
  const queryClient = useQueryClient();
  const current = row.groups.map((g) => String(g.id));
  // The admin's intent is measured against what they were shown, never the
  // live list: a refetch while open must not turn an unseen group into a
  // removal. The live list then drops changes already made (a retry after a
  // partial save, or another admin's edit).
  const [base] = useState<readonly string[]>(current);
  const [picked, setPicked] = useState<readonly string[]>(current);
  const added = picked.filter(
    (id) => !base.includes(id) && !current.includes(id),
  );
  const removed = base.filter(
    (id) => !picked.includes(id) && current.includes(id),
  );

  const save = useMutation({
    meta: { notify: false },
    mutationFn: async () => {
      // One call per group; stop at the first failure and say how far it got.
      const steps = [
        ...added.map((id) => () => addGroupMembers(Number(id), [row.id])),
        ...removed.map((id) => () => removeGroupMember(Number(id), row.id)),
      ];
      let saved = 0;
      for (const step of steps) {
        try {
          await step();
        } catch (cause) {
          throw new PartialSave(saved, cause);
        }
        saved += 1;
      }
    },
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: groupKeys.all() }),
    onSuccess: () => {
      toast.success(`${row.name}’s groups saved`);
      onOpenChange(false);
    },
  });

  const failure = save.error instanceof PartialSave ? save.error : null;
  const apiError = failure ? toApiError(failure.failure) : null;

  return (
    <Dialog open onOpenChange={onOpenChange} busy={save.isPending}>
      <DialogContent size="md" data-testid="access-manage-groups">
        <DialogHeader
          title={`${row.name}’s groups`}
          description="Everyone in a group gets what is shared with it."
        />
        <DialogBody>
          <div className="ui:flex ui:flex-col ui:gap-3">
            <Field label="Groups">
              <MultiSelect
                options={groups.map((g) => ({
                  value: String(g.id),
                  label: g.name,
                  description: g.description || undefined,
                }))}
                value={picked}
                onValueChange={setPicked}
                placeholder="Add a group…"
                disabled={save.isPending}
              />
            </Field>
            {failure && apiError ? (
              <InlineAlert
                title={
                  failure.saved > 0
                    ? `${plural(failure.saved, "change")} saved, then one failed`
                    : "Nothing was saved"
                }
              >
                {groupErrorMessage(failure.failure)}
                {apiError.requestId ? ` Request ID ${apiError.requestId}` : ""}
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
              !save.isPending && added.length === 0 && removed.length === 0
            }
            onClick={() => save.mutate()}
          >
            Save groups
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
