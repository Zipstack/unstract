import { cn } from "@v1/lib/cn";
import type { TestStatus as Status } from "@v1/services/adapters";
import type { JSX } from "react";

const LABEL: Readonly<Record<Status, string>> = {
  connected: "Connected",
  failed: "Failed",
  never_tested: "Never tested",
};

const DOT: Readonly<Record<Status, string>> = {
  connected: "ui:bg-success",
  failed: "ui:bg-destructive",
  never_tested: "ui:bg-muted-foreground",
};

/**
 * A profile's last recorded connection test, as the lists draw it (L16): a
 * dot and a word. P2-T12 adds the time and the failure's cause.
 */
export function TestStatus({
  status,
  className,
}: Readonly<{ status: Status; className?: string }>): JSX.Element {
  return (
    <span
      data-status={status}
      className={cn(
        "ui:inline-flex ui:items-center ui:gap-1.5 ui:text-body-small",
        status === "failed" ? "ui:text-destructive" : "ui:text-foreground",
        className,
      )}
    >
      <span
        aria-hidden
        className={cn("ui:size-2 ui:shrink-0 ui:rounded-full", DOT[status])}
      />
      {LABEL[status]}
    </span>
  );
}
