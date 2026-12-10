import { cn } from "@v1/lib/cn";
import type { JSX, ReactNode } from "react";

export const BADGE_VARIANTS = ["neutral", "count", "outline"] as const;

export type BadgeVariant = (typeof BADGE_VARIANTS)[number];

const VARIANT_CLASS: Record<BadgeVariant, string> = {
  // `input` rather than `muted`, which equals the Unstract page background;
  // muted-foreground on `input`, and primary on primary-muted, fall under
  // 4.5:1 in some theme, so the text is foreground.
  neutral: "ui:bg-input ui:text-foreground",
  count: "ui:bg-primary-muted ui:text-foreground",
  // No fill, so it sits on the page: muted-foreground there is under 4.5:1
  // in Unstract.
  outline: "ui:border ui:border-border ui:text-foreground",
};

export type BadgeProps = Readonly<{
  variant?: BadgeVariant;
  children: ReactNode;
  className?: string;
}>;

/**
 * A fixed fact or a count ("PDF", "12"). It carries no state, so it has no
 * dot; a state is a StatusChip.
 */
export function Badge({
  variant = "neutral",
  children,
  className,
}: BadgeProps): JSX.Element {
  return (
    <span
      data-slot="badge"
      data-variant={variant}
      // The transparent outline is the badge's edge in forced-colors mode,
      // which drops the tinted background.
      className={cn(
        "ui:inline-flex ui:h-5 ui:max-w-full ui:shrink-0 ui:items-center ui:rounded-sm ui:px-1.5 ui:text-caption ui:font-medium ui:whitespace-nowrap ui:outline ui:-outline-offset-1 ui:outline-transparent ui:tabular-nums",
        VARIANT_CLASS[variant],
        className,
      )}
    >
      {children}
    </span>
  );
}
