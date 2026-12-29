import { sampleWorkbook, workbookBytes } from "@v1/test/fixtures/spreadsheets";
import { describe, expect, it, vi } from "vitest";
import { createSpreadsheetHost } from "./host";

vi.mock("./parseWorkbook", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./parseWorkbook")>()),
  loadCodePages: () =>
    Promise.reject(
      new TypeError("Failed to fetch dynamically imported module"),
    ),
}));

describe("createSpreadsheetHost without its code page tables", () => {
  it("says the viewer stopped, not that the file is unreadable", async () => {
    const host = createSpreadsheetHost();
    const reply = await host.handle({
      id: 1,
      type: "open",
      bytes: workbookBytes(sampleWorkbook(), "xls").slice().buffer,
      format: "xls",
    });
    expect(reply).toEqual({ id: 1, ok: false, failure: { kind: "stopped" } });
  });
});
