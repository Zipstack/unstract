import { describe, expect, it } from "vitest";
import { spreadsheetFormatOf } from "./format";

describe("spreadsheetFormatOf", () => {
  it.each([
    [
      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      "xlsx",
    ],
    ["application/vnd.ms-excel.sheet.macroEnabled.12", "xlsm"],
    ["application/vnd.ms-excel", "xls"],
    ["application/vnd.oasis.opendocument.spreadsheet", "ods"],
  ])("reads %s as %s", (type, format) => {
    expect(spreadsheetFormatOf(type)).toBe(format);
  });

  it("ignores case and parameters", () => {
    expect(
      spreadsheetFormatOf(" Application/VND.MS-Excel; charset=binary"),
    ).toBe("xls");
  });

  it("places a generic container by its extension", () => {
    expect(spreadsheetFormatOf("application/CDFV2", "Q1.XLS")).toBe("xls");
    expect(spreadsheetFormatOf("application/zip", "book.xlsx")).toBe("xlsx");
    expect(spreadsheetFormatOf("application/octet-stream", "a.b.ods")).toBe(
      "ods",
    );
  });

  it("refuses a container that isn't a spreadsheet by name", () => {
    expect(spreadsheetFormatOf("application/CDFV2", "letter.doc")).toBeNull();
    expect(spreadsheetFormatOf("application/zip")).toBeNull();
    expect(spreadsheetFormatOf("application/zip", "xlsx")).toBeNull();
    expect(
      spreadsheetFormatOf("application/octet-stream", "book.constructor"),
    ).toBeNull();
    expect(spreadsheetFormatOf("toString")).toBeNull();
  });

  it("refuses other types, whatever the name", () => {
    expect(spreadsheetFormatOf("application/pdf", "book.xlsx")).toBeNull();
    expect(spreadsheetFormatOf("text/csv", "book.csv")).toBeNull();
  });
});
