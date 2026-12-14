import type { AuditChanges } from "@v1/services/audit";
import { auditEventFixtures } from "@v1/test/fixtures/audit";
import { describe, expect, it, vi } from "vitest";
import {
  actorText,
  actorTypeText,
  changeLine,
  changeRows,
  countLine,
  formatWhen,
  rangeStart,
  retentionNote,
  valueText,
} from "./model";

const [roleChanged, keyRotated, removed, defaultChanged] = auditEventFixtures;

describe("rangeStart", () => {
  it("is local midnight of the first day, counting today", () => {
    const now = new Date(2026, 8, 30, 15, 20).getTime();
    expect(rangeStart("30", now)).toBe(
      new Date(2026, 8, 1, 0, 0, 0, 0).toISOString(),
    );
    expect(rangeStart("7", now)).toBe(new Date(2026, 8, 24).toISOString());
  });

  it("counts calendar days across a daylight-saving change", () => {
    // New York moved to daylight time on 8 March 2026.
    vi.stubEnv("TZ", "America/New_York");
    const now = new Date(2026, 3, 1, 0, 30).getTime();
    const start = new Date(rangeStart("30", now) ?? "");
    expect([start.getMonth(), start.getDate(), start.getHours()]).toEqual([
      2, 3, 0,
    ]);
  });

  it("is undefined for the whole retention period or a value that is not a day count", () => {
    expect(rangeStart(undefined, 0)).toBeUndefined();
    expect(rangeStart("", 0)).toBeUndefined();
    expect(rangeStart("0", 0)).toBeUndefined();
    expect(rangeStart("1.5", 0)).toBeUndefined();
  });
});

describe("wording", () => {
  it("counts events in the chosen range, singular for one", () => {
    expect(countLine(7, "30")).toBe("7 events in the last 30 days");
    expect(countLine(1, "7")).toBe("1 event in the last 7 days");
    expect(countLine(1200, undefined)).toBe("1,200 events");
  });

  it("states the retention", () => {
    expect(retentionNote(365)).toBe(
      "Events are kept for 365 days, then deleted.",
    );
    expect(retentionNote(1)).toBe("Events are kept for 1 day, then deleted.");
  });

  it("formats when as day, month and 24-hour time", () => {
    expect(formatWhen(new Date(2026, 8, 15, 11, 42).toISOString())).toBe(
      "15 Sep, 11:42",
    );
  });
});

describe("actor", () => {
  it("is the e-mail, the key's name, or System", () => {
    expect(actorText(roleChanged.actor)).toBe("tanushree@zipstack.com");
    expect(actorText(keyRotated.actor)).toBe("ci-deploy");
    expect(actorText(defaultChanged.actor)).toBe("System");
    expect(actorText({ ...keyRotated.actor, key_name: "", name: "" })).toBe(
      "service-account@zipstack.com",
    );
    expect(actorText({ ...roleChanged.actor, email: "" })).toBe("System");
  });

  it("names its type", () => {
    expect(actorTypeText(roleChanged.actor)).toBe("Person");
    expect(actorTypeText(keyRotated.actor)).toBe("API key");
    expect(actorTypeText(defaultChanged.actor)).toBe("System");
  });
});

describe("changes", () => {
  it("lists each field with the sides the event carries", () => {
    expect(changeRows(defaultChanged.changes)).toEqual([
      { field: "llm", before: "Sonnet 5 bedrock", after: "gpt 5.6_openai" },
      { field: "tags", before: undefined, after: '["a","b"]' },
    ]);
    expect(changeRows(removed.changes)).toEqual([
      { field: "role", before: "unstract_user", after: undefined },
    ]);
    expect(changeRows({})).toEqual([]);
  });

  it("writes a missing value as none", () => {
    expect(valueText(null)).toBe("none");
    expect(valueText("")).toBe("none");
    expect(valueText(3)).toBe("3");
  });

  it("prefers the server's summary, else one field's before → after", () => {
    expect(changeLine(roleChanged)).toBe("unstract_user → unstract_admin");
    expect(changeLine({ ...roleChanged, summary: "user → admin" })).toBe(
      "user → admin",
    );
    const one = (changes: AuditChanges) =>
      changeLine({ ...removed, summary: "", changes });
    expect(one({ before: { a: "x" }, after: { a: "y" } })).toBe("x → y");
    expect(one({ after: { a: "y" } })).toBe("y");
    expect(one({ before: { a: "x" } })).toBe("was x");
    expect(changeLine(defaultChanged)).toBe("");
    expect(changeLine(keyRotated)).toBe("");
  });
});
