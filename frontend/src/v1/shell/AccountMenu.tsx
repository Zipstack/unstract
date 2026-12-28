import { Avatar } from "@v1/components/ui/display";
// biome-ignore lint/style/noRestrictedImports: the sign-out dialog's error is a failed action, not a screen state.
import { InlineAlert } from "@v1/components/ui/feedback";
import { cn } from "@v1/lib/cn";
import { ACTION_ICONS, SHELL_ICONS } from "@v1/lib/icons";
import { initial } from "@v1/lib/organizations";
import { Slot } from "@v1/lib/plugins";
import { getPortalContainer } from "@v1/lib/portal";
import { ApiError } from "@v1/services/errors";
import {
  signOutAndLeave,
  signOutEverywhereAndLeave,
} from "@v1/services/session";
import { CircleQuestionMark, CircleUserRound } from "lucide-react";
import { AlertDialog, DropdownMenu } from "radix-ui";
import { type ReactNode, useState } from "react";

const HELP_URL = "https://docs.unstract.com";
const MenuIcon = SHELL_ICONS.accountMenu;
const ExternalIcon = ACTION_ICONS.openExternal;
const SignOutIcon = SHELL_ICONS.signOut;
const SignOutEverywhereIcon = SHELL_ICONS.signOutEverywhere;
const BUTTON =
  "ui:inline-flex ui:h-9 ui:items-center ui:gap-2 ui:rounded-lg ui:px-3.5 ui:text-body ui:font-medium ui:disabled:opacity-60";

// Frame NEW09 (1638:44719). Colours are the design's token names.
const ITEM =
  "ui:flex ui:h-8.5 ui:cursor-pointer ui:items-center ui:gap-2.5 ui:rounded-md ui:px-2.25 ui:text-body-small ui:font-medium ui:text-foreground ui:outline-none ui:data-highlighted:bg-muted";
const ICON = "ui:size-4.5 ui:shrink-0 ui:text-muted-foreground";

export interface AccountMenuProps {
  user: { name: string; email: string };
  /** The profile page (P3-T10) in the current organisation. */
  profileHref: string;
}

function Item({
  children,
  href,
  testId,
}: {
  children: ReactNode;
  href: string;
  testId: string;
}) {
  const external = href.startsWith("http");
  return (
    <DropdownMenu.Item asChild className={ITEM}>
      <a
        href={href}
        data-testid={testId}
        {...(external ? { target: "_blank", rel: "noreferrer" } : {})}
      >
        {children}
      </a>
    </DropdownMenu.Item>
  );
}

/**
 * Stays open on failure: nothing confirms the other devices were signed out.
 */
function SignOutEverywhereDialog({
  onClose,
}: Readonly<{ onClose: () => void }>) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  async function confirm() {
    setBusy(true);
    setFailed(false);
    try {
      await signOutEverywhereAndLeave();
    } catch (error) {
      console.error("Could not sign out of all devices", error);
      // A 401 has already sent the page to sign in.
      if (!(error instanceof ApiError && error.kind === "unauthenticated")) {
        setFailed(true);
        setBusy(false);
      }
    }
  }

  return (
    <AlertDialog.Root open onOpenChange={(open) => !open && !busy && onClose()}>
      <AlertDialog.Portal container={getPortalContainer()}>
        <AlertDialog.Overlay className="ui:fixed ui:inset-0 ui:z-50 ui:bg-scrim" />
        <AlertDialog.Content
          data-testid="sign-out-everywhere-dialog"
          className="ui:fixed ui:top-1/2 ui:left-1/2 ui:z-50 ui:w-115 ui:max-w-[calc(100vw-var(--space-8))] ui:-translate-x-1/2 ui:-translate-y-1/2 ui:rounded-lg ui:border ui:border-border ui:bg-popover ui:shadow-xl"
        >
          <div className="ui:flex ui:flex-col ui:gap-1 ui:px-6 ui:pt-6 ui:pb-4">
            <AlertDialog.Title className="ui:text-section-title ui:font-semibold ui:text-foreground">
              Sign out of all devices?
            </AlertDialog.Title>
            <AlertDialog.Description className="ui:text-body-small ui:text-muted-foreground">
              This signs you out everywhere, including this browser.
            </AlertDialog.Description>
          </div>
          {failed && (
            <InlineAlert
              className="ui:mx-6 ui:mb-4"
              title="Could not sign out of all devices. Try again."
            />
          )}
          <div className="ui:flex ui:justify-end ui:gap-2 ui:border-t ui:border-border ui:px-6 ui:py-5">
            <AlertDialog.Cancel
              data-testid="sign-out-everywhere-dialog-cancel"
              disabled={busy}
              className={cn(
                BUTTON,
                "ui:border ui:border-border ui:bg-card ui:text-foreground ui:hover:bg-muted",
              )}
            >
              Cancel
            </AlertDialog.Cancel>
            <button
              type="button"
              data-testid="sign-out-everywhere-dialog-ok"
              disabled={busy}
              onClick={() => void confirm()}
              className={cn(
                BUTTON,
                "ui:bg-destructive ui:text-destructive-foreground",
              )}
            >
              Sign out everywhere
            </button>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}

/**
 * The avatar menu: identity, Profile & preferences, Plan & billing (a cloud
 * plugin fills the slot, TRIAL badge included), Help & docs, Sign out, Sign
 * out of all devices. No "Switch to old version" item: that control lives only
 * on Human Review (D14).
 */
export function AccountMenu({ user, profileHref }: AccountMenuProps) {
  const label = user.name || user.email;
  const [confirmingEverywhere, setConfirmingEverywhere] = useState(false);
  return (
    <>
      <DropdownMenu.Root>
        <DropdownMenu.Trigger
          aria-label="Account menu"
          className="ui:flex ui:h-10 ui:items-center ui:gap-2 ui:rounded-lg ui:pr-1.5 ui:pl-1 ui:outline-none ui:hover:bg-sidebar-accent ui:focus-visible:focus-ring"
        >
          <Avatar
            name={label}
            initials={initial(label)}
            tone="primary"
            decorative
            className="ui:rounded-md ui:text-body-small"
          />
          <MenuIcon
            aria-hidden
            className="ui:size-3.25 ui:text-sidebar-muted-foreground"
          />
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal container={getPortalContainer()}>
          <DropdownMenu.Content
            data-testid="account-menu"
            align="end"
            sideOffset={6}
            className="ui:z-50 ui:flex ui:w-70 ui:flex-col ui:gap-0.5 ui:rounded-lg ui:border ui:border-border ui:bg-popover ui:p-1.5 ui:shadow-md"
          >
            <div className="ui:flex ui:items-center ui:gap-2.5 ui:px-2.25 ui:pt-1.5 ui:pb-2">
              <Avatar name={label} size="lg" tone="primary-muted" decorative />
              <span className="ui:flex ui:min-w-0 ui:flex-col ui:gap-px">
                <span className="ui:truncate ui:text-body ui:font-semibold ui:text-foreground">
                  {user.name || user.email}
                </span>
                {user.name && (
                  <span className="ui:truncate ui:text-caption ui:text-muted-foreground">
                    {user.email}
                  </span>
                )}
              </span>
            </div>
            <DropdownMenu.Separator className="ui:h-px ui:bg-border" />
            <Item href={profileHref} testId="account-menu-profile">
              <CircleUserRound aria-hidden className={ICON} />
              Profile & preferences
            </Item>
            <Slot id="account-menu.plan-billing" props={{}} fallback={null} />
            <Item href={HELP_URL} testId="account-menu-help">
              <CircleQuestionMark aria-hidden className={ICON} />
              <span className="ui:flex-1">
                Help & docs{" "}
                <span className="ui:sr-only">(opens in a new tab)</span>
              </span>
              <ExternalIcon
                aria-hidden
                className="ui:size-4 ui:text-muted-foreground"
              />
            </Item>
            <DropdownMenu.Separator className="ui:h-px ui:bg-border" />
            <DropdownMenu.Item
              data-testid="account-menu-sign-out"
              className={ITEM}
              onSelect={() => void signOutAndLeave()}
            >
              <SignOutIcon aria-hidden className={ICON} />
              Sign out
            </DropdownMenu.Item>
            <DropdownMenu.Item
              data-testid="account-menu-sign-out-everywhere"
              className={ITEM}
              onSelect={() => setConfirmingEverywhere(true)}
            >
              <SignOutEverywhereIcon aria-hidden className={ICON} />
              Sign out of all devices
            </DropdownMenu.Item>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
      {confirmingEverywhere && (
        <SignOutEverywhereDialog
          onClose={() => setConfirmingEverywhere(false)}
        />
      )}
    </>
  );
}
