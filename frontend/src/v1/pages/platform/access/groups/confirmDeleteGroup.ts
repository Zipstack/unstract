import type { QueryClient } from "@tanstack/react-query";
import { confirm } from "@v1/components/ui/dialog";
import { toast } from "@v1/lib/notify";
import { plural } from "@v1/pages/platform/access/model";
import {
  deleteGroup,
  type Group,
  groupKeys,
  groupQueries,
} from "@v1/services/groups";

/**
 * Delete group, with v0's impact line: what its members stop reaching. The
 * resources are read first, so the dialog says it before asking. Resolves
 * true once the group is gone.
 */
export async function confirmDeleteGroup(
  group: Group,
  queryClient: QueryClient,
): Promise<boolean> {
  let impact =
    "Members will lose access to anything shared with this group, unless they have it directly or through the whole organisation.";
  try {
    const resources = await queryClient.fetchQuery(
      groupQueries.resources(group.id),
    );
    if (resources.length > 0) {
      impact = `Deleting revokes access to ${plural(resources.length, "resource")} for ${plural(group.memberCount, "member")}, unless they have it directly or through the whole organisation.`;
    }
  } catch {
    // Unknown impact: the general line stands.
  }
  const deleted = await confirm({
    tone: "destructive",
    title: `Delete group ${group.name}?`,
    description: impact,
    consequence: "This cannot be undone.",
    confirmLabel: "Delete group",
    action: async () => {
      await deleteGroup(group.id);
      // Drop the group before refetching: its own member and resource reads
      // would 404 now, and each would raise an error notice.
      queryClient.setQueryData<readonly Group[]>(groupKeys.list(), (list) =>
        list?.filter((g) => g.id !== group.id),
      );
      queryClient.removeQueries({ queryKey: groupKeys.members(group.id) });
      queryClient.removeQueries({ queryKey: groupKeys.resources(group.id) });
      await queryClient.invalidateQueries({ queryKey: groupKeys.list() });
    },
  });
  if (deleted) {
    toast.success(`Group ${group.name} deleted`);
  }
  return deleted;
}
