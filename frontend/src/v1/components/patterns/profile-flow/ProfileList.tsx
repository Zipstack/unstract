import { useQuery } from "@tanstack/react-query";
import {
  type ResourceContextBarProps,
  ResourceList,
  type ResourceRowAction,
} from "@v1/components/patterns/resource-list";
import {
  defineListState,
  ListToolbar,
  useListState,
} from "@v1/components/ui/list-toolbar";
import { ACTION_ICONS } from "@v1/lib/icons";
import {
  type ComponentType,
  type JSX,
  type ReactNode,
  useCallback,
  useMemo,
  useState,
} from "react";
import { profileApi } from "./api";
import { profileColumns } from "./columns";
import { profileDrawer } from "./ProfileDrawer";
import { ProfileFlowDialog } from "./ProfileFlowDialog";
import { normaliseProviderName } from "./providers";
import type { Profile, ProfileTarget } from "./types";
import {
  type DeleteProfileOptions,
  useDeleteProfile,
} from "./useDeleteProfile";
import { useProfilePermissions } from "./usePermissions";

// The endpoints return every profile; the list pages them in the browser.
const ROW_LIMIT = 1000;

export type ProfileListProps = Readonly<{
  target: ProfileTarget;
  /** The list's name: "LLMs", "Connectors". */
  title: string;
  /** The page's context bar (`ContextBar` from `@v1/shell`). */
  contextBar: ComponentType<ResourceContextBarProps>;
  /** Before every URL parameter, for a page that holds several lists ("llm."). */
  prefix?: string;
  /** P2-T12's health and Used in sections, in the drawer. */
  drawerSections?: (profile: Profile) => ReactNode;
  usedIn?: DeleteProfileOptions["usedIn"];
}>;

/** One kind of profile as a resource list, wired to the whole flow. */
export function ProfileList({
  target,
  title,
  contextBar,
  prefix,
  drawerSections,
  usedIn,
}: ProfileListProps): JSX.Element {
  const api = useMemo(() => profileApi(target), [target]);
  const config = useMemo(
    () => defineListState(prefix ? { prefix } : {}),
    [prefix],
  );
  const list = useListState(config);
  const query = useQuery(api.list());
  const providers = useQuery(api.providers());
  const permissions = useProfilePermissions(api);
  const remove = useDeleteProfile(api, { usedIn });
  const [editing, setEditing] = useState<Profile | null>(null);

  const providerName = useCallback(
    (providerId: string) =>
      providers.data?.find((p) => p.id === providerId)?.name ??
      normaliseProviderName(providerId, providerId.split("|")[0]),
    [providers.data],
  );
  const columns = useMemo(() => profileColumns(providerName), [providerName]);
  const plural = target.kind === "connector" ? "connectors" : "profiles";
  const rowActions = (profile: Profile): ResourceRowAction[] => [
    {
      id: "edit",
      label: "Edit",
      icon: ACTION_ICONS.edit,
      allowed: permissions.canEdit(profile),
      onSelect: () => setEditing(profile),
    },
  ];

  return (
    <section className="ui:flex ui:flex-col" data-testid="profile-list">
      <ResourceList
        title={title}
        contextBar={contextBar}
        noun={api.texts.noun}
        list={list}
        data={{
          status: query.status,
          rows: query.data,
          error: query.error?.message,
          cause: query.error,
          refetch: () => void query.refetch(),
        }}
        paging={{ mode: "client", limit: ROW_LIMIT }}
        columns={columns}
        getRowId={(p) => p.id}
        getRowLabel={(p) => p.name}
        getRowTone={(p) => (p.testStatus === "failed" ? "failure" : "default")}
        rowActions={rowActions}
        drawer={profileDrawer({
          api,
          permissions,
          onEdit: setEditing,
          sections: drawerSections,
        })}
        create={{
          allowed: permissions.canAdd,
          dialog: ({ open, onOpenChange }) => (
            <ProfileFlowDialog
              target={target}
              open={open}
              onOpenChange={onOpenChange}
            />
          ),
        }}
        remove={{ ...remove, allowed: permissions.canDelete }}
        empty={{
          title: `No ${plural} yet`,
          description: `Add one to use it in workflows and projects.`,
        }}
        toolbar={
          <ListToolbar
            list={list}
            label={title}
            searchPlaceholder={`Search ${plural} by name`}
          />
        }
        drawerParam={prefix ? `${prefix}id` : undefined}
      />
      <ProfileFlowDialog
        target={target}
        open={editing !== null}
        onOpenChange={(open) => {
          if (!open) {
            setEditing(null);
          }
        }}
        editId={editing?.id}
      />
    </section>
  );
}
