import {
  LIBREOFFICE_REPEATED_TABLE,
  odsDocument,
  odsWithContent,
  sampleWorkbook,
  withEntryText,
  workbookBytes,
} from "@v1/test/fixtures/spreadsheets";
import { describe, expect, it } from "vitest";
import { utils, type WorkBook } from "xlsx";
import { MAX_BLOCK_TEXT, MAX_GRID_PX, MAX_SHEETS } from "./limits";
import {
  cellText,
  failureOf,
  type ParsedSheet,
  parseSheets,
  parseWorkbook,
  readBlock,
  summarise,
} from "./parseWorkbook";

function sheetAt(
  sheets: ReturnType<typeof parseSheets>,
  index: number,
): ParsedSheet {
  const sheet = sheets.get(index);
  if (!sheet) {
    throw new Error(`no sheet ${index}`);
  }
  return sheet;
}

/** An xlsx of `rows` rows whose `<dimension>` is replaced, or dropped. */
function claimingXlsx(rows: number, claim: string | null): Uint8Array {
  return withEntryText(
    workbookBytes(
      bookWith(
        utils.aoa_to_sheet(Array.from({ length: rows }, (_, r) => [r, "x"])),
      ),
      "xlsx",
    ),
    "xl/worksheets/sheet1.xml",
    (xml) =>
      xml.replace(
        /<dimension ref="[^"]*"\/>/,
        claim === null ? "" : `<dimension ref="${claim}"/>`,
      ),
  );
}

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
    expect(parsed.meta).toMatchObject({
      rowCount: 1,
      totalRows: null,
      truncated: true,
    });

    const all = sheetAt(parseSheets(bytes, 0, 500_000), 0);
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

  it("says a sheet that fills the limit may have more, when it states no size", () => {
    // openpyxl's write-only mode writes no <dimension>.
    const bytes = claimingXlsx(20_000, null);
    const [open] = parseWorkbook(bytes, 10_000).sheets;
    expect(open.meta).toMatchObject({
      rowCount: 10_000,
      totalRows: null,
      truncated: true,
    });
    expect(sheetAt(parseSheets(bytes, 0, 500_000), 0).meta).toMatchObject({
      rowCount: 20_000,
      totalRows: 20_000,
      truncated: false,
    });
  });

  it.each([
    ["A1:B200000", 5],
    ["A1:B200000", 20_000],
  ])("settles a claim of %s over %i rows once all rows are read", (claim, rows) => {
    const bytes = claimingXlsx(rows, claim);
    const [open] = parseWorkbook(bytes, 10_000).sheets;
    expect(open.meta).toMatchObject({
      rowCount: Math.min(rows, 10_000),
      // The claim is the total only beside a full read, where it is plausible.
      totalRows: rows > 10_000 ? 200_000 : null,
      truncated: true,
      loadable: true,
    });
    expect(sheetAt(parseSheets(bytes, 0, 500_000), 0).meta).toMatchObject({
      rowCount: rows,
      totalRows: rows,
      truncated: false,
      loadable: false,
    });
  });

  it.each([
    ["A1:B1048576", 5],
    ["A1:B1048576", 20_000],
  ])("keeps a claim of %s over %i rows unsettled, as no read reaches it", (claim, rows) => {
    const bytes = claimingXlsx(rows, claim);
    expect(sheetAt(parseSheets(bytes, 0, 500_000), 0).meta).toMatchObject({
      rowCount: rows,
      totalRows: null,
      truncated: true,
      loadable: false,
    });
  });

  it("keeps cells past the Load all limit from looking absent", () => {
    const sheet = utils.aoa_to_sheet([["first"]]);
    utils.sheet_add_aoa(sheet, [["far"]], { origin: "A600001" });
    const bytes = workbookBytes(bookWith(sheet), "xlsx");
    expect(parseWorkbook(bytes, 10_000).sheets[0].meta).toMatchObject({
      rowCount: 1,
      truncated: true,
      loadable: true,
    });
    expect(sheetAt(parseSheets(bytes, 0, 500_000), 0).meta).toMatchObject({
      rowCount: 1,
      totalRows: null,
      truncated: true,
      loadable: false,
    });
  });

  it("can load all of a sheet only after its first read", () => {
    const bytes = claimingXlsx(20_000, null);
    expect(parseWorkbook(bytes, 10_000).sheets[0].meta.loadable).toBe(true);
    const all = sheetAt(parseSheets(bytes, 0, 500_000), 0).meta;
    expect(all).toMatchObject({ rowCount: 20_000, loadable: false });
  });

  it("shows every column LibreOffice wrote as one repeated cell", () => {
    const ods = odsWithContent(odsDocument(LIBREOFFICE_REPEATED_TABLE));
    const [sheet] = parseWorkbook(ods).sheets;
    expect(sheet.meta).toMatchObject({
      rowCount: 2,
      columnCount: 3,
      truncated: false,
    });
    expect(
      readBlock(sheet, {
        rowStart: 0,
        rowEnd: 2,
        columnStart: 0,
        columnEnd: 3,
      }),
    ).toEqual([
      ["1", "1", "1"],
      ["2", "2", "2"],
    ]);
  });

  it("shows the cells an xlsx holds past its stated dimension", () => {
    const rows = Array.from({ length: 100 }, (_, r) =>
      Array.from({ length: 5 }, (_, c) => r * 5 + c),
    );
    const xlsx = withEntryText(
      workbookBytes(bookWith(utils.aoa_to_sheet(rows)), "xlsx"),
      "xl/worksheets/sheet1.xml",
      (xml) =>
        xml.replace(/<dimension ref="[^"]*"\/>/, '<dimension ref="A1:B2"/>'),
    );
    const [sheet] = parseWorkbook(xlsx).sheets;
    expect(sheet.meta).toMatchObject({
      rowCount: 100,
      columnCount: 5,
      totalRows: 100,
      truncated: false,
    });
    expect(
      readBlock(sheet, {
        rowStart: 99,
        rowEnd: 100,
        columnStart: 4,
        columnEnd: 5,
      }),
    ).toEqual([["499"]]);
  });

  it.each([
    ["across columns", [["Title"]], "A1:D1", 1, 4, { bottom: 0, right: 3 }],
    ["down rows", [["Label"]], "A1:A3", 3, 1, { bottom: 2, right: 0 }],
  ] as const)("keeps a merge %s whose covered cells are empty", (_, rows, ref, rowCount, columnCount, corner) => {
    const sheet = utils.aoa_to_sheet(rows.map((row) => [...row]));
    sheet["!merges"] = [utils.decode_range(ref)];
    const [parsed] = parseWorkbook(
      workbookBytes(bookWith(sheet), "xlsx"),
    ).sheets;
    expect(parsed.meta).toMatchObject({ rowCount, columnCount });
    expect(parsed.meta.merges).toEqual([{ top: 0, left: 0, ...corner }]);
  });

  it("builds no cell for an ods's empty or covered repeats", () => {
    const ods = odsWithContent(
      odsDocument(
        '<table:table table:name="S"><table:table-row><table:table-cell><text:p>a</text:p></table:table-cell><table:covered-table-cell table:number-columns-repeated="1000000"/><table:table-cell table:number-columns-repeated="1000000"></table:table-cell></table:table-row></table:table>',
      ),
    );
    const [sheet] = parseWorkbook(ods).sheets;
    const built = sheet.cells.reduce(
      (count, row) =>
        count + (row ?? []).filter((cell) => cell !== undefined).length,
      0,
    );
    expect(built).toBe(1);
  });

  it("sizes a sheet by its cells, not by a claim within the limit", () => {
    const [sheet] = parseWorkbook(claimingXlsx(5, "A1:B5000")).sheets;
    expect(sheet.meta).toMatchObject({
      rowCount: 5,
      totalRows: 5,
      truncated: false,
    });
  });

  it.each([
    ["xlsx", [1]],
    ["xls", [0, 1]],
    ["ods", [0, 1]],
  ] as const)("returns every sheet a %s read parsed", (format, positions) => {
    const bytes = workbookBytes(sampleWorkbook(), format);
    expect([...parseSheets(bytes, 1, 1000).keys()]).toEqual(positions);
  });

  it("reads one sheet again with a higher limit", () => {
    const bytes = workbookBytes(sampleWorkbook(100), "xlsx");
    const sheet = sheetAt(parseSheets(bytes, 0, 1000), 0);
    expect(sheet.meta).toMatchObject({
      name: "Data",
      rowCount: 102,
      truncated: false,
    });
    expect(sheetAt(parseSheets(bytes, 1, 1000), 1).meta.name).toBe("Empty");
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
    // The claim does not inflate the grid, and is no total: past the row
    // limit it may be sparse rows or a lie, so "Load all rows" settles it.
    expect(parsed.meta).toMatchObject({
      rowCount: 1,
      columnCount: 2,
      totalRows: null,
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

  it("clamps a sheet wider than Excel to Excel's columns", () => {
    // A cell written past column XFD, the last Excel has.
    const bytes = withEntryText(
      workbookBytes(bookWith(utils.aoa_to_sheet([["a"]])), "xlsx"),
      "xl/worksheets/sheet1.xml",
      (xml) =>
        xml
          .replace(/<dimension ref="[^"]*"\/>/, "")
          .replace(
            /<\/row>/,
            '<c r="ZZZ1" t="inlineStr"><is><t>far</t></is></c></row>',
          ),
    );
    expect(parseWorkbook(bytes).sheets[0].meta.columnCount).toBe(16_384);
  });

  it("keeps at most MAX_MERGES merged ranges", () => {
    const merges = Array.from(
      { length: 10_001 },
      (_, r) => `<mergeCell ref="A${r + 1}:B${r + 1}"/>`,
    ).join("");
    const bytes = withEntryText(
      workbookBytes(
        bookWith(
          utils.aoa_to_sheet(Array.from({ length: 10_001 }, () => ["a", "b"])),
        ),
        "xlsx",
      ),
      "xl/worksheets/sheet1.xml",
      (xml) =>
        xml.replace(
          "</sheetData>",
          `</sheetData><mergeCells count="10001">${merges}</mergeCells>`,
        ),
    );
    const [sheet] = parseWorkbook(bytes, 20_000).sheets;
    expect(sheet.meta.merges).toHaveLength(10_000);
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

  it("raises column widths and row heights a file claims below the floor", () => {
    const sheet = utils.aoa_to_sheet([["a", "b"], ["c"], ["d"], ["e"]], {
      dense: true,
    });
    sheet["!cols"] = [{ wpx: 1 }, { wpx: 3 }];
    sheet["!rows"] = [{ hpx: 0.25 }, { hpx: 0.75 }, { hpx: 1 }, { hpx: 30 }];
    const [parsed] = parseWorkbook(
      workbookBytes(bookWith(sheet), "xlsx"),
    ).sheets;
    expect(parsed.meta.columnWidths).toEqual({ 0: 16, 1: 16 });
    expect(parsed.meta.rowHeights).toEqual({ 0: 16, 1: 16, 2: 16, 3: 30 });
  });

  it("leaves out the rows past the height a browser can scroll", () => {
    const rows = MAX_GRID_PX / 1000 + 5_000;
    const sheet = utils.aoa_to_sheet(
      Array.from({ length: rows }, (_, r) => [r]),
      { dense: true },
    );
    sheet["!rows"] = Array.from({ length: rows }, () => ({ hpx: 1000 }));
    const [parsed] = parseWorkbook(
      workbookBytes(bookWith(sheet), "xlsx"),
      rows + 1,
    ).sheets;
    expect(parsed.meta).toMatchObject({
      rowCount: MAX_GRID_PX / 1000,
      totalRows: rows,
      truncated: true,
      loadable: false,
      sizeLimited: true,
    });
  });

  it("leaves out the columns past the width a browser can scroll", () => {
    const columns = MAX_GRID_PX / 2000 + 500;
    const sheet = utils.aoa_to_sheet(
      [Array.from({ length: columns }, (_, c) => c)],
      { dense: true },
    );
    sheet["!cols"] = Array.from({ length: columns }, () => ({ wpx: 2000 }));
    const [parsed] = parseWorkbook(
      workbookBytes(bookWith(sheet), "xlsx"),
    ).sheets;
    expect(parsed.meta).toMatchObject({
      columnCount: MAX_GRID_PX / 2000,
      truncated: false,
      sizeLimited: true,
    });
  });

  it("keeps at most MAX_SHEETS sheets and counts the rest", () => {
    const book = utils.book_new();
    for (let i = 0; i < MAX_SHEETS + 3; i += 1) {
      utils.book_append_sheet(book, utils.aoa_to_sheet([[i]]), `S${i}`);
    }
    const parsed = parseWorkbook(workbookBytes(book, "xlsx"));
    expect(parsed.sheets).toHaveLength(MAX_SHEETS);
    expect(summarise(parsed).omittedSheets).toBe(3);
  }, 30_000);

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

  it("shares a block's text budget among its cells", () => {
    const long = "y".repeat(1_000);
    const [dense] = parseWorkbook(
      workbookBytes(
        bookWith(
          utils.aoa_to_sheet(
            Array.from({ length: 100 }, () =>
              Array.from({ length: 50 }, () => long),
            ),
          ),
        ),
        "xlsx",
      ),
      100,
    ).sheets;
    const block = readBlock(dense, {
      rowStart: 0,
      rowEnd: 100,
      columnStart: 0,
      columnEnd: 50,
    });
    const total = block.flat().reduce((sum, text) => sum + text.length, 0);
    expect(total).toBeLessThanOrEqual(MAX_BLOCK_TEXT);
    expect(block[99][49]).toBe(long.slice(0, MAX_BLOCK_TEXT / 5_000));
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
