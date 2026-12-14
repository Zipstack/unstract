import { useQuery } from "@tanstack/react-query";
import { QueryView } from "@v1/components/patterns/QueryView";
import { Card } from "@v1/components/ui/display";
import { SegmentedControl } from "@v1/components/ui/select";
import { canChangeCapabilities } from "@v1/lib/permissions";
import { useSession } from "@v1/lib/session";
import {
  type CapabilitySetting,
  capabilityQueries,
} from "@v1/services/capabilities";
import { ShieldCheck } from "lucide-react";
import { type JSX, type ReactNode, useId } from "react";
import {
  headline,
  LEGACY_NOTE,
  type PermissionRow,
  SETTING_LABELS,
  toRows,
} from "./copy";
import { useSaveCapability } from "./useSaveCapability";

export type PermissionsTabProps = Readonly<{
  /** The Access segment switch (Members, Groups, Permissions), between the band and the rows. */
  segments?: ReactNode;
}>;

/**
 * Platform → Access → Permissions (frame P12): who may use each capability.
 * Admins change a row and it saves at once; members see the rows read-only.
 */
export function PermissionsTab({ segments }: PermissionsTabProps): JSX.Element {
  const session = useSession();
  const canChange = canChangeCapabilities(session);
  const capabilities = useQuery(capabilityQueries.list());
  const save = useSaveCapability();
  return (
    <div
      className="ui:flex ui:flex-col ui:gap-4"
      data-testid="platform-permissions"
    >
      {/* SEAM: P3-T06 UN-4351 — the frame's ReadOnlyBanner goes here for members once it is on main. */}
      {capabilities.data ? (
        <Band headline={headline(capabilities.data)} />
      ) : null}
      {segments}
      <QueryView query={capabilities}>
        {(data) => (
          <Card data-testid="platform-permissions-rows">
            {toRows(data).map((row) => (
              <CapabilityRow
                key={row.key}
                row={row}
                canChange={canChange}
                onChange={(setting) =>
                  save.mutate({ key: row.key, setting, title: row.title })
                }
              />
            ))}
          </Card>
        )}
      </QueryView>
    </div>
  );
}

function Band({ headline }: Readonly<{ headline: string }>): JSX.Element {
  return (
    <div className="ui:flex ui:items-center ui:gap-3 ui:rounded-xl ui:border ui:border-border ui:bg-card ui:px-6 ui:py-4">
      <span className="ui:flex ui:size-9 ui:shrink-0 ui:items-center ui:justify-center ui:rounded-lg ui:bg-primary-muted">
        <ShieldCheck aria-hidden className="ui:size-4.5 ui:text-primary" />
      </span>
      <div className="ui:flex ui:min-w-0 ui:flex-col">
        <h2
          className="ui:m-0 ui:text-section-title ui:font-semibold ui:text-foreground"
          data-testid="platform-permissions-headline"
        >
          {headline}
        </h2>
        <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
          {LEGACY_NOTE}
        </p>
      </div>
    </div>
  );
}

type CapabilityRowProps = Readonly<{
  row: PermissionRow;
  canChange: boolean;
  onChange: (setting: CapabilitySetting) => void;
}>;

function CapabilityRow({
  row,
  canChange,
  onChange,
}: CapabilityRowProps): JSX.Element {
  const titleId = useId();
  const summaryId = useId();
  return (
    <div
      className="ui:flex ui:items-center ui:gap-6 ui:px-6 ui:py-4"
      data-testid={`platform-permission-${row.key}`}
    >
      <div className="ui:flex ui:min-w-0 ui:flex-1 ui:flex-col">
        <h3
          id={titleId}
          className="ui:m-0 ui:text-body ui:font-medium ui:text-foreground"
        >
          {row.title}
        </h3>
        <p
          id={summaryId}
          className="ui:m-0 ui:text-body-small ui:text-muted-foreground"
        >
          {row.description}
        </p>
      </div>
      <SegmentedControl
        aria-labelledby={titleId}
        aria-describedby={summaryId}
        value={row.setting}
        disabled={!canChange}
        onValueChange={(next) => onChange(next as CapabilitySetting)}
        options={[
          { value: "admins_only", label: SETTING_LABELS.admins_only },
          {
            value: "any_member",
            label: SETTING_LABELS.any_member,
            // The backend refuses it until the endpoints enforce the setting.
            disabled: !row.configurable,
          },
        ]}
        data-testid={`platform-permission-${row.key}-setting`}
      />
    </div>
  );
}
