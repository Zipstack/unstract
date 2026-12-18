import {
  sampleWorkbook,
  withEntryText,
  workbookBytes,
} from "@v1/test/fixtures/spreadsheets";
import { describe, expect, it } from "vitest";
import { utils, type WorkBook } from "xlsx";
import {
  cellText,
  failureOf,
  parseSheet,
  parseWorkbook,
  readBlock,
  summarise,
} from "./parseWorkbook";

function bookWith(sheet: ReturnType<typeof utils.aoa_to_sheet>): WorkBook {
  const book = utils.book_new();
  utils.book_append_sheet(book, sheet, "S");
  return book;
}

describe("parseWorkbook", () => {
  it.each([
    "xlsx",
    "xlsm",
    "xls",
  ] as const)("shows %s cells as Excel formats them", (format) => {
    const parsed = parseWorkbook(workbookBytes(sampleWorkbook(), format));
    const [data, empty] = parsed.sheets;
    expect(data.meta).toMatchObject({
      name: "Data",
      kind: "grid",
      hidden: false,
      rowCount: 27,
      columnCount: 4,
      totalRows: 27,
      truncated: false,
      merges: [{ top: 0, left: 0, bottom: 0, right: 1 }],
    });
    expect(data.meta.columnWidths[0]).toBe(125);
    expect(
      readBlock(data, { rowStart: 0, rowEnd: 2, columnStart: 0, columnEnd: 4 }),
    ).toEqual([
      ["Name", "Pct", "Amt", "Date"],
      ["r0", "15.3%", "$1,234.50", "2023-03-15"],
    ]);
    expect(empty.meta).toMatchObject({
      name: "Empty",
      kind: "grid",
      rowCount: expect.any(Number),
    });
    expect(empty.meta.rowCount).toBeLessThanOrEqual(1);
  });

  it("reads ods", () => {
    const [data] = parseWorkbook(workbookBytes(sampleWorkbook(), "ods")).sheets;
    expect(data.meta.rowCount).toBe(27);
    expect(
      readBlock(data, { rowStart: 1, rowEnd: 2, columnStart: 0, columnEnd: 1 }),
    ).toEqual([["r0"]]);
  });

  it("cuts a long sheet short and says so", () => {
    const parsed = parseWorkbook(
      workbookBytes(sampleWorkbook(100), "xlsx"),
      10,
    );
    expect(parsed.sheets[0].meta).toMatchObject({
      rowCount: 10,
      totalRows: 102,
      truncated: true,
    });
    expect(summarise(parsed).sheets.map((sheet) => sheet.name)).toEqual([
      "Data",
      "Empty",
    ]);
  });

  it.each([
    "xlsx",
    "xls",
    "ods",
  ] as const)("cuts short a sparse %s whose later rows sit past the limit", (format) => {
    const sheet = utils.aoa_to_sheet([["first"]]);
    utils.sheet_add_aoa(sheet, [["far"]], { origin: "A20001" });
    const bytes = workbookBytes(bookWith(sheet), format);
    const [parsed] = parseWorkbook(bytes, 10_000).sheets;
    expect(parsed.meta).toMatchObject({ totalRows: 20_001, truncated: true });

    const all = parseSheet(bytes, 0, 500_000);
    expect(all.meta).toMatchObject({ rowCount: 20_001, truncated: false });
    expect(
      readBlock(all, {
        rowStart: 20_000,
        rowEnd: 20_001,
        columnStart: 0,
        columnEnd: 1,
      }),
    ).toEqual([["far"]]);
  });

  it("reads one sheet again with a higher limit", () => {
    const bytes = workbookBytes(sampleWorkbook(100), "xlsx");
    const sheet = parseSheet(bytes, 0, 1000);
    expect(sheet.meta).toMatchObject({
      name: "Data",
      rowCount: 102,
      truncated: false,
    });
    expect(parseSheet(bytes, 1, 1000).meta.name).toBe("Empty");
  });

  it("clamps a range past Excel's size and clips merges to the sheet", () => {
    const sheet = utils.aoa_to_sheet([["a", "b"]], { dense: true });
    sheet["!merges"] = [{ s: { r: 0, c: 0 }, e: { r: 0, c: 1 } }];
    const crafted = withEntryText(
      workbookBytes(bookWith(sheet), "xlsx"),
      "xl/worksheets/sheet1.xml",
      (xml) =>
        xml
          .replace(
            /<dimension ref="[^"]*"\/>/,
            '<dimension ref="A1:ZZZZZ99999999"/>',
          )
          .replace(
            /<mergeCells[\s\S]*<\/mergeCells>/,
            '<mergeCells count="3"><mergeCell ref="A1:ZZZZ99999999"/>' +
              '<mergeCell ref="F6:F6"/><mergeCell ref="B2:C4"/></mergeCells>',
          ),
    );
    const [parsed] = parseWorkbook(crafted).sheets;
    // The claim does not inflate the grid. Past the row limit it is the only
    // trace of sparse rows, so "Load all rows" is offered.
    expect(parsed.meta).toMatchObject({
      rowCount: 1,
      columnCount: 2,
      totalRows: 1_048_576,
      truncated: true,
    });
    // Within the limit, a claim never marks a sheet as cut short.
    const [small] = parseWorkbook(
      withEntryText(
        workbookBytes(bookWith(utils.aoa_to_sheet([["a"]])), "xlsx"),
        "xl/worksheets/sheet1.xml",
        (xml) =>
          xml.replace(
            /<dimension ref="[^"]*"\/>/,
            '<dimension ref="A1:A500"/>',
          ),
      ),
    ).sheets;
    expect(small.meta.truncated).toBe(false);
    expect(parsed.meta.merges).toEqual([
      { top: 0, left: 0, bottom: 0, right: 1 },
    ]);
  });

  it("caps column widths and row heights a file claims", () => {
    const sheet = utils.aoa_to_sheet([["a", "b", "c"], ["d"]], { dense: true });
    sheet["!cols"] = [{ wpx: 99_999 }, { wpx: 50, hidden: true }, { wpx: 0 }];
    sheet["!rows"] = [{ hpx: 99_999 }];
    const [parsed] = parseWorkbook(
      workbookBytes(bookWith(sheet), "xlsx"),
    ).sheets;
    expect(parsed.meta.columnWidths).toEqual({ 0: 2000 });
    expect(parsed.meta.rowHeights).toEqual({ 0: 1000 });
  });

  it("marks hidden sheets", () => {
    const book = sampleWorkbook();
    book.Workbook = { Sheets: [{ Hidden: 0 }, { Hidden: 1 }] };
    const parsed = parseWorkbook(workbookBytes(book, "xlsx"));
    expect(parsed.sheets.map((sheet) => sheet.meta.hidden)).toEqual([
      false,
      true,
    ]);
  });
});

describe("readBlock", () => {
  const [sheet] = parseWorkbook(
    workbookBytes(sampleWorkbook(3), "xlsx"),
  ).sheets;

  it("clips the window to the sheet", () => {
    const block = readBlock(sheet, {
      rowStart: -5,
      rowEnd: 999,
      columnStart: 3,
      columnEnd: 999,
    });
    expect(block).toHaveLength(sheet.meta.rowCount);
    expect(block.every((row) => row.length === 1)).toBe(true);
  });

  it("returns nothing for an empty or inverted window", () => {
    expect(
      readBlock(sheet, {
        rowStart: 2,
        rowEnd: 1,
        columnStart: 0,
        columnEnd: 4,
      }),
    ).toEqual([]);
    expect(
      readBlock(sheet, {
        rowStart: 0,
        rowEnd: 1,
        columnStart: 3,
        columnEnd: 2,
      }),
    ).toEqual([[]]);
  });

  it("refuses a block past the cell budget", () => {
    const wide = utils.aoa_to_sheet([["a"]]);
    utils.sheet_add_aoa(wide, [["z"]], { origin: "Z5000" });
    const [big] = parseWorkbook(workbookBytes(bookWith(wide), "xlsx")).sheets;
    const whole = {
      rowStart: 0,
      rowEnd: big.meta.rowCount,
      columnStart: 0,
      columnEnd: big.meta.columnCount,
    };
    expect(big.meta.rowCount * big.meta.columnCount).toBeGreaterThan(50_000);
    expect(() => readBlock(big, whole)).toThrow(RangeError);
    expect(
      readBlock(big, { ...whole, rowEnd: 100, columnEnd: 26 }),
    ).toHaveLength(100);
  });

  it("cuts a long cell's text", () => {
    const [long] = parseWorkbook(
      workbookBytes(
        bookWith(utils.aoa_to_sheet([["x".repeat(5_000)]])),
        "xlsx",
      ),
    ).sheets;
    const [[text]] = readBlock(long, {
      rowStart: 0,
      rowEnd: 1,
      columnStart: 0,
      columnEnd: 1,
    });
    expect(text).toBe("x".repeat(1_000));
  });

  it("shows a boolean as Excel does", () => {
    const last = sheet.meta.rowCount - 1;
    expect(
      readBlock(sheet, {
        rowStart: last,
        rowEnd: last + 1,
        columnStart: 0,
        columnEnd: 2,
      }),
    ).toEqual([["flag", "TRUE"]]);
  });
});

describe("cellText", () => {
  it("prefers the formatted text and falls back to the value", () => {
    expect(cellText(undefined)).toBe("");
    expect(cellText({ t: "n", v: 0.5, w: "50%" })).toBe("50%");
    expect(cellText({ t: "n", v: 2 })).toBe("2");
    expect(cellText({ t: "b", v: false })).toBe("FALSE");
    expect(cellText({ t: "z" })).toBe("");
    expect(cellText({ t: "d", v: new Date("2024-01-02T00:00:00Z") })).toBe(
      "2024-01-02T00:00:00.000Z",
    );
    expect(cellText({ t: "s", v: "<b>bold</b>", h: "<b>bold</b>" })).toBe(
      "<b>bold</b>",
    );
  });
});

describe("failureOf", () => {
  it("maps SheetJS errors without showing their text", () => {
    expect(failureOf(new Error("File is password-protected"))).toEqual({
      kind: "encrypted",
    });
    expect(failureOf(new Error("Encryption scheme unsupported"))).toEqual({
      kind: "encrypted",
    });
    expect(failureOf(new Error("Unsupported file 123"))).toEqual({
      kind: "unsupported",
    });
    expect(failureOf("Bad compressed size")).toEqual({
      kind: "failed",
      message: "This file could not be read.",
    });
  });
});
