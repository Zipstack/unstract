/* What the Audit log tab shows for an event, and the date ranges it offers. Pure. */

import type { AuditActor, AuditChanges, AuditEvent } from "@v1/services/audit";

/** The date ranges, in days back from today (today counted). */
export const RANGE_OPTIONS = [
  { value: "7", label: "Last 7 days" },
  { value: "30", label: "Last 30 days" },
  { value: "90", label: "Last 90 days" },
] as const;

export type AuditRange = (typeof RANGE_OPTIONS)[number]["value"];

export const DEFAULT_RANGE: AuditRange = "30";

/**
 * The start of a range as an ISO datetime: local midnight `days - 1` days
 * before `now`, so "Last 30 days" is today and the 29 before it in the
 * user's own timezone. No range (the whole retention window) is undefined.
 */
export function rangeStart(
  range: string | undefined,
  now: number,
): string | undefined {
  const days = Number(range);
  if (!range || !Number.isInteger(days) || days < 1) {
    return undefined;
  }
  // Calendar days, not 24-hour blocks, so a daylight-saving change keeps the count.
  const start = new Date(now);
  start.setDate(start.getDate() - (days - 1));
  start.setHours(0, 0, 0, 0);
  return start.toISOString();
}

const plural = (count: number, one: string) =>
  `${count.toLocaleString("en-GB")} ${one}${count === 1 ? "" : "s"}`;

/** "7 events in the last 30 days"; with no range, the whole retention window. */
export function countLine(count: number, range: string | undefined): string {
  const option = RANGE_OPTIONS.find((o) => o.value === range);
  const events = plural(count, "event");
  return option ? `${events} in the ${option.label.toLowerCase()}` : events;
}

/** The retention note under the table. */
export function retentionNote(days: number): string {
  return `Events are kept for ${plural(days, "day")}, then deleted.`;
}

// Fixed month names: ICU versions differ on "Sep" and "Sept".
const MONTHS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
] as const;

const two = (n: number) => String(n).padStart(2, "0");

const FULL = new Intl.DateTimeFormat("en-GB", {
  dateStyle: "medium",
  timeStyle: "long",
});

/** "15 Sep, 11:42" in the user's timezone. */
export function formatWhen(iso: string): string {
  const d = new Date(iso);
  return `${two(d.getDate())} ${MONTHS[d.getMonth()]}, ${two(d.getHours())}:${two(d.getMinutes())}`;
}

/** The full timestamp in the expanded record. */
export function formatFull(iso: string): string {
  return FULL.format(new Date(iso));
}

/** Who acted: the e-mail, the API key's name, or System. */
export function actorText(actor: AuditActor): string {
  if (actor.type === "api_key") {
    return actor.key_name || actor.name || actor.email;
  }
  if (actor.type === "system" || !actor.email) {
    return "System";
  }
  return actor.email;
}

const ACTOR_TYPES: Readonly<Record<AuditActor["type"], string>> = {
  user: "Person",
  api_key: "API key",
  system: "System",
};

export function actorTypeText(actor: AuditActor): string {
  return ACTOR_TYPES[actor.type] ?? actor.type;
}

/** A value in a change line: text as is, anything else as JSON. */
export function valueText(value: unknown): string {
  if (value === undefined || value === null || value === "") {
    return "none";
  }
  return typeof value === "string" ? value : JSON.stringify(value);
}

export type ChangeRow = Readonly<{
  field: string;
  before: string | undefined;
  after: string | undefined;
}>;

/** One row per changed field; a side the event does not carry is undefined. */
export function changeRows(changes: AuditChanges): ChangeRow[] {
  const before = changes.before ?? {};
  const after = changes.after ?? {};
  const fields = [...new Set([...Object.keys(before), ...Object.keys(after)])];
  return fields.map((field) => ({
    field,
    before:
      changes.before && field in before ? valueText(before[field]) : undefined,
    after:
      changes.after && field in after ? valueText(after[field]) : undefined,
  }));
}

/**
 * The "What changed" line: the server's summary, else a single field's
 * before → after. Empty when neither says anything.
 */
export function changeLine(event: AuditEvent): string {
  if (event.summary) {
    return event.summary;
  }
  const rows = changeRows(event.changes);
  if (rows.length !== 1) {
    return "";
  }
  const [{ before, after }] = rows;
  if (before !== undefined && after !== undefined) {
    return `${before} → ${after}`;
  }
  return after ?? `was ${before}`;
}
