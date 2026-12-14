import {
  type UseQueryResult,
  useQueries,
  useQuery,
} from "@tanstack/react-query";
import { useSession } from "@v1/lib/session";
import { capabilityQueries } from "@v1/services/capabilities";
import { type GroupMember, groupQueries } from "@v1/services/groups";
import { invitationQueries } from "@v1/services/invitations";
// SEAM: P3-T06 UN-4351 — services/members.ts is a byte-identical copy of the
// P3-T06 file, so git merges the two cleanly; nothing to swap.
import { memberQueries } from "@v1/services/members";
import { useCallback, useMemo } from "react";
import { accessDistribution } from "./distribution";
import { buildRows, groupsByUser, type MemberRow } from "./model";
import { type AccessRules, accessRules } from "./permissions";

/** The rules for the signed-in user; capabilities still loading count as not granted. */
export function useAccessRules(): AccessRules {
  const session = useSession();
  const capabilities = useQuery(capabilityQueries.list());
  return useMemo(
    () => accessRules(session, capabilities.data, accessDistribution()),
    [session, capabilities.data],
  );
}

type GroupMembersResult = Readonly<{
  pending: boolean;
  byGroup: ReadonlyMap<number, readonly GroupMember[]>;
}>;

/**
 * Everything both segments read: members, invitations (where the user may
 * see them), groups and each group's members, merged into rows.
 */
export function useAccessData(rules: AccessRules) {
  const members = useQuery(memberQueries.list());
  const invitations = useQuery({
    ...invitationQueries.list(),
    enabled: rules.canSeeInvitations,
  });
  const groups = useQuery(groupQueries.list());
  const groupList = groups.data;
  const combine = useCallback(
    (
      results: UseQueryResult<readonly GroupMember[]>[],
    ): GroupMembersResult => ({
      pending: results.some((r) => r.isPending),
      byGroup: new Map(
        (groupList ?? []).map((g, i) => [g.id, results[i]?.data ?? []]),
      ),
    }),
    [groupList],
  );
  const groupMembers = useQueries({
    queries: (groupList ?? []).map((g) => groupQueries.members(g.id)),
    combine,
  });
  const rows = useMemo<readonly MemberRow[]>(
    () =>
      buildRows(
        members.data ?? [],
        rules.canSeeInvitations ? (invitations.data ?? []) : [],
        groupsByUser(groupList ?? [], groupMembers.byGroup),
        Date.now(),
      ),
    [
      members.data,
      invitations.data,
      groupList,
      groupMembers.byGroup,
      rules.canSeeInvitations,
    ],
  );
  return { members, invitations, groups, groupMembers, rows };
}

export type AccessData = ReturnType<typeof useAccessData>;
