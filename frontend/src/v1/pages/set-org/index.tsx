/*
 * The organisation picker, for a user in several organisations with none
 * current (frame 421:9158). The session gate loads the list and shows this
 * page only then; anyone with one organisation goes straight into the app.
 */
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@v1/components/ui/button";
import { InlineCode } from "@v1/components/ui/code";
import { Avatar } from "@v1/components/ui/display";
// biome-ignore lint/style/noRestrictedImports: choosing failed, a failed action beside its button, not a screen state.
import { InlineAlert } from "@v1/components/ui/feedback";
import { Radio, RadioGroup } from "@v1/components/ui/toggles";
import {
  describeOrganization,
  organizationInitials,
  SIGN_IN_PATH,
} from "@v1/lib/organizations";
import { ApiError } from "@v1/services/errors";
import {
  type Organization,
  OrganizationError,
  organizationLoginUrl,
  switchOrganization,
} from "@v1/services/organizations";
import {
  type SessionLoad,
  sessionKeys,
  signOutAndLeave,
} from "@v1/services/session";
import { type JSX, useState } from "react";
import { Navigate } from "react-router-dom";

type Choice = Extract<SessionLoad, Readonly<{ kind: "choose-organization" }>>;

type Failure = Readonly<{ title: string; requestId?: string }>;

/** What to tell the user; null when a 401 is already taking the page to sign in. */
function failureOf(error: unknown, org: Organization): Failure | null {
  if (error instanceof OrganizationError) {
    return {
      title: `You no longer have access to ${org.display_name}.`,
      requestId: error.requestId,
    };
  }
  if (error instanceof ApiError) {
    return error.kind === "unauthenticated"
      ? null
      : {
          title: `Could not open ${org.display_name}. Try again.`,
          requestId: error.requestId,
        };
  }
  return { title: `Could not open ${org.display_name}. Try again.` };
}

function OrganizationRow({ org }: Readonly<{ org: Organization }>) {
  const members = describeOrganization({ member_count: org.member_count });
  return (
    <Radio
      value={org.id}
      // The label's ::after covers the row, so all of it selects.
      className="ui:group ui:relative ui:min-w-0 ui:flex-row-reverse ui:items-center ui:rounded-lg ui:border ui:border-border ui:px-4 ui:py-3 ui:hover:bg-accent ui:has-data-[state=checked]:border-primary ui:has-data-[state=checked]:bg-primary-muted ui:[&>div]:min-w-0 ui:[&>div]:flex-1 ui:[&_label]:min-w-0"
      label={
        <span className="ui:flex ui:min-w-0 ui:cursor-pointer ui:items-center ui:gap-3 ui:after:absolute ui:after:inset-0">
          <Avatar
            name={org.display_name}
            initials={organizationInitials(org.display_name)}
            size="lg"
            shape="square"
            tone="primary-muted"
            decorative
            // The selected row has the avatar's own fill.
            className="ui:group-has-data-[state=checked]:bg-popover"
          />
          <span className="ui:flex ui:min-w-0 ui:flex-col">
            <span className="ui:truncate ui:text-body ui:font-semibold ui:text-foreground">
              {org.display_name}
            </span>
            {members && (
              <span className="ui:text-caption ui:font-normal ui:text-muted-foreground ui:group-has-data-[state=checked]:text-foreground">
                {members}
              </span>
            )}
          </span>
        </span>
      }
    />
  );
}

function Picker({
  email,
  switchViaLogin,
  organizations,
}: Omit<Choice, "kind">) {
  const [chosenId, setChosenId] = useState(organizations[0].id);
  const [busy, setBusy] = useState<"continue" | "sign-out">();
  const [failure, setFailure] = useState<Failure | null>(null);

  async function enter() {
    const org = organizations.find((o) => o.id === chosenId);
    if (!org) {
      return;
    }
    setBusy("continue");
    setFailure(null);
    if (switchViaLogin) {
      window.location.assign(organizationLoginUrl(org.id));
      return;
    }
    try {
      await switchOrganization(org.id);
      // A full load reads the session again; the sign-in page knows each user's home.
      window.location.assign(SIGN_IN_PATH);
    } catch (error) {
      console.error("Could not choose the organisation", error);
      const found = failureOf(error, org);
      if (found) {
        setFailure(found);
        setBusy(undefined);
      }
    }
  }

  return (
    // Its own scroll box, as wide as the window: the app's body neither scrolls nor gets narrower than a desktop.
    <div className="ui:h-dvh ui:w-screen ui:overflow-y-auto ui:bg-background">
      <div className="ui:flex ui:min-h-full ui:flex-col ui:items-center ui:justify-center ui:gap-5 ui:px-4 ui:py-10">
        <div className="ui:flex ui:w-full ui:max-w-120 ui:flex-col ui:gap-5 ui:rounded-xl ui:border ui:border-border ui:bg-card ui:p-5 ui:text-card-foreground ui:shadow-md ui:sm:p-8">
          <div className="ui:flex ui:flex-col ui:gap-1 ui:border-b ui:border-border ui:pb-5 ui:text-center">
            <h1
              id="choose-organisation"
              className="ui:m-0 ui:text-page-title ui:font-semibold ui:text-foreground"
            >
              Choose an organisation
            </h1>
            <p className="ui:m-0 ui:text-body-small ui:break-words ui:text-muted-foreground">
              Signed in as {email}
            </p>
          </div>
          {/* The padding keeps the first and last focus rings inside the scroll box. */}
          <div className="ui:-m-1 ui:max-h-96 ui:overflow-y-auto ui:p-1">
            <RadioGroup
              className="ui:[&>div]:min-w-0"
              aria-labelledby="choose-organisation"
              value={chosenId}
              onValueChange={(id) => {
                setChosenId(id);
                setFailure(null);
              }}
              disabled={busy !== undefined}
            >
              {organizations.map((org) => (
                <OrganizationRow key={org.id} org={org} />
              ))}
            </RadioGroup>
          </div>
          {failure && (
            <InlineAlert title={failure.title}>
              {failure.requestId && (
                <>
                  Request ID{" "}
                  <InlineCode variant="plain">{failure.requestId}</InlineCode>
                </>
              )}
            </InlineAlert>
          )}
          <Button
            size="lg"
            className="ui:w-full"
            loading={busy === "continue"}
            disabled={busy === "sign-out"}
            onClick={() => void enter()}
          >
            Continue
          </Button>
        </div>
        <p className="ui:m-0 ui:flex ui:items-center ui:text-body-small ui:text-muted-foreground">
          Not you?
          <Button
            variant="link"
            className="ui:px-1.5"
            loading={busy === "sign-out"}
            disabled={busy === "continue"}
            onClick={() => {
              setBusy("sign-out");
              void signOutAndLeave();
            }}
          >
            Sign out
          </Button>
        </p>
      </div>
    </div>
  );
}

export function SetOrgPage(): JSX.Element {
  // The gate's own query, already loaded: this page never opens without it.
  const load = useQueryClient().getQueryData<SessionLoad>(
    sessionKeys.current(),
  );
  return load?.kind === "choose-organization" ? (
    <Picker
      email={load.email}
      switchViaLogin={load.switchViaLogin}
      organizations={load.organizations}
    />
  ) : (
    <Navigate to={SIGN_IN_PATH} replace />
  );
}
