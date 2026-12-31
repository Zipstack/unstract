import { KeyValueList } from "@v1/components/ui/display";
import { Field } from "@v1/components/ui/form";
import {
  type DateRangeValue,
  formatDayRange,
  formatDuration,
  formatRelative,
  formatTimeRange,
  RANGE_PRESETS,
  type RangePreset,
} from "@v1/lib/datetime";
import { type ReactElement, useState } from "react";
import { DatePicker, type DatePickerProps } from "./DatePicker";
import { DateRangePicker, type DateRangePickerProps } from "./DateRangePicker";
import { DateTime } from "./DateTime";
import { RelativeTime } from "./RelativeTime";
import { ScheduleText } from "./ScheduleText";

// Every format and picker state, for the component gallery (P1-T01).

export type GalleryEntry = Readonly<{ name: string; element: ReactElement }>;

const AT = "2026-08-24T07:30:00Z";
const NOW = new Date("2026-08-24T12:00:00Z");

const LOGS_PRESETS: readonly RangePreset[] = [
  RANGE_PRESETS.last1Hour,
  RANGE_PRESETS.last24Hours,
  RANGE_PRESETS.last7Days,
  RANGE_PRESETS.last30Days,
  RANGE_PRESETS.thisMonth,
];

function Range({
  start,
  ...props
}: Pick<DateRangePickerProps, "showTimes" | "disabled"> &
  Readonly<{ start: DateRangeValue }>) {
  const [value, setValue] = useState(start);
  return (
    <DateRangePicker
      value={value}
      onValueChange={setValue}
      presets={LOGS_PRESETS}
      align="start"
      {...props}
    />
  );
}

function Day({
  start,
  error,
  ...props
}: Pick<DatePickerProps, "disabled" | "readOnly" | "clearable"> &
  Readonly<{ start: string; error?: string }>) {
  const [value, setValue] = useState(start);
  return (
    <Field id="g-day" label="Expires on" error={error}>
      <DatePicker value={value} onValueChange={setValue} {...props} />
    </Field>
  );
}

/** Counts back from the real clock, so the entry never ages into a date. */
function Ago({ ms, short }: Readonly<{ ms: number; short?: boolean }>) {
  const [value] = useState(() => new Date(Date.now() - ms));
  return <RelativeTime value={value} short={short} />;
}

export const DATE_GALLERY: readonly GalleryEntry[] = [
  {
    name: "Absolute formats",
    element: (
      <KeyValueList
        items={[
          { label: "Table", value: <DateTime format="table" value={AT} /> },
          {
            label: "Table, stacked",
            value: <DateTime format="table" stacked value={AT} />,
          },
          { label: "Detail", value: <DateTime format="detail" value={AT} /> },
          { label: "Day", value: <DateTime format="day" value={AT} /> },
          { label: "Caption", value: <DateTime format="caption" value={AT} /> },
          { label: "Missing", value: <DateTime format="table" value={null} /> },
        ]}
      />
    ),
  },
  {
    name: "Relative times",
    element: (
      <KeyValueList
        items={[
          {
            label: "Kept current",
            value: <Ago ms={120_000} />,
          },
          {
            label: "Short",
            value: <Ago ms={3_600_000} short />,
          },
          {
            label: "After 7 days",
            value: formatRelative("2026-02-03T09:00:00Z", { now: NOW }),
          },
        ]}
      />
    ),
  },
  {
    name: "Ranges and durations",
    element: (
      <KeyValueList
        items={[
          { label: "Days", value: formatDayRange("2026-07-21", "2026-08-20") },
          {
            label: "Times",
            value: formatTimeRange(AT, "2026-08-24T07:31:00Z", NOW),
          },
          { label: "Duration", value: formatDuration(72) },
          { label: "Long duration", value: formatDuration(3_533_742) },
          {
            label: "Short duration",
            value: formatDuration(4.2, { short: true }),
          },
        ]}
      />
    ),
  },
  {
    name: "Schedules",
    element: (
      <KeyValueList
        items={[
          { label: "Hourly", value: <ScheduleText cron="0 * * * *" /> },
          { label: "At a time", value: <ScheduleText cron="53 6 * * *" /> },
          { label: "Unreadable", value: <ScheduleText cron="soon" /> },
          { label: "None", value: <ScheduleText cron={null} /> },
        ]}
      />
    ),
  },
  { name: "Date picker, empty", element: <Day start="" /> },
  { name: "Date picker, chosen", element: <Day start="2026-08-20" /> },
  {
    name: "Date picker, invalid",
    element: <Day start="2026-08-20" error="Pick a later day." />,
  },
  {
    name: "Date picker, read-only",
    element: <Day start="2026-08-20" readOnly />,
  },
  { name: "Date picker, disabled", element: <Day start="" disabled /> },
  {
    name: "Range picker, preset",
    element: <Range start={{ preset: "last-30-days" }} />,
  },
  {
    name: "Range picker, preset with times",
    element: <Range start={{ preset: "last-24-hours" }} showTimes />,
  },
  {
    name: "Range picker, custom range",
    element: <Range start={{ from: "2026-07-21", to: "2026-08-20" }} />,
  },
  {
    name: "Range picker, disabled",
    element: <Range start={{ preset: "last-7-days" }} disabled />,
  },
];
