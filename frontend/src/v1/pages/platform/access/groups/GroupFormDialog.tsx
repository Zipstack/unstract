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
import { Field, Input, Textarea } from "@v1/components/ui/form";
import { toast } from "@v1/lib/notify";
import {
  type OrgMember,
  PrincipalPicker,
  parsePrincipal,
} from "@v1/pages/platform/access/seams/sharePattern";
import {
  addGroupMembers,
  createGroup,
  type Group,
  groupKeys,
  groupQueries,
  updateGroup,
} from "@v1/services/groups";
import { type FormEvent, type JSX, useId, useState } from "react";
import { groupErrorMessage } from "./groupErrors";

export const NAME_MAX = 255;
export const DESCRIPTION_MAX = 1000;

const NOT_FOUND =
  "The new group was renamed or removed before its members could be added. Add them from the group.";

export type GroupFormDialogProps = Readonly<{
  /** The group to edit; leave out for a new group. */
  group?: Group;
  onOpenChange: (open: boolean) => void;
  /** Every group, to refuse a name already taken (names are unique per organisation). */
  groups: readonly Group[];
  /** People to offer in the member picker (new group only). */
  members: readonly OrgMember[];
  /** After a new group is made, with its id; called even when adding its members failed. */
  onCreated?: (group: Group) => void;
}>;

/** Raised when the group was made but its members could not be added. */
export class MembersNotAdded extends Error {
  constructor(
    /** Null when the new group could not be found again to add them. */
    readonly group: Group | null,
    readonly failure: unknown,
  ) {
    super("Group created; adding members failed");
  }
}

/**
 * New group (frame P11) and Edit group (P10). Creating takes two calls, since
 * `POST groups/` returns no id: make the group, find it by its name, then add
 * the people picked. Mounted while open.
 */
export function GroupFormDialog({
  group,
  onOpenChange,
  groups,
  members,
  onCreated,
}: GroupFormDialogProps): JSX.Element {
  const queryClient = useQueryClient();
  const formId = useId();
  const [name, setName] = useState(group?.name ?? "");
  const [description, setDescription] = useState(group?.description ?? "");
  const [picked, setPicked] = useState<readonly string[]>([]);
  const [submitted, setSubmitted] = useState(false);
  const editing = group !== undefined;

  const trimmed = name.trim();
  const taken = groups.some((g) => g.id !== group?.id && g.name === trimmed);
  const nameError = !submitted
    ? undefined
    : trimmed === ""
      ? "Give the group a name."
      : trimmed.length > NAME_MAX
        ? `Keep the name to ${NAME_MAX} characters.`
        : taken
          ? `A group named “${trimmed}” already exists.`
          : undefined;
  const descriptionError =
    submitted && description.length > DESCRIPTION_MAX
      ? `Keep the description to ${DESCRIPTION_MAX} characters.`
      : undefined;

  const save = useMutation({
    meta: { notify: false },
    mutationFn: async (): Promise<Group | null> => {
      const input = { name: trimmed, description: description.trim() };
      if (editing) {
        await updateGroup(group.id, input);
        return null;
      }
      await createGroup(input);
      const fresh = await queryClient.fetchQuery({
        ...groupQueries.list(),
        staleTime: 0,
      });
      const made = fresh.find((g) => g.name === input.name);
      const userIds = picked.flatMap((value) => {
        const principal = parsePrincipal(value);
        return principal?.kind === "user" ? [principal.id] : [];
      });
      if (userIds.length > 0) {
        if (!made) {
          throw new MembersNotAdded(null, null);
        }
        try {
          await addGroupMembers(made.id, userIds);
        } catch (failure) {
          throw new MembersNotAdded(made, failure);
        }
      }
      return made ?? null;
    },
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: groupKeys.all() }),
    onSuccess: (made) => {
      toast.success(editing ? "Group saved" : `Group ${trimmed} created`);
      onOpenChange(false);
      if (made) {
        onCreated?.(made);
      }
    },
    onError: (error) => {
      if (error instanceof MembersNotAdded) {
        // The group exists: close, say so, and open it to add them again.
        toast.error("Group created; adding members failed", {
          description: error.group
            ? groupErrorMessage(error.failure)
            : NOT_FOUND,
        });
        onOpenChange(false);
        if (error.group) {
          onCreated?.(error.group);
        }
      }
    },
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    if (
      trimmed === "" ||
      trimmed.length > NAME_MAX ||
      taken ||
      description.length > DESCRIPTION_MAX
    ) {
      return;
    }
    save.mutate();
  };

  const failed =
    save.error && !(save.error instanceof MembersNotAdded) ? save.error : null;

  return (
    <Dialog open onOpenChange={onOpenChange} busy={save.isPending}>
      <DialogContent size="md" data-testid="access-group-form">
        <DialogHeader
          title={editing ? "Edit group" : "New group"}
          description="A group is a set of people who get the same access. Name it after the team, not the thing it can reach."
        />
        <form id={formId} noValidate onSubmit={submit} className="ui:contents">
          <DialogBody>
            <div className="ui:flex ui:flex-col ui:gap-4">
              <Field label="Name" error={nameError}>
                <Input
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  placeholder="Finance ops"
                  data-autofocus
                />
              </Field>
              <Field label="Description" error={descriptionError}>
                <Textarea
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                  placeholder="Everyone who works the invoice and claims queues"
                  rows={2}
                />
              </Field>
              {editing ? null : (
                <Field label="Add members">
                  <PrincipalPicker
                    members={members}
                    value={picked}
                    onValueChange={setPicked}
                    placeholder={`Search all ${members.length}`}
                    disabled={save.isPending}
                  />
                </Field>
              )}
              {failed ? (
                <InlineAlert title={groupErrorMessage(failed)} />
              ) : null}
            </div>
          </DialogBody>
          <DialogFooter>
            {editing ? null : (
              <span className="ui:mr-auto ui:text-body-small ui:text-muted-foreground">
                {picked.length} selected
              </span>
            )}
            <DialogCancel />
            <Button type="submit" size="lg" loading={save.isPending}>
              {editing ? "Save group" : "Create group"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
