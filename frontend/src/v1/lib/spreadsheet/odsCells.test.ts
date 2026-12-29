import { describe, expect, it } from "vitest";
import { CFB, read } from "xlsx";
import { MAX_REPEATED_CELLS } from "./limits";
import { odsText, repeatedCells } from "./odsCells";

describe("repeatedCells", () => {
  const sheet = (rows: string) =>
    `<table:table table:name="S">${rows}</table:table>`;
  const cell = (columns: number, text = true) =>
    `<table:table-cell table:number-columns-repeated="${columns}">` +
    `${text ? "<text:p>x</text:p>" : ""}</table:table-cell>`;
  const row = (repeat: number, cells: string) =>
    `<table:table-row table:number-rows-repeated="${repeat}">${cells}</table:table-row>`;

  it("counts cells with text that repeats add, across rows and columns", () => {
    expect(repeatedCells(sheet(row(1, cell(1))), 100)).toBe(0);
    expect(repeatedCells(sheet(row(10, cell(5))), 100)).toBe(49);
    expect(repeatedCells(sheet(row(2, cell(3)) + row(4, cell(1))), 100)).toBe(
      5 + 3,
    );
  });

  it("does not count the empty padding LibreOffice writes", () => {
    const padding =
      row(
        1_048_000,
        '<table:table-cell table:number-columns-repeated="1024"/>',
      ) + row(5, cell(1000, false));
    expect(repeatedCells(sheet(padding), MAX_REPEATED_CELLS)).toBe(0);
  });

  it("ignores rows past the Load all limit, which SheetJS never fills", () => {
    const far = row(600_000, "<table:table-cell/>") + row(1000, cell(1000));
    expect(repeatedCells(sheet(far), MAX_REPEATED_CELLS)).toBe(0);
  });

  it("starts each sheet at row 0 and stops once past the limit", () => {
    const tall = row(600_000, "<table:table-cell/>");
    // Each cell adds 19,999; counting stops at the first past the limit.
    const counted = repeatedCells(
      sheet(tall) + sheet(row(1000, cell(20).repeat(50))),
      10_000,
    );
    expect(counted).toBe(19_999);
  });
});

/** An ods holding `content`, as bytes a zip would carry. */
function odsWith(content: Uint8Array): Uint8Array {
  const zip = CFB.utils.cfb_new();
  CFB.utils.cfb_add(
    zip,
    "mimetype",
    "application/vnd.oasis.opendocument.spreadsheet",
  );
  CFB.utils.cfb_add(zip, "META-INF/manifest.xml", "<manifest:manifest/>");
  CFB.utils.cfb_add(zip, "styles.xml", "<office:document-styles/>");
  CFB.utils.cfb_add(zip, "content.xml", content);
  return new Uint8Array(CFB.write(zip, { fileType: "zip", type: "array" }));
}

/** Cells SheetJS builds from an ods's content.xml. */
function cellsBuilt(content: Uint8Array): number {
  const book = read(odsWith(content), { type: "array", dense: true });
  let count = 0;
  for (const name of book.SheetNames) {
    for (const row of book.Sheets[name]["!data"] ?? []) {
      for (const cell of row ?? []) {
        if (cell !== undefined) {
          count += 1;
        }
      }
    }
  }
  return count;
}

const utf8 = (text: string) => new TextEncoder().encode(text);
const document = (body: string) =>
  `<office:document-content><office:body><office:spreadsheet><table:table table:name="S">${body}</table:table></office:spreadsheet></office:body></office:document-content>`;
const filled = "<text:p>x</text:p>";

describe("odsText", () => {
  it("decodes as SheetJS does, across chunk boundaries", () => {
    // Overlong "<", a 4-byte character and a truncated sequence at the end,
    // around more text than one chunk holds.
    const bytes = new Uint8Array([
      ...utf8("a".repeat(40_000)),
      0xc0,
      0xbc,
      ...utf8("é😀".repeat(20_000)),
      0xe2,
    ]);
    const text = odsText(bytes);
    expect(text.slice(0, 40_001)).toBe(`${"a".repeat(40_000)}<`);
    expect(text.slice(40_001, -1)).toBe("é😀".repeat(20_000));
    expect(text.charCodeAt(text.length - 1)).toBe(0x2000);
    expect(odsText(utf8("plain"))).toBe("plain");
  });
});

describe("repeatedCells against SheetJS", () => {
  // Each case builds 30 rows x 40 columns of one cell, or more, in a way a
  // plain reading of the attributes would miss. The guard must count at
  // least what SheetJS builds, beyond the one cell each case writes.
  const cases: [string, Uint8Array][] = [
    [
      "plain attributes",
      utf8(
        document(
          `<table:table-row table:number-rows-repeated="30"><table:table-cell table:number-columns-repeated="40">${filled}</table:table-cell></table:table-row>`,
        ),
      ),
    ],
    [
      "attribute names in another case",
      utf8(
        document(
          `<table:table-row table:Number-Rows-Repeated="30"><table:table-cell table:NUMBER-COLUMNS-REPEATED="40">${filled}</table:table-cell></table:table-row>`,
        ),
      ),
    ],
    [
      "a repeated attribute, where the last one wins",
      utf8(
        document(
          `<table:table-row table:number-rows-repeated="1" table:number-rows-repeated="30"><table:table-cell table:number-columns-repeated="40">${filled}</table:table-cell></table:table-row>`,
        ),
      ),
    ],
    [
      "unprefixed names with a suffix",
      utf8(
        document(
          `<table:table-row number-rows-repeated_a="30"><table:table-cell number-columns-repeated_b="40">${filled}</table:table-cell></table:table-row>`,
        ),
      ),
    ],
    [
      "a count in exponent form",
      utf8(
        document(
          `<table:table-row table:number-rows-repeated="3e1"><table:table-cell table:number-columns-repeated="40">${filled}</table:table-cell></table:table-row>`,
        ),
      ),
    ],
    [
      "a number cell with no text",
      utf8(
        document(
          '<table:table-row table:number-rows-repeated="30"><table:table-cell office:value-type="float" office:value="1" table:number-columns-repeated="40"></table:table-cell></table:table-row>',
        ),
      ),
    ],
    [
      "an error cell with no paragraph",
      utf8(
        document(
          '<table:table-row table:number-rows-repeated="30"><table:table-cell office:value-type="string" calcext:value-type="error" office:string-value="#N/A" table:number-columns-repeated="40"></table:table-cell></table:table-row>',
        ),
      ),
    ],
    [
      "stray closing tags, each repeating the last cell",
      utf8(
        document(
          `<table:table-row table:number-rows-repeated="30"><table:table-cell table:number-columns-repeated="40">${filled}</table:table-cell></table:table-cell></table:table-cell></table:table-row>`,
        ),
      ),
    ],
    [
      "tag names with a suffix",
      utf8(
        document(
          `<table:table-row_a table:number-rows-repeated="30"><table:table-cell_b table:number-columns-repeated="40">${filled}</table:table-cell_b></table:table-row_a>`,
        ),
      ),
    ],
    [
      "UOF tag names",
      utf8(
        document(
          `<行 number-rows-repeated="30"><数据 number-columns-repeated="40">${filled}</数据></行>`,
        ),
      ),
    ],
    [
      "a comment inside a tag name",
      utf8(
        document(
          `<table:table-ro<!-- -->w table:number-rows-repeated="30"><table:table-cell table:number-columns-repeated="40">${filled}</table:table-cell></table:table-row>`,
        ),
      ),
    ],
    [
      "an overlong encoding of <",
      (() => {
        const text = utf8(
          document(
            `#table:table-row table:number-rows-repeated="30"><table:table-cell table:number-columns-repeated="40">${filled}</table:table-cell></table:table-row>`,
          ),
        );
        const at = text.indexOf(0x23);
        return new Uint8Array([
          ...text.subarray(0, at),
          0xc0,
          0xbc,
          ...text.subarray(at + 1),
        ]);
      })(),
    ],
    [
      "UTF-16 after a byte order mark",
      (() => {
        const text = document(
          `<table:table-row table:number-rows-repeated="30"><table:table-cell table:number-columns-repeated="40">${filled}</table:table-cell></table:table-row>`,
        );
        const out = new Uint8Array(2 + text.length * 2);
        out.set([0xff, 0xfe]);
        for (let i = 0; i < text.length; i += 1) {
          out[2 + i * 2] = text.charCodeAt(i) & 0xff;
          out[3 + i * 2] = text.charCodeAt(i) >> 8;
        }
        return out;
      })(),
    ],
  ];

  it.each(cases)("counts %s as SheetJS builds them", (name, content) => {
    // SheetJS decodes overlong UTF-8 only without Buffer, as in the worker;
    // under node it uses Buffer, which rejects it.
    const built =
      name === "an overlong encoding of <" ? 1200 : cellsBuilt(content);
    expect(built).toBeGreaterThanOrEqual(1200);
    const counted = repeatedCells(odsText(content), MAX_REPEATED_CELLS);
    expect(counted).toBeGreaterThanOrEqual(built - 1);
  });
});
