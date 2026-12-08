import { cn } from "@v1/lib/cn";
import { getPortalContainer } from "@v1/lib/portal";
import { Dialog as RadixDialog } from "radix-ui";
import {
  type ComponentProps,
  type JSX,
  type ReactElement,
  type ReactNode,
  type RefObject,
  useRef,
  useState,
} from "react";
import {
  dismissGuards,
  OVERLAY_SCRIM,
  OverlayFooter,
  OverlayHeader,
  withoutUnset,
} from "./parts";
import { useReturnFocus } from "./returnFocus";

// Right-hand detail panel (A05, L07, L08, C05); no Dialog.Overlay, so page scroll is not locked.

const SIZE = { md: "ui:w-120", lg: "ui:w-160" } as const;

const DRAWER_BODY =
  "ui:flex ui:min-h-0 ui:flex-1 ui:flex-col ui:overflow-y-auto ui:px-6 ui:py-5 ui:focus-visible:focus-ring";

const DRAWER_SURFACE =
  "ui:fixed ui:inset-y-0 ui:right-0 ui:z-50 ui:flex ui:max-w-full ui:flex-col ui:border-l ui:border-border ui:bg-card ui:text-card-foreground ui:shadow-xl ui:outline-none";

type ContentProps = ComponentProps<typeof RadixDialog.Content>;

type PanelProps = Omit<
  ContentProps,
  "title" | "children" | "asChild" | "forceMount" | "onCloseAutoFocus"
> &
  Readonly<{
    title: string;
    /** The title names the drawer. */
    "aria-label"?: never;
    description?: ReactNode;
    /** A logo or icon before the title (C05). */
    leading?: ReactNode;
    /** A status chip after the title. */
    badge?: ReactNode;
    /** `md` 480 (default) or `lg` 640 wide, never wider than the screen. */
    size?: keyof typeof SIZE;
    /** Buttons for the bar at the bottom, primary first. */
    actions?: ReactNode;
    /** While true, Escape, a click outside and the close button do nothing. */
    busy?: boolean;
    /** The sections, a skeleton while loading, or an InlineAlert on error. */
    children: ReactNode;
  }>;

export type DrawerProps = PanelProps &
  Readonly<{
    open?: boolean;
    defaultOpen?: boolean;
    onOpenChange?: (open: boolean) => void;
    /** The opener, used as the trigger itself (`asChild`); omit it when another control drives `open`. */
    trigger?: ReactElement;
  }>;

/** A right-hand drawer with a header, scrolling sections and an action bar; other props reach its panel. */
export function Drawer({
  open,
  defaultOpen,
  onOpenChange,
  trigger,
  ...panel
}: DrawerProps): JSX.Element {
  const drawer = useDrawerState({ open, defaultOpen, onOpenChange });
  // Radix drops the trigger's aria-controls while the panel is not on the page.
  const panelId = drawer.isOpen ? panel.id : undefined;
  return (
    <RadixDialog.Root
      open={open}
      defaultOpen={defaultOpen}
      onOpenChange={drawer.onOpenChange}
    >
      {trigger ? (
        <DrawerTrigger
          panelId={panelId}
          trigger={trigger}
          triggerRef={drawer.triggerRef}
        />
      ) : null}
      <RadixDialog.Portal container={getPortalContainer()}>
        <div data-slot="drawer-scrim" className={OVERLAY_SCRIM} />
        <DrawerPanel {...panel} onCloseAutoFocus={drawer.onCloseAutoFocus} />
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}

/** Its open state; focus returns to the trigger when that opened it, else to where focus was. */
function useDrawerState({
  open,
  defaultOpen,
  onOpenChange,
}: Pick<DrawerProps, "open" | "defaultOpen" | "onOpenChange">) {
  const [shown, setShown] = useState(defaultOpen === true);
  const isOpen = open ?? shown;
  const triggerRef = useRef<HTMLButtonElement>(null);
  const opener = useRef<HTMLElement>(null);
  const onCloseAutoFocus = useReturnFocus(isOpen, opener);
  const handleOpenChange = (next: boolean) => {
    // Only the trigger asks to open.
    if (next) {
      opener.current = triggerRef.current;
    }
    setShown(next);
    onOpenChange?.(next);
  };
  return {
    isOpen,
    triggerRef,
    onCloseAutoFocus,
    onOpenChange: handleOpenChange,
  };
}

function DrawerTrigger({
  panelId,
  trigger,
  triggerRef,
}: Readonly<{
  panelId?: string;
  trigger: ReactElement;
  triggerRef: RefObject<HTMLButtonElement | null>;
}>) {
  // Radix names its own generated id, which a caller's id replaces on the panel.
  const controls = panelId ? { "aria-controls": panelId } : {};
  return (
    <RadixDialog.Trigger asChild ref={triggerRef} {...controls}>
      {trigger}
    </RadixDialog.Trigger>
  );
}

function DrawerPanel({
  title,
  description,
  leading,
  badge,
  size = "md",
  actions,
  busy,
  children,
  className,
  ...props
}: PanelProps & Pick<ContentProps, "onCloseAutoFocus">) {
  return (
    <RadixDialog.Content
      data-slot="drawer"
      {...withoutUnset(props)}
      {...dismissGuards(busy, props)}
      className={cn(DRAWER_SURFACE, SIZE[size], className)}
    >
      <OverlayHeader {...{ title, description, leading, badge, busy }} />
      <DrawerBody label={title}>{children}</DrawerBody>
      {actions ? <OverlayFooter align="start">{actions}</OverlayFooter> : null}
    </RadixDialog.Content>
  );
}

function DrawerBody({
  label,
  children,
}: Readonly<{ label: string; children: ReactNode }>) {
  return (
    <section
      aria-label={label}
      data-slot="drawer-body"
      // biome-ignore lint/a11y/noNoninteractiveTabindex: a scrollable region must be focusable (WCAG 2.1.1)
      tabIndex={0} // NOSONAR: a scrollable region must be focusable (WCAG 2.1.1)
      className={DRAWER_BODY}
    >
      {children}
    </section>
  );
}

type SectionHeadingProps = Readonly<{
  /** Shown small and upper-case above the content. */
  title: string;
  /** A short note at the right of the title, e.g. "11 workflows". */
  meta?: ReactNode;
}>;

export type DrawerSectionProps = Omit<ComponentProps<"section">, "title"> &
  (SectionHeadingProps | Readonly<{ title?: undefined; meta?: never }>);

/** One part of a drawer's body; a rule separates sections. */
export function DrawerSection({
  title,
  meta,
  className,
  children,
  ...props
}: DrawerSectionProps): JSX.Element {
  return (
    <section
      data-slot="drawer-section"
      {...props}
      className={cn(
        "ui:flex ui:flex-col ui:gap-3 ui:border-b ui:border-border ui:py-5 ui:first:pt-0 ui:last:border-b-0 ui:last:pb-0",
        className,
      )}
    >
      {title ? <SectionHeading title={title} meta={meta} /> : null}
      {children}
    </section>
  );
}

function SectionHeading({ title, meta }: SectionHeadingProps) {
  return (
    <div className="ui:flex ui:items-baseline ui:justify-between ui:gap-3">
      <h3 className="ui:m-0 ui:text-overline ui:tracking-wide ui:text-muted-foreground ui:uppercase">
        {title}
      </h3>
      {meta ? (
        <div className="ui:text-caption ui:text-muted-foreground">{meta}</div>
      ) : null}
    </div>
  );
}
