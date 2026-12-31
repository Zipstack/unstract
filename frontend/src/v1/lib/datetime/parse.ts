import { isValid, parseISO } from "date-fns";

/** A time as the API sends it: ISO text, epoch milliseconds or a Date. */
export type DateInput = Date | string | number | null | undefined;

const HAS_TIME = /\d[T ]\d/;
const HAS_ZONE = /(Z|[+-]\d{2}(:?\d{2})?)$/i;

/** ISO text as a Date; a date-time without a zone is UTC, as the backend stores it. */
function parseText(text: string): Date {
  const utc = HAS_TIME.test(text) && !HAS_ZONE.test(text);
  return parseISO(utc ? `${text}Z` : text);
}

/**
 * The input as a Date, or null when it is missing or unreadable. A plain day
 * (`2026-08-10`) is that day in the browser's zone, so it never shifts.
 */
export function toDate(input: DateInput): Date | null {
  if (input === null || input === undefined || input === "") {
    return null;
  }
  const date =
    typeof input === "string" ? parseText(input.trim()) : new Date(input);
  return isValid(date) ? date : null;
}
