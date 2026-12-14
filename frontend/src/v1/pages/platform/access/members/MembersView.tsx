import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ProductMark } from "@v1/components/ui/BrandMark";
import { Button } from "@v1/components/ui/button";
import {
  DataTable,
  type DataTableColumn,
  type DataTableRowAction,
} from "@v1/components/ui/data-table";
import { Avatar, Badge, StatusChip } from "@v1/components/ui/display";
import {
  defineListState,
  ListToolbar,
  useListState,
} from "@v1/components/ui/list-toolbar";
import { useSession } from "@v1/lib/session";
import { STATE_TEST_IDS } from "@v1/lib/testIds";
import { AccessBanner } from "@v1/pages/platform/access/AccessBanner";
import {
  filterRows,
  invitationsBanner,
  isEmail,
  type JoinedRow,
  type MemberRow,
  membersBanner,
  NO_GROUP,
  sentText,
  statusText,
} from "@v1/pages/platform/access/model";
import type { AccessRules } from "@v1/pages/platform/access/permissions";
import {
  memberProducts,
  PRODUCT_NAMES,
  type ProductAccess,
  useProductAccess,
} from "@v1/pages/platform/access/products";
import {
  assignableRoles,
  isAdminRole,
  roleName,
} from "@v1/pages/platform/access/roles";
import { ReadOnlyBanner } from "@v1/pages/platform/access/seams/ReadOnlyBanner";
import type { AccessData } from "@v1/pages/platform/access/useAccessData";
import { roleQueries } from "@v1/services/roles";
import {
  ArrowRight,
  Mail,
  SearchX,
  ShieldCheck,
  UserCog,
  UserMinus,
  UserPlus,
  Users,
  X,
} from "lucide-react";
import { type JSX, type ReactNode, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ChangeRoleDialog } from "./ChangeRoleDialog";
import { InviteDrawer } from "./InviteDrawer";
import { ManageGroupsDialog } from "./ManageGroupsDialog";
import { removeRow } from "./removeRow";

const STATUS_OPTIONS = [
  { value: "active", label: "Active" },
  { value: "invited", label: "Invited" },
] as const;

const BASE_FILTERS = {
  role: { label: "Role", multiple: true, allLabel: "Every role" },
  group: { label: "Group", multiple: true, allLabel: "Any group" },
} as const;

// Status filters invitations, so only those who may see invitations get it.
const WITH_STATUS = defineListState({
  filters: {
    ...BASE_FILTERS,
    status: {
      label: "Status",
      allLabel: "Any status",
      options: STATUS_OPTIONS,
    },
  },
});
const WITHOUT_STATUS = defineListState({ filters: BASE_FILTERS });

/** `?invite=1` opens the invite drawer; v0's /users/invite lands here (P3-T09). */
export const INVITE_PARAM = "invite";

type Dialog =
  | Readonly<{ kind: "role"; key: string }>
  | Readonly<{ kind: "groups"; key: string }>
  | null;

export type MembersViewProps = Readonly<{
  rules: AccessRules;
  data: AccessData;
  /** The Members / Groups switch, placed at the toolbar's start. */
  segments: ReactNode;
}>;

/** Access → Members (frames P04 to P08, P13, P14, A02). */
export function MembersView({
  rules,
  data,
  segments,
}: MembersViewProps): JSX.Element {
  const { organization } = useSession();
  const queryClient = useQueryClient();
  const list = useListState(
    rules.canSeeInvitations ? WITH_STATUS : WITHOUT_STATUS,
  );
  const [params, setParams] = useSearchParams();
  const [dialog, setDialog] = useState<Dialog>(null);
  const [inviteEmails, setInviteEmails] = useState<readonly string[]>([]);
  const roles = useQuery({
    ...roleQueries.list(),
    enabled: rules.canManageMembers,
  });
  const products = useProductAccess();
  const retryRoles = roles.isError ? () => void roles.refetch() : undefined;
  const { rows } = data;
  const groups = data.groups.data ?? [];
  // One clock per visit: ages read the same everywhere and the columns stay memoised.
  const [now] = useState(Date.now);

  const filters = list.state.filters as Readonly<{
    role: readonly string[];
    group: readonly string[];
    status?: readonly ("active" | "invited")[];
  }>;
  const shown = filterRows(rows, {
    search: list.state.search,
    roles: filters.role,
    groups: filters.group,
    statuses: filters.status ?? [],
  });
  const invitedOnly =
    filters.status?.length === 1 && filters.status[0] === "invited";
  const adminCount = rows.filter(
    (r) => r.kind === "member" && r.isAdmin,
  ).length;
  const offeredRoles = assignableRoles(roles.data ?? [], rules.isAdmin);
  const inviteOpen = rules.canInvite && params.get(INVITE_PARAM) === "1";

  const openInvite = (emails: readonly string[] = []) => {
    setInviteEmails(emails);
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set(INVITE_PARAM, "1");
        return next;
      },
      { replace: true },
    );
  };
  const closeInvite = () =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete(INVITE_PARAM);
        return next;
      },
      { replace: true },
    );

  const roleOptions = useMemo(() => {
    const names = new Set(
      rows.flatMap((r) => (r.kind === "member" ? [r.role] : [])),
    );
    return [...names].map((name) => ({ value: name, label: roleName(name) }));
  }, [rows]);
  const groupOptions = [
    ...groups.map((g) => ({ value: String(g.id), label: g.name })),
    { value: NO_GROUP, label: "No group" },
  ];

  const columns = useMemo(
    () => memberColumns({ now, products, invitedOnly }),
    [now, products, invitedOnly],
  );

  const rowActions = (row: MemberRow): DataTableRowAction[] => {
    const actions: DataTableRowAction[] = [];
    if (rules.canChangeRole(row)) {
      actions.push({
        id: "role",
        label: "Change role",
        icon: UserCog,
        onSelect: () => setDialog({ kind: "role", key: row.key }),
      });
    }
    if (row.kind === "member" && rules.canManageGroups) {
      actions.push({
        id: "groups",
        label: "Manage groups",
        icon: Users,
        onSelect: () => setDialog({ kind: "groups", key: row.key }),
      });
    }
    if (rules.canRemove(row)) {
      actions.push({
        id: "remove",
        label: "Remove from organisation",
        icon: UserMinus,
        destructive: true,
        onSelect: () =>
          void removeRow(row, {
            organization: organization.displayName,
            adminCount,
            queryClient,
          }),
      });
    }
    return actions;
  };

  const banner = invitedOnly
    ? invitationsBanner(shown)
    : membersBanner(rows, now);
  const adminRoles = roleOptions
    .map((o) => o.value)
    .filter((name) => isAdminRole(name));
  const dialogRow = rows.find(
    (r): r is JoinedRow => r.kind === "member" && r.key === dialog?.key,
  );

  const search = list.state.search.trim();
  // Rows' groups come from each group's member list: until they arrive every
  // row would read "no group", in the table, the banner and Manage groups.
  const loading =
    data.members.isPending ||
    data.groups.isPending ||
    data.groupMembers.pending;
  const error = data.members.error ?? data.groups.error;

  return (
    <div className="ui:flex ui:flex-col ui:gap-4" data-testid="access-members">
      {rules.canManageMembers ? null : (
        <ReadOnlyBanner reason="Inviting people and changing roles is admin-only." />
      )}
      {products ? (
        <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
          People in {organization.displayName} and the products they can open.
        </p>
      ) : null}
      {loading ? null : (
        <AccessBanner
          data-testid="access-members-banner"
          icon={invitedOnly ? Mail : ShieldCheck}
          title={banner.title}
          detail={banner.detail}
          action={
            invitedOnly || adminRoles.length === 0 ? undefined : (
              <Button
                variant="outline"
                size="lg"
                onClick={() => list.setFilter("role", adminRoles)}
              >
                Review admins
              </Button>
            )
          }
        />
      )}
      <div className="ui:flex ui:flex-wrap ui:items-start ui:gap-3">
        {segments}
        <ListToolbar
          className="ui:min-w-0 ui:flex-1"
          list={list}
          label="members"
          searchPlaceholder="Search members"
          options={{ role: roleOptions, group: groupOptions }}
          actions={
            rules.canInvite ? (
              <Button
                size="lg"
                leadingIcon={UserPlus}
                onClick={() => openInvite()}
              >
                Invite people
              </Button>
            ) : undefined
          }
        />
      </div>
      <DataTable
        label="Members"
        columns={columns}
        rows={shown}
        getRowId={(row) => row.key}
        getRowLabel={(row) => row.email}
        rowActions={rowActions}
        loading={loading}
        error={
          error
            ? {
                title: "Could not load the members",
                onRetry: () => {
                  void data.members.refetch();
                  void data.groups.refetch();
                },
              }
            : null
        }
        filtered={list.isFiltered}
        pagination={{ mode: "client", resetKey: list.key }}
        noResults={
          <NoResults
            search={search}
            total={rows.length}
            onClear={list.clear}
            onInvite={
              rules.canInvite
                ? () => openInvite(isEmail(search) ? [search] : [])
                : undefined
            }
          />
        }
      />
      {products?.apiHubUrl ? (
        <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
          API Hub has its own administration.{" "}
          <a
            href={products.apiHubUrl}
            className="ui:inline-flex ui:items-center ui:gap-1 ui:text-primary"
          >
            Go to API Hub
            <ArrowRight aria-hidden className="ui:size-3.5" />
          </a>
        </p>
      ) : null}
      {inviteOpen ? (
        <InviteDrawer
          open
          onOpenChange={(open) => (open ? undefined : closeInvite())}
          initialEmails={inviteEmails}
          roles={offeredRoles}
          rows={rows}
          onRetryRoles={retryRoles}
        />
      ) : null}
      {dialog?.kind === "role" && dialogRow ? (
        <ChangeRoleDialog
          row={dialogRow}
          roles={offeredRoles}
          adminCount={adminCount}
          onRetryRoles={retryRoles}
          onOpenChange={(open) => (open ? undefined : setDialog(null))}
        />
      ) : null}
      {dialog?.kind === "groups" && dialogRow ? (
        <ManageGroupsDialog
          row={dialogRow}
          groups={groups}
          onOpenChange={(open) => (open ? undefined : setDialog(null))}
        />
      ) : null}
    </div>
  );
}

function memberColumns({
  now,
  products,
  invitedOnly,
}: Readonly<{
  now: number;
  products: ProductAccess | null;
  invitedOnly: boolean;
}>): DataTableColumn<MemberRow>[] {
  const columns: DataTableColumn<MemberRow>[] = [
    {
      id: "member",
      header: "Member",
      width: "xl",
      cell: (row) => (
        <span className="ui:flex ui:min-w-0 ui:items-center ui:gap-3">
          <Avatar name={row.email} size="md" decorative />
          <span className="ui:flex ui:min-w-0 ui:flex-col">
            <span className="ui:truncate ui:text-body ui:text-foreground">
              {row.name}
            </span>
            <span className="ui:truncate ui:text-caption ui:text-muted-foreground">
              {row.email}
            </span>
          </span>
        </span>
      ),
    },
    {
      id: "role",
      header: "Role",
      width: "sm",
      cell: (row) =>
        row.kind === "member" ? (
          <Badge variant={row.isAdmin ? "outline" : "neutral"}>
            {roleName(row.role)}
          </Badge>
        ) : (
          <Dash />
        ),
    },
  ];
  if (products) {
    columns.push({
      id: "products",
      header: "Products",
      priority: 3,
      cell: (row) => {
        const open = memberProducts(products, row.kind === "member");
        return open.length === 0 ? (
          <Dash />
        ) : (
          <span className="ui:flex ui:gap-1">
            {open.map((p) => (
              <ProductMark
                key={p}
                product={p}
                label={PRODUCT_NAMES[p]}
                size="sm"
              />
            ))}
          </span>
        );
      },
    });
  }
  columns.push({
    id: "groups",
    header: "Groups",
    priority: 2,
    cell: (row) =>
      row.kind === "member" && row.groups.length > 0 ? (
        <span className="ui:flex ui:flex-wrap ui:gap-1">
          {row.groups.map((g) => (
            <Badge key={g.id} variant="outline">
              {g.name}
            </Badge>
          ))}
        </span>
      ) : (
        <Dash />
      ),
  });
  if (invitedOnly) {
    columns.push({
      id: "sent",
      header: "Sent",
      priority: 2,
      cell: (row) =>
        row.kind === "invitation" ? sentText(row.sentAt, now) : <Dash />,
    });
  }
  columns.push({
    id: "status",
    header: "Status",
    width: "lg",
    cell: (row) => (
      <StatusChip
        tone={
          row.status === "active"
            ? "done"
            : row.status === "expired"
              ? "failed"
              : "waiting"
        }
      >
        {statusText(row, now)}
      </StatusChip>
    ),
  });
  return columns;
}

function Dash(): JSX.Element {
  return (
    <span className="ui:text-muted-foreground">
      <span aria-hidden>—</span>
      <span className="ui:sr-only">None</span>
    </span>
  );
}

function NoResults({
  search,
  total,
  onClear,
  onInvite,
}: Readonly<{
  search: string;
  total: number;
  onClear: () => void;
  onInvite?: () => void;
}>): JSX.Element {
  return (
    <div
      data-testid={STATE_TEST_IDS.empty}
      className="ui:flex ui:flex-col ui:items-center ui:gap-3 ui:px-6 ui:py-16 ui:text-center"
    >
      <span className="ui:flex ui:size-12 ui:items-center ui:justify-center ui:rounded-lg ui:bg-primary-muted">
        <SearchX aria-hidden className="ui:size-5 ui:text-primary" />
      </span>
      <p className="ui:m-0 ui:text-body ui:font-semibold ui:text-foreground">
        {search
          ? `No member matches “${search}”`
          : "No member matches these filters"}
      </p>
      <p className="ui:m-0 ui:max-w-md ui:text-body-small ui:text-muted-foreground">
        Search looks at name and e-mail across all {total} members, invited ones
        included.{" "}
        {onInvite && search
          ? "Clear the search or invite them instead."
          : "Clear the search and filters to see everyone."}
      </p>
      <div className="ui:flex ui:gap-2">
        <Button variant="outline" leadingIcon={X} onClick={onClear}>
          {search ? "Clear search" : "Clear filters"}
        </Button>
        {onInvite && search ? (
          <Button leadingIcon={UserPlus} onClick={onInvite}>
            Invite {search}
          </Button>
        ) : null}
      </div>
    </div>
  );
}
