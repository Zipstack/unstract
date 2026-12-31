import { cn } from "@v1/lib/cn";
import { describeSchedule, NO_DATE } from "@v1/lib/datetime";
import type { ComponentProps, JSX } from "react";

export type ScheduleTextProps = Omit<ComponentProps<"span">, "children"> &
  Readonly<{ cron: string | null | undefined }>;

/** A cron schedule in words, with the expression on hover; one it cannot read shows as written. */
export function ScheduleText({
  cron,
  className,
  ...props
}: ScheduleTextProps): JSX.Element {
  const expression = cron?.trim();
  const words = expression ? describeSchedule(expression) : NO_DATE;
  return (
    <span
      data-slot="schedule-text"
      title={expression || undefined}
      className={cn(!words && "ui:font-mono", className)}
      {...props}
    >
      {words ?? expression}
    </span>
  );
}
