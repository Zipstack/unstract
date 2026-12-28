import { Button, type ButtonProps } from "@v1/components/ui/button";
import { InlineAlert, type InlineAlertProps } from "@v1/components/ui/feedback";
import {
  type DismissHandlers,
  dismissGuards,
  OVERLAY_SCRIM,
  OverlayFooter,
  OverlayHeader,
  type OverlayHeaderProps,
  useReturnFocus,
} from "@v1/components/ui/overlay";
import { cn } from "@v1/lib/cn";
import { getPortalContainer } from "@v1/lib/portal";
import { Dialog as RadixDialog } from "radix-ui";
import {
  type ComponentProps,
  type ComponentPropsWithoutRef,
  createContext,
  type JSX,
  type ReactNode,
  type RefObject,
  type SyntheticEvent,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { type CloseGuard, useGuardedClose } from "./useGuardedClose";

type DialogState = Readonly<{
  open: boolean;
  busy: boolean;
  dismissible: boolean;
  /** `beforeClose` threw on the last request to close. */
  closeFailed: boolean;
  /** The trigger, when its click opened the dialog: in Safari a click does not focus a button. */
  opener: RefObject<HTMLElement | null>;
}>;

const DialogContext = createContext<DialogState>({
  open: false,
  busy: false,
  dismissible: true,
  closeFailed: false,
  opener: { current: null },
});

export type DialogProps = Omit<CloseGuard, "onOpenChange"> &
  Readonly<{
    open?: boolean;
    defaultOpen?: boolean;
    onOpenChange?: (open: boolean) => void;
    /** Default true; false keeps the dialog open on an outside click. */
    dismissible?: boolean;
    children: ReactNode;
  }>;

/** Controlled when `open` is given; otherwise the dialog keeps its own state. */
function useOpenState(
  open: boolean | undefined,
  defaultOpen: boolean,
  onOpenChange?: (open: boolean) => void,
) {
  const [ownOpen, setOwnOpen] = useState(defaultOpen);
  const change = useCallback(
    (next: boolean) => {
      setOwnOpen(next);
      onOpenChange?.(next);
    },
    [onOpenChange],
  );
  return [open ?? ownOpen, change] as const;
}

/** The one dialog: Escape, outside click, Close and Cancel pass `busy` and `beforeClose` first. */
export function Dialog({
  open,
  defaultOpen = false,
  onOpenChange,
  busy = false,
  dismissible = true,
  beforeClose,
  children,
}: DialogProps): JSX.Element {
  const [isOpen, change] = useOpenState(open, defaultOpen, onOpenChange);
  const { request, failed: closeFailed } = useGuardedClose({
    open: isOpen,
    busy,
    beforeClose,
    onOpenChange: change,
  });
  const opener = useRef<HTMLElement>(null);
  const state = useMemo(
    () => ({ open: isOpen, busy, dismissible, closeFailed, opener }),
    [isOpen, busy, dismissible, closeFailed],
  );
  return (
    <DialogContext.Provider value={state}>
      <RadixDialog.Root open={isOpen} onOpenChange={request}>
        {children}
      </RadixDialog.Root>
    </DialogContext.Provider>
  );
}

export type DialogTriggerProps = ComponentProps<typeof RadixDialog.Trigger>;

/** Opens the dialog; focus returns to it. */
export function DialogTrigger({
  onClick,
  ...props
}: DialogTriggerProps): JSX.Element {
  const { opener } = useContext(DialogContext);
  const open: DialogTriggerProps["onClick"] = (event) => {
    onClick?.(event);
    if (!event.defaultPrevented) {
      opener.current = event.currentTarget;
    }
  };
  return <RadixDialog.Trigger {...props} onClick={open} />;
}

const SIZE_CLASS = {
  sm: "ui:max-w-lg",
  md: "ui:max-w-xl",
  lg: "ui:max-w-4xl",
  full: "ui:h-full ui:max-w-7xl",
} as const;

export type DialogSize = keyof typeof SIZE_CLASS;

// Keeps the panel 16px inside the viewport and takes no presses, so one beside the panel is outside it.
const FRAME =
  "ui:pointer-events-none ui:fixed ui:inset-0 ui:z-50 ui:flex ui:items-center ui:justify-center ui:p-4";

const PANEL =
  "ui:pointer-events-auto ui:flex ui:max-h-full ui:w-full ui:flex-col ui:overflow-hidden ui:rounded-xl ui:border ui:border-border ui:bg-popover ui:text-popover-foreground ui:shadow-xl ui:outline-none";

const BODY_FIELD = [
  "input:not([type=hidden])",
  "select",
  "textarea",
  "button",
  "a[href]",
  "[tabindex]",
]
  .map(
    (tag) =>
      `[data-slot=dialog-body] ${tag}:not(:disabled):not([tabindex="-1"])`,
  )
  .join(", ");

// A hidden or disabled control does not take focus; a group hands it to its active item.
function takesFocus(element: HTMLElement): boolean {
  element.focus();
  return element.contains(element.ownerDocument.activeElement);
}

/** First focus: the control marked `data-autofocus`, else the body's first control, else Radix's default. */
function focusDefault(event: Event): void {
  const root = event.target;
  if (!(root instanceof HTMLElement)) {
    return;
  }
  const candidates = [
    ...root.querySelectorAll<HTMLElement>("[data-autofocus]"),
    ...root.querySelectorAll<HTMLElement>(BODY_FIELD),
  ];
  if (candidates.some(takesFocus)) {
    event.preventDefault();
  }
}

type ContentProps = ComponentPropsWithoutRef<typeof RadixDialog.Content>;

export type DialogContentProps = Omit<
  ContentProps,
  "asChild" | "forceMount" | "onOpenAutoFocus" | "onCloseAutoFocus"
> &
  Readonly<{ size?: DialogSize; "data-slot"?: string }>;

// The shared rules, plus no outside-click close when the dialog is not dismissible.
function guardsFor(
  { busy, dismissible }: DialogState,
  own: DismissHandlers,
): DismissHandlers {
  const outside = own.onInteractOutside;
  return dismissGuards(busy, {
    ...own,
    onInteractOutside: dismissible
      ? outside
      : (event) => {
          outside?.(event);
          event.preventDefault();
        },
  });
}

// No Dialog.Overlay, as in Drawer: its scroll lock blocks the wheel in a popover opened from the dialog.
function Scrim() {
  return <div data-slot="dialog-scrim" className={OVERLAY_SCRIM} />;
}

// While a modal is open the page takes no pointer events, so a press outside lands on <html>; it must not move focus out.
function useKeepFocus(open: boolean): void {
  useEffect(() => {
    if (!open) {
      return;
    }
    const keep = (event: MouseEvent) => {
      if (event.target === document.documentElement) {
        event.preventDefault();
      }
    };
    document.addEventListener("mousedown", keep);
    return () => document.removeEventListener("mousedown", keep);
  }, [open]);
}

/** The panel: portal, scrim, size, dismiss rules and focus handling. */
export function DialogContent({
  size = "md",
  className,
  onEscapeKeyDown,
  onInteractOutside,
  "data-slot": slot = "dialog",
  ...props
}: DialogContentProps): JSX.Element {
  const state = useContext(DialogContext);
  const returnFocus = useReturnFocus(state.open, state.opener);
  useKeepFocus(state.open);
  return (
    <RadixDialog.Portal container={getPortalContainer()}>
      <Scrim />
      <div className={FRAME}>
        <RadixDialog.Content
          {...props}
          {...guardsFor(state, { onEscapeKeyDown, onInteractOutside })}
          data-slot={slot}
          aria-busy={state.busy || undefined}
          onOpenAutoFocus={focusDefault}
          onCloseAutoFocus={returnFocus}
          className={cn(PANEL, SIZE_CLASS[size], className)}
        />
      </div>
    </RadixDialog.Portal>
  );
}

export type DialogHeaderProps = Omit<OverlayHeaderProps, "busy">;

/** Title, optional description and the close button, off while busy; a failed `beforeClose` shows under it. */
export function DialogHeader(props: DialogHeaderProps): JSX.Element {
  const { busy, closeFailed } = useContext(DialogContext);
  return (
    <>
      <OverlayHeader {...props} busy={busy} />
      {closeFailed ? (
        <PinnedAlert title="This could not be closed. Try again." />
      ) : null}
    </>
  );
}

/** An error under the header, in view however the body is scrolled; a long one scrolls (a tab stop, as the body is), so the footer stays. */
export function PinnedAlert(
  props: Pick<InlineAlertProps, "title" | "children">,
): JSX.Element {
  return (
    <InlineAlert
      {...props}
      tabIndex={0}
      className="ui:mx-6 ui:mt-5 ui:max-h-32 ui:overflow-y-auto ui:break-words ui:focus-visible:focus-ring"
    />
  );
}

// Shrinks before the alert above it, which then stays readable.
const BODY =
  "ui:flex ui:min-h-0 ui:flex-1 ui:shrink-[9999] ui:flex-col ui:gap-4 ui:overflow-y-auto ui:px-6 ui:py-5 ui:text-body ui:text-foreground ui:focus-visible:focus-ring";

/** The scrolling middle, a tab stop so the keyboard can scroll it; its first control takes focus when the dialog opens. */
export function DialogBody({
  className,
  ...props
}: ComponentProps<"section">): JSX.Element {
  return (
    <section
      aria-label="Content"
      data-slot="dialog-body"
      // biome-ignore lint/a11y/noNoninteractiveTabindex: a scrollable region must be focusable (WCAG 2.1.1)
      tabIndex={0} // NOSONAR: a scrollable region must be focusable (WCAG 2.1.1)
      {...props}
      className={cn(BODY, className)}
    />
  );
}

export const DialogFooter = OverlayFooter;

export type DialogCancelProps = Omit<ButtonProps, "variant" | "disabled">;

/** The look of a button that is off but keeps focus, which `disabled` would drop. */
export const OFF = "ui:pointer-events-none ui:opacity-50";

const preventDefault = (event: SyntheticEvent): void => event.preventDefault();

/** Closes the dialog through the same guards; off while busy, but keeps focus, as Close does. */
export function DialogCancel({
  children = "Cancel",
  size = "lg",
  className,
  ...props
}: DialogCancelProps): JSX.Element {
  const { busy } = useContext(DialogContext);
  // Off without `disabled`, which would drop its focus out of the trap.
  const off = busy
    ? { "aria-disabled": true, onClick: preventDefault }
    : undefined;
  return (
    <RadixDialog.Close asChild>
      <Button
        {...props}
        {...off}
        variant="outline"
        size={size}
        className={cn(busy && OFF, className)}
      >
        {children}
      </Button>
    </RadixDialog.Close>
  );
}
