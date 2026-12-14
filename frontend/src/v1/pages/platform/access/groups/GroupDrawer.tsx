import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { QueryView } from "@v1/components/patterns/QueryView";
import { Button } from "@v1/components/ui/button";
import { confirm } from "@v1/components/ui/dialog";
import { Avatar } from "@v1/components/ui/display";
import { InlineAlert, SkeletonText } from "@v1/components/ui/feedback";
import { Drawer, DrawerSection } from "@v1/components/ui/overlay";
import { ACTION_ICONS } from "@v1/lib/icons";
import { toast } from "@v1/lib/notify";
import { formatDate } from "@v1/pages/platform/access/model";
import {
  nameFromEmail,
  type OrgMember,
  PrincipalPicker,
  parsePrincipal,
} from "@v1/pages/platform/access/seams/sharePattern";
import {
  addGroupMembers,
  type Group,
  type GroupMember,
  groupKeys,
  groupQueries,
  removeGroupMember,
} from "@v1/services/groups";
import { UserPlus } from "lucide-react";
import { type JSX, useState } from "react";
import { confirmDeleteGroup } from "./confirmDeleteGroup";
import { groupErrorMessage } from "./groupErrors";
import { groupResources, namesPreview } from "./resources";

export type GroupDrawerProps = Readonly<{
  group: Group;
  onOpenChange: (open: boolean) => void;
  /** The creator's e-mail, when they are still in the organisation. */
  createdByEmail: string | null;
  /** The organisation's people, for Add members. */
  members: readonly OrgMember[];
  canManage: boolean;
  /** What the group reaches is shown to admins only (the backend's rule). */
  canSeeGrants: boolean;
  onEdit: () => void;
}>;

/** Group detail (frame P10). */
export function GroupDrawer({
  group,
  onOpenChange,
  createdByEmail,
  members,
  canManage,
  canSeeGrants,
  onEdit,
}: GroupDrawerProps): JSX.Element {
  const queryClient = useQueryClient();
  const groupMembers = useQuery(groupQueries.members(group.id));
  const resources = useQuery({
    ...groupQueries.resources(group.id),
    enabled: canSeeGrants,
  });
  const [adding, setAdding] = useState(false);

  const created = [
    group.description,
    `created ${formatDate(group.createdAt)}${createdByEmail ? ` by ${createdByEmail}` : ""}`,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <Drawer
      open
      onOpenChange={onOpenChange}
      title={group.name}
      description={created}
      data-testid="access-group-drawer"
      actions={
        canManage ? (
          <>
            <Button
              variant="outline"
              size="lg"
              leadingIcon={ACTION_ICONS.edit}
              onClick={onEdit}
            >
              Edit group
            </Button>
            <Button
              variant="destructive"
              size="lg"
              leadingIcon={ACTION_ICONS.delete}
              onClick={async () => {
                if (await confirmDeleteGroup(group, queryClient)) {
                  onOpenChange(false);
                }
              }}
            >
              Delete group
            </Button>
          </>
        ) : undefined
      }
    >
      <DrawerSection
        title="Members"
        meta={groupMembers.data ? String(groupMembers.data.length) : ""}
      >
        <QueryView query={groupMembers} loading={<SkeletonText />}>
          {(list) => (
            <div className="ui:flex ui:flex-col ui:gap-3">
              {list.length === 0 ? (
                <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
                  No members yet.
                </p>
              ) : (
                <ul className="ui:m-0 ui:flex ui:list-none ui:flex-col ui:gap-2 ui:p-0">
                  {list.map((m) => (
                    <MemberLine
                      key={m.userId}
                      group={group}
                      member={m}
                      canManage={canManage}
                    />
                  ))}
                </ul>
              )}
              {canManage ? (
                adding ? (
                  <AddMembers
                    group={group}
                    members={members}
                    current={list}
                    onDone={() => setAdding(false)}
                  />
                ) : (
                  <Button
                    variant="outline"
                    leadingIcon={UserPlus}
                    className="ui:self-start"
                    onClick={() => setAdding(true)}
                  >
                    Add members
                  </Button>
                )
              ) : null}
            </div>
          )}
        </QueryView>
      </DrawerSection>
      {canSeeGrants ? (
        <DrawerSection title="What this group reaches">
          <p className="ui:m-0 ui:mb-2 ui:text-body-small ui:text-muted-foreground">
            Everyone in {group.name} can open and run these, whoever made them.
          </p>
          <QueryView query={resources} loading={<SkeletonText />}>
            {(list) => {
              const kinds = groupResources(list);
              return kinds.length === 0 ? (
                <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
                  Nothing is shared with this group yet.
                </p>
              ) : (
                <dl className="ui:m-0 ui:grid ui:grid-cols-[auto_1fr] ui:gap-x-4">
                  {kinds.map((k) => (
                    <div key={k.kind} className="ui:contents">
                      <dt className="ui:border-b ui:border-border ui:py-1.5 ui:text-body-small ui:text-foreground">
                        {k.label}
                      </dt>
                      <dd className="ui:m-0 ui:border-b ui:border-border ui:py-1.5 ui:text-body-small ui:text-muted-foreground">
                        {namesPreview(k.names)}
                      </dd>
                    </div>
                  ))}
                </dl>
              );
            }}
          </QueryView>
        </DrawerSection>
      ) : null}
    </Drawer>
  );
}

function MemberLine({
  group,
  member,
  canManage,
}: Readonly<{
  group: Group;
  member: GroupMember;
  canManage: boolean;
}>): JSX.Element {
  const queryClient = useQueryClient();
  const name = nameFromEmail(member.email);
  const remove = async () => {
    const removed = await confirm({
      tone: "destructive",
      title: `Remove ${name} from ${group.name}?`,
      description: `${name} stops reaching what is shared with ${group.name}, unless they have it another way.`,
      consequence: "They stay in the organisation.",
      confirmLabel: "Remove",
      action: async () => {
        await removeGroupMember(group.id, member.userId);
        await queryClient.invalidateQueries({ queryKey: groupKeys.all() });
      },
    });
    if (removed) {
      toast.success(`${name} removed from ${group.name}`);
    }
  };
  return (
    <li className="ui:flex ui:items-center ui:gap-3">
      <Avatar name={member.email} size="md" decorative />
      <span className="ui:flex ui:min-w-0 ui:flex-1 ui:flex-col">
        <span className="ui:truncate ui:text-body ui:text-foreground">
          {name}
        </span>
        <span className="ui:truncate ui:text-caption ui:text-muted-foreground">
          {member.email}
        </span>
      </span>
      {canManage ? (
        <Button
          variant="ghost"
          size="sm"
          aria-label={`Remove ${member.email} from ${group.name}`}
          onClick={() => void remove()}
        >
          Remove
        </Button>
      ) : null}
    </li>
  );
}

function AddMembers({
  group,
  members,
  current,
  onDone,
}: Readonly<{
  group: Group;
  members: readonly OrgMember[];
  current: readonly GroupMember[];
  onDone: () => void;
}>): JSX.Element {
  const queryClient = useQueryClient();
  const [picked, setPicked] = useState<readonly string[]>([]);
  const add = useMutation({
    meta: { notify: false },
    mutationFn: (userIds: readonly string[]) =>
      addGroupMembers(group.id, userIds),
    onSuccess: async (_, userIds) => {
      await queryClient.invalidateQueries({ queryKey: groupKeys.all() });
      toast.success(
        userIds.length === 1
          ? `1 person added to ${group.name}`
          : `${userIds.length} people added to ${group.name}`,
      );
      onDone();
    },
  });
  const userIds = picked.flatMap((value) => {
    const principal = parsePrincipal(value);
    return principal?.kind === "user" ? [principal.id] : [];
  });
  return (
    <div className="ui:flex ui:flex-col ui:gap-2">
      <PrincipalPicker
        aria-label={`People to add to ${group.name}`}
        members={members}
        excludeUsers={new Set(current.map((m) => m.userId))}
        value={picked}
        onValueChange={setPicked}
        placeholder="Search by name or email"
        disabled={add.isPending}
      />
      {add.error ? <InlineAlert title={groupErrorMessage(add.error)} /> : null}
      <div className="ui:flex ui:gap-2">
        <Button
          loading={add.isPending}
          disabled={!add.isPending && userIds.length === 0}
          onClick={() => add.mutate(userIds)}
        >
          Add
        </Button>
        <Button variant="ghost" disabled={add.isPending} onClick={onDone}>
          Cancel
        </Button>
      </div>
    </div>
  );
}
