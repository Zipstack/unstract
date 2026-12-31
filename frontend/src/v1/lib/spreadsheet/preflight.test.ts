import {
  craftedZip,
  encryptedXlsxBytes,
  odsDocument,
  odsWithContent,
  sampleWorkbook,
  storedZip,
  withDeclaredSize,
  withEntryText,
  workbookBytes,
  zipBytes,
} from "@v1/test/fixtures/spreadsheets";
import { describe, expect, it } from "vitest";
import { CFB, read } from "xlsx";
import { odsExpansion } from "./odsCells";
import { containerOf, preflight } from "./preflight";

const MANIFEST = "META-INF/manifest.xml";

describe("containerOf", () => {
  it("names each signature", () => {
    expect(containerOf(workbookBytes(sampleWorkbook(), "xlsx"))).toBe("zip");
    expect(containerOf(workbookBytes(sampleWorkbook(), "xls"))).toBe("cfb");
    expect(containerOf(new Uint8Array([0x09, 0x04, 0x06, 0x00]))).toBe("biff");
    expect(containerOf(new Uint8Array([0x09, 0x01]))).toBeNull();
    expect(containerOf(new TextEncoder().encode("<html>"))).toBeNull();
    expect(containerOf(new Uint8Array())).toBeNull();
  });
});

describe("preflight", () => {
  it.each([
    "xlsx",
    "xlsm",
    "xls",
    "ods",
  ] as const)("passes a real %s", async (format) => {
    expect(
      await preflight(workbookBytes(sampleWorkbook(), format), format),
    ).toBeNull();
  });

  it("passes an encrypted xlsx through to SheetJS, which names the password", async () => {
    expect(await preflight(encryptedXlsxBytes(), "xlsx")).toBeNull();
  });

  it("refuses bytes that are not the declared format", async () => {
    const xlsx = workbookBytes(sampleWorkbook(), "xlsx");
    const xls = workbookBytes(sampleWorkbook(), "xls");
    expect(await preflight(xlsx, "xls")).toEqual({ kind: "unsupported" });
    expect(await preflight(xls, "ods")).toEqual({ kind: "unsupported" });
    expect(
      await preflight(new TextEncoder().encode("a,b\n1,2"), "xlsx"),
    ).toEqual({
      kind: "unsupported",
    });
  });

  it("refuses a zip that declares more than the unpacked limit", async () => {
    const bomb = withDeclaredSize(
      workbookBytes(sampleWorkbook(), "xlsx"),
      60 * 1024 * 1024,
    );
    expect(await preflight(bomb, "xlsx")).toEqual({
      kind: "too-large",
      limit: "unpacked",
    });
  });

  it("refuses a zip whose local headers alone declare too much", async () => {
    const bomb = workbookBytes(sampleWorkbook(), "xlsx").slice();
    const view = new DataView(bomb.buffer);
    for (let at = 0; at + 30 <= bomb.byteLength; at += 1) {
      if (view.getUint32(at, true) === 0x04034b50) {
        view.setUint32(at + 22, 60 * 1024 * 1024, true);
      }
    }
    expect(await preflight(bomb, "xlsx")).toEqual({
      kind: "too-large",
      limit: "unpacked",
    });
  });

  it("refuses a zip that unpacks past the limit while declaring nothing", async () => {
    // Both headers say 0; SheetJS would inflate all of it regardless.
    const bomb = craftedZip({
      content: new Uint8Array(101 * 1024 * 1024),
      deflate: true,
      localSize: 0,
      centralSize: 0,
    });
    expect(await preflight(bomb, "xlsx")).toEqual({
      kind: "too-large",
      limit: "unpacked",
    });
  });

  it("refuses an ods whose repeated cells expand past the limit", async () => {
    const content =
      "<office:document-content><table:table>" +
      '<table:table-row table:number-rows-repeated="4000000">' +
      "<table:table-cell><text:p>x</text:p></table:table-cell>" +
      "</table:table-row></table:table></office:document-content>";
    const ods = zipBytes({
      [MANIFEST]: "<manifest:manifest/>",
      "content.xml": content,
    });
    expect(await preflight(ods, "ods")).toEqual({
      kind: "too-large",
      limit: "unpacked",
    });
  });

  it("refuses a zip whose files send SheetJS to another reader", async () => {
    const ods = workbookBytes(sampleWorkbook(), "ods");
    const xlsx = workbookBytes(sampleWorkbook(), "xlsx");
    // SheetJS reads an ods named .xlsx as an ods, past the ods checks.
    expect(await preflight(ods, "xlsx")).toEqual({ kind: "unsupported" });
    expect(await preflight(xlsx, "ods")).toEqual({ kind: "unsupported" });
    // With no [Content_Types].xml SheetJS reads a nested Index.zip, which
    // no check here sees.
    const zip = CFB.utils.cfb_new();
    CFB.utils.cfb_add(zip, "Index.zip", xlsx);
    const nested = new Uint8Array(
      CFB.write(zip, { fileType: "zip", type: "array" }),
    );
    expect(await preflight(nested, "xlsx")).toEqual({ kind: "unsupported" });
  });

  it("checks every content.xml SheetJS may take", async () => {
    const bomb =
      "<table:table>" +
      '<table:table-row table:number-rows-repeated="4000000">' +
      "<table:table-cell><text:p>x</text:p></table:table-cell>" +
      "</table:table-row></table:table>";
    // Added unchecked, so both names stay: SheetJS takes the first match,
    // ignoring case, and the bomb comes first.
    const zip = CFB.utils.cfb_new();
    for (const [name, text] of [
      ["/META-INF/manifest.xml", "<manifest:manifest/>"],
      ["Content.XML", bomb],
      ["content.xml", "<table:table/>"],
    ]) {
      CFB.utils.cfb_add(zip, name, new TextEncoder().encode(text), {
        unsafe: true,
      });
    }
    const ods = new Uint8Array(
      CFB.write(zip, { fileType: "zip", type: "array" }),
    );
    expect(await preflight(ods, "ods")).toEqual({
      kind: "too-large",
      limit: "unpacked",
    });
  });

  it("accepts the ods of a real sheet", async () => {
    const ods = workbookBytes(sampleWorkbook(), "ods");
    expect(await preflight(ods, "ods")).toBeNull();
  });

  it.each([
    ["xlsm", "cfb", encryptedXlsxBytes()],
    ["xls", "biff", new Uint8Array([0x09, 0x04, 0x06, 0x00, 0, 0])],
  ] as const)("passes a %s in a %s container", async (format, _container, bytes) => {
    expect(await preflight(bytes, format)).toBeNull();
  });

  it("refuses a broken zip", async () => {
    const broken = workbookBytes(sampleWorkbook(), "xlsx").slice(0, 200);
    expect(await preflight(broken, "xlsx")).toEqual({ kind: "unsupported" });
  });

  it("finds an encrypted ods by its manifest", async () => {
    const manifest =
      '<manifest:manifest><manifest:file-entry manifest:full-path="content.xml">' +
      "<manifest:encryption-data/></manifest:file-entry></manifest:manifest>";
    for (const compression of [false, true]) {
      const ods = zipBytes(
        { [MANIFEST]: manifest, "content.xml": "x" },
        compression,
      );
      expect(await preflight(ods, "ods")).toEqual({ kind: "encrypted" });
    }
    const plain = zipBytes({ [MANIFEST]: "<manifest:manifest/>" });
    expect(await preflight(plain, "ods")).toBeNull();
  });

  it("refuses an ods whose manifest cannot be read", async () => {
    const ods = zipBytes({ [MANIFEST]: "x".repeat(2 * 1024 * 1024) });
    expect(await preflight(ods, "ods")).toEqual({ kind: "unsupported" });
  });
});

describe("preflight on markup SheetJS expands", () => {
  const TOO_LARGE = { kind: "too-large", limit: "unpacked" };
  const SHEET = "xl/worksheets/sheet1.xml";
  const utf8 = (text: string) => new TextEncoder().encode(text);
  const xlsx = () => workbookBytes(sampleWorkbook(), "xlsx");
  const table = (rows: string) =>
    odsDocument(`<table:table table:name="S">${rows}</table:table>`);

  it("refuses a hyperlink over more cells than the limit", async () => {
    const link = (ref: string) =>
      withEntryText(xlsx(), SHEET, (xml) =>
        xml.replace(
          "</sheetData>",
          `</sheetData><hyperlinks><hyperlink ref="${ref}" display="x"/></hyperlinks>`,
        ),
      );
    expect(await preflight(link("A1:XFD1048576"), "xlsx")).toEqual(TOO_LARGE);
    expect(await preflight(link("A1:B20"), "xlsx")).toBeNull();
  });

  it("refuses a column range past Excel's last column", async () => {
    const columns = (max: string) =>
      withEntryText(xlsx(), SHEET, (xml) =>
        xml.replace(
          "<sheetData",
          `<cols><col min="1" max="${max}" width="9" customWidth="1"/></cols><sheetData`,
        ),
      );
    expect(await preflight(columns("20000000"), "xlsx")).toEqual(TOO_LARGE);
    expect(await preflight(columns("16384"), "xlsx")).toBeNull();
  });

  it("refuses an ods that repeats a long text across many cells", async () => {
    const long = `<text:p>${"x".repeat(100_000)}</text:p>`;
    const repeated = (columns: number) =>
      odsWithContent(
        table(
          `<table:table-row><table:table-cell table:number-columns-repeated="${columns}">${long}</table:table-cell></table:table-row>`,
        ),
      );
    expect(await preflight(repeated(1000), "ods")).toEqual(TOO_LARGE);
    expect(await preflight(repeated(10), "ods")).toBeNull();
  });

  it("refuses an ods whose text:s asks for too many spaces", async () => {
    const spaces = (count: number) =>
      odsWithContent(
        table(
          `<table:table-row><table:table-cell><text:p>a<text:s text:c="${count}"/>b</text:p></table:table-cell></table:table-row>`,
        ),
      );
    expect(await preflight(spaces(100_000_000), "ods")).toEqual(TOO_LARGE);
    expect(await preflight(spaces(20), "ods")).toBeNull();
  });

  it("refuses an ods whose paragraph is closed again and again", async () => {
    const closes = (count: number) =>
      odsWithContent(
        table(
          `<table:table-row><table:table-cell><text:p>${"x".repeat(1000)}${"</text:p>".repeat(count)}</table:table-cell></table:table-row>`,
        ),
      );
    expect(await preflight(closes(100_000), "ods")).toEqual(TOO_LARGE);
    expect(await preflight(closes(1), "ods")).toBeNull();
  });

  it.each([
    ["a self-closing frame", "<draw:frame/>"],
    ["shapes opened and closed", "<table:shapes></table:shapes>"],
    ["a self-closing settings tag", "<office:settings/>"],
  ])("refuses an ods that rereads all it holds after %s", async (_, reset) => {
    const rereads = (closes: number) =>
      odsWithContent(
        table(
          `<table:table-row><table:table-cell><text:p>${"x".repeat(100_000)}</text:p></table:table-cell><table:table-cell><text:p>y</text:p>${reset}${"</text:p>".repeat(closes)}</table:table-cell></table:table-row>`,
        ),
      );
    expect(await preflight(rereads(1000), "ods")).toEqual(TOO_LARGE);
    expect(await preflight(rereads(1), "ods")).toBeNull();
  });

  it("refuses an ods that rereads its earlier spaces after a frame", async () => {
    const rereads = (closes: number) =>
      odsWithContent(
        table(
          `<table:table-row><table:table-cell><text:p>a<text:s text:c="1000000"/></text:p></table:table-cell><table:table-cell><text:p>y</text:p><draw:frame/>${"</text:p>".repeat(closes)}</table:table-cell></table:table-row>`,
        ),
      );
    expect(await preflight(rereads(10), "ods")).toEqual(TOO_LARGE);
    expect(await preflight(rereads(1), "ods")).toBeNull();
  });

  it("counts at least the text SheetJS rereads after a frame", () => {
    const content = table(
      `<table:table-row><table:table-cell><text:p>${"x".repeat(1000)}</text:p></table:table-cell><table:table-cell><text:p>y</text:p><draw:frame/>${"</text:p>".repeat(20)}<text:p>z</text:p></table:table-cell></table:table-row>`,
    );
    const sheet = read(odsWithContent(content), { type: "array", dense: true })
      .Sheets.S;
    const built = String(sheet?.["!data"]?.[0]?.[1]?.v ?? "");
    expect(built.length).toBeGreaterThan(20 * 1000);
    expect(odsExpansion(content).text).toBeGreaterThanOrEqual(built.length);
  });

  const hostile = table(
    '<table:table-row table:number-rows-repeated="4000000"><table:table-cell><text:p>x</text:p></table:table-cell></table:table-row>',
  );
  const odsEntries = [
    {
      name: "mimetype",
      data: utf8("application/vnd.oasis.opendocument.spreadsheet"),
    },
    { name: "META-INF/manifest.xml", data: utf8("<manifest:manifest/>") },
  ];

  it("refuses an entry whose local header gives another name", async () => {
    const renamed = storedZip([
      ...odsEntries,
      { name: "content.xmm", localName: "content.xml", data: utf8(hostile) },
    ]);
    expect(await preflight(renamed, "ods")).toEqual({ kind: "unsupported" });
  });

  it("reads a stored entry as far as SheetJS does when the central zip64 size is larger", async () => {
    const benign = hostile.indexOf("<table:table-row");
    const zip = storedZip([
      ...odsEntries,
      {
        name: "content.xml",
        data: utf8(hostile),
        localSize: benign,
        centralZip64Compressed: utf8(hostile).length,
      },
    ]);
    expect(await preflight(zip, "ods")).toEqual(TOO_LARGE);
  });

  it("refuses a workbook SheetJS would read as xlsb", async () => {
    const binary = withEntryText(xlsx(), "[Content_Types].xml", (xml) =>
      xml.replace('PartName="/xl/workbook.xml"', 'PartName="/xl/workbook.bin"'),
    );
    expect(await preflight(binary, "xlsx")).toEqual({ kind: "unsupported" });
  });

  it("refuses a sheet SheetJS would read with its binary reader", async () => {
    const binary = withEntryText(xlsx(), "xl/_rels/workbook.xml.rels", (xml) =>
      xml.replace("worksheets/sheet1.xml", "worksheets/sheet1.bin"),
    );
    expect(await preflight(binary, "xlsx")).toEqual({ kind: "unsupported" });
  });

  it("passes an xlsm whose macros sit in a .bin part", async () => {
    const macros = withEntryText(
      workbookBytes(sampleWorkbook(), "xlsm"),
      "xl/_rels/workbook.xml.rels",
      (xml) =>
        xml.replace(
          "</Relationships>",
          '<Relationship Id="rId99" Type="http://schemas.microsoft.com/office/2006/relationships/vbaProject" Target="vbaProject.bin"/></Relationships>',
        ),
    );
    expect(await preflight(macros, "xlsm")).toBeNull();
  });
});
