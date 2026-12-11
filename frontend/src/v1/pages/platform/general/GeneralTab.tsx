import { ReadOnlyBanner } from "@v1/pages/platform/shared/ReadOnlyBanner";
import { usePlatformAccess } from "@v1/pages/platform/shared/usePlatformAccess";
import type { JSX } from "react";
import { NotificationsSection } from "./NotificationsSection";
import { OrganisationSection } from "./OrganisationSection";

/** Platform → General (frames P02, P03, P30). */
export function GeneralTab(): JSX.Element {
  const { canChangeSettings } = usePlatformAccess();
  return (
    <div
      className="ui:flex ui:flex-col ui:gap-4"
      data-testid="platform-general"
    >
      {canChangeSettings ? null : (
        <ReadOnlyBanner reason="Changing organisation settings is admin-only on the Permissions tab." />
      )}
      <OrganisationSection />
      <NotificationsSection canChange={canChangeSettings} />
    </div>
  );
}
