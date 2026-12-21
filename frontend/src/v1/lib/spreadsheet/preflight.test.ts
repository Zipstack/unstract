import {
  craftedZip,
  encryptedXlsxBytes,
  sampleWorkbook,
  withDeclaredSize,
  workbookBytes,
  zipBytes,
} from "@v1/test/fixtures/spreadsheets";
import { describe, expect, it } from "vitest";
import { MAX_REPEATED_CELLS } from "./limits";
import { containerOf, preflight, repeatedCells } from "./preflight";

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
