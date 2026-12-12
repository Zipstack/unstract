// SEAM: replace with P2-T04's resource list page (UN-4319). The flow, the
// drawer and the grouped view do not depend on this file; the list page
// mounts them the same way.

import { useQuery } from "@tanstack/react-query";
import { Button } from "@v1/components/ui/button";
import { DataTable } from "@v1/components/ui/data-table";
import { SegmentedControl } from "@v1/components/ui/select";
import { ACTION_ICONS } from "@v1/lib/icons";
import { type JSX, useCallback, useMemo, useState } from "react";
import { profileApi } from "./api";
import { profileColumns, profileRowActions } from "./columns";
import { GroupedProfiles } from "./GroupedProfiles";
import { ProfileDrawer } from "./ProfileDrawer";
import { ProfileFlowDialog } from "./ProfileFlowDialog";
import { normaliseProviderName } from "./providers";
import type { Profile, ProfileTarget } from "./types";
import { useDeleteProfile } from "./useDeleteProfile";
import { useProfilePermissions } from "./usePermissions";

type View = "list" | "grouped";

export type ProfileListSeamProps = Readonly<{
  target: ProfileTarget;
  /** The list's name: "LLMs", "Connectors". */
  title: string;
}>;

/** A plain list of one kind of profile, wired to the whole flow. */
export function ProfileListSeam({
  target,
  title,
}: ProfileListSeamProps): JSX.Element {
  const api = useMemo(() => profileApi(target), [target]);
  const list = useQuery(api.list());
  const providers = useQuery(api.providers());
  const permissions = useProfilePermissions(api);
  const remove = useDeleteProfile(api);
  const [view, setView] = useState<View>("list");
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<Profile | null>(null);
  const [opened, setOpened] = useState<Profile | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const providerName = useCallback(
    (providerId: string) =>
      providers.data?.find((p) => p.id === providerId)?.name ??
      normaliseProviderName(providerId, providerId.split("|")[0]),
    [providers.data],
  );
  const columns = useMemo(() => profileColumns(providerName), [providerName]);

  const openDetails = (profile: Profile) => {
    setOpened(profile);
    setDrawerOpen(true);
  };
  const edit = (profile: Profile) => {
    setDrawerOpen(false);
    setEditing(profile);
  };
  const del = async (profile: Profile) => {
    if (await remove(profile)) {
      setDrawerOpen(false);
    }
  };
  const rowActions = profileRowActions(permissions, edit, del);
  const plural = target.kind === "connector" ? "connectors" : "profiles";
  const rows = list.data ?? [];

  return (
    <section className="ui:grid ui:gap-4" data-testid="profile-list">
      <div className="ui:flex ui:items-center ui:justify-between ui:gap-4">
        <h2 className="ui:text-section-title">{title}</h2>
        <div className="ui:flex ui:items-center ui:gap-3">
          <SegmentedControl
            aria-label="View"
            options={[
              { value: "list", label: "List" },
              { value: "grouped", label: "By provider" },
            ]}
            value={view}
            onValueChange={(next) => setView(next as View)}
          />
          {permissions.canAdd && (
            <Button
              leadingIcon={ACTION_ICONS.add}
              onClick={() => setAdding(true)}
            >
              New {api.texts.noun}
            </Button>
          )}
        </div>
      </div>
      {view === "grouped" && rows.length > 0 ? (
        <GroupedProfiles
          profiles={rows}
          providerName={providerName}
          onOpen={openDetails}
          rowActions={rowActions}
          plural={plural}
        />
      ) : (
        <DataTable
          label={title}
          columns={columns}
          rows={rows}
          getRowId={(p) => p.id}
          getRowLabel={(p) => p.name}
          onRowClick={openDetails}
          rowActions={rowActions}
          getRowTone={(p) =>
            p.testStatus === "failed" ? "failure" : "default"
          }
          loading={list.isPending}
          error={
            list.isError
              ? {
                  title: `Could not load ${title}`,
                  message: list.error.message,
                  onRetry: () => void list.refetch(),
                }
              : null
          }
          pagination={{ mode: "client" }}
          empty={
            <p className="ui:p-6 ui:text-center ui:text-body-small ui:text-muted-foreground">
              No {plural} yet.
            </p>
          }
        />
      )}
      {opened && (
        <ProfileDrawer
          api={api}
          profile={opened}
          open={drawerOpen}
          onOpenChange={setDrawerOpen}
          permissions={permissions}
          onEdit={edit}
          onDelete={del}
        />
      )}
      <ProfileFlowDialog
        target={target}
        open={adding || editing !== null}
        onOpenChange={(open) => {
          if (!open) {
            setAdding(false);
            setEditing(null);
          }
        }}
        editId={editing?.id}
      />
    </section>
  );
}
