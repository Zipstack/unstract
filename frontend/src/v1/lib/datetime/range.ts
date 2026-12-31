import {
  endOfDay,
  format,
  isValid,
  parseISO,
  startOfDay,
  startOfMonth,
  subDays,
  subHours,
} from "date-fns";

/** Two instants, both included. */
export type TimeSpan = Readonly<{ from: Date; to: Date }>;

/** A named range that moves with the clock. */
export type RangePreset = Readonly<{
  id: string;
  label: string;
  span: (now: Date) => TimeSpan;
}>;

/** A preset by its id, or two days (`2026-07-21`), both included. */
export type DateRangeValue =
  | Readonly<{ preset: string }>
  | Readonly<{ from: string; to: string }>;

const lastHours = (hours: number, unit: string): RangePreset => ({
  id: `last-${hours}-${unit}`,
  label: `Last ${hours} ${unit}`,
  span: (now) => ({ from: subHours(now, hours), to: now }),
});

const lastDays = (days: number): RangePreset => ({
  id: `last-${days}-days`,
  label: `Last ${days} days`,
  span: (now) => ({ from: subDays(now, days), to: now }),
});

/** The presets the designs draw; a page passes the ones it offers, and may add its own. */
export const RANGE_PRESETS = {
  today: {
    id: "today",
    label: "Today",
    span: (now) => ({ from: startOfDay(now), to: now }),
  },
  last1Hour: lastHours(1, "hour"),
  last24Hours: lastHours(24, "hours"),
  last7Days: lastDays(7),
  last30Days: lastDays(30),
  last90Days: lastDays(90),
  thisMonth: {
    id: "this-month",
    label: "This month",
    span: (now) => ({ from: startOfMonth(now), to: now }),
  },
} as const satisfies Record<string, RangePreset>;

/** The preset a value names, if it names one the page offers. */
export function presetOf(
  value: DateRangeValue,
  presets: readonly RangePreset[],
): RangePreset | undefined {
  return "preset" in value
    ? presets.find((preset) => preset.id === value.preset)
    : undefined;
}

/** The instants a range covers at `now`, for the API. Throws on a preset the page does not offer. */
export function resolveRange(
  value: DateRangeValue,
  presets: readonly RangePreset[],
  now = new Date(),
): TimeSpan {
  if (!("preset" in value)) {
    return {
      from: startOfDay(parseISO(value.from)),
      to: endOfDay(parseISO(value.to)),
    };
  }
  const preset = presetOf(value, presets);
  if (!preset) {
    throw new Error(`Unknown date range preset "${value.preset}"`);
  }
  return preset.span(now);
}

/** A Date as its day in the browser's zone: "2026-08-20". */
export function toDayText(date: Date): string {
  return format(date, "yyyy-MM-dd");
}

/** Whether text is a real day, such as "2026-08-20". */
export function isDayText(text: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(text) && isValid(parseISO(text));
}

const SEPARATOR = "..";

/** A range as URL text: the preset's id, or "2026-07-21..2026-08-20". */
export function rangeToText(value: DateRangeValue): string {
  return "preset" in value
    ? value.preset
    : `${value.from}${SEPARATOR}${value.to}`;
}

/** Reads `rangeToText` back; null for text that is not a range the page offers. */
export function rangeFromText(
  text: string | null,
  presets: readonly RangePreset[],
): DateRangeValue | null {
  if (!text) {
    return null;
  }
  if (presetOf({ preset: text }, presets)) {
    return { preset: text };
  }
  const [from, to, ...rest] = text.split(SEPARATOR);
  const readable =
    rest.length === 0 && isDayText(from) && isDayText(to ?? "") && from <= to;
  return readable ? { from, to } : null;
}
