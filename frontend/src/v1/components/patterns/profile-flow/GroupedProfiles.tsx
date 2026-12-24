import { ProviderLogo } from "@v1/components/ui/BrandMark";
import {
  DataTable,
  type DataTableColumn,
  type DataTableRowAction,
} from "@v1/components/ui/data-table";
import { type JSX, useId, useMemo } from "react";
import { profileColumns } from "./columns";
import type { Profile } from "./types";

export type GroupedProfilesProps = Readonly<{
  profiles: readonly Profile[];
  /** A provider id's display name. */
  providerName: (providerId: string) => string;
  onOpen: (profile: Profile) => void;
  rowActions?: (profile: Profile) => readonly DataTableRowAction[];
  /** "profiles", "connectors": the count's noun. */
  plural: string;
  /** The count's noun for one; defaults to `plural` without its final "s". */
  singular?: string;
}>;

type Group = Readonly<{
  providerId: string;
  name: string;
  icon: string;
  rows: Profile[];
}>;

/** Groups by provider key, so one vendor's adapters share a group; groups A–Z. */
export function groupByProvider(
  profiles: readonly Profile[],
  providerName: (providerId: string) => string,
): Group[] {
  const groups = new Map<string, Group>();
  for (const profile of profiles) {
    const name = providerName(profile.providerId);
    const group = groups.get(name) ?? {
      providerId: profile.providerId,
      name,
      icon: profile.icon,
      rows: [],
    };
    group.rows.push(profile);
    groups.set(name, group);
  }
  return [...groups.values()].sort((a, b) => a.name.localeCompare(b.name));
}

function ProviderGroup({
  group,
  columns,
  onOpen,
  rowActions,
  plural,
  singular,
}: Readonly<{
  group: Group;
  columns: DataTableColumn<Profile>[];
  onOpen: (profile: Profile) => void;
  rowActions?: (profile: Profile) => readonly DataTableRowAction[];
  plural: string;
  singular: string;
}>): JSX.Element {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="ui:grid ui:gap-2">
      <div className="ui:flex ui:items-center ui:justify-between ui:gap-2">
        <h3
          id={headingId}
          className="ui:flex ui:items-center ui:gap-2 ui:text-body ui:font-medium"
        >
          <ProviderLogo
            provider={group.providerId}
            name={group.name}
            icon={group.icon}
            size="sm"
            decorative
          />
          {group.name}
        </h3>
        <span className="ui:text-caption ui:text-muted-foreground">
          {group.rows.length} {group.rows.length === 1 ? singular : plural}
        </span>
      </div>
      <DataTable
        label={group.name}
        columns={columns}
        rows={group.rows}
        getRowId={(p) => p.id}
        getRowLabel={(p) => p.name}
        onRowClick={onOpen}
        rowActions={rowActions}
      />
    </section>
  );
}

/** The grouped-by-provider view (L15): one table per provider, A–Z, with counts. */
export function GroupedProfiles({
  profiles,
  providerName,
  onOpen,
  rowActions,
  plural,
  singular = plural.replace(/s$/, ""),
}: GroupedProfilesProps): JSX.Element {
  const groups = useMemo(
    () => groupByProvider(profiles, providerName),
    [profiles, providerName],
  );
  const columns = useMemo(
    () => profileColumns(providerName, { withProvider: false }),
    [providerName],
  );
  return (
    <div className="ui:grid ui:gap-6" data-testid="grouped-profiles">
      {groups.map((group) => (
        <ProviderGroup
          key={group.name}
          group={group}
          columns={columns}
          onOpen={onOpen}
          rowActions={rowActions}
          plural={plural}
          singular={singular}
        />
      ))}
    </div>
  );
}
