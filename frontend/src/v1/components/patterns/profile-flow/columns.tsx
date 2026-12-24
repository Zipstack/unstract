import { ProviderLogo } from "@v1/components/ui/BrandMark";
import type {
  DataTableColumn,
  DataTableRowAction,
} from "@v1/components/ui/data-table";
import { ACTION_ICONS } from "@v1/lib/icons";
import { TestStatus } from "./TestStatus";
import type { Profile } from "./types";
import type { ProfilePermissions } from "./usePermissions";

const formatDate = (iso: string) => {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleDateString();
};

/** The profile columns; `providerName` resolves a provider id for display. */
export function profileColumns(
  providerName: (providerId: string) => string,
  { withProvider = true }: Readonly<{ withProvider?: boolean }> = {},
): DataTableColumn<Profile>[] {
  const columns: DataTableColumn<Profile>[] = [
    {
      id: "name",
      header: "Name",
      width: "xl",
      sortKey: (p) => p.name.toLowerCase(),
      cell: (p) => (
        <span className="ui:flex ui:min-w-0 ui:items-center ui:gap-2">
          <ProviderLogo
            provider={p.providerId}
            name={providerName(p.providerId)}
            icon={p.icon}
            size="sm"
            decorative
          />
          <span className="ui:truncate">{p.name}</span>
        </span>
      ),
    },
  ];
  if (withProvider) {
    columns.push({
      id: "provider",
      header: "Provider",
      priority: 2,
      sortKey: (p) => providerName(p.providerId),
      cell: (p) => providerName(p.providerId),
    });
  }
  columns.push(
    {
      id: "status",
      header: "Status",
      priority: 1,
      cell: (p) => <TestStatus status={p.testStatus} />,
    },
    {
      id: "owner",
      header: "Owner",
      priority: 3,
      cell: (p) => p.createdByEmail ?? "—",
    },
    {
      id: "modified",
      header: "Modified",
      align: "end",
      priority: 4,
      sortKey: (p) => new Date(p.modifiedAt),
      cell: (p) => formatDate(p.modifiedAt),
    },
  );
  return columns;
}

/** Edit and Delete, removed when the user may not take them. */
export function profileRowActions(
  permissions: ProfilePermissions,
  onEdit: (p: Profile) => void,
  onDelete: (p: Profile) => void,
): (p: Profile) => DataTableRowAction[] {
  return (p) => {
    const actions: DataTableRowAction[] = [];
    if (permissions.canEdit(p)) {
      actions.push({
        id: "edit",
        label: "Edit",
        icon: ACTION_ICONS.edit,
        onSelect: () => onEdit(p),
      });
    }
    if (permissions.canDelete(p)) {
      actions.push({
        id: "delete",
        label: "Delete",
        icon: ACTION_ICONS.delete,
        destructive: true,
        onSelect: () => onDelete(p),
      });
    }
    return actions;
  };
}
