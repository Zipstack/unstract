import { ErrorState } from "@v1/components/patterns/screen-states";
import { InlineCode } from "@v1/components/ui/code";
import { Avatar, Badge } from "@v1/components/ui/display";
// biome-ignore-start lint/style/noRestrictedImports: the switch dialog's error is a failed action, not a screen state, and the kit has no skeleton for the popover's avatar rows.
import {
  InlineAlert,
  Skeleton,
  SkeletonAvatar,
  SkeletonText,
} from "@v1/components/ui/feedback";
// biome-ignore-end lint/style/noRestrictedImports: see above
import { cn } from "@v1/lib/cn";
import { ACTION_ICONS, SHELL_ICONS } from "@v1/lib/icons";
import {
  describeOrganization,
  initial,
  landingPath,
  organizationInitials,
  sessionEndedPath,
} from "@v1/lib/organizations";
import { getPortalContainer } from "@v1/lib/portal";
import { ApiError } from "@v1/services/errors";
import {
  listOrganizations,
  type Organization,
  OrganizationError,
  organizationLoginUrl,
  switchOrganization,
} from "@v1/services/organizations";
import { ArrowRightLeft } from "lucide-react";
import { AlertDialog, Popover as RadixPopover } from "radix-ui";
import { type ReactNode, useCallback, useRef, useState } from "react";

// Frames NEW10 (1638:44855) and page 19, O01 to O04 (2259:182 to 2259:656).
// ponytail: one colour for every organisation avatar; the frames rotate five,
// which have no tokens yet. Rotate again once the tokens include an avatar palette.
// Decorative: the organisation's name is always written beside it.
const ORG_AVATAR = {
  shape: "square",
  tone: "primary-muted",
  decorative: true,
} as const;
const PillIcon = SHELL_ICONS.orgSwitcher;
const SearchIcon = SHELL_ICONS.search;
const NextIcon = ACTION_ICONS.next;
const BUTTON =
  "ui:inline-flex ui:h-8 ui:items-center ui:gap-1.5 ui:rounded-lg ui:border ui:border-border ui:bg-card ui:text-body ui:font-medium ui:text-foreground ui:hover:bg-muted ui:disabled:opacity-50";

export interface CurrentOrganization {
  id: string;
  /** The URL name: paths are /<name>/... */
  name: string;
  displayName: string;
  /** The session's `org_switch_via_login`: switch by signing in again. */
  switchViaLogin?: boolean;
}

// A 401 has already sent the page to sign in, so no error is shown.
const isLeaving = (error: unknown): boolean =>
  error instanceof ApiError && error.kind === "unauthenticated";

// The id of the request that failed, for support; refusals carry their ApiError's.
const requestIdOf = (error: unknown): string | undefined =>
  error instanceof ApiError || error instanceof OrganizationError
    ? error.requestId
    : undefined;

/* "Request ID <id>" under an alert, as QueryView and toasts show it. */
const requestIdNote = (id: string | undefined): ReactNode =>
  id ? (
    <>
      Request ID <InlineCode variant="plain">{id}</InlineCode>
    </>
  ) : null;

type ListState =
  | { status: "idle" | "loading" }
  | { status: "error"; requestId?: string }
  | { status: "ready"; organizations: Organization[] };

function useOrganizationList() {
  const [state, setState] = useState<ListState>({ status: "idle" });
  const latest = useRef(0);
  const load = useCallback(() => {
    const request = ++latest.current;
    setState({ status: "loading" });
    listOrganizations().then(
      (organizations) => {
        if (request === latest.current) {
          setState({ status: "ready", organizations });
        }
      },
      (error: unknown) => {
        if (request !== latest.current || isLeaving(error)) {
          return;
        }
        if (
          error instanceof OrganizationError &&
          error.kind === "session-ended"
        ) {
          window.location.assign(sessionEndedPath(error.body));
          return;
        }
        console.error("Could not load the organisations", error);
        setState({ status: "error", requestId: requestIdOf(error) });
      },
    );
  }, []);
  return { state, load };
}

function OrgLine({ org }: { org: Organization }) {
  return (
    <span className="ui:flex ui:min-w-0 ui:flex-1 ui:flex-col">
      <span className="ui:truncate ui:text-body-small ui:font-medium ui:text-foreground">
        {org.display_name}
      </span>
      <span className="ui:truncate ui:text-caption ui:text-muted-foreground">
        {describeOrganization(org)}
      </span>
    </span>
  );
}

function ConfirmSwitch({
  from,
  to,
  viaLogin,
  onClose,
  onAccessRemoved,
  returnFocus,
}: {
  from: Organization;
  to: Organization;
  viaLogin: boolean;
  onClose: () => void;
  /** The user lost access to `to`: the cached list is stale. */
  onAccessRemoved: () => void;
  /** The pill: the button that opened this dialog unmounted with the popover. */
  returnFocus: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<"retry" | "removed">();
  const [failedId, setFailedId] = useState<string>();

  async function confirm() {
    setBusy(true);
    setFailed(undefined);
    if (viaLogin) {
      window.location.assign(organizationLoginUrl(to.id));
      return;
    }
    try {
      await switchOrganization(to.id);
      // A full load clears every client store, so nothing of the old organisation survives.
      window.location.assign(
        landingPath(window.location.pathname, from.name, to.name),
      );
    } catch (error) {
      console.error("Could not switch organisation", error);
      setFailedId(requestIdOf(error));
      // Retrying cannot work once the user is out of the organisation.
      if (
        error instanceof OrganizationError &&
        error.kind === "access-removed"
      ) {
        setFailed("removed");
        onAccessRemoved();
        return;
      }
      if (!isLeaving(error)) {
        setFailed("retry");
        setBusy(false);
      }
    }
  }

  return (
    <AlertDialog.Root
      open
      onOpenChange={(open) =>
        !open && (!busy || failed === "removed") && onClose()
      }
    >
      <AlertDialog.Portal container={getPortalContainer()}>
        <AlertDialog.Overlay className="ui:fixed ui:inset-0 ui:z-50 ui:bg-scrim" />
        <AlertDialog.Content
          data-testid="org-switch-dialog"
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            returnFocus();
          }}
          className="ui:fixed ui:top-1/2 ui:left-1/2 ui:z-50 ui:w-130 ui:max-w-[calc(100vw-var(--space-8))] ui:-translate-x-1/2 ui:-translate-y-1/2 ui:rounded-lg ui:border ui:border-border ui:bg-popover ui:shadow-xl"
        >
          <div className="ui:flex ui:gap-3 ui:px-6 ui:pt-6 ui:pb-1">
            <span className="ui:flex ui:size-9 ui:shrink-0 ui:items-center ui:justify-center ui:rounded-lg ui:bg-primary-muted">
              <ArrowRightLeft
                aria-hidden
                className="ui:size-4.5 ui:text-primary"
              />
            </span>
            <div className="ui:flex ui:min-w-0 ui:flex-1 ui:flex-col ui:gap-1">
              <AlertDialog.Title className="ui:text-section-title ui:font-semibold ui:text-foreground">
                Switch to {to.display_name}?
              </AlertDialog.Title>
              <AlertDialog.Description className="ui:text-body-small ui:text-muted-foreground">
                Every screen is replaced — projects, workflows, deployments,
                logs, members and the plan. Nothing is lost; you can switch back
                from here.
              </AlertDialog.Description>
            </div>
          </div>
          <div className="ui:mx-6 ui:mb-6 ui:flex ui:items-center ui:gap-3 ui:rounded-lg ui:bg-muted ui:px-4 ui:py-3.5">
            <Avatar
              name={from.display_name}
              initials={organizationInitials(from.display_name)}
              size="sm"
              {...ORG_AVATAR}
            />
            <OrgLine org={{ ...from, region: undefined }} />
            <NextIcon
              aria-hidden
              className="ui:size-4.5 ui:text-muted-foreground"
            />
            <Avatar
              name={to.display_name}
              initials={organizationInitials(to.display_name)}
              size="sm"
              {...ORG_AVATAR}
            />
            <OrgLine org={{ ...to, region: undefined }} />
          </div>
          {failed && (
            <InlineAlert
              className="ui:mx-6 ui:-mt-3 ui:mb-4"
              title={
                failed === "removed"
                  ? `You no longer have access to ${to.display_name}.`
                  : "Could not switch. Try again."
              }
            >
              {requestIdNote(failedId)}
            </InlineAlert>
          )}
          <div className="ui:flex ui:justify-end ui:gap-2 ui:border-t ui:border-border ui:px-6 ui:py-5">
            <AlertDialog.Cancel
              data-testid="org-switch-dialog-cancel"
              disabled={busy && failed !== "removed"}
              className={cn(BUTTON, "ui:h-9 ui:px-3.5")}
            >
              Cancel
            </AlertDialog.Cancel>
            <button
              type="button"
              data-testid="org-switch-dialog-ok"
              disabled={busy}
              onClick={() => void confirm()}
              className="ui:inline-flex ui:h-9 ui:items-center ui:gap-2 ui:rounded-lg ui:bg-primary ui:px-3.5 ui:text-body ui:font-medium ui:text-primary-foreground ui:disabled:opacity-60"
            >
              <ArrowRightLeft aria-hidden className="ui:size-4" />
              Switch organisation
            </button>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}

/**
 * The organisation pill and its switcher (page 19). The list loads when the
 * switcher opens; until then, and if it fails, the pill shows the current name.
 * ponytail: no Create organisation item yet; v0 has none and the plan rule that
 * hides it is undecided (P2-T02 plan, gap 6).
 */
export function OrganizationSwitcher({
  current,
}: {
  current: CurrentOrganization;
}) {
  const { state, load } = useOrganizationList();
  const [query, setQuery] = useState("");
  // `from` is captured on Switch, so a reload after a 403 (which empties the
  // list) cannot blank the current organisation's details in the dialog.
  const [pending, setPending] = useState<{
    from: Organization;
    to: Organization;
  }>();
  const pill = useRef<HTMLButtonElement>(null);

  const organizations = state.status === "ready" ? state.organizations : [];
  const shown = organizations.filter((org) =>
    org.display_name.toLowerCase().includes(query.trim().toLowerCase()),
  );
  // The current organisation can be missing from the list; it still counts.
  const count =
    organizations.length +
    (organizations.some((o) => o.id === current.id) ? 0 : 1);
  const nothingToSwitchTo = organizations.every((o) => o.id === current.id);

  return (
    <>
      <RadixPopover.Root
        onOpenChange={(open) => {
          if (open && state.status !== "ready") {
            load();
          }
          if (!open) {
            setQuery("");
          }
        }}
      >
        <RadixPopover.Trigger
          ref={pill}
          aria-label={`Organisation: ${current.displayName}`}
          data-testid="org-switcher-trigger"
          className="ui:flex ui:h-9 ui:w-42.75 ui:items-center ui:gap-2 ui:rounded-lg ui:border ui:border-border ui:bg-card ui:px-2 ui:outline-none ui:focus-visible:focus-ring "
        >
          <Avatar
            name={current.displayName}
            initials={initial(current.displayName)}
            size="xs"
            shape="square"
            tone="primary"
            decorative
          />
          <span className="ui:flex-1 ui:truncate ui:text-left ui:text-body-small ui:font-medium ui:text-foreground">
            {current.displayName}
          </span>
          <PillIcon
            aria-hidden
            className="ui:size-3.5 ui:text-muted-foreground"
          />
        </RadixPopover.Trigger>
        <RadixPopover.Portal container={getPortalContainer()}>
          <RadixPopover.Content
            data-testid="org-switcher"
            align="end"
            sideOffset={8}
            collisionPadding={8}
            className="ui:z-50 ui:flex ui:max-h-(--radix-popover-content-available-height) ui:w-90 ui:flex-col ui:rounded-lg ui:border ui:border-border ui:bg-popover ui:p-1.5 ui:shadow-md"
          >
            <label className="ui:mb-1 ui:flex ui:h-9 ui:items-center ui:gap-2 ui:rounded-md ui:px-2.5 ui:text-muted-foreground">
              <SearchIcon aria-hidden className="ui:size-4" />
              <input
                type="search"
                aria-label="Find an organisation"
                placeholder="Find an organisation"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                className="ui:flex-1 ui:bg-transparent ui:text-body-small ui:text-foreground ui:outline-none ui:placeholder:text-muted-foreground"
              />
            </label>
            {(state.status === "loading" || state.status === "idle") && (
              <Skeleton
                label="Loading organisations"
                className="ui:px-2.5 ui:py-2"
              >
                {[0, 1].map((row) => (
                  <span
                    key={row}
                    className="ui:flex ui:items-center ui:gap-2.5"
                  >
                    <SkeletonAvatar className="ui:rounded-lg" />
                    <SkeletonText lines={2} className="ui:flex-1" />
                  </span>
                ))}
              </Skeleton>
            )}
            {state.status === "error" && (
              <ErrorState
                title="Could not load your organisations."
                requestId={state.requestId}
                onRetry={load}
              />
            )}
            {state.status === "ready" && (
              <>
                {shown.length === 0 ? (
                  query.trim() !== "" && (
                    <p className="ui:px-3 ui:py-4 ui:text-body-small ui:text-muted-foreground">
                      No organisations match
                    </p>
                  )
                ) : (
                  <p className="ui:px-1.5 ui:pt-1 ui:pb-2 ui:text-overline ui:uppercase ui:text-muted-foreground">
                    You belong to {count} organisation{count === 1 ? "" : "s"}
                  </p>
                )}
                <ul className="ui:flex ui:min-h-0 ui:flex-col ui:overflow-y-auto">
                  {shown.map((org) => {
                    const isCurrent = org.id === current.id;
                    return (
                      <li
                        key={org.id}
                        data-testid={`org-switcher-row-${org.id}`}
                        {...(isCurrent ? { "aria-current": "true" } : {})}
                        className={cn(
                          "ui:flex ui:h-14 ui:items-center ui:gap-2.5 ui:rounded-md ui:px-2.5",
                          isCurrent && "ui:bg-muted",
                        )}
                      >
                        <Avatar
                          name={org.display_name}
                          initials={organizationInitials(org.display_name)}
                          {...ORG_AVATAR}
                          className="ui:rounded-lg"
                        />
                        <OrgLine org={org} />
                        {isCurrent ? (
                          <Badge variant="count">Current</Badge>
                        ) : (
                          <button
                            type="button"
                            aria-label={`Switch to ${org.display_name}`}
                            data-testid={`org-switcher-switch-${org.id}`}
                            className={cn(BUTTON, "ui:px-2.5")}
                            onClick={() =>
                              setPending({
                                from: {
                                  ...organizations.find(
                                    (o) => o.id === current.id,
                                  ),
                                  id: current.id,
                                  name: current.name,
                                  display_name: current.displayName,
                                },
                                to: org,
                              })
                            }
                          >
                            <ArrowRightLeft aria-hidden className="ui:size-4" />
                            Switch
                          </button>
                        )}
                      </li>
                    );
                  })}
                </ul>
                {nothingToSwitchTo && (
                  <p className="ui:px-3 ui:pt-1.5 ui:text-caption ui:text-muted-foreground">
                    Nothing to switch to.
                  </p>
                )}
              </>
            )}
          </RadixPopover.Content>
        </RadixPopover.Portal>
      </RadixPopover.Root>
      {pending && (
        <ConfirmSwitch
          from={pending.from}
          to={pending.to}
          viaLogin={current.switchViaLogin === true}
          onClose={() => setPending(undefined)}
          onAccessRemoved={load}
          returnFocus={() => pill.current?.focus()}
        />
      )}
    </>
  );
}
