import {
  differenceInDays,
  differenceInHours,
  differenceInMinutes,
  format,
  isSameDay,
  isSameYear,
} from "date-fns";
import { type DateInput, toDate } from "./parse";
import { zoneName } from "./zone";

// The one place v1 turns a time into text; the README of ui/date lists the formats.

/** Shown for a time that is missing or unreadable. */
export const NO_DATE = "—";

const DAY = "d MMM";
const DAY_AND_YEAR = "d MMM yyyy";
const CLOCK = "HH:mm";
const RELATIVE_DAYS = 7;

const dayPattern = (date: Date, now: Date) =>
  isSameYear(date, now) ? DAY : DAY_AND_YEAR;

/** A table cell's two lines: "Aug 24, 2026" and "1:00 PM IST". */
export function tableParts(
  input: DateInput,
): Readonly<{ date: string; time: string }> | null {
  const date = toDate(input);
  return (
    date && {
      date: format(date, "MMM d, yyyy"),
      time: `${format(date, "h:mm a")} ${zoneName(date)}`,
    }
  );
}

/** Table cell: "Aug 24, 2026 1:00 PM IST". Also the full form shown on hover. */
export function formatTable(input: DateInput): string {
  const parts = tableParts(input);
  return parts ? `${parts.date} ${parts.time}` : NO_DATE;
}

/** Detail: "24 Aug, 13:00", with the year when it is not this year. */
export function formatDetail(input: DateInput, now = new Date()): string {
  const date = toDate(input);
  return date ? format(date, `${dayPattern(date, now)}, ${CLOCK}`) : NO_DATE;
}

/** Detail without a time: "3 Feb 2026". */
export function formatDay(input: DateInput): string {
  const date = toDate(input);
  return date ? format(date, DAY_AND_YEAR) : NO_DATE;
}

/** Caption and chart axis: "10 Aug", with the year when it is not this year. */
export function formatCaption(input: DateInput, now = new Date()): string {
  const date = toDate(input);
  return date ? format(date, dayPattern(date, now)) : NO_DATE;
}

/** A range of days: "21 Jul – 20 Aug 2026"; one day reads as that day. */
export function formatDayRange(from: DateInput, to: DateInput): string {
  const start = toDate(from);
  const end = toDate(to);
  if (!(start && end)) {
    return NO_DATE;
  }
  if (isSameDay(start, end)) {
    return format(end, DAY_AND_YEAR);
  }
  const startText = format(start, dayPattern(start, end));
  return `${startText} – ${format(end, DAY_AND_YEAR)}`;
}

/** A span of time: "24 Aug, 12:00 → 12:01", with the second day when it differs. */
export function formatTimeRange(
  from: DateInput,
  to: DateInput,
  now = new Date(),
): string {
  const start = toDate(from);
  const end = toDate(to);
  if (!(start && end)) {
    return NO_DATE;
  }
  const endText = isSameDay(start, end)
    ? format(end, CLOCK)
    : formatDetail(end, now);
  return `${formatDetail(start, now)} → ${endText}`;
}

function elapsed(date: Date, now: Date) {
  const minutes = differenceInMinutes(now, date);
  if (minutes < 60) {
    return { count: minutes, unit: "minute" };
  }
  const hours = differenceInHours(now, date);
  return hours < 24
    ? { count: hours, unit: "hour" }
    : { count: differenceInDays(now, date), unit: "day" };
}

export type RelativeOptions = Readonly<{
  /** "1h ago" instead of "1 hour ago". */
  short?: boolean;
  now?: Date;
}>;

/**
 * "2 minutes ago", up to 7 days; then the date ("3 Feb 2026"). A time more
 * than a minute ahead reads as its detail form.
 */
export function formatRelative(
  input: DateInput,
  { short = false, now = new Date() }: RelativeOptions = {},
): string {
  const date = toDate(input);
  if (!date) {
    return NO_DATE;
  }
  if (differenceInMinutes(date, now) >= 1) {
    return formatDetail(date, now);
  }
  if (differenceInDays(now, date) > RELATIVE_DAYS) {
    return formatDay(date);
  }
  const { count, unit } = elapsed(date, now);
  if (count < 1) {
    return "just now";
  }
  return short
    ? `${count}${unit[0]} ago`
    : `${count} ${unit}${count === 1 ? "" : "s"} ago`;
}

const pad = (n: number) => String(n).padStart(2, "0");

function shortDuration(seconds: number): string {
  // Rounded first, so 59.97 reads "1m 0s", not "60s".
  const tenths = Math.round(seconds * 10) / 10;
  if (tenths < 60) {
    return `${tenths}s`;
  }
  const whole = Math.round(seconds);
  const minutes = Math.floor(whole / 60);
  return minutes < 60
    ? `${minutes}m ${whole % 60}s`
    : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

/**
 * Seconds as "0:01:12" or "40 days, 21:35:42", the form the backend sends;
 * `short` gives "4.2s", "2m 5s" or "1h 5m".
 */
export function formatDuration(
  seconds: number | null | undefined,
  { short = false }: Readonly<{ short?: boolean }> = {},
): string {
  if (typeof seconds !== "number" || !(seconds >= 0 && seconds < Infinity)) {
    return NO_DATE;
  }
  if (short) {
    return shortDuration(seconds);
  }
  const whole = Math.floor(seconds);
  const days = Math.floor(whole / 86_400);
  const hours = Math.floor((whole % 86_400) / 3600);
  const clock = `${hours}:${pad(Math.floor((whole % 3600) / 60))}:${pad(whole % 60)}`;
  return days > 0 ? `${days} day${days === 1 ? "" : "s"}, ${clock}` : clock;
}
