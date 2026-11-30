import { cn } from "@v1/lib/cn";
import type { JSX } from "react";
import { type StatusTone, TONE_CLASS } from "./StatusChip";

/** How many runs the bar shows. */
export const RUN_HISTORY_MAX = 5;

export type RunHistoryRun = Readonly<{
  id: string;
  /** The backend status (SUCCESS, ERROR, PARTIAL, ...). */
  status: string;
  /** Replaces the status name as the pill's text. */
  label?: string;
  /** When the run happened, already formatted for display. */
  at?: string;
}>;

const KNOWN_STATUS: Readonly<
  Record<string, Readonly<{ tone: StatusTone; name: string }>>
> = {
  SUCCESS: { tone: "done", name: "Done" },
  ERROR: { tone: "failed", name: "Failed" },
  PARTIAL: { tone: "waiting", name: "Partial" },
  EXECUTING: { tone: "waiting", name: "Running" },
  PENDING: { tone: "waiting", name: "Queued" },
  STOPPED: { tone: "not-started", name: "Stopped" },
};

/** The tone for a backend run status; an unknown status reads as not started. */
export function runStatusTone(status: string): StatusTone {
  return KNOWN_STATUS[status.toUpperCase()]?.tone ?? "not-started";
}

/** The name users see for a backend run status; an unknown one is sentence-cased. */
export function runStatusName(status: string): string {
  const known = KNOWN_STATUS[status.toUpperCase()];
  if (known) {
    return known.name;
  }
  const lower = status.toLowerCase();
  return lower.charAt(0).toUpperCase() + lower.slice(1);
}

export type RunHistoryBarProps = Readonly<{
  /** Oldest first; only the last five are shown. */
  runs: ReadonlyArray<RunHistoryRun>;
  onSelect?: (run: RunHistoryRun) => void;
  /** Names the list. */
  "aria-label"?: string;
  className?: string;
}>;

/** The last five runs as status pills, oldest on the left. */
export function RunHistoryBar({
  runs,
  onSelect,
  "aria-label": ariaLabel = "Recent runs",
  className,
}: RunHistoryBarProps): JSX.Element {
  if (runs.length === 0) {
    return (
      <p
        data-slot="run-history-bar"
        className={cn("ui:text-caption ui:text-muted-foreground", className)}
      >
        No runs yet
      </p>
    );
  }
  return (
    <ul
      data-slot="run-history-bar"
      aria-label={ariaLabel}
      className={cn(
        "ui:m-0 ui:flex ui:list-none ui:items-center ui:gap-1 ui:p-0",
        className,
      )}
    >
      {runs.slice(-RUN_HISTORY_MAX).map((run) => {
        const toneClass = TONE_CLASS[runStatusTone(run.status)];
        const text = run.label ?? runStatusName(run.status);
        return (
          <li key={run.id} className="ui:flex">
            <button
              type="button"
              data-slot="run-history-pill"
              aria-label={run.at ? `${text}, run at ${run.at}` : text}
              onClick={onSelect ? () => onSelect(run) : undefined}
              className={cn(
                "ui:cursor-pointer ui:rounded-sm ui:border ui:px-2.5 ui:py-1 ui:text-overline ui:uppercase ui:transition-transform ui:hover:scale-105 ui:motion-reduce:transition-none ui:motion-reduce:hover:scale-100 ui:focus-visible:focus-ring",
                toneClass.border,
                toneClass.bg,
                toneClass.text,
              )}
            >
              {text}
            </button>
          </li>
        );
      })}
    </ul>
  );
}
