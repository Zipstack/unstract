import {
  cyrillicBiff5,
  encryptedXlsxBytes,
  sampleWorkbook,
  withEntryText,
  workbookBytes,
} from "@v1/test/fixtures/spreadsheets";
import { describe, expect, it } from "vitest";
import { set_cptable, utils } from "xlsx";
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

  it("keeps the rows on screen when the rest of a sheet cannot be read", async () => {
    const sheet = utils.aoa_to_sheet(
      Array.from({ length: 10_501 }, (_, r) => [`r${r}`]),
    );
    const book = utils.book_new();
    utils.book_append_sheet(book, sheet, "S");
    // A cell past the first read points at a shared string that is missing.
    const bytes = withEntryText(
      workbookBytes(book, "xlsx"),
      "xl/worksheets/sheet1.xml",
      (xml) =>
        xml.replace(
          /<c r="A10200"[^>]*>[\s\S]*?<\/c>/,
          '<c r="A10200" t="s"><v>999999</v></c>',
        ),
    );
    const host = createSpreadsheetHost();
    await host.handle({
      id: 1,
      type: "open",
      bytes: buffer(bytes),
      format: "xlsx",
    });
    expect(await host.handle({ id: 2, type: "loadAll", sheet: 0 })).toEqual({
      id: 2,
      ok: false,
      failure: {
        kind: "failed",
        message: "The rest of this sheet could not be read.",
      },
    });
    expect(
      await host.handle({
        id: 3,
        type: "rows",
        sheet: 0,
        rowStart: 9_999,
        rowEnd: 10_000,
        columnStart: 0,
        columnEnd: 1,
      }),
    ).toMatchObject({ ok: true, rows: [["r9999"]] });
  });

  it.each([
    "xls",
    "ods",
  ] as const)("keeps the other sheets a %s Load all read too", async (format) => {
    const book = utils.book_new();
    for (const name of ["A", "B"]) {
      utils.book_append_sheet(
        book,
        utils.aoa_to_sheet(
          Array.from({ length: 10_050 }, (_, r) => [`${name}${r}`]),
        ),
        name,
      );
    }
    const host = createSpreadsheetHost();
    await host.handle({
      id: 1,
      type: "open",
      bytes: buffer(workbookBytes(book, format)),
      format,
    });
    await host.handle({ id: 2, type: "loadAll", sheet: 0 });
    expect(
      await host.handle({
        id: 3,
        type: "rows",
        sheet: 1,
        rowStart: 10_049,
        rowEnd: 10_050,
        columnStart: 0,
        columnEnd: 1,
      }),
    ).toMatchObject({ ok: true, rows: [["B10049"]] });
    expect(
      await host.handle({ id: 4, type: "loadAll", sheet: 1 }),
    ).toMatchObject({
      ok: true,
      sheet: { name: "B", rowCount: 10_050, truncated: false },
    });
  });

  it("reads the text of an Excel 95 file in its own code page", async () => {
    // Undo any tables an earlier read left behind; the host loads its own.
    set_cptable({});
    const host = createSpreadsheetHost();
    await host.handle({
      id: 1,
      type: "open",
      bytes: buffer(cyrillicBiff5()),
      format: "xls",
    });
    expect(
      await host.handle({
        id: 2,
        type: "rows",
        sheet: 0,
        rowStart: 0,
        rowEnd: 1,
        columnStart: 0,
        columnEnd: 1,
      }),
    ).toMatchObject({ ok: true, rows: [["Привет"]] });
  });

  it("settles a sheet whose Load all reads no more rows than it had", async () => {
    // Two rows that claim 200,000: past the first read, within Load all.
    const bytes = withEntryText(
      workbookBytes(sampleWorkbook(1), "xlsx"),
      "xl/worksheets/sheet1.xml",
      (xml) =>
        xml.replace(
          /<dimension ref="[^"]*"\/>/,
          '<dimension ref="A1:D200000"/>',
        ),
    );
    const host = createSpreadsheetHost();
    const open = await host.handle({
      id: 1,
      type: "open",
      bytes: buffer(bytes),
      format: "xlsx",
    });
    expect(open).toMatchObject({
      ok: true,
      info: { sheets: [{ rowCount: 3, truncated: true, loadable: true }, {}] },
    });
    expect(
      await host.handle({ id: 2, type: "loadAll", sheet: 0 }),
    ).toMatchObject({
      ok: true,
      sheet: { rowCount: 3, truncated: false, loadable: false },
    });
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
