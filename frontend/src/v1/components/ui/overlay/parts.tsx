import { IconButton } from "@v1/components/ui/button";
import { isComposing, isEscapeClearTarget } from "@v1/components/ui/form";
import { cn } from "@v1/lib/cn";
import { ACTION_ICONS } from "@v1/lib/icons";
import { Dialog as RadixDialog } from "radix-ui";
import type { ComponentProps, JSX, ReactNode, SyntheticEvent } from "react";

// Parts the drawer and dialogs share; the popover uses dismissGuards too.

/** The dim layer behind a drawer or dialog: the whole viewport, under the panel. */
export const OVERLAY_SCRIM = "ui:fixed ui:inset-0 ui:z-50 ui:bg-scrim";

const TITLE_SIZE = {
  page: "ui:text-page-title",
  section: "ui:text-section-title",
} as const;

export type OverlayHeaderProps = Omit<
  ComponentProps<"div">,
  "title" | "children"
> &
  Readonly<{
    title: string;
    /** `page` 20 (default; drawers, form dialogs) or `section` 16 (confirm dialogs). */
    titleSize?: keyof typeof TITLE_SIZE;
    description?: ReactNode;
    /** A logo or icon before the title. */
    leading?: ReactNode;
    /** A status chip after the title. */
    badge?: ReactNode;
    /** Turns the close button off while the overlay's work runs. */
    busy?: boolean;
    /** Default true; false drops the close button, for an overlay that only a choice inside it may end. */
    closable?: boolean;
  }>;

/** Title, description and a "Close" button inside a Radix Dialog; it does not work inside an AlertDialog, so a confirm is a Dialog with role="alertdialog". */
export function OverlayHeader({
  title,
  titleSize,
  description,
  leading,
  badge,
  busy,
  closable = true,
  className,
  ...props
}: OverlayHeaderProps): JSX.Element {
  return (
    <div
      data-slot="overlay-header"
      {...props}
      className={cn(
        "ui:flex ui:shrink-0 ui:items-start ui:gap-3 ui:border-b ui:border-border ui:px-6 ui:py-5",
        className,
      )}
    >
      {leading ? <div className="ui:flex ui:shrink-0">{leading}</div> : null}
      <HeaderText {...{ title, titleSize, description, badge }} />
      {closable ? <HeaderClose busy={busy} /> : null}
    </div>
  );
}

const preventDefault = (event: SyntheticEvent): void => event.preventDefault();

function HeaderClose({ busy }: Pick<OverlayHeaderProps, "busy">) {
  // Off without `disabled`, which would drop its focus out of the trap.
  const off = busy
    ? { "aria-disabled": true, onClick: preventDefault }
    : undefined;
  return (
    <RadixDialog.Close asChild>
      <IconButton
        aria-label="Close"
        icon={ACTION_ICONS.close}
        {...off}
        className="ui:-mt-1 ui:-mr-2 ui:aria-disabled:pointer-events-none ui:aria-disabled:opacity-50"
      />
    </RadixDialog.Close>
  );
}

function HeaderText({
  title,
  titleSize = "page",
  description,
  badge,
}: Pick<OverlayHeaderProps, "title" | "titleSize" | "description" | "badge">) {
  return (
    <div className="ui:flex ui:min-w-0 ui:flex-1 ui:flex-col ui:gap-1 ui:break-words">
      <div className="ui:flex ui:flex-wrap ui:items-center ui:gap-x-2 ui:gap-y-1">
        <RadixDialog.Title
          className={cn(
            "ui:m-0 ui:min-w-0 ui:text-foreground",
            TITLE_SIZE[titleSize],
          )}
        >
          {title}
        </RadixDialog.Title>
        {badge}
      </div>
      {description ? (
        <RadixDialog.Description className="ui:m-0 ui:text-body ui:text-muted-foreground">
          {description}
        </RadixDialog.Description>
      ) : null}
    </div>
  );
}

export type OverlayFooterProps = ComponentProps<"div"> &
  Readonly<{
    /** `end` (default) for a dialog; a drawer's actions start at the left. */
    align?: "start" | "end";
  }>;

/** The action bar at the bottom of a drawer or dialog. */
export function OverlayFooter({
  align = "end",
  className,
  ...props
}: OverlayFooterProps): JSX.Element {
  return (
    <div
      data-slot="overlay-footer"
      {...props}
      className={cn(
        "ui:flex ui:shrink-0 ui:flex-wrap ui:items-center ui:gap-3 ui:border-t ui:border-border ui:px-6 ui:py-4",
        align === "end" && "ui:justify-end",
        className,
      )}
    />
  );
}

/** The dismiss handlers of a Radix Dialog or Popover Content. */
export type DismissHandlers = Pick<
  ComponentProps<typeof RadixDialog.Content>,
  "onEscapeKeyDown" | "onInteractOutside"
>;

// The last click's presses: 0 for the keyboard's (Enter, an implicit submit).
let lastClickPresses = 1;

if (typeof document !== "undefined") {
  document.addEventListener(
    "click",
    (event) => {
      lastClickPresses = event.detail;
    },
    true,
  );
}

type OutsideEvent = Parameters<
  NonNullable<DismissHandlers["onInteractOutside"]>
>[0];

/** A press outside that became no click of its own (a scrollbar drag, a swipe): Radix waits for the next click, here the keyboard's. */
function isStalePress({ detail: { originalEvent } }: OutsideEvent): boolean {
  // Other buttons close at once, and a focus event has no button.
  const waited = (originalEvent as PointerEvent).button === 0;
  return waited && lastClickPresses === 0;
}

/** The caller's props without the unset ones, which would erase what Radix wires up. */
export function withoutUnset<T extends object>(props: T): T {
  return Object.fromEntries(
    Object.entries(props).filter(([, value]) => value !== undefined),
  ) as T;
}

/** Shared Escape and outside-click rules, spread onto a Radix Content; `own` handlers run first. */
export function dismissGuards(
  busy = false,
  own: DismissHandlers = {},
): DismissHandlers {
  return {
    onEscapeKeyDown: (event) => {
      own.onEscapeKeyDown?.(event);
      if (busy || isComposing(event) || isEscapeClearTarget(event)) {
        event.preventDefault();
      }
    },
    onInteractOutside: (event) => {
      if (isStalePress(event)) {
        event.preventDefault();
        return;
      }
      own.onInteractOutside?.(event);
      if (busy) {
        event.preventDefault();
      }
    },
  };
}
