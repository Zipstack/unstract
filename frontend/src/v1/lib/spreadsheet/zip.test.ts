import { withDeclaredSize, zipBytes } from "@v1/test/fixtures/spreadsheets";
import { describe, expect, it } from "vitest";
import { readZipDirectory, readZipEntry, ZipError } from "./zip";

const ENTRIES = { "a.txt": "hello", "dir/b.xml": "<x>".repeat(500) };

function problemOf(run: () => unknown): string | null {
  try {
    run();
    return null;
  } catch (error) {
    return error instanceof ZipError ? error.problem : "other";
  }
}

describe("readZipDirectory", () => {
  it("lists every entry with the sizes it declares", () => {
    const { entries, unpackedBytes } = readZipDirectory(zipBytes(ENTRIES));
    const names = entries.map((entry) => entry.name);
    expect(names).toEqual(expect.arrayContaining(["a.txt", "dir/b.xml"]));
    const a = entries.find((entry) => entry.name === "a.txt");
    expect(a?.uncompressedSize).toBe(5);
    expect(unpackedBytes).toBe(
      entries.reduce((sum, entry) => sum + entry.uncompressedSize, 0),
    );
    expect(unpackedBytes).toBeGreaterThanOrEqual(5 + 1500);
  });

  it("reports what the central directory claims, not what the data holds", () => {
    const bomb = withDeclaredSize(zipBytes(ENTRIES), 200 * 1024 * 1024);
    expect(readZipDirectory(bomb).unpackedBytes).toBeGreaterThanOrEqual(
      400 * 1024 * 1024,
    );
  });

  it("refuses bytes with no end record", () => {
    expect(problemOf(() => readZipDirectory(new Uint8Array(10)))).toBe(
      "malformed",
    );
    expect(problemOf(() => readZipDirectory(new Uint8Array(100)))).toBe(
      "malformed",
    );
  });

  it("refuses a zip64 archive", () => {
    const zip = zipBytes(ENTRIES);
    expect(
      problemOf(() => readZipDirectory(withDeclaredSize(zip, 0xffffffff))),
    ).toBe("zip64");
    const view = new DataView(zip.buffer);
    const end = zip.byteLength - 22;
    expect(view.getUint32(end, true)).toBe(0x06054b50);
    const zip64 = zip.slice();
    new DataView(zip64.buffer).setUint16(end + 10, 0xffff, true);
    expect(problemOf(() => readZipDirectory(zip64))).toBe("zip64");
  });

  it("refuses a directory that points past its own end", () => {
    const zip = zipBytes(ENTRIES).slice();
    const end = zip.byteLength - 22;
    new DataView(zip.buffer).setUint32(end + 16, end, true);
    expect(problemOf(() => readZipDirectory(zip))).toBe("malformed");
  });

  it("refuses a directory whose entries are not where it says", () => {
    const zip = zipBytes(ENTRIES).slice();
    const end = zip.byteLength - 22;
    const view = new DataView(zip.buffer);
    const offset = view.getUint32(end + 16, true);
    view.setUint32(offset, 0, true);
    expect(problemOf(() => readZipDirectory(zip))).toBe("malformed");
  });
});

describe("readZipEntry", () => {
  it.each([
    false,
    true,
  ])("reads an entry (deflated: %s)", async (compression) => {
    const zip = zipBytes(ENTRIES, compression);
    const entry = readZipDirectory(zip).entries.find(
      (e) => e.name === "dir/b.xml",
    );
    if (!entry) {
      throw new Error("missing entry");
    }
    const text = new TextDecoder().decode(
      await readZipEntry(zip, entry, 10_000),
    );
    expect(text).toBe(ENTRIES["dir/b.xml"]);
  });

  it.each([
    false,
    true,
  ])("stops at the limit whatever the entry declares (deflated: %s)", async (compression) => {
    const zip = zipBytes(ENTRIES, compression);
    const entry = readZipDirectory(zip).entries.find(
      (e) => e.name === "dir/b.xml",
    );
    if (!entry) {
      throw new Error("missing entry");
    }
    await expect(readZipEntry(zip, entry, 100)).rejects.toBeInstanceOf(
      ZipError,
    );
  });

  it("refuses an entry with no local header or an unknown method", async () => {
    const zip = zipBytes(ENTRIES);
    const [entry] = readZipDirectory(zip).entries;
    await expect(
      readZipEntry(zip, { ...entry, localOffset: zip.byteLength - 4 }, 100),
    ).rejects.toBeInstanceOf(ZipError);
    await expect(
      readZipEntry(zip, { ...entry, method: 99 }, 100),
    ).rejects.toBeInstanceOf(ZipError);
    await expect(
      readZipEntry(zip, { ...entry, compressedSize: zip.byteLength }, 100),
    ).rejects.toBeInstanceOf(ZipError);
  });
});
