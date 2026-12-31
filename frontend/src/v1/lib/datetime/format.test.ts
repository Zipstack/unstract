import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  formatCaption,
  formatDay,
  formatDayRange,
  formatDetail,
  formatDuration,
  formatRelative,
  formatTable,
  formatTimeRange,
  NO_DATE,
  toDate,
  zoneName,
} from "./index";

const AT = "2026-08-24T07:30:00Z";
const NOW = new Date("2026-08-24T12:00:00Z");
const ZONE = process.env.TZ;

beforeAll(() => {
  process.env.TZ = "Asia/Kolkata";
});
afterAll(() => {
  if (ZONE === undefined) {
    delete process.env.TZ;
  } else {
    process.env.TZ = ZONE;
  }
});

describe("absolute formats", () => {
  it("has one form per context", () => {
    expect(formatTable(AT)).toBe("Aug 24, 2026 1:00 PM IST");
    expect(formatDetail(AT, NOW)).toBe("24 Aug, 13:00");
    expect(formatDay(AT)).toBe("24 Aug 2026");
    expect(formatCaption(AT, NOW)).toBe("24 Aug");
  });

  it("adds the year when it is not this year", () => {
    const later = new Date("2027-01-02T00:00:00Z");
    expect(formatDetail(AT, later)).toBe("24 Aug 2026, 13:00");
    expect(formatCaption(AT, later)).toBe("24 Aug 2026");
  });

  it.each([
    null,
    undefined,
    "",
    "soon",
    Number.NaN,
  ])("shows a dash for %s", (input) => {
    for (const format of [
      formatTable,
      formatDetail,
      formatDay,
      formatCaption,
    ]) {
      expect(format(input)).toBe(NO_DATE);
    }
    expect(formatRelative(input)).toBe(NO_DATE);
    expect(formatDayRange(input, AT)).toBe(NO_DATE);
    expect(formatTimeRange(AT, input)).toBe(NO_DATE);
  });
});

describe("toDate", () => {
  it("reads every form the API sends as the same instant", () => {
    const instant = Date.parse(AT);
    for (const input of [
      "2026-08-24T07:30:00.000000Z",
      "2026-08-24T07:30:00",
      "2026-08-24 07:30:00",
      "2026-08-24T13:00:00+05:30",
      instant,
      new Date(instant),
    ]) {
      expect(toDate(input)?.getTime()).toBe(instant);
    }
  });

  it("keeps a plain day on its day west of UTC", () => {
    process.env.TZ = "America/New_York";
    expect(formatDay("2026-08-10")).toBe("10 Aug 2026");
    process.env.TZ = "Asia/Kolkata";
  });
});

describe("ranges", () => {
  it("writes the year once, and one day once", () => {
    expect(formatDayRange("2026-07-21", "2026-08-20")).toBe(
      "21 Jul – 20 Aug 2026",
    );
    expect(formatDayRange("2025-12-21", "2026-01-20")).toBe(
      "21 Dec 2025 – 20 Jan 2026",
    );
    expect(formatDayRange("2026-08-20", "2026-08-20")).toBe("20 Aug 2026");
  });

  it("writes a span's second day only when it differs", () => {
    expect(
      formatTimeRange("2026-08-24T06:30:00Z", "2026-08-24T06:31:00Z", NOW),
    ).toBe("24 Aug, 12:00 → 12:01");
    expect(
      formatTimeRange("2026-08-23T07:00:00Z", "2026-08-24T07:00:00Z", NOW),
    ).toBe("23 Aug, 12:30 → 24 Aug, 12:30");
  });
});

describe("formatRelative", () => {
  it.each([
    ["2026-08-24T11:59:30Z", "just now", "just now"],
    ["2026-08-24T12:00:40Z", "just now", "just now"],
    ["2026-08-24T11:59:00Z", "1 minute ago", "1m ago"],
    ["2026-08-24T11:00:20Z", "59 minutes ago", "59m ago"],
    ["2026-08-24T11:00:00Z", "1 hour ago", "1h ago"],
    ["2026-08-23T12:00:00Z", "1 day ago", "1d ago"],
    ["2026-08-17T12:00:00Z", "7 days ago", "7d ago"],
    ["2026-08-16T12:00:00Z", "16 Aug 2026", "16 Aug 2026"],
    ["2026-08-24T13:00:00Z", "24 Aug, 18:30", "24 Aug, 18:30"],
  ])("%s reads %s", (at, long, short) => {
    expect(formatRelative(at, { now: NOW })).toBe(long);
    expect(formatRelative(at, { now: NOW, short: true })).toBe(short);
  });
});

describe("formatDuration", () => {
  it.each([
    [0, "0:00:00", "0s"],
    [4.21, "0:00:04", "4.2s"],
    [59.97, "0:00:59", "1m 0s"],
    [72, "0:01:12", "1m 12s"],
    [3900, "1:05:00", "1h 5m"],
    [86_400, "1 day, 0:00:00", "24h 0m"],
    [40 * 86_400 + 77_742, "40 days, 21:35:42", "981h 35m"],
  ])("%s seconds", (seconds, long, short) => {
    expect(formatDuration(seconds)).toBe(long);
    expect(formatDuration(seconds, { short: true })).toBe(short);
  });

  it.each([
    null,
    undefined,
    -1,
    Number.NaN,
    Infinity,
  ])("shows a dash for %s", (seconds) => {
    expect(formatDuration(seconds)).toBe(NO_DATE);
  });
});

describe("zoneName", () => {
  it.each([
    ["Asia/Kolkata", "IST"],
    ["America/New_York", "EDT"],
    ["Europe/London", "BST"],
    ["Australia/Sydney", "AEST"],
    ["UTC", "UTC"],
    ["Asia/Singapore", "GMT+8"],
  ])("%s reads %s", (zone, name) => {
    expect(zoneName(new Date(AT), zone)).toBe(name);
  });
});
