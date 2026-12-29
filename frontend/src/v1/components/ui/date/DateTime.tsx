import {
  type DateInput,
  formatCaption,
  formatDay,
  formatDetail,
  formatTable,
  NO_DATE,
  tableParts,
  toDate,
} from "@v1/lib/datetime";
import type { ComponentProps, JSX } from "react";

/** Where the time is shown; each context has one format. */
export type DateTimeFormat = "table" | "detail" | "day" | "caption";

const FORMATS: Readonly<Record<DateTimeFormat, (value: DateInput) => string>> =
  {
    table: formatTable,
    detail: (value) => formatDetail(value),
    day: formatDay,
    caption: (value) => formatCaption(value),
  };

export type TimeProps = Omit<
  ComponentProps<"time">,
  "children" | "dateTime" | "title"
> &
  Readonly<{ value: DateInput }>;

/** The `<time>` every component here draws: machine-readable, with the full form on hover. */
export function TimeElement({
  value,
  children,
  ...props
}: TimeProps & Pick<ComponentProps<"time">, "children">): JSX.Element {
  const date = toDate(value);
  if (!date) {
    return <span {...props}>{NO_DATE}</span>;
  }
  return (
    <time {...props} dateTime={date.toISOString()} title={formatTable(date)}>
      {children}
    </time>
  );
}

export type DateTimeProps = TimeProps &
  Readonly<{
    format: DateTimeFormat;
    /** Table format only: the time on a second, muted line. */
    stacked?: boolean;
  }>;

/** A time in its context's one format; a dash when it is missing or unreadable. */
export function DateTime({
  value,
  format,
  stacked = false,
  ...props
}: DateTimeProps): JSX.Element {
  const parts = stacked && format === "table" ? tableParts(value) : null;
  return (
    <TimeElement data-slot="date-time" value={value} {...props}>
      {parts ? (
        <>
          <span className="ui:block">{parts.date} </span>
          <span className="ui:block ui:text-caption ui:text-muted-foreground">
            {parts.time}
          </span>
        </>
      ) : (
        FORMATS[format](value)
      )}
    </TimeElement>
  );
}
