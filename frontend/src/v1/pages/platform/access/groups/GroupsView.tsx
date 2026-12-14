import { useQueries, useQueryClient } from "@tanstack/react-query";
import { Button } from "@v1/components/ui/button";
import {
  DataTable,
  type DataTableColumn,
  type DataTableRowAction,
} from "@v1/components/ui/data-table";
import { AvatarGroup } from "@v1/components/ui/display";
import {
  defineListState,
  ListToolbar,
  useListState,
} from "@v1/components/ui/list-toolbar";
import { ACTION_ICONS } from "@v1/lib/icons";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { AccessBanner } from "@v1/pages/platform/access/AccessBanner";
import {
  formatDate,
  groupsBanner,
  plural,
} from "@v1/pages/platform/access/model";
import type { AccessRules } from "@v1/pages/platform/access/permissions";
import type { OrgMember } from "@v1/pages/platform/access/seams/sharePattern";
import type { AccessData } from "@v1/pages/platform/access/useAccessData";
import { type Group, groupQueries } from "@v1/services/groups";
import { Users } from "lucide-react";
import { type JSX, type ReactNode, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { confirmDeleteGroup } from "./confirmDeleteGroup";
import { GroupDrawer } from "./GroupDrawer";
import { GroupFormDialog } from "./GroupFormDialog";
import { grantsSummary } from "./resources";

const GROUPS = defineListState({});

/** `?group=<id>` opens a group's detail. */
export const GROUP_PARAM = "group";

type Form = Readonly<{ kind: "new" } | { kind: "edit"; id: number }> | null;

export type GroupsViewProps = Readonly<{
  rules: AccessRules;
  data: AccessData;
  segments: ReactNode;
  /** Assign members: the Members list, narrowed to people in no group. */
  onAssignMembers: () => void;
}>;

/** Access → Groups (frames P09 to P11). */
export function GroupsView({
  rules,
  data,
  segments,
  onAssignMembers,
}: GroupsViewProps): JSX.Element {
  const queryClient = useQueryClient();
  const list = useListState(GROUPS);
  const [params, setParams] = useSearchParams();
  const [form, setForm] = useState<Form>(null);
  const groups = data.groups.data ?? [];
  const byGroup = data.groupMembers.byGroup;

  const emails = useMemo(
    () => new Map((data.members.data ?? []).map((m) => [m.id, m.email])),
    [data.members.data],
  );
  const people = useMemo<readonly OrgMember[]>(
    () =>
      (data.members.data ?? []).map((m) => ({
        id: m.id,
        email: m.email,
        isAdmin: m.is_admin,
        isServiceAccount: m.is_service_account,
      })),
    [data.members.data],
  );

  // Grants come from each group's resources, which only admins may read.
  const grants = useQueries({
    queries: rules.canSeeGrants
      ? groups.map((g) => groupQueries.resources(g.id))
      : [],
  });
  const grantsOf = new Map(
    rules.canSeeGrants ? groups.map((g, i) => [g.id, grants[i]] as const) : [],
  );

  const needle = list.state.search.trim().toLowerCase();
  const shown = groups.filter(
    (g) => needle === "" || g.name.toLowerCase().includes(needle),
  );

  const openId = Number(params.get(GROUP_PARAM));
  const open = groups.find((g) => g.id === openId);
  const setOpen = (id: number | null) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (id === null) {
          next.delete(GROUP_PARAM);
        } else {
          next.set(GROUP_PARAM, String(id));
        }
        return next;
      },
      { replace: true },
    );

  const columns: DataTableColumn<Group>[] = [
    {
      id: "group",
      header: "Group",
      width: "xl",
      cell: (g) => (
        <span className="ui:flex ui:min-w-0 ui:flex-col">
          <span className="ui:truncate ui:text-body ui:text-foreground">
            {g.name}
          </span>
          {g.description ? (
            <span className="ui:truncate ui:text-caption ui:text-muted-foreground">
              {g.description}
            </span>
          ) : null}
        </span>
      ),
    },
    {
      id: "members",
      header: "Members",
      width: "lg",
      cell: (g) => (
        <span className="ui:flex ui:items-center ui:gap-2">
          {(byGroup.get(g.id)?.length ?? 0) > 0 ? (
            <AvatarGroup
              size="xs"
              max={3}
              people={(byGroup.get(g.id) ?? []).map((m) => ({
                id: m.userId,
                name: m.email,
              }))}
            />
          ) : null}
          <span className="ui:text-body-small ui:text-foreground">
            {plural(g.memberCount, "member")}
          </span>
        </span>
      ),
    },
  ];
  if (rules.canSeeGrants) {
    columns.push({
      id: "grants",
      header: "Grants",
      priority: 2,
      cell: (g) => {
        const query = grantsOf.get(g.id);
        if (!query?.data) {
          return (
            <span className="ui:text-muted-foreground">
              {query?.isError ? "Could not load" : "…"}
            </span>
          );
        }
        return grantsSummary(query.data);
      },
    });
  }
  columns.push(
    {
      id: "createdBy",
      header: "Created by",
      priority: 3,
      cell: (g) =>
        (g.createdBy && emails.get(g.createdBy)) ?? (
          <span className="ui:text-muted-foreground">—</span>
        ),
    },
    {
      id: "created",
      header: "Created",
      priority: 2,
      width: "md",
      cell: (g) => formatDate(g.createdAt),
    },
  );

  const rowActions = (g: Group): DataTableRowAction[] =>
    rules.canManageGroups
      ? [
          {
            id: "edit",
            label: "Edit group",
            icon: ACTION_ICONS.edit,
            onSelect: () => setForm({ kind: "edit", id: g.id }),
          },
          {
            id: "delete",
            label: "Delete group",
            icon: ACTION_ICONS.delete,
            destructive: true,
            onSelect: () => void confirmDeleteGroup(g, queryClient),
          },
        ]
      : [];

  const editing =
    form?.kind === "edit" ? groups.find((g) => g.id === form.id) : undefined;
  const loading = data.groups.isPending;

  return (
    <div className="ui:flex ui:flex-col ui:gap-4" data-testid="access-groups">
      {loading || data.members.isPending || data.groupMembers.pending ? null : (
        <AccessBanner
          data-testid="access-groups-banner"
          icon={Users}
          title={groupsBanner(data.rows)}
          detail="Groups are how a set of people gets the same access — a member outside every group only sees what they made themselves."
          action={
            rules.canManageGroups ? (
              <Button variant="outline" size="lg" onClick={onAssignMembers}>
                Assign members
              </Button>
            ) : undefined
          }
        />
      )}
      <div className="ui:flex ui:flex-wrap ui:items-start ui:gap-3">
        {segments}
        <ListToolbar
          className="ui:min-w-0 ui:flex-1"
          list={list}
          label="groups"
          searchPlaceholder="Search groups"
          actions={
            rules.canManageGroups ? (
              <Button
                size="lg"
                leadingIcon={ACTION_ICONS.add}
                onClick={() => setForm({ kind: "new" })}
              >
                New group
              </Button>
            ) : undefined
          }
        />
      </div>
      <DataTable
        label="Groups"
        columns={columns}
        rows={shown}
        getRowId={(g) => String(g.id)}
        getRowLabel={(g) => g.name}
        onRowClick={(g) => setOpen(g.id)}
        rowActions={rowActions}
        loading={loading}
        error={
          data.groups.error
            ? {
                title: "Could not load the groups",
                onRetry: () => void data.groups.refetch(),
              }
            : null
        }
        filtered={list.isFiltered}
        pagination={{ mode: "client", resetKey: list.key }}
        empty={
          <EmptyState
            title="No groups yet"
            detail="A group gives a set of people the same access."
            action={
              rules.canManageGroups ? (
                <Button
                  leadingIcon={ACTION_ICONS.add}
                  onClick={() => setForm({ kind: "new" })}
                >
                  New group
                </Button>
              ) : null
            }
          />
        }
        noResults={
          <EmptyState
            title={`No group matches “${list.state.search.trim()}”`}
            detail="Search looks at group names."
            action={
              <Button variant="outline" onClick={list.clear}>
                Clear search
              </Button>
            }
          />
        }
      />
      {open ? (
        <GroupDrawer
          group={open}
          onOpenChange={(isOpen) => (isOpen ? undefined : setOpen(null))}
          createdByEmail={
            (open.createdBy && emails.get(open.createdBy)) ?? null
          }
          members={people}
          canManage={rules.canManageGroups}
          canSeeGrants={rules.canSeeGrants}
          onEdit={() => setForm({ kind: "edit", id: open.id })}
        />
      ) : null}
      {form?.kind === "new" || editing ? (
        <GroupFormDialog
          group={editing}
          groups={groups}
          members={people}
          onOpenChange={(isOpen) => (isOpen ? undefined : setForm(null))}
          onCreated={(g) => setOpen(g.id)}
        />
      ) : null}
    </div>
  );
}

function EmptyState({
  title,
  detail,
  action,
}: Readonly<{
  title: string;
  detail: string;
  action: ReactNode;
}>): JSX.Element {
  return (
    <div
      data-testid={STATE_TEST_IDS.empty}
      className="ui:flex ui:flex-col ui:items-center ui:gap-3 ui:px-6 ui:py-16 ui:text-center"
    >
      <p className="ui:m-0 ui:text-body ui:font-semibold ui:text-foreground">
        {title}
      </p>
      <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
        {detail}
      </p>
      {action}
    </div>
  );
}
