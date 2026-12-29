import { describe, expect, it } from "vitest";
import {
  type DateRangeValue,
  describeCron,
  describeSchedule,
  RANGE_PRESETS,
  rangeFromText,
  rangeToText,
  resolveRange,
} from "./index";

const PRESETS = Object.values(RANGE_PRESETS);
const NOW = new Date(2026, 7, 20, 12, 30);

describe("resolveRange", () => {
  it.each([
    ["today", new Date(2026, 7, 20)],
    ["last-1-hour", new Date(2026, 7, 20, 11, 30)],
    ["last-24-hours", new Date(2026, 7, 19, 12, 30)],
    ["last-7-days", new Date(2026, 7, 13, 12, 30)],
    ["last-30-days", new Date(2026, 6, 21, 12, 30)],
    ["last-90-days", new Date(2026, 4, 22, 12, 30)],
    ["this-month", new Date(2026, 7, 1)],
  ])("%s ends now", (preset, from) => {
    expect(resolveRange({ preset }, PRESETS, NOW)).toEqual({ from, to: NOW });
  });

  it("covers both custom days whole", () => {
    const span = resolveRange(
      { from: "2026-07-21", to: "2026-07-22" },
      PRESETS,
    );
    expect(span.from).toEqual(new Date(2026, 6, 21));
    expect(span.to).toEqual(new Date(2026, 6, 22, 23, 59, 59, 999));
  });

  it("rejects a preset the page does not offer", () => {
    expect(() => resolveRange({ preset: "ever" }, PRESETS)).toThrow('"ever"');
  });
});

describe("the URL form", () => {
  it.each<DateRangeValue>([
    { preset: "last-30-days" },
    { from: "2026-07-21", to: "2026-08-20" },
  ])("reads back %o", (value) => {
    expect(rangeFromText(rangeToText(value), PRESETS)).toEqual(value);
  });

  it.each([
    null,
    "",
    "ever",
    "2026-07-21",
    "2026-07-21..",
    "2026-02-30..2026-03-01",
    "2026-08-20..2026-07-21",
    "2026-07-21..2026-07-22..2026-07-23",
  ])("drops %s", (text) => {
    expect(rangeFromText(text, PRESETS)).toBeNull();
  });
});

describe("schedules", () => {
  it.each([
    ["53 6 * * *", "At 06:53 AM UTC"],
    ["0 9 * * 1-5", "At 09:00 AM UTC, Monday through Friday"],
    ["*/5 9-17 * * *", "Every 5 minutes, between 09:00 AM and 05:59 PM UTC"],
    ["0 * * * *", "Every hour"],
    ["0,30 * * * *", "At 0 and 30 minutes past the hour"],
  ])("%s reads %s", (cron, words) => {
    expect(describeSchedule(cron)).toBe(words);
  });

  it("is null for text that is not cron", () => {
    expect(describeCron("soon")).toBeNull();
    expect(describeSchedule("soon")).toBeNull();
  });
});
