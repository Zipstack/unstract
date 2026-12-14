import type { CapabilityDetail } from "@v1/services/capabilities";
import { capabilityFixtures } from "@v1/test/fixtures/capabilities";
import { describe, expect, it } from "vitest";
import { headline, savedMessage, toRows } from "./copy";

const withAdminOnly = (n: number): CapabilityDetail[] =>
  capabilityFixtures.map((row, i) => ({
    ...row,
    setting: i < n ? "admins_only" : "any_member",
  }));

describe("headline", () => {
  it.each([
    [7, "All seven capabilities are admin-only"],
    [6, "Six of seven capabilities are admin-only"],
    [2, "Two of seven capabilities are admin-only"],
    [1, "One of seven capabilities is admin-only"],
    [0, "Every capability is open to any member"],
  ])("%i admin-only: %s", (n, text) => {
    expect(headline(withAdminOnly(n))).toBe(text);
  });

  it("counts past ten in digits", () => {
    const many = Array.from({ length: 12 }, (_, i) => ({
      ...capabilityFixtures[0],
      setting: i < 11 ? "admins_only" : "any_member",
    })) as CapabilityDetail[];
    expect(headline(many)).toBe("11 of 12 capabilities are admin-only");
  });
});

describe("toRows", () => {
  it("puts the design's title on each row, in the design's order, and keeps the backend's description", () => {
    const rows = toRows([...capabilityFixtures].reverse());
    expect(rows.map((r) => r.key)).toEqual(
      capabilityFixtures.map((r) => r.key),
    );
    expect(rows[3]).toMatchObject({
      key: "manage_api_keys",
      title: "Create and rotate API keys",
      description: capabilityFixtures[3].description,
    });
  });

  it("keeps a capability the design does not name, last, in the backend's words", () => {
    const extra = {
      ...capabilityFixtures[0],
      key: "run_exports",
      label: "Run exports",
      description: "Export data.",
    } as unknown as CapabilityDetail;
    const rows = toRows([extra, ...capabilityFixtures]);
    expect(rows.at(-1)).toMatchObject({
      title: "Run exports",
      description: "Export data.",
    });
  });
});

it("savedMessage says who may now use it", () => {
  expect(savedMessage("Create connectors", "admins_only")).toBe(
    "Create connectors is now admin-only",
  );
  expect(savedMessage("Create connectors", "any_member")).toBe(
    "Create connectors is now open to any member",
  );
});
