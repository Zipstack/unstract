import { cn } from "@v1/lib/cn";
import type { JSX, ReactNode } from "react";

/*
 * The one status vocabulary for things that run or connect. Kept apart from
 * the navigation step states, which describe a user's progress through steps
 * rather than the outcome of a run.
 */
export const STATUS_TONES = [
  "done",
  "waiting",
  "failed",
  "not-started",
] as const;

export type StatusTone = (typeof STATUS_TONES)[number];

/**
 * Border, tinted background and dot per tone; RunHistoryBar shares them. Text
 * is foreground for every tone: tone text on its own tint falls under 4.5:1
 * in at least one theme (tokens.test.ts checks the foreground pairs).
 */
export const TONE_CLASS: Record<
  StatusTone,
  Readonly<{ bg: string; border: string; dot: string }>
> = {
  done: {
    bg: "ui:bg-success/10",
    border: "ui:border-success",
    dot: "ui:bg-success",
  },
  waiting: {
    bg: "ui:bg-warning/10",
    border: "ui:border-warning",
    dot: "ui:bg-warning",
  },
  failed: {
    bg: "ui:bg-destructive/10",
    border: "ui:border-destructive",
    dot: "ui:bg-destructive",
  },
  "not-started": {
    bg: "ui:bg-input",
    border: "ui:border-border",
    dot: "ui:bg-muted-foreground",
  },
};

export type StatusChipProps = Readonly<{
  tone: StatusTone;
  /** The status in words; the colour only repeats it. */
  children: ReactNode;
  className?: string;
}>;

/** A dot plus a label for a state: connected, partial, failed, not run. */
export function StatusChip({
  tone,
  children,
  className,
}: StatusChipProps): JSX.Element {
  const toneClass = TONE_CLASS[tone];
  return (
    <span
      data-slot="status-chip"
      data-tone={tone}
      // The transparent outline is the chip's edge in forced-colors mode,
      // which drops the tinted background.
      className={cn(
        "ui:inline-flex ui:h-5 ui:max-w-full ui:shrink-0 ui:items-center ui:gap-1.5 ui:rounded-sm ui:px-2 ui:text-caption ui:font-medium ui:text-foreground ui:whitespace-nowrap ui:outline ui:-outline-offset-1 ui:outline-transparent",
        toneClass.bg,
        className,
      )}
    >
      <span
        aria-hidden
        data-slot="status-dot"
        className={cn("ui:size-1.5 ui:shrink-0 ui:rounded-full", toneClass.dot)}
      />
      <span className="ui:truncate">{children}</span>
    </span>
  );
}
