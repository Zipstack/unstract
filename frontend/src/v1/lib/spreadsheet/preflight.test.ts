import {
  encryptedXlsxBytes,
  sampleWorkbook,
  withDeclaredSize,
  workbookBytes,
  zipBytes,
} from "@v1/test/fixtures/spreadsheets";
import { describe, expect, it } from "vitest";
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
