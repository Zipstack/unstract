import { describe, expect, it } from "vitest";
import { documentKindOf, documentSourceFor } from "./documentSource";

const DATA = new Uint8Array([1, 2, 3]);

describe("documentKindOf", () => {
  it.each([
    ["application/pdf", undefined, { kind: "pdf" }],
    ["application/PDF; charset=binary", undefined, { kind: "pdf" }],
    [
      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      "a.xlsx",
      { kind: "spreadsheet", format: "xlsx" },
    ],
    [
      "application/vnd.ms-excel.sheet.macroEnabled.12",
      "a.xlsm",
      { kind: "spreadsheet", format: "xlsm" },
    ],
    [
      "application/vnd.ms-excel",
      "a.xls",
      { kind: "spreadsheet", format: "xls" },
    ],
    [
      "application/vnd.oasis.opendocument.spreadsheet",
      "a.ods",
      { kind: "spreadsheet", format: "ods" },
    ],
    ["text/plain", "a.txt", { kind: "text" }],
    ["text/csv", "a.csv", { kind: "text" }],
    ["image/png", "a.png", { kind: "image" }],
    ["image/jpeg", "a.jpg", { kind: "image" }],
  ])("%s (%s) is %o", (type, name, kind) => {
    expect(documentKindOf(type, name)).toEqual(kind);
  });

  it("places a generic container by its spreadsheet extension", () => {
    expect(documentKindOf("application/CDFV2", "Old.XLS")).toEqual({
      kind: "spreadsheet",
      format: "xls",
    });
    expect(documentKindOf("application/zip", "book.xlsx")).toEqual({
      kind: "spreadsheet",
      format: "xlsx",
    });
    expect(documentKindOf("application/octet-stream", "sheet.ods")).toEqual({
      kind: "spreadsheet",
      format: "ods",
    });
  });

  it("shows nothing for a container that isn't a spreadsheet, or has no name", () => {
    expect(documentKindOf("application/CDFV2", "letter.doc")).toBeNull();
    expect(documentKindOf("application/zip", "noextension")).toBeNull();
    expect(documentKindOf("application/zip")).toBeNull();
    expect(documentKindOf("application/zip", "book.")).toBeNull();
  });

  it("shows nothing for types the viewer can't render", () => {
    expect(
      documentKindOf(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "a.xlsx",
      ),
    ).toBeNull();
    expect(documentKindOf("application/vnd.ms-powerpoint", "a.ppt")).toBeNull();
  });
});

describe("documentSourceFor", () => {
  it("gives a PDF as bytes", () => {
    expect(
      documentSourceFor({ data: DATA, contentType: "application/pdf" }),
    ).toEqual({ kind: "data", data: DATA });
  });

  it("gives a spreadsheet with its format and name", () => {
    expect(
      documentSourceFor({
        data: DATA,
        contentType: "application/vnd.ms-excel",
        name: "q3.xls",
      }),
    ).toEqual({
      kind: "spreadsheet",
      data: DATA,
      format: "xls",
      name: "q3.xls",
    });
  });

  it("decodes text as UTF-8", () => {
    const data = new TextEncoder().encode("a,b\nrésumé,2");
    expect(documentSourceFor({ data, contentType: "text/csv" })).toEqual({
      kind: "text",
      text: "a,b\nrésumé,2",
    });
  });

  it("places a spreadsheet sent as a generic container by its name", () => {
    expect(
      documentSourceFor({
        data: DATA,
        contentType: "application/CDFV2",
        name: "book.xls",
      }),
    ).toEqual({
      kind: "spreadsheet",
      data: DATA,
      format: "xls",
      name: "book.xls",
    });
  });

  it.each([
    [
      "Windows-1252, as Excel on Windows saves a CSV",
      // "Müller,1.200 €"
      [
        0x4d, 0xfc, 0x6c, 0x6c, 0x65, 0x72, 0x2c, 0x31, 0x2e, 0x32, 0x30, 0x30,
        0x20, 0x80,
      ],
    ],
    [
      "UTF-16LE with a byte order mark",
      [
        0xff,
        0xfe,
        ...[..."Müller,1.200 €"].flatMap((ch) => {
          const code = ch.charCodeAt(0);
          return [code & 0xff, code >> 8];
        }),
      ],
    ],
    [
      "UTF-16BE with a byte order mark",
      [
        0xfe,
        0xff,
        ...[..."Müller,1.200 €"].flatMap((ch) => {
          const code = ch.charCodeAt(0);
          return [code >> 8, code & 0xff];
        }),
      ],
    ],
    [
      "UTF-8 with a byte order mark",
      [0xef, 0xbb, 0xbf, ...new TextEncoder().encode("Müller,1.200 €")],
    ],
  ])("decodes text in %s", (_, bytes) => {
    expect(
      documentSourceFor({
        data: new Uint8Array(bytes),
        contentType: "text/csv",
      }),
    ).toEqual({ kind: "text", text: "Müller,1.200 €" });
  });

  it("gives an image only with a URL for it", () => {
    const file = { data: DATA, contentType: "image/png", name: "scan.png" };
    expect(documentSourceFor(file)).toBeNull();
    expect(documentSourceFor(file, "blob:x")).toEqual({
      kind: "image",
      url: "blob:x",
      alt: "scan.png",
    });
  });

  it("gives null for a type it can't show", () => {
    expect(
      documentSourceFor({ data: DATA, contentType: "application/msword" }),
    ).toBeNull();
  });
});
