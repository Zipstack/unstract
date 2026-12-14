/*
 * SEAM: P3-T07 UN-4352 — a stand-in for the Access tab, only so Permissions
 * has its route and segment switch. P3-T07 owns this file: Members and
 * Groups, the counts on their segments ("Members 40"), and their bands.
 * SEAM: P3-T06 UN-4351 — the Platform page renders <AccessTab /> for its
 * "access" tab, in place of its PendingTab.
 */
import { Tabs, TabsList, TabsTrigger } from "@v1/components/ui/navigation";
import type { JSX } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { PermissionsTab } from "./permissions/PermissionsTab";
import {
  ACCESS_SEGMENTS,
  type AccessSegment,
  segmentFromPath,
  segmentPath,
} from "./segments";

/** Platform → Access: Members, Groups and Permissions. */
export function AccessTab(): JSX.Element {
  const orgName = useParams().orgName ?? "";
  const navigate = useNavigate();
  const segment = segmentFromPath(useLocation().pathname);
  const segments = (
    <Tabs
      variant="segmented"
      value={segment}
      onValueChange={(next) =>
        navigate(segmentPath(orgName, next as AccessSegment))
      }
    >
      <TabsList aria-label="Access sections">
        {ACCESS_SEGMENTS.map(({ value, label }) => (
          // Each segment is a route rendered below, not a panel: no element to control.
          <TabsTrigger key={value} value={value} aria-controls={undefined}>
            {label}
          </TabsTrigger>
        ))}
      </TabsList>
    </Tabs>
  );
  if (segment === "permissions") {
    return <PermissionsTab segments={segments} />;
  }
  return (
    <div className="ui:flex ui:flex-col ui:gap-4" data-testid="platform-access">
      {segments}
      <p
        className="ui:m-0 ui:text-body-small ui:text-muted-foreground"
        data-testid="platform-access-pending"
      >
        {segment === "members" ? "Members" : "Groups"} is not built yet.
      </p>
    </div>
  );
}
