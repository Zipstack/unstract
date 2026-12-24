import { Button } from "@v1/components/ui/button";
import {
  DialogBody,
  DialogCancel,
  DialogFooter,
} from "@v1/components/ui/dialog";
import { Avatar } from "@v1/components/ui/display";
import { InlineAlert } from "@v1/components/ui/feedback";
import { Field } from "@v1/components/ui/form";
import { type MenuAction, RowActionMenu } from "@v1/components/ui/menu";
import { Switch } from "@v1/components/ui/toggles";
import { ACTION_ICONS } from "@v1/lib/icons";
import type { OrgGroup, OrgMember, ShareAccess } from "@v1/services/sharing";
import { Crown } from "lucide-react";
import { type JSX, type ReactNode, useId, useMemo, useState } from "react";
import {
  type AccessRow,
  type ApplyStep,
  accessRows,
  addPrincipals,
  canDropOwner,
  draftFrom,
  planChanges,
  promoteToOwner,
  ROLE_LABELS,
  removeGroup,
  removeOwner,
  removeViewer,
  type ShareDraft,
  setOrgShare,
} from "./draft";
import { PrincipalPicker } from "./PrincipalPicker";

export type ShareAccessFormProps = Readonly<{
  access: ShareAccess;
  members: readonly OrgMember[];
  groups: readonly OrgGroup[];
  /** The signed-in user's id: never offered, and their own removal runs last. */
  selfId: string;
  /** For the switch: "Share with everyone in {orgName}". */
  orgName: string;
  /** The switch's second line, worded for the resource. */
  orgShareDescription?: string;
  /** Show the organisation-wide switch; false for a resource that cannot be shared org-wide. */
  allowOrgShare?: boolean;
  /** False shows the access list only, with a Close button. */
  canEdit: boolean;
  applying?: boolean;
  /** Locks every control without Apply's spinner, e.g. while the list is read again. */
  locked?: boolean;
  /** Shown at the top of the body, e.g. why the last Apply stopped. */
  error?: ReactNode;
  onApply: (steps: readonly ApplyStep[]) => void;
  /** The user chose Start over: drop anything describing the abandoned draft, e.g. `error`. */
  onStartOver?: () => void;
}>;

/**
 * The body and footer of the share dialog: the organisation-wide switch, the
 * people and group picker, and the access list. Every change is staged until
 * Apply. A new `access` starts the draft again from it unless the user has
 * unsaved changes; then they keep them and may start over from the new list.
 */
export function ShareAccessForm({
  access,
  members,
  groups,
  selfId,
  orgName,
  orgShareDescription,
  allowOrgShare = true,
  canEdit,
  applying = false,
  locked = false,
  error,
  onApply,
  onStartOver,
}: ShareAccessFormProps): JSX.Element {
  const [draft, setDraft] = useState<ShareDraft>(() => draftFrom(access));
  const [picked, setPicked] = useState<readonly string[]>([]);
  // Someone else changed the access while this user had unsaved changes.
  const [changedElsewhere, setChangedElsewhere] = useState(false);
  const startOver = () => {
    setDraft(draftFrom(access));
    setPicked([]);
    setChangedElsewhere(false);
  };
  // Re-seeded while rendering, not in an effect, so no frame shows a draft
  // from the previous access list.
  const [seededFrom, setSeededFrom] = useState(access);
  if (seededFrom !== access) {
    setSeededFrom(access);
    const unsaved =
      planChanges(seededFrom, stagedDraft(draft, picked), selfId).length > 0;
    if (unsaved) {
      setChangedElsewhere(true);
    } else {
      startOver();
    }
  }

  const memberIds = useMemo(() => new Set(members.map((m) => m.id)), [members]);
  const rows = accessRows(draft, { access, members, groups, selfId });
  const withPicked = stagedDraft(draft, picked);
  const steps = planChanges(access, withPicked, selfId);
  const listId = useId();
  const frozen = applying || locked;

  const excludeUsers = useMemo(
    () =>
      new Set([
        selfId,
        ...draft.owners,
        // An owner removed in this draft and added back would lose ownership
        // first, which clears their adapter defaults: Cancel brings them back.
        ...access.owners.map((owner) => owner.id),
        ...draft.viewers,
        // Admins already reach every resource.
        ...members.filter((m) => m.isAdmin).map((m) => m.id),
      ]),
    [selfId, draft.owners, access.owners, draft.viewers, members],
  );
  const excludeGroups = useMemo(() => new Set(draft.groups), [draft.groups]);

  const addPicked = () => {
    setDraft(withPicked);
    setPicked([]);
  };

  const actionsFor = (row: AccessRow): MenuAction[] => {
    if (row.role === "group") {
      const id = Number(row.id);
      return [removeAction(() => setDraft((d) => removeGroup(d, id)))];
    }
    if (row.role === "viewer") {
      // The backend makes only members owners.
      if (!memberIds.has(row.id)) {
        return [removeAction(() => setDraft((d) => removeViewer(d, row.id)))];
      }
      return [
        {
          id: "promote",
          label: "Make co-owner",
          icon: Crown,
          onSelect: () => setDraft((d) => promoteToOwner(d, row.id)),
        },
        removeAction(() => setDraft((d) => removeViewer(d, row.id))),
      ];
    }
    if (!canDropOwner(draft, row.id, memberIds)) {
      return [];
    }
    // No demotion to "Can use": the backend has no atomic one, and removing
    // the owner row first clears the user's adapter defaults and mails them.
    return [removeAction(() => setDraft((d) => removeOwner(d, row.id)))];
  };

  const lastOwner = rows.find(
    (row) =>
      (row.role === "owner" || row.role === "co-owner") &&
      !canDropOwner(draft, row.id, memberIds),
  );

  return (
    <>
      <DialogBody className="ui:flex ui:flex-col ui:gap-5">
        {error}
        {changedElsewhere ? (
          <InlineAlert
            kind="warning"
            title="Someone else changed this access"
            // Not while Apply runs: its requests keep going either way.
            onRetry={
              frozen
                ? undefined
                : () => {
                    startOver();
                    onStartOver?.();
                  }
            }
            retryLabel="Start over"
          >
            Apply saves your version of the list; Start over drops your changes
            and shows theirs.
          </InlineAlert>
        ) : null}
        {allowOrgShare ? (
          <Switch
            label={`Share with everyone in ${orgName}`}
            description={orgShareDescription}
            checked={draft.sharedToOrg}
            onCheckedChange={(on) => setDraft((d) => setOrgShare(d, on))}
            disabled={!canEdit || frozen}
          />
        ) : null}
        {canEdit && !draft.sharedToOrg ? (
          <div className="ui:flex ui:items-end ui:gap-3">
            <Field
              label="Add people or groups"
              className="ui:min-w-0 ui:flex-1"
            >
              <PrincipalPicker
                members={members}
                groups={groups}
                excludeUsers={excludeUsers}
                excludeGroups={excludeGroups}
                value={picked}
                onValueChange={setPicked}
                disabled={frozen}
              />
            </Field>
            <Button
              size="md"
              onClick={addPicked}
              disabled={frozen || picked.length === 0}
            >
              Add
            </Button>
          </div>
        ) : null}
        <section
          aria-labelledby={listId}
          className="ui:flex ui:flex-col ui:gap-2"
        >
          <h3
            id={listId}
            className="ui:m-0 ui:text-overline ui:text-muted-foreground ui:uppercase"
          >
            Shared with
          </h3>
          <ul className="ui:m-0 ui:flex ui:list-none ui:flex-col ui:p-0">
            {rows.map((row) => (
              <AccessListRow
                key={row.key}
                row={row}
                actions={canEdit ? actionsFor(row) : []}
                disabled={frozen}
              />
            ))}
          </ul>
          {canEdit && lastOwner ? (
            <p className="ui:m-0 ui:text-caption ui:text-muted-foreground">
              {lastOwner.isSelf ? "You are" : `${lastOwner.name} is`} the only
              owner, so ownership can't be removed. Make someone else a co-owner
              first.
            </p>
          ) : null}
        </section>
      </DialogBody>
      <DialogFooter>
        {canEdit ? (
          <>
            <DialogCancel />
            <Button
              size="lg"
              loading={applying}
              disabled={locked || steps.length === 0}
              onClick={() => onApply(steps)}
            >
              Apply
            </Button>
          </>
        ) : (
          <DialogCancel>Close</DialogCancel>
        )}
      </DialogFooter>
    </>
  );
}

/** Chips left in the picker count, unless the switch has hidden the picker. */
const stagedDraft = (
  draft: ShareDraft,
  picked: readonly string[],
): ShareDraft => (draft.sharedToOrg ? draft : addPrincipals(draft, picked));

function removeAction(onSelect: () => void): MenuAction {
  return {
    id: "remove",
    label: "Remove access",
    icon: ACTION_ICONS.delete,
    destructive: true,
    onSelect,
  };
}

/** Unique per row: two people can share an e-mail's local part. */
const accessLabel = (row: AccessRow): string =>
  row.role === "group"
    ? `Access for group ${row.name}`
    : `Access for ${row.email ?? row.name}`;

function AccessListRow({
  row,
  actions,
  disabled,
}: Readonly<{
  row: AccessRow;
  actions: MenuAction[];
  disabled: boolean;
}>): JSX.Element {
  const name = row.isSelf ? `${row.name} (you)` : row.name;
  return (
    <li className="ui:flex ui:min-h-12 ui:items-center ui:gap-3 ui:py-2">
      <Avatar name={row.name} size="md" decorative />
      <div className="ui:flex ui:min-w-0 ui:flex-1 ui:flex-col">
        <span className="ui:truncate ui:text-body-small ui:font-medium ui:text-foreground">
          {name}
        </span>
        <span className="ui:truncate ui:text-caption ui:text-muted-foreground">
          {row.detail}
        </span>
      </div>
      <span className="ui:shrink-0 ui:text-body-small ui:text-muted-foreground">
        {ROLE_LABELS[row.role]}
      </span>
      {actions.length > 0 ? (
        <RowActionMenu
          label={accessLabel(row)}
          // An already-open menu keeps its items, so they are locked too.
          actions={
            disabled ? actions.map((a) => ({ ...a, disabled: true })) : actions
          }
          disabled={disabled}
        />
      ) : null}
    </li>
  );
}
