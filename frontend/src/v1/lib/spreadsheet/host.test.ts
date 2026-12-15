import {
  encryptedXlsxBytes,
  sampleWorkbook,
  workbookBytes,
} from "@v1/test/fixtures/spreadsheets";
import { describe, expect, it } from "vitest";
import { createSpreadsheetHost } from "./host";
import type { SpreadsheetFormat } from "./types";

function buffer(bytes: Uint8Array): ArrayBuffer {
  return bytes.slice().buffer;
}

async function opened(format: SpreadsheetFormat = "xlsx", rows = 25) {
  const host = createSpreadsheetHost();
  const reply = await host.handle({
    id: 1,
    type: "open",
    bytes: buffer(workbookBytes(sampleWorkbook(rows), format)),
    format,
  });
  return { host, reply };
}

describe("createSpreadsheetHost", () => {
  it("opens a workbook and serves blocks of it", async () => {
    const { host, reply } = await opened();
    expect(reply).toMatchObject({ id: 1, ok: true, type: "open" });
    if (!reply.ok || reply.type !== "open") {
      throw new Error("not opened");
    }
    expect(reply.info.sheets.map((sheet) => sheet.name)).toEqual([
      "Data",
      "Empty",
    ]);
    expect(
      await host.handle({
        id: 2,
        type: "rows",
        sheet: 0,
        rowStart: 1,
        rowEnd: 2,
        columnStart: 1,
        columnEnd: 3,
      }),
    ).toEqual({
      id: 2,
      ok: true,
      type: "rows",
      rows: [["15.3%", "$1,234.50"]],
    });
  });

  it("refuses a file that fails the preflight", async () => {
    const host = createSpreadsheetHost();
    expect(
      await host.handle({
        id: 7,
        type: "open",
        bytes: buffer(new TextEncoder().encode("a,b")),
        format: "xlsx",
      }),
    ).toEqual({ id: 7, ok: false, failure: { kind: "unsupported" } });
  });

  it("reports a password-protected file", async () => {
    const host = createSpreadsheetHost();
    expect(
      await host.handle({
        id: 3,
        type: "open",
        bytes: buffer(encryptedXlsxBytes()),
        format: "xlsx",
      }),
    ).toEqual({ id: 3, ok: false, failure: { kind: "encrypted" } });
  });

  it("loads all of a cut-short sheet", async () => {
    const { host } = await opened("xlsx", 10_050);
    const before = await host.handle({ id: 2, type: "loadAll", sheet: 1 });
    expect(before).toMatchObject({
      ok: true,
      sheet: { name: "Empty", truncated: false },
    });
    const reply = await host.handle({ id: 3, type: "loadAll", sheet: 0 });
    expect(reply).toMatchObject({
      ok: true,
      type: "loadAll",
      sheet: { name: "Data", rowCount: 10_052, truncated: false },
    });
    expect(
      await host.handle({
        id: 4,
        type: "rows",
        sheet: 0,
        rowStart: 10_051,
        rowEnd: 10_052,
        columnStart: 0,
        columnEnd: 1,
      }),
    ).toMatchObject({ ok: true, rows: [["flag"]] });
  });

  it("answers a request for a sheet that does not exist", async () => {
    const { host } = await opened();
    const missing = {
      ok: false,
      failure: { kind: "failed", message: "No such sheet." },
    };
    expect(
      await host.handle({
        id: 5,
        type: "rows",
        sheet: 9,
        rowStart: 0,
        rowEnd: 1,
        columnStart: 0,
        columnEnd: 1,
      }),
    ).toMatchObject(missing);
    expect(
      await host.handle({ id: 6, type: "loadAll", sheet: 9 }),
    ).toMatchObject(missing);
    const fresh = createSpreadsheetHost();
    expect(
      await fresh.handle({ id: 8, type: "loadAll", sheet: 0 }),
    ).toMatchObject(missing);
  });
});
