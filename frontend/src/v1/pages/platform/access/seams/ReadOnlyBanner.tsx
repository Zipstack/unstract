// SEAM: P3-T06 UN-4351 — a copy of pages/platform/shared/ReadOnlyBanner.tsx
// (with its useOtherAdmins) on origin/UN-4351-v1-platform. When P3-T06 lands,
// delete this file and import ReadOnlyBanner from
// "@v1/pages/platform/shared/ReadOnlyBanner".
import { useQuery } from "@tanstack/react-query";
import { buttonVariants } from "@v1/components/ui/button";
import { useSession } from "@v1/lib/session";
import { memberQueries } from "@v1/services/members";
import { Lock } from "lucide-react";
import { type JSX, useId } from "react";

export type ReadOnlyBannerProps = Readonly<{
  /** Why it is read-only, e.g. "Changing these settings is admin-only on the Permissions tab." */
  reason: string;
}>;

// An e-mail link drawn as the outline button.
const REQUEST_ACCESS_CLASS = buttonVariants({ variant: "outline", size: "lg" });

/** The e-mails of the organisation's admins, without the signed-in user or service accounts. */
function useOtherAdmins(): readonly string[] {
  const session = useSession();
  const members = useQuery({
    ...memberQueries.list(),
    select: (rows) =>
      rows
        .filter(
          (m) =>
            m.is_admin && !m.is_service_account && m.id !== session.user.id,
        )
        .map((m) => m.email),
  });
  return members.data ?? [];
}

function whomToAsk(admins: readonly string[]): string {
  if (admins.length === 0) {
    return "Ask an admin of this organisation.";
  }
  if (admins.length === 1) {
    return `Ask ${admins[0]}.`;
  }
  const others = admins.length - 1;
  return `Ask ${admins[0]} or one of the other ${others} admin${others === 1 ? "" : "s"}.`;
}

/**
 * Above a Platform tab the user can read but not change (frame P30): why,
 * whom to ask, and Request access, an e-mail to the organisation's admins.
 */
export function ReadOnlyBanner({ reason }: ReadOnlyBannerProps): JSX.Element {
  const { organization } = useSession();
  const admins = useOtherAdmins();
  const titleId = useId();
  const subject = `Access to Platform settings in ${organization.displayName}`;
  const mailto = `mailto:${admins.map(encodeURIComponent).join(",")}?subject=${encodeURIComponent(subject)}`;
  return (
    <section
      aria-labelledby={titleId}
      data-testid="platform-read-only"
      className="ui:flex ui:items-center ui:gap-3 ui:rounded-lg ui:border ui:border-border ui:bg-card ui:px-4 ui:py-3"
    >
      <span className="ui:flex ui:size-9 ui:shrink-0 ui:items-center ui:justify-center ui:rounded-md ui:bg-muted">
        <Lock aria-hidden className="ui:size-4 ui:text-muted-foreground" />
      </span>
      <div className="ui:flex ui:min-w-0 ui:flex-1 ui:flex-col">
        <h2
          id={titleId}
          className="ui:m-0 ui:text-body ui:font-semibold ui:text-foreground"
        >
          You can see this page, but not change it
        </h2>
        <p className="ui:m-0 ui:text-body-small ui:text-muted-foreground">
          {reason} {whomToAsk(admins)}
        </p>
      </div>
      {admins.length > 0 ? (
        <a href={mailto} className={REQUEST_ACCESS_CLASS}>
          Request access
        </a>
      ) : null}
    </section>
  );
}
