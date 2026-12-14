/*
 * Platform → Access (P3-T07, UN-4352): Members and Groups, and the
 * Permissions segment P3-T12 fills. The segment is the `view` query
 * parameter, so the tab keeps P3-T06's one route.
 */
import { SegmentedControl } from "@v1/components/ui/select";
import { type JSX, type ReactNode, useCallback } from "react";
import { useSearchParams } from "react-router-dom";
import { GroupsView } from "./groups/GroupsView";
import { MembersView } from "./members/MembersView";
import { NO_GROUP } from "./model";
import { useAccessData, useAccessRules } from "./useAccessData";

export type AccessSegment = "members" | "groups" | "permissions";

/** `?view=groups`; Members is the bare tab. v0's /groups lands on `?view=groups` (P3-T09). */
export const VIEW_PARAM = "view";

export type AccessTabProps = Readonly<{
  /**
   * The Permissions segment (P3-T12), given the segment switch to place as it
   * likes, as MembersView and GroupsView do. Left out, the segment is not offered.
   */
  permissions?: (segments: ReactNode) => ReactNode;
}>;

function readSegment(
  value: string | null,
  permissions: boolean,
): AccessSegment {
  if (value === "groups") {
    return "groups";
  }
  return value === "permissions" && permissions ? "permissions" : "members";
}

export function AccessTab({ permissions }: AccessTabProps): JSX.Element {
  const [params, setParams] = useSearchParams();
  const segment = readSegment(
    params.get(VIEW_PARAM),
    permissions !== undefined,
  );
  const rules = useAccessRules();
  const data = useAccessData(rules);

  // A segment starts clean: the other list's search and filters do not carry over.
  const go = useCallback(
    (next: string, extra: Readonly<Record<string, string>> = {}) =>
      setParams(() => {
        const fresh = new URLSearchParams(extra);
        if (next !== "members") {
          fresh.set(VIEW_PARAM, next);
        }
        return fresh;
      }),
    [setParams],
  );

  const memberCount = data.rows.filter((r) => r.kind === "member").length;
  const options = [
    {
      value: "members",
      label: data.members.data ? `Members ${memberCount}` : "Members",
    },
    {
      value: "groups",
      label: data.groups.data ? `Groups ${data.groups.data.length}` : "Groups",
    },
    ...(permissions === undefined
      ? []
      : [{ value: "permissions", label: "Permissions" }]),
  ];
  const segments = (
    <SegmentedControl
      aria-label="Access"
      options={options}
      value={segment}
      onValueChange={(next) => go(next)}
      data-testid="access-segments"
    />
  );

  return (
    <div data-testid="platform-access">
      {segment === "members" ? (
        <MembersView rules={rules} data={data} segments={segments} />
      ) : null}
      {segment === "groups" ? (
        <GroupsView
          rules={rules}
          data={data}
          segments={segments}
          onAssignMembers={() => go("members", { group: NO_GROUP })}
        />
      ) : null}
      {segment === "permissions" && permissions ? permissions(segments) : null}
    </div>
  );
}
