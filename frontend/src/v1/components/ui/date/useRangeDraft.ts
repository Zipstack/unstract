import {
  type DateRangeValue,
  type RangePreset,
  resolveRange,
  toDate,
  toDayText,
} from "@v1/lib/datetime";
import { subMonths } from "date-fns";
import { useState } from "react";

/** The picker's choice before Apply; `to` is missing until the second day is picked. */
type Draft = DateRangeValue | Readonly<{ from: string; to?: undefined }>;

const isComplete = (draft: Draft): draft is DateRangeValue =>
  "preset" in draft || draft.to !== undefined;

/** The next custom draft: the first pick starts a range, the second ends it, in either order. */
function nextDraft(draft: Draft, day: string): Draft {
  if (isComplete(draft)) {
    return { from: day };
  }
  return day < draft.from
    ? { from: day, to: draft.from }
    : { from: draft.from, to: day };
}

/** The first of the two months shown, so the range's last day is in the second. */
const firstMonth = (last: Date) => subMonths(last, 1);

/** The open picker's state: starts from the applied value, and is dropped unless applied. */
export function useRangeDraft(
  value: DateRangeValue,
  presets: readonly RangePreset[],
) {
  const [now] = useState(() => new Date());
  const [draft, setDraft] = useState<Draft>(value);
  const complete = isComplete(draft) ? draft : null;
  const span = complete ? resolveRange(complete, presets, now) : null;
  const start = "preset" in draft ? null : toDate(draft.from);
  const from = span?.from ?? start ?? now;
  const to = span?.to ?? from;
  const [month, setMonth] = useState(() => firstMonth(to));
  return {
    now,
    draft,
    /** The draft when it can be applied; null while its last day is missing. */
    complete,
    from,
    to,
    month,
    setMonth,
    choosePreset: (preset: RangePreset) => {
      setDraft({ preset: preset.id });
      setMonth(firstMonth(preset.span(now).to));
    },
    /** Keeps the days on show as a fixed range, to adjust in the calendar. */
    chooseCustom: () => setDraft({ from: toDayText(from), to: toDayText(to) }),
    pickDay: (day: Date) => setDraft(nextDraft(draft, toDayText(day))),
  };
}
