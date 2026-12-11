import { useQuery } from "@tanstack/react-query";
import { QueryView } from "@v1/components/patterns/QueryView";
import { Field, HelperText, Input } from "@v1/components/ui/form";
import { roleLabel } from "@v1/lib/organizations";
import { platformVersion } from "@v1/lib/runtimeConfig";
import { useSession } from "@v1/lib/session";
import { SettingsSection } from "@v1/pages/platform/shared/SettingsSection";
import { organizationQueries } from "@v1/services/organization";
import { organizationListQueries } from "@v1/services/organizations";
import type { JSX } from "react";

function ReadOnly({
  label,
  value,
  testId,
}: Readonly<{ label: string; value: string; testId: string }>) {
  return (
    <Field label={label} readOnly>
      <Input value={value} readOnly data-testid={testId} />
    </Field>
  );
}

/** The current organisation's region, from the organisation list; cloud only, so absent elsewhere. */
function useRegion(): string | undefined {
  const { organization } = useSession();
  const list = useQuery({
    ...organizationListQueries.list(),
    select: (rows) => rows.find((row) => row.id === organization.id)?.region,
  });
  return list.data || undefined;
}

/**
 * Organisation (frame P02): name, ID, region, the user's role and the
 * platform version. All fixed here: the backend has no rename.
 */
export function OrganisationSection(): JSX.Element {
  const { user } = useSession();
  const organization = useQuery(organizationQueries.detail());
  const region = useRegion();
  const version = platformVersion();
  return (
    <SettingsSection
      title="Organisation"
      description="Identity other services use to reach this organisation."
      data-testid="platform-organisation"
    >
      <QueryView query={organization}>
        {(org) => (
          <div className="ui:flex ui:flex-col ui:gap-4">
            <div className="ui:grid ui:grid-cols-3 ui:gap-4">
              <ReadOnly
                label="Name"
                value={org.display_name || org.name}
                testId="platform-org-name"
              />
              <ReadOnly
                label="Organisation ID"
                value={org.organization_id}
                testId="platform-org-id"
              />
              {region ? (
                <ReadOnly
                  label="Region"
                  value={region}
                  testId="platform-org-region"
                />
              ) : null}
            </div>
            <HelperText>
              {region
                ? "Region and ID are fixed when the organisation is created."
                : "The ID is fixed when the organisation is created."}
            </HelperText>
            <div className="ui:grid ui:grid-cols-3 ui:gap-4">
              <ReadOnly
                label="Your role"
                value={roleLabel(user.role) ?? user.role}
                testId="platform-your-role"
              />
              <ReadOnly
                label="Platform version"
                value={version ?? "Not reported"}
                testId="platform-version"
              />
            </div>
            <HelperText>
              Your role is set in Platform → Access. The version is the build
              this organisation runs.
            </HelperText>
          </div>
        )}
      </QueryView>
    </SettingsSection>
  );
}
