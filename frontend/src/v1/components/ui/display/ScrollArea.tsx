import { cn } from "@v1/lib/cn";
import { ScrollArea as ScrollAreaPrimitive } from "radix-ui";
import type { ComponentProps, JSX, ReactNode } from "react";

export type ScrollAreaProps = Readonly<
  Omit<
    ComponentProps<typeof ScrollAreaPrimitive.Root>,
    "children" | "aria-label"
  > & {
    /** Names the scrolling region; keyboard users tab to it to scroll. */
    label: string;
    /** Which way the content scrolls. Default vertical. */
    orientation?: "vertical" | "horizontal" | "both";
    children: ReactNode;
  }
>;

function Scrollbar({
  orientation,
}: Readonly<{ orientation: "vertical" | "horizontal" }>): JSX.Element {
  return (
    <ScrollAreaPrimitive.Scrollbar
      data-slot="scroll-area-scrollbar"
      orientation={orientation}
      className="ui:flex ui:touch-none ui:p-px ui:select-none ui:data-[orientation=horizontal]:h-2 ui:data-[orientation=horizontal]:flex-col ui:data-[orientation=vertical]:w-2"
    >
      <ScrollAreaPrimitive.Thumb className="ui:relative ui:flex-1 ui:rounded-full ui:bg-border ui:hover:bg-muted-foreground" />
    </ScrollAreaPrimitive.Scrollbar>
  );
}

/**
 * A scrolling region with a thin themed scrollbar in place of the browser's
 * (v0's global scrollbar colours would otherwise reach it). The viewport is a
 * named, focusable region so the keyboard can scroll it. Radix lays the
 * content out in a table box, so a `truncate` child needs a set width.
 */
export function ScrollArea({
  label,
  orientation = "vertical",
  className,
  children,
  ...props
}: ScrollAreaProps): JSX.Element {
  return (
    <ScrollAreaPrimitive.Root
      data-slot="scroll-area"
      // The root clips overflow, which would clip a ring on the viewport, so
      // the root draws the ring when the viewport has keyboard focus.
      className={cn(
        "ui:relative ui:overflow-hidden ui:has-[>[data-slot=scroll-area-viewport]:focus-visible]:focus-ring",
        className,
      )}
      {...props}
    >
      <ScrollAreaPrimitive.Viewport
        data-slot="scroll-area-viewport"
        role="region"
        aria-label={label}
        tabIndex={0}
        className="ui:size-full ui:rounded-[inherit] ui:outline-none"
      >
        {children}
      </ScrollAreaPrimitive.Viewport>
      {orientation !== "horizontal" ? (
        <Scrollbar orientation="vertical" />
      ) : null}
      {orientation !== "vertical" ? (
        <Scrollbar orientation="horizontal" />
      ) : null}
      <ScrollAreaPrimitive.Corner />
    </ScrollAreaPrimitive.Root>
  );
}
